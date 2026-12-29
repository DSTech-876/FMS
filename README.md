# Government Chemist FMS — Phase 1 (Backend Foundation)

Implementation-ready backend for the Financial Management System: branch
budgeting, role-based access control, approval lifecycle, audit logging, and
in-app notifications. See `docs/REQUIREMENTS.md` for the full specification
(assumptions, permission matrix, state machine, acceptance criteria, and
phased milestones).

This slice is a JSON API (Flask) plus server-rendered account pages (sign in,
sign up, password reset, user approval); Phase 2 adds the full responsive
dashboard described in the system purpose.

## Web pages
Browsing to `/` redirects to the sign-in page (API clients such as `curl`
still get the JSON service summary).

| Page | Purpose |
|---|---|
| `/login` | Sign in with username or email |
| `/signup` | Request an account. New accounts are **inactive** (role `viewer`) until an administrator approves them; admins get an in-app notification |
| `/forgot-password` | Request a password reset (same response whether or not the account exists) |
| `/reset-password/<token>` | Choose a new password. Links are signed, expire after 1 hour and work once |
| `/dashboard` | Landing page after sign-in |
| `/admin/users` | Admins approve (assign role + branch) or reject sign-ups, edit users (username, email, role, branch), disable/re-enable or delete accounts, and issue reset links. See [User administration](#user-administration) |
| `/budgets` | Budget list. Branch Heads / Director HRM&A see their branch's budgets; the Director, Finance & Accounts sees a **review queue** of submitted budgets from every branch; read-only roles see all |
| `/budgets/new` | Branch users start a monthly, quarterly or yearly budget for their own branch |
| `/admin/branches` | Admins assign each branch's head and import the department's yearly cash-flow workbook as the account-by-account reference ceiling shared by every branch. A reference can be updated until a branch submits a budget for that fiscal year |
| `/budgets/<id>` | Add, edit or remove line items while the budget is a draft or returned for revision (blank months spread the annual amount evenly), submit for review; the Director, Finance & Accounts marks it under review and approves, denies or returns it with a comment. Yearly submissions require an imported department reference and cannot push the combined submitted, under-review and approved branch allocations above any account's ceiling. The chart-of-account picker has a search box (code or description words), and each line item can be tagged with an **activity** |
| `/budgets/<id>/line-items/<item_id>/edit` | Change a line item's account, activity, annual amount or monthly figures (audited as `BUDGET_LINE_ITEM_UPDATED`) |
| `/budgets/summary` | Director, Finance & Accounts only: **summary sheet** totalling line items from every branch by activity and object (chart-of-account line), with activity subtotals and totals by object class. Search by activity and by object (code prefix such as `21.1` or words such as `salaries`), and filter by fiscal year, branch and status (drafts excluded by default) |
| `/budgets/summary.xlsx` | Download the filtered summary sheet as Excel (audited as `BUDGET_SUMMARY_EXPORTED`) |
| `/budgets/<id>/export.xlsx` | Download one budget as an Excel workbook in the `Cash flow.xlsx` layout |
| `/budgets/export.xlsx` | Download every budget matching the list filters (branch, fiscal year, status) consolidated into one `Cash flow.xlsx`-layout workbook; the filters must resolve to a single fiscal year |

Branch heads get a three-step guide on the dashboard (create a draft → add
line items → submit for review) and a "Waiting for you to submit" list of
drafts and returned budgets, including the reviewer's comment. Every page has a
light/dark mode toggle in the top bar; the choice is remembered per browser and
defaults to the operating-system setting.

### Excel export
Exports reuse `Cash flow.xlsx` as a template, so the downloaded file keeps the
department's rows, styling and formulas. Each line item's annual amount goes in
the **Budget** column and its monthly figures in the April–March columns of the
row with the matching Obj/S1/S2/S3 code; "Total to Date", "Balance on Budget",
section subtotals and **TOTAL HEAD** are left as live formulas. Month headers
and the title reflect the budget's fiscal year and branch. Links to the
external source workbook are removed, and section subtotals are made to span
their whole section. Lines whose code isn't in the template are listed on an
extra "Unmapped lines" sheet. Every download is written to the audit log
(`BUDGET_EXPORTED`). Set `FMS_CASHFLOW_TEMPLATE` to use a different template
path.

Password reset delivery: when `FMS_SMTP_HOST` is set the link is emailed.
Without SMTP, administrators receive an in-app notification and issue a link
from **Users → Issue reset link**, then share it with the user directly.

Web settings (all optional, set in `.env`):

| Variable | Default | Purpose |
|---|---|---|
| `FMS_ALLOW_SIGNUP` | `1` | Set `0` to disable self-service sign-up |
| `FMS_PASSWORD_MIN_LENGTH` | `10` | Minimum password length |
| `FMS_PASSWORD_RESET_MAX_AGE` | `3600` | Reset link lifetime (seconds) |
| `FMS_BASE_URL` | request host | Public URL used in emailed links, e.g. `http://10.1.20.156:8088` |
| `FMS_SMTP_HOST`, `FMS_SMTP_PORT` (`587`), `FMS_SMTP_USER`, `FMS_SMTP_PASSWORD`, `FMS_SMTP_STARTTLS` (`1`), `FMS_MAIL_FROM` | — | Outgoing email |
| `FMS_SECURE_COOKIES` | `0` | Set `1` once served over HTTPS |

All web forms are CSRF-protected; sign-up, approval, rejection and password
resets are written to the audit log.

### User administration
Every action on `/admin/users` is written to the audit log with the acting
administrator, and before/after values where relevant:

| Action | Audit entry | Notes |
|---|---|---|
| Edit | `USER_UPDATED` (changed fields only) | Usernames/emails must stay unique; Branch Head and Director, HRM&A need a branch. Admins cannot change their own role. Moving a branch head to another branch unassigns them as head of the old one (`BRANCH_UPDATED`) |
| Disable | `USER_DISABLED` | The user is signed out immediately and cannot sign in; any branch-head assignment is cleared (`BRANCH_UPDATED`) |
| Enable | `USER_ENABLED` | Restores a disabled account with its existing role and branch |
| Delete | `USER_DELETED` (snapshot of the account) | Only for accounts with no budgets, decisions or audit-log activity of their own — disable those instead so the history keeps pointing at a real account. Their notifications are removed |

Administrators cannot disable or delete their own account, and the last active
administrator can never be removed.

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
pip install -r requirements-dev.txt   # requirements.txt alone for production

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
It loads settings from `.env` if present and writes the gunicorn master PID
to `fms.pid` (`/run/fms/fms.pid` under systemd), used by `update.sh` for
zero-downtime reloads. Other overridable env vars: `FMS_BIND_HOST`,
`FMS_WORKERS`, `FMS_THREADS`, `FMS_TIMEOUT`, `FMS_PID_FILE`.

Workers use gunicorn's `gthread` class (`--threads`, default 4 per worker)
so idle keep-alive connections (e.g. browser tabs left open to the API)
don't block an entire worker and trigger spurious `WORKER TIMEOUT` log
entries, which can happen with the default `sync` worker class.

## Updating from GitHub
`update.sh` fast-forwards the deployed checkout to the latest commit on
`origin/main`, lists the changed files, reinstalls dependencies, applies
pending migrations, and gracefully reloads the running server (via `SIGHUP`)
if the gunicorn PID file is present. Migrations (`flask db upgrade`) run on
every invocation, even when the checkout is already up to date:
```bash
./update.sh
FMS_BRANCH=develop ./update.sh   # track a different branch
FMS_FORCE=1 ./update.sh          # re-run deps/migrations/reload even if unchanged
```
The last successfully deployed commit is recorded in `.deployed_rev`, so if a
run fails after pulling (e.g. a pip or migration error) the next run retries.
Both `run.sh` and `update.sh` load settings from `.env` (override with
`FMS_ENV_FILE`).

## Auto-start on boot + auto-update (systemd)
On the Linux server, clone the repo as a non-root service user and run the
installer once:
```bash
sudo useradd --system --create-home fms
sudo git clone https://github.com/DSTech-876/FMS.git /opt/fms
sudo chown -R fms: /opt/fms
cd /opt/fms && sudo FMS_USER=fms ./deploy/install.sh
```
The installer:
- creates `.venv`, installs dependencies, and writes `.env` (port `8088`,
  generated `FMS_SECRET_KEY`, SQLite DB in `instance/fms.db`) if missing;
- applies migrations and seeds branches/chart of accounts, creating the
  `admin` user (random password printed once unless `FMS_ADMIN_PASSWORD` is set);
- installs and enables `fms.service` (runs `run.sh`; pulls from GitHub via
  `update.sh` before every start, including boot) and `fms-update.timer`
  (pulls every 5 minutes and hot-reloads; set `FMS_UPDATE_INTERVAL`);
- opens the port in `ufw`/`firewalld` if active, and waits for `/healthz`.

Verify / test:
```bash
curl http://<server-ip>:8088/healthz        # {"status":"ok"}
curl http://<server-ip>:8088/               # service info + API endpoint list
curl -c cookies -H 'Content-Type: application/json' \
     -d '{"username":"admin","password":"<password>"}' \
     http://<server-ip>:8088/api/auth/login
curl -b cookies http://<server-ip>:8088/api/branches
```
Operations: `systemctl status fms`, `journalctl -u fms -f`,
`journalctl -u fms-update`, `systemctl reload fms`, `systemctl list-timers fms-update.timer`.
To change the port, edit `FMS_PORT` in `.env` and `sudo systemctl restart fms`.
If the GitHub repo is private, give the `fms` user read access (e.g. a deploy
key in `~fms/.ssh` with an SSH remote URL) so unattended `git fetch` works.
The checkout must not be edited by hand on the server; local changes block
the fast-forward and are reported in `journalctl -u fms-update`.

## Tests
```bash
pytest -q
```
61 tests cover: authentication, the web sign-in/sign-up/password-reset
pages, the permission matrix (allowed/forbidden per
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
| `/api/budgets/<id>/line-items` | POST | Add a chart-of-account line item (optional `activity`) |
| `/api/budgets/<id>/line-items/<item_id>` | PUT | Edit a line item (`account_id`, `activity`, `annual_amount`, `monthly_amounts`) while Draft/Returned |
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
  web/                                    # sign-in, sign-up, password reset, user approval pages
  templates/, static/                     # Jinja templates and CSS for the web pages
  chart_of_accounts/loader.py             # parses Cash flow.xlsx into ChartOfAccount rows
docs/REQUIREMENTS.md                      # full specification for this phase
migrations/                               # Alembic migrations
tests/                                    # pytest suite
seed.py, wsgi.py
run.sh, update.sh                         # serve on :8088 / pull from GitHub + reload
deploy/                                   # install.sh + systemd unit templates
```
