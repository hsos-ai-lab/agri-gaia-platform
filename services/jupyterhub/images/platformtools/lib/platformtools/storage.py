# SPDX-FileCopyrightText: 2024 Osnabrück University of Applied Sciences
# SPDX-FileContributor: Andreas Schliebitz
# SPDX-FileContributor: Henri Graf
# SPDX-FileContributor: Jonas Tüpker
# SPDX-FileContributor: Lukas Hesse
# SPDX-FileContributor: Maik Fruhner
# SPDX-FileContributor: Prof. Dr.-Ing. Heiko Tapken
# SPDX-FileContributor: Tobias Wamhof
#
# SPDX-License-Identifier: MIT

import os
import json
import requests
import subprocess

from contextlib import ExitStack
from glob import glob

from minio import Minio
from minio.credentials import WebIdentityProvider

from platformtools.constants import BACKEND_URL, MOUNT_POINT, MODEL_FORMATS
from platformtools.auth import (
    get_access_token,
    fetch_auth_tokens,
    load_tokens,
    BackendAuth,
)


class PlatformStorage(Minio):
    def __init__(self):
        fetch_auth_tokens()  # TODO: refresh
        self._endpoint = "minio:9000"
        self._endpoint_url = f"http://{self._endpoint}"

        self._credentials = self._get_credentials_provider(
            self._endpoint_url, load_tokens
        )

        super().__init__(
            self._endpoint,
            access_key=None,
            secret_key=None,
            session_token=None,
            secure=False,
            region=None,
            http_client=None,
            credentials=self._credentials,
        )

        self.datasets = DatasetStorage(self)
        self.models = ModelStorage(self)
        self.services = ServiceStorage(self)

    def _get_credentials_provider(
        self,
        s3_endpoint_url,
        credentials_func=None,
    ):
        assert credentials_func
        return WebIdentityProvider(jwt_provider_func=credentials_func, sts_endpoint=s3_endpoint_url)

    def mount_bucket(self, bucket_name):
        bucket_mount_point = os.path.join(MOUNT_POINT, bucket_name)
        os.makedirs(bucket_mount_point, exist_ok=True)
        subprocess.run(
            [
                "mount-s3.sh",
                "-t",
                get_access_token(),
                "-s",
                self._endpoint_url,
                "-b",
                bucket_name,
                "-m",
                bucket_mount_point,
            ],
            check=True,
            text=True,
        )

    def mount_bucket_for_object(self, s3_object):
        return self.mount_bucket(s3_object["bucket_name"])

    def get_mounted_path_for_object(self, s3_object):
        bucket = s3_object["bucket_name"]
        loc = s3_object["minio_location"]
        return f"{MOUNT_POINT}/{bucket}/{loc}"

    def mount_bucket_for_service(self, service):
        return self.mount_bucket(service["bucket_name"])

    def get_mounted_path_for_service(self, service):
        bucket = service["bucket_name"]
        name = service["name"]
        return f"{MOUNT_POINT}/{bucket}/services/{name}/"


class DatasetStorage:
    def __init__(self, mc: PlatformStorage) -> None:
        self.mc = mc

    def list(self):
        r = requests.get(f"{BACKEND_URL}/datasets", auth=BackendAuth())
        r.raise_for_status()
        return r.json()

    def file_metadata(self, dataset):
        """Returns per-file metadata from the RO-Crate the dataset was imported with.

        Only available for datasets imported from an ARC. Each entry has the
        file's ``path`` (relative to the dataset's mounted root, see
        ``PlatformStorage.get_mounted_path_for_object``), the ``sample`` it was
        taken from, that sample's ``characteristics`` (e.g. "Infection Label")
        and the ``parameters`` of the process that produced it (e.g. "Latitude").
        """
        r = requests.get(
            f"{BACKEND_URL}/datasets/{dataset['id']}/ro-crate/files", auth=BackendAuth()
        )
        r.raise_for_status()
        return r.json()


class ModelStorage:
    def __init__(self, mc: PlatformStorage) -> None:
        self.mc = mc

    def list(self):
        r = requests.get(f"{BACKEND_URL}/models", auth=BackendAuth())
        r.raise_for_status()
        return r.json()

    def create(
        self,
        name,
        model_file_path,
        description,
        format,
        labels=None,
        dataset_id=None,
        notebook_path=None,
    ):
        """Creates a new model entry in the platform from a local model file.

        Args:
            name: Display name for the model. Required.
            model_file_path: Path to the model file to upload. Required.
            description: Human-readable description of the model. Required.
            format: One of MODEL_FORMATS. Required.
            labels: Optional list of Agrovoc keyword URIs to attach to the model.
            dataset_id: Optional ID of the dataset (see `PlatformStorage.datasets.list()`)
                this model was trained on or derived from.
            notebook_path: Path to the notebook that produced the model; it is stored
                next to the model and included when the model is pushed to GitLab.
                Defaults to the running notebook, as last saved to disk, so save the
                notebook before calling this. Pass False to upload no notebook.

        Returns:
            The created model's JSON representation, as returned by the platform API.
        """
        if not name or not name.strip():
            raise ValueError("name is required.")
        if not description or not description.strip():
            raise ValueError("description is required.")
        if format not in MODEL_FORMATS:
            raise ValueError(f"format must be one of {MODEL_FORMATS}, got '{format}'.")
        if not model_file_path or not os.path.isfile(model_file_path):
            raise ValueError(f"model_file_path '{model_file_path}' does not exist.")

        data = [("name", name), ("description", description), ("format", format)]
        if dataset_id is not None:
            data.append(("dataset_id", dataset_id))
        for label in labels or []:
            data.append(("labels", label))

        if notebook_path is None:
            notebook_path = _running_notebook_path()
            if notebook_path is None:
                print("Could not find the running notebook; uploading the model without it.")
            else:
                print(f"Uploading the notebook '{notebook_path}' as last saved to disk.")
        if notebook_path and not os.path.isfile(notebook_path):
            raise ValueError(f"notebook_path '{notebook_path}' does not exist.")

        with ExitStack() as stack:
            files = {
                "modelfile": (
                    os.path.basename(model_file_path),
                    stack.enter_context(open(model_file_path, "rb")),
                )
            }
            if notebook_path:
                files["notebook"] = (
                    os.path.basename(notebook_path),
                    stack.enter_context(open(notebook_path, "rb")),
                )
            r = requests.post(
                f"{BACKEND_URL}/models", auth=BackendAuth(), data=data, files=files
            )
        r.raise_for_status()
        return r.json()


def _running_notebook_path():
    """Returns the path of the notebook this kernel belongs to, or None.

    Jupyter Server passes the notebook's path, relative to its root directory, to
    the kernel as JPY_SESSION_NAME; the kernel itself runs in the notebook's folder.
    """
    session = os.environ.get("JPY_SESSION_NAME")
    if not session or not session.endswith(".ipynb"):
        return None
    candidates = [
        session,
        os.path.join(os.path.expanduser("~"), session),
        os.path.join(os.getcwd(), os.path.basename(session)),
    ]
    return next((c for c in candidates if os.path.isfile(c)), None)


class ServiceStorage:
    def __init__(self, mc: PlatformStorage) -> None:
        self.mc = mc

    def list(self):
        r = requests.get(f"{BACKEND_URL}/integrated-services", auth=BackendAuth())
        r.raise_for_status()
        return r.json()

    def get_definition(self, service):
        sp = self.mc.get_mounted_path_for_service(
            service
        )  # '/home/jovyan/.buckets/maik/services/bright/'
        path_splits = sp.split(os.sep)
        path = path_splits[:-2]
        name = path_splits[-2]
        path.extend(["definitions", name, f"{name}.json"])
        sp = os.path.join("/", *path)
        with open(sp, "r") as sdf:
            return json.load(sdf)

    def list_endpoints(self, service):
        # '/home/jovyan/.buckets/maik/services/bright/'
        endpoints_path = self.mc.get_mounted_path_for_service(service)

        if not os.path.exists(endpoints_path):
            print("Service has no called endpoints, yet. Please do a request first.")

        return [call.split("/")[-1] for call in glob(f"{endpoints_path}/*")]

    def list_calls(self, service, endpoint):
        endpoints_path = self.mc.get_mounted_path_for_service(service)

        return [call.split("/")[-1] for call in glob(f"{endpoints_path}/{endpoint}/*")]

    def list_call_history(self, service, endpoint, call):
        endpoints_path = self.mc.get_mounted_path_for_service(service)

        return [
            call.split("/")[-1]
            for call in glob(f"{endpoints_path}/{endpoint}/{call}/*")
        ]

    def get_call_data(self, service, endpoint, call, time, requested_data="output"):
        file_path = os.path.join(
            self.mc.get_mounted_path_for_service(service),
            endpoint,
            call,
            time,
            f"{requested_data}.json",
        )

        if not os.path.exists(file_path):
            print("No such service call or data.")

        with open(file_path, "r") as data:
            return json.load(data)
