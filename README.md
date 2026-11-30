# Government Chemist FMS — Phase 1 (Backend Foundation)

Implementation-ready backend for the Financial Management System: branch
budgeting, role-based access control, approval lifecycle, audit logging, and
in-app notifications. See `docs/REQUIREMENTS.md` for the full specification
(assumptions, permission matrix, state machine, acceptance criteria, and
phased milestones).

This slice is a JSON API (Flask) with no rendered UI; Phase 2 adds the
responsive dashboard described in the system purpose.

## Stack
- Python 3.12, Flask, Flask-SQLAlchemy, Flask-Migrate (Alembic), Flask-Login
- SQLite for development/tests; any SQLAlchemy-supported database (e.g.
  PostgreSQL) via `FMS_DATABASE_URL` in production
- Password hashing via Werkzeug (PBKDF2); session-based auth (swap for SSO in
  a later phase by replacing `fms/auth`)

## Setup
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Apply database migrations
export FLASK_APP=wsgi.py
export FMS_DATABASE_URL=sqlite:///fms_dev.db   # or a Postgres URL
export FMS_SECRET_KEY=$(python -c "import secrets; print(secrets.token_hex(32))")
flask db upgrade

# Seed branches, an admin user, and the chart of accounts from Cash flow.xlsx
export FMS_ADMIN_PASSWORD='ChangeMe123!'
python seed.py

# Run the dev server
flask run
```

## Hosting on a custom port (production)
`run.sh` serves the app with gunicorn, bound to port `8088` by default:
```bash
./run.sh                   # http://0.0.0.0:8088
FMS_PORT=9000 ./run.sh     # override the port
```
It writes the gunicorn master PID to `fms.pid`, used by `update.sh` for
zero-downtime reloads. Other overridable env vars: `FMS_BIND_HOST`,
`FMS_WORKERS`, `FMS_THREADS`, `FMS_TIMEOUT`, `FMS_PID_FILE`.

Workers use gunicorn's `gthread` class (`--threads`, default 4 per worker)
so idle keep-alive connections (e.g. browser tabs left open to the API)
don't block an entire worker and trigger spurious `WORKER TIMEOUT` log
entries, which can happen with the default `sync` worker class.

## Updating from GitHub
`update.sh` fast-forwards the deployed checkout to the latest commit on
`origin/main`, reinstalls dependencies, applies pending migrations, and
gracefully reloads the running server (via `SIGHUP`) if `fms.pid` is present:
```bash
./update.sh
FMS_BRANCH=develop ./update.sh   # track a different branch
```

## Tests
```bash
pytest -q
```
39 tests cover: authentication, the permission matrix (allowed/forbidden per
role), the full budget state machine, validation/reconciliation rules,
duplicate-submission prevention, branch-head reassignment auditing,
audit-log scoping, and notification recipient isolation.

## Database migrations
Alembic migrations live in `migrations/`. After changing a model:
```bash
flask db migrate -m "Describe the change"
flask db upgrade
```

## API overview
| Endpoint | Method | Purpose |
|---|---|---|
| `/api/auth/login` | POST | Session login |
| `/api/auth/logout` | POST | Session logout |
| `/api/auth/me` | GET | Current user |
| `/api/branches` | GET | List branches |
| `/api/branches/<id>/head` | POST | Reassign branch head (admin; audited) |
| `/api/budgets` | GET/POST | List/create budget submissions |
| `/api/budgets/<id>` | GET | View a submission |
| `/api/budgets/<id>/line-items` | POST | Add a chart-of-account line item |
| `/api/budgets/<id>/submit` | POST | Draft/Returned → Submitted |
| `/api/budgets/<id>/start-review` | POST | Submitted → Under Review |
| `/api/budgets/<id>/decide` | POST | Approve/Deny/Return (comment required for Deny/Return) |
| `/api/notifications` | GET | Current user's notifications |
| `/api/notifications/<id>/read` | POST | Mark as read |
| `/api/audit` | GET | Audit log (scope depends on role) |

## Security-sensitive decisions
- Every write/read endpoint enforces permissions server-side via
  `fms/rbac.py::requires_permission` — the client never controls access.
- Financial totals (`total_to_date`, `balance`) are always recomputed
  server-side; client-submitted totals are ignored.
- State transitions, their `DecisionHistory` row, `AuditLog` row, and any
  `Notification` are written and committed together so they succeed or roll
  back as a unit.
- `AuditLog` is append-only; no update/delete route exists for it.
- Secrets (`FMS_SECRET_KEY`, `FMS_DATABASE_URL`, `FMS_ADMIN_PASSWORD`) are
  read from environment variables only.

## Project layout
```
fms/
  config.py, extensions.py, rbac.py      # configuration, DB/login setup, permission matrix
  models/                                 # User, Branch, ChartOfAccount, Budget*, AuditLog, Notification
  auth/, branches/, budgets/, notifications/, audit/   # blueprints + service layers
  chart_of_accounts/loader.py             # parses Cash flow.xlsx into ChartOfAccount rows
docs/REQUIREMENTS.md                      # full specification for this phase
migrations/                               # Alembic migrations
tests/                                    # pytest suite
seed.py, wsgi.py
```
