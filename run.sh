#!/usr/bin/env bash
# Start the FMS backend with gunicorn on a custom port (default 8088).
#
# Usage:
#   ./run.sh                 # bind 0.0.0.0:8088
#   FMS_PORT=9000 ./run.sh   # override the port
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"

# Load deployment settings (FMS_PORT, FMS_SECRET_KEY, FMS_DATABASE_URL, ...).
# gunicorn does not read .env itself, so export everything from it here.
FMS_ENV_FILE="${FMS_ENV_FILE:-.env}"
if [ -f "${FMS_ENV_FILE}" ]; then
  # Preserve explicitly-set environment variables (e.g.
  # `FMS_PORT=9000 ./run.sh`) so they take precedence over the .env file's
  # defaults instead of being silently overwritten by it.
  preset="$(env | grep -E '^FMS_[A-Z0-9_]*=' || true)"
  set -a
  # shellcheck disable=SC1090
  source "${FMS_ENV_FILE}"
  set +a
  if [ -n "${preset}" ]; then
    while IFS= read -r line; do
      export "${line?}"
    done <<< "${preset}"
  fi
fi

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
