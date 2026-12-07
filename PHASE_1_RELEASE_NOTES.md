# Phase 1 Release Notes — Government Chemist FMS Backend

**Commit:** `a2a5539`  
**Status:** ✅ All 39 tests passing. Ready for review.

## Scope
Phase 1 delivers a production-ready JSON API backend with:
- Role-based access control (7 roles, permission matrix enforced server-side)
- Budget submission lifecycle (Draft → Submitted → Under Review → Approved/Denied/Returned for Revision)
- Financial validation (monthly reconciliation, negative-balance detection, duplicate-submission prevention)
- Audit logging (append-only, transactional, role-scoped)
- In-app notifications (recipient-scoped, read/unread tracking)
- Chart-of-account ingestion from the provided `Cash flow.xlsx` workbook (400 rows)

## What's included
- **docs/REQUIREMENTS.md** – Full specification: assumptions, entities, permission matrix, state machine, acceptance criteria, phased milestones
- **fms/** – Flask app with SQLAlchemy models, RBAC layer, service business logic, and JSON API blueprints
- **migrations/** – Alembic schema migrations
- **tests/** – 39 pytest cases (auth, permissions, lifecycle, validation, audit, notifications)
- **seed.py** – Initialize database with branches, admin user, and chart-of-accounts
- **README.md** – Setup, run, and test instructions

## Key design decisions
1. **Permission matrix is centralized** (`fms/rbac.py`). Every route enforces checks server-side. Business logic can adjust all permission boundaries in one file.
2. **Financial state transitions are transactional**. Submission state, decision history, audit log entry, and notifications all commit together or roll back as one unit.
3. **Chart-of-accounts is seeded from your workbook**. The loader (`fms/chart_of_accounts/loader.py`) parses the 4-segment government code structure.
4. **Government Chemist/Deputy are read-only oversight roles** (by assumption). Budget approval is exclusively Director for Finance and Accounts. This can be changed in `fms/rbac.py` if incorrect.

## Validation & testing
- 39 pytest cases cover: auth login/logout, per-role allowed/forbidden actions on every endpoint, the full budget lifecycle (create → edit → submit → review → decide), deny/return comment requirements, resubmission after return, terminal-state immutability, duplicate-submission rejection, reconciliation failures, negative-balance detection, branch-head reassignment auditing, audit-log scoping by role, and notification recipient isolation.
- Smoke-tested migrations, seed script, and running app with real `Cash flow.xlsx` workbook (400 chart-of-account rows inserted).

## Setup
```bash
# Install dependencies
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt   # requirements.txt alone for production

# Configure environment
export FMS_DATABASE_URL=sqlite:///fms_dev.db
export FMS_SECRET_KEY=$(python -c "import secrets; print(secrets.token_hex(32))")
export FMS_ADMIN_PASSWORD='ChangeMe123!'

# Run migrations and seed
export FLASK_APP=wsgi.py
flask db upgrade
python seed.py

# Start dev server
flask run  # http://localhost:5000/healthz

# Run tests
pytest -q
```

## API endpoints
| Method | Path | Purpose |
|--------|------|---------|
| POST | `/api/auth/login` | Session login |
| POST | `/api/auth/logout` | Session logout |
| GET | `/api/auth/me` | Current user |
| GET | `/api/branches` | List branches |
| POST | `/api/branches/<id>/head` | Reassign branch head (Admin + audit) |
| GET/POST | `/api/budgets` | List/create submissions |
| GET | `/api/budgets/<id>` | View submission |
| POST | `/api/budgets/<id>/line-items` | Add account line item |
| POST | `/api/budgets/<id>/submit` | Submit (Draft/Returned → Submitted) |
| POST | `/api/budgets/<id>/start-review` | Start review (Submitted → Under Review) |
| POST | `/api/budgets/<id>/decide` | Approve/deny/return (comment required for deny/return) |
| GET | `/api/notifications` | Current user's notifications |
| POST | `/api/notifications/<id>/read` | Mark notification as read |
| GET | `/api/audit` | Audit log (role-scoped) |

## Next steps (Phase 2+)
- Responsive dashboard UI (role-based views, status badges, review queue, forms)
- Scheduled deadline notifications (cron/Celery job)
- Export/reporting (PDF, XLSX)
- SSO integration (replace `fms/auth/routes.py`)
- Production deployment guide (containerization, secrets manager, structured logging)
