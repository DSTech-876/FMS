#!/usr/bin/env bash
# Pull the latest FMS code from GitHub, update dependencies, apply database
# migrations (on every run, even when the code is unchanged), and gracefully
# reload the running gunicorn server (started via ./run.sh).
#
# Usage:
#   ./update.sh                  # pull "origin main" and reload
#   FMS_BRANCH=develop ./update.sh
#   FMS_FORCE=1 ./update.sh      # re-run deps/migrations/reload even if unchanged
set -euo pipefail

# Everything runs inside main() so bash parses the whole script before
# executing it; otherwise a `git merge` that rewrites this file mid-run could
# make bash execute garbage.
main() {
  cd "$(dirname "${BASH_SOURCE[0]}")"

  FMS_ENV_FILE="${FMS_ENV_FILE:-.env}"
  if [ -f "${FMS_ENV_FILE}" ]; then
    # Preserve explicitly-set environment variables (e.g.
    # `FMS_BRANCH=develop ./update.sh`) so they take precedence over the
    # .env file's defaults instead of being silently overwritten by it.
    local preset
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

  local remote="${FMS_REMOTE:-origin}"
  local branch="${FMS_BRANCH:-main}"
  local pid_file="${FMS_PID_FILE:-fms.pid}"
  local rev_file=".deployed_rev"

  # Prevent overlapping runs (boot-time pull vs. the periodic timer). Wait
  # for any in-progress update/restart instead of skipping, so fms.service
  # never starts against a half-updated checkout.
  exec 9>".update.lock"
  flock 9

  local before_rev after_rev deployed_rev
  before_rev="$(git rev-parse HEAD)"

  echo "==> Fetching latest changes from ${remote}/${branch}"
  if git fetch --quiet "${remote}" "${branch}"; then
    if ! git merge --ff-only --quiet "${remote}/${branch}"; then
      echo "!! Cannot fast-forward to ${remote}/${branch}. The server checkout has" >&2
      echo "!! local commits or modified files; inspect with 'git status'." >&2
      return 1
    fi
  else
    # Don't return early: a previous run may have merged code but failed to
    # install dependencies or migrate. Fall through so the check below
    # either confirms HEAD was fully deployed or completes that deployment
    # (failing, and so blocking startup, if it still can't).
    echo "!! Fetch failed (offline?); deploying current checkout" >&2
  fi
  after_rev="$(git rev-parse HEAD)"

  if [ "${before_rev}" != "${after_rev}" ]; then
    echo "==> Updated ${before_rev} -> ${after_rev}; changed files:"
    git --no-pager diff --name-status "${before_rev}" "${after_rev}" | sed 's/^/    /'
  fi

  # Compare against the last *successfully deployed* revision, so a run that
  # failed after pulling (e.g. pip/migration error) is retried next time.
  if [ -d ".venv" ]; then
    # venv's activate script references unset variables, which trips `set -u`.
    set +u
    # shellcheck disable=SC1091
    source .venv/bin/activate
    set -u
  fi
  export FLASK_APP=wsgi.py

  deployed_rev="$(cat "${rev_file}" 2>/dev/null || true)"
  if [ "${deployed_rev}" = "${after_rev}" ] && [ -z "${FMS_FORCE:-}" ]; then
    # Always apply migrations (a no-op when the schema is current) so a
    # database that is new, restored or otherwise behind the code is upgraded
    # even when the checkout itself hasn't changed.
    echo "==> Applying database migrations"
    flask db upgrade
    echo "==> Already up to date (${after_rev})"
    return 0
  fi

  echo "==> Installing/updating Python dependencies"
  pip install --quiet --disable-pip-version-check --retries 10 --timeout 60 -r requirements.txt

  echo "==> Applying database migrations"
  flask db upgrade

  echo "${after_rev}" > "${rev_file}"

  if [ -f "${pid_file}" ] && kill -0 "$(cat "${pid_file}")" 2>/dev/null; then
    echo "==> Reloading running server (pid $(cat "${pid_file}"))"
    kill -HUP "$(cat "${pid_file}")"
  else
    echo "==> No running server detected; skipping reload"
  fi

  echo "==> Update complete (${after_rev})"
}

main "$@"
