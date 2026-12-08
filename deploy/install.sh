#!/usr/bin/env bash
# One-time installer: sets up the venv, .env, database, and systemd units so
# FMS starts on boot (on port 8088 by default) and auto-updates from GitHub.
#
# Usage (from the repository checkout on the server):
#   sudo ./deploy/install.sh
#
# Optional environment overrides:
#   FMS_USER=fms                 user that owns the checkout and runs the app
#                                (default: owner of the checkout directory)
#   FMS_PORT=8088                listening port (only used when creating .env)
#   FMS_ADMIN_PASSWORD=...       initial 'admin' password (random if unset)
#   FMS_UPDATE_INTERVAL=5min     how often to pull from GitHub
#   FMS_BRANCH=main              branch to track
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "Run as root: sudo $0" >&2
  exit 1
fi
if ! command -v systemctl >/dev/null || [ ! -d /run/systemd/system ]; then
  echo "systemd is required for auto-start on boot." >&2
  exit 1
fi

FMS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FMS_USER="${FMS_USER:-$(stat -c %U "${FMS_DIR}")}"
FMS_GROUP="$(id -gn "${FMS_USER}")"
FMS_UPDATE_INTERVAL="${FMS_UPDATE_INTERVAL:-5min}"
FMS_BRANCH="${FMS_BRANCH:-main}"

if [ "${FMS_USER}" = "root" ]; then
  echo "!! Refusing to run FMS as root. Create a service user, e.g.:" >&2
  echo "!!   sudo useradd --system --create-home fms && sudo chown -R fms: ${FMS_DIR}" >&2
  echo "!! then re-run with FMS_USER=fms." >&2
  exit 1
fi

as_user() { runuser -u "${FMS_USER}" -- "$@"; }

echo "==> Installing FMS from ${FMS_DIR} as user ${FMS_USER}"
chown -R "${FMS_USER}:${FMS_GROUP}" "${FMS_DIR}"
chmod +x "${FMS_DIR}/run.sh" "${FMS_DIR}/update.sh"

if ! python3 -m venv --help >/dev/null 2>&1 || ! python3 -c 'import ensurepip' 2>/dev/null; then
  echo "!! python3-venv is missing. Install it (e.g. 'apt install python3-venv') and re-run." >&2
  exit 1
fi

cd "${FMS_DIR}"
if [ ! -x .venv/bin/python ]; then
  echo "==> Creating virtualenv"
  as_user python3 -m venv .venv
fi
echo "==> Installing Python dependencies"
pip_opts=(--disable-pip-version-check --retries 10 --timeout 60)
# Distro-bundled pip in a fresh venv can be old; upgrading is best-effort.
as_user .venv/bin/pip install --quiet "${pip_opts[@]}" --upgrade pip || true
if ! as_user .venv/bin/pip install --quiet "${pip_opts[@]}" -r requirements.txt; then
  echo "!! pip install failed; retrying verbosely to show why (last lines):" >&2
  if ! as_user .venv/bin/pip install "${pip_opts[@]}" -v -r requirements.txt >/tmp/fms-pip.log 2>&1; then
    tail -n 40 /tmp/fms-pip.log >&2
    echo "!! Full log: /tmp/fms-pip.log" >&2
    echo "!! 'from versions: none' means pip got no usable answer from the package index. Check:" >&2
    echo "!!  - network/DNS/TLS: curl -I https://pypi.org/simple/packaging/" >&2
    echo "!!  - proxy (sudo drops it): sudo FMS_USER=${FMS_USER} https_proxy=\$https_proxy http_proxy=\$http_proxy $0" >&2
    echo "!!  - custom index/mirror: sudo -u ${FMS_USER} ${FMS_DIR}/.venv/bin/pip config debug" >&2
    exit 1
  fi
fi

if [ ! -f .env ]; then
  echo "==> Creating .env"
  secret="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
  cat > .env <<ENV
# FMS deployment settings (read by run.sh / update.sh / flask CLI).
FMS_PORT=${FMS_PORT:-8088}
FMS_BIND_HOST=0.0.0.0
FMS_SECRET_KEY=${secret}
# Relative SQLite paths resolve inside ./instance/
FMS_DATABASE_URL=sqlite:///fms.db
FMS_BRANCH=${FMS_BRANCH}
# Optional: public URL and SMTP for emailed password-reset links. Without
# SMTP, admins issue reset links from the Users page instead.
#FMS_BASE_URL=http://<server-ip>:${FMS_PORT:-8088}
#FMS_SMTP_HOST=
#FMS_SMTP_USER=
#FMS_SMTP_PASSWORD=
#FMS_MAIL_FROM=fms@example.gov
ENV
  chown "${FMS_USER}:${FMS_GROUP}" .env
  chmod 600 .env
fi
chown "${FMS_USER}:${FMS_GROUP}" .env
chmod 600 .env
port="$(grep -E '^FMS_PORT=' .env | tail -1 | cut -d= -f2)"
port="${port:-8088}"

echo "==> Applying database migrations"
as_user bash -c 'set -a; source .env; set +a; FLASK_APP=wsgi.py .venv/bin/flask db upgrade'

admin_note=""
if ! as_user bash -c 'set -a; source .env; set +a; .venv/bin/python -c "
from fms import create_app
from fms.models import User
app = create_app()
with app.app_context():
    raise SystemExit(0 if User.query.filter_by(username=\"admin\").first() else 1)
"' 2>/dev/null; then
  if [ -z "${FMS_ADMIN_PASSWORD:-}" ]; then
    FMS_ADMIN_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_urlsafe(12))')"
    admin_note="Generated admin password: ${FMS_ADMIN_PASSWORD}  (save it now; it is not stored)"
  fi
fi
echo "==> Seeding reference data"
as_user env FMS_ADMIN_PASSWORD="${FMS_ADMIN_PASSWORD:-}" bash -c \
  'set -a; source .env; set +a; .venv/bin/python seed.py'
as_user git rev-parse HEAD > .deployed_rev
chown "${FMS_USER}:${FMS_GROUP}" .deployed_rev

# Show the generated admin credential now: seed.py has already created the
# account at this point, so it must not be lost if a later step (systemd
# restart, health check) fails.
[ -n "${admin_note}" ] && echo "==> ${admin_note}"

echo "==> Installing systemd units"
render() {
  sed -e "s|@FMS_DIR@|${FMS_DIR}|g" \
      -e "s|@FMS_USER@|${FMS_USER}|g" \
      -e "s|@FMS_GROUP@|${FMS_GROUP}|g" \
      -e "s|@FMS_UPDATE_INTERVAL@|${FMS_UPDATE_INTERVAL}|g" \
      "deploy/$1.in" > "/etc/systemd/system/$1"
}
render fms.service
render fms-update.service
render fms-update.timer
systemctl daemon-reload
systemctl enable fms.service fms-update.timer
systemctl restart fms.service
systemctl restart fms-update.timer

if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then
  echo "==> Opening port ${port}/tcp in ufw"
  ufw allow "${port}/tcp"
elif command -v firewall-cmd >/dev/null && firewall-cmd --state >/dev/null 2>&1; then
  echo "==> Opening port ${port}/tcp in firewalld"
  firewall-cmd --permanent --add-port="${port}/tcp" && firewall-cmd --reload
fi

echo "==> Waiting for FMS to respond on port ${port}"
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:${port}/healthz" >/dev/null 2>&1; then
    echo "==> FMS is up: http://$(hostname -I 2>/dev/null | awk '{print $1}'):${port}/"
    exit 0
  fi
  sleep 2
done
echo "!! FMS did not respond; check: journalctl -u fms -n 100" >&2
exit 1
