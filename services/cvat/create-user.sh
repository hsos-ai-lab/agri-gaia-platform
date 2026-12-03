#!/usr/bin/env bash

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

# The values reach Python through the environment and a quoted heredoc,
# so a quote in a name or email is never parsed as code.
export CU_USERNAME="${1}"
export CU_EMAIL="${2}"
export CU_PASSWORD="${3}"
export CU_FIRST_NAME="${4}"
export CU_LAST_NAME="${5}"

cat <<'EOF' | python3 "${HOME}/manage.py" shell && echo "User ${CU_USERNAME} created!"
import os
from django.contrib.auth.models import User
env = os.environ
u = User.objects.create_user(username=env['CU_USERNAME'], email=env['CU_EMAIL'], password=env['CU_PASSWORD'])
u.first_name = env['CU_FIRST_NAME']
u.last_name = env['CU_LAST_NAME']
u.save()
EOF
