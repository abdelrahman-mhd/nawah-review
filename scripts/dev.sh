#!/usr/bin/env bash
# Local development bootstrap. Requires PostgreSQL reachable through DB_HOST.
set -euo pipefail
cd "$(dirname "$0")/.."
python backend/manage.py migrate
python backend/manage.py runserver "${1:-127.0.0.1:8000}"
