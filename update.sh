#!/usr/bin/env bash
# Pull the latest FMS code from GitHub, update dependencies/migrations, and
# gracefully reload the running gunicorn server (started via ./run.sh).
#
# Usage:
#   ./update.sh                  # pull "origin main" and reload
#   FMS_BRANCH=develop ./update.sh
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"

FMS_REMOTE="${FMS_REMOTE:-origin}"
FMS_BRANCH="${FMS_BRANCH:-main}"
FMS_PID_FILE="${FMS_PID_FILE:-fms.pid}"

echo "==> Fetching latest changes from ${FMS_REMOTE}/${FMS_BRANCH}"
git fetch "${FMS_REMOTE}" "${FMS_BRANCH}"

before_rev="$(git rev-parse HEAD)"
git merge --ff-only "${FMS_REMOTE}/${FMS_BRANCH}"
after_rev="$(git rev-parse HEAD)"

if [ "${before_rev}" = "${after_rev}" ]; then
  echo "==> Already up to date (${after_rev})"
  exit 0
fi

echo "==> Updated ${before_rev} -> ${after_rev}"

if [ -d ".venv" ]; then
  # venv's activate script references unset variables, which trips `set -u`.
  set +u
  # shellcheck disable=SC1091
  source .venv/bin/activate
  set -u
fi

echo "==> Installing/updating Python dependencies"
pip install -r requirements.txt

echo "==> Applying database migrations"
export FLASK_APP=wsgi.py
flask db upgrade

if [ -f "${FMS_PID_FILE}" ] && kill -0 "$(cat "${FMS_PID_FILE}")" 2>/dev/null; then
  echo "==> Reloading running server (pid $(cat "${FMS_PID_FILE}"))"
  kill -HUP "$(cat "${FMS_PID_FILE}")"
else
  echo "==> No running server detected; start it with ./run.sh"
fi

echo "==> Update complete"
