#!/usr/bin/env bash
# Start the FMS backend with gunicorn on a custom port (default 8088).
#
# Usage:
#   ./run.sh                 # bind 0.0.0.0:8088
#   FMS_PORT=9000 ./run.sh   # override the port
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"

FMS_PORT="${FMS_PORT:-8088}"
FMS_BIND_HOST="${FMS_BIND_HOST:-0.0.0.0}"
FMS_WORKERS="${FMS_WORKERS:-3}"
FMS_THREADS="${FMS_THREADS:-4}"
FMS_TIMEOUT="${FMS_TIMEOUT:-30}"
FMS_PID_FILE="${FMS_PID_FILE:-fms.pid}"

if [ -d ".venv" ]; then
  # venv's activate script references unset variables, which trips `set -u`.
  set +u
  # shellcheck disable=SC1091
  source .venv/bin/activate
  set -u
fi

export FLASK_APP=wsgi.py

exec gunicorn \
  --bind "${FMS_BIND_HOST}:${FMS_PORT}" \
  --workers "${FMS_WORKERS}" \
  --worker-class gthread \
  --threads "${FMS_THREADS}" \
  --timeout "${FMS_TIMEOUT}" \
  --pid "${FMS_PID_FILE}" \
  wsgi:app
