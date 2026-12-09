# Government Chemist FMS — Phase 1 Requirements

## Delivery slice (this document + code)
Phase 1 ("smallest usable release") delivers the backend foundation: data model,
role-based access control (RBAC), the budget submission/approval lifecycle, audit
logging, and in-app notifications, exposed through a JSON API with automated tests.
Phase 2+ (not in this slice) adds the rendered dashboard UI, SSO integration, and
reporting exports — see "Phased milestones" below.

## Assumptions
1. **Branches** are seeded at setup time with four defaults: `HRM&A`,
   `Analytical & Advisory`, `Executive Branch`, `Quality Assurance Branch`.
   Administrators can add, view, edit and delete branches from `/admin/branches`
   (guarded by `Permission.MANAGE_BRANCHES`), and every change is recorded as an
   audit log entry (`BRANCH_CREATED`/`BRANCH_UPDATED`/`BRANCH_DELETED`). A branch
   cannot be deleted while it still has members or budget submissions attached.
   Each branch has exactly one active head at a time (`Branch.head_user_id`);
   administrators may reassign a head, which is always recorded as an audit log
   entry (`action=BRANCH_HEAD_ASSIGNED` via the API, or `BRANCH_UPDATED` via the
   admin UI).
2. **Government Chemist** and **Deputy Government Chemist** are organization-wide
   oversight roles (read access to all branches/budgets/audit trail) but, per
   separation-of-duties, do not approve budgets themselves — approval authority is
   held by **Director for Finance and Accounts** only. This is an assumption the
   business owner should confirm; the permission matrix is centralized in
   `fms/rbac.py` so it can be adjusted in one place.
3. **Director HRM&A** acts as the branch head for HRM&A Branch in addition to any
   explicit `head_user_id` assignment (a user can hold both the role and the
   assignment).
4. **Admin** manages users, roles, and branch-head assignments, and can view (but
   not approve/deny) budgets and the audit log — admins are kept out of the
   financial approval chain.
5. Chart-of-account records are seeded from the supplied `Cash flow.xlsx`
   structure: a code built from four workbook segments (`Obj.S1.S2.S3` rendered as `ObjS1.S2.S3`, e.g. `21.1.5`), a description, and header rows
   (`S1=S2=S3=0`) that represent category subtotals (e.g. "COMPENSATION OF
   EMPLOYEES"). The summary sheet's object-code search matches whole segments
   of this rendered code: `21` or `21.1` match `21.1.5` as prefixes, whereas
   the old `2.1` form matches nothing.
6. Budget periods are one of `MONTHLY`, `QUARTERLY`, `YEARLY`, identified by
   `(period_type, fiscal_year, period_index)`.
7. "Amendment" of an approved budget is modeled as a new linked submission
   (`parent_submission_id`) that goes through the same review lifecycle rather
   than mutating approved financial rows in place.

## Entities (summary — see `fms/models/`)
- `User` (username, email, password hash, role, active flag, branch association)
- `Branch` (name, code, head_user_id)
- `ChartOfAccount` (code, obj, s1, s2, s3, description, is_header)
- `BudgetSubmission` (branch, period_type, fiscal_year, period_index, state,
  submitted_by, parent_submission_id, timestamps)
- `BudgetLineItem` (submission_id, account_id, annual_amount, monthly_amounts
  JSON[12], total_to_date, balance)
- `DecisionHistory` (submission_id, actor, from_state, to_state, comment,
  decided_at) — immutable, append-only
- `AuditLog` (actor, action, entity_type, entity_id, before/after, created_at)
- `Notification` (recipient, type, message, related_entity, read_at, created_at)

## Roles & permissions
See the permission matrix in `fms/rbac.py` (single source of truth, enforced
server-side in every route via `@requires_permission(...)`). Summary:

| Role | Submit/edit own branch budget | Approve/deny/return any budget | View all branches | Manage users/roles | Assign branch head | View audit log |
|---|---|---|---|---|---|---|
| Branch Head | ✅ (own branch) | ❌ | ❌ | ❌ | ❌ | ❌ (own branch only) |
| Director HRM&A | ✅ (HRM&A) | ❌ | ❌ | ❌ | ❌ | ❌ (own branch only) |
| Director for Finance and Accounts | ❌ | ✅ | ✅ | ❌ | ❌ | ✅ |
| Government Chemist | ❌ | ❌ | ✅ (read) | ❌ | ❌ | ✅ |
| Deputy Government Chemist | ❌ | ❌ | ✅ (read) | ❌ | ❌ | ✅ |
| Admin | ❌ | ❌ | ✅ (read) | ✅ | ✅ | ✅ |
| Viewer | ❌ | ❌ | ✅ (read) | ❌ | ❌ | ❌ |

## Budget lifecycle (state machine)
```
DRAFT --submit--> SUBMITTED --start_review--> UNDER_REVIEW --approve--> APPROVED
                                            UNDER_REVIEW --deny--> DENIED
                                            UNDER_REVIEW --return--> RETURNED_FOR_REVISION
RETURNED_FOR_REVISION --submit--> SUBMITTED (resubmission, same record)
```
- Only the submission's branch head (or Director HRM&A for HRM&A) may transition
  `DRAFT -> SUBMITTED` or `RETURNED_FOR_REVISION -> SUBMITTED`.
- Only Director for Finance and Accounts may transition out of
  `SUBMITTED`/`UNDER_REVIEW` (`approve`, `deny`, `return`), and must supply a
  comment for `deny`/`return`.
- `APPROVED` and `DENIED` are terminal for that record; further changes require a
  new amendment submission.
- Every transition writes one `DecisionHistory` row and one `AuditLog` row and
  triggers a `Notification` to the relevant actor(s).
- Duplicate-submission rule: a branch may have at most one non-terminal
  (`DRAFT`/`SUBMITTED`/`UNDER_REVIEW`/`RETURNED_FOR_REVISION`) submission per
  `(period_type, fiscal_year, period_index)`.

## Validation rules
- Each `BudgetLineItem.monthly_amounts` must have exactly 12 numeric entries for a
  `MONTHLY`-period annual submission; their sum must equal `annual_amount` within
  a configurable tolerance (default 0.01), else the submission cannot move out of
  `DRAFT`.
- `annual_amount`, every monthly amount, and `balance` must be non-negative; a
  negative `balance` (spent > budgeted) blocks submission and is flagged in the
  validation summary returned to the caller.
- `total_to_date` and `balance` are recomputed server-side on every transition,
  never trusted from client input.

## Acceptance criteria (Phase 1)
- A branch head can create a Draft budget for their own branch only (403 for any
  other branch), add line items against seeded chart-of-account codes, and submit
  it; submission is blocked if validation rules fail, with a structured error list.
- Director for Finance and Accounts can approve/deny/return any submitted budget
  with a comment; the action is recorded in `DecisionHistory` and `AuditLog`, and
  a `Notification` is created for the submitter.
- All other roles attempting approve/deny/return receive `403` and no state
  change occurs (covered by tests for every role).
- Admin reassigning a branch head creates an `AuditLog` entry
  (`BRANCH_HEAD_ASSIGNED`) with before/after user ids.
- Viewer/Government Chemist/Deputy Government Chemist can read all branches and
  budgets but every write endpoint returns `403` for them (covered by tests).
- Duplicate active submissions for the same branch/period are rejected with `409`.

## Phased milestones
- **Phase 1 (this delivery):** data model, RBAC, lifecycle, audit log,
  notifications, JSON API, automated tests, migrations.
- **Phase 2:** server-rendered/responsive dashboard UI (role-based views, status
  badges, review queue, accessible forms, validation summaries, confirmation
  dialogs), deadline-based notifications (scheduled job).
- **Phase 3:** chart-of-account import tooling from the full `Cash flow.xlsx`
  workbook, export/reporting (PDF/XLSX), SSO integration, production deployment
  guidance (containerization, secrets manager, structured logging pipeline).

## Security-sensitive decisions
- Passwords hashed with Werkzeug's `generate_password_hash` (PBKDF2); never
  stored or logged in plaintext.
- All permission checks happen server-side in `fms/rbac.py` /
  `@requires_permission`; the API never relies on the client to hide actions.
- Financial state transitions run inside a single DB transaction
  (`db.session.begin()` scope) so a line-item recompute and the resulting audit
  log/notification writes either all succeed or all roll back.
- `AuditLog` rows are append-only (no update/delete route is exposed).
- Secrets (DB URL, `SECRET_KEY`) are read from environment variables via
  `fms/config.py`, never hard-coded.
