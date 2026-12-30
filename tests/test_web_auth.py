import re

import pytest
from flask import g

from fms.models import AuditLog, Branch, Notification, User
from fms.web.security import make_reset_token

CSRF = "test-csrf-token"
GOOD_PASSWORD = "N3w-Passw0rd!"


@pytest.fixture()
def web(client):
    with client.session_transaction() as sess:
        sess["_csrf_token"] = CSRF
    return client


def post(client, url, **data):
    data.setdefault("csrf_token", CSRF)
    return client.post(url, data=data)


def web_login(client, identifier, password="Sup3rSecret!"):
    return post(client, "/login", identifier=identifier, password=password)


def test_browser_root_redirects_to_login_but_api_clients_get_json(client):
    resp = client.get("/", headers={"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"})
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/login")
    assert client.get("/", headers={"Accept": "*/*"}).get_json()["status"] == "ok"


def test_protected_page_redirects_but_api_still_401(client):
    resp = client.get("/dashboard")
    assert resp.status_code == 302 and "/login?next=/dashboard" in resp.headers["Location"]
    assert client.get("/api/auth/me").status_code == 401


def test_pages_render(client):
    for url in ("/login", "/signup", "/forgot-password"):
        resp = client.get(url)
        assert resp.status_code == 200
        assert b'name="csrf_token"' in resp.data


def test_post_without_csrf_rejected(web, users):
    resp = web.post("/login", data={"identifier": "admin", "password": "Sup3rSecret!"})
    assert resp.status_code == 400
    assert web.get("/api/auth/me").status_code == 401


def test_login_by_username_or_email_and_logout(web, users):
    resp = web_login(web, "viewer@example.gov")
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/dashboard")
    assert web.get("/dashboard").status_code == 200
    post(web, "/logout")
    assert web.get("/api/auth/me").status_code == 401
    assert web_login(web, "viewer").status_code == 302


def test_login_failure_and_unsafe_next_ignored(web, users):
    resp = web_login(web, "viewer", "wrong-password")
    assert resp.status_code == 401
    assert b"Invalid username/email or password" in resp.data
    resp = post(web, "/login", identifier="viewer", password="Sup3rSecret!",
                next="//evil.example/x")
    assert resp.headers["Location"].endswith("/dashboard")


def test_signup_creates_inactive_account_and_notifies_admins(web, users, branches):
    resp = post(web, "/signup", username="new.user", email="New.User@Example.gov",
                branch_id=str(branches["anad"].id), password=GOOD_PASSWORD,
                confirm_password=GOOD_PASSWORD)
    assert resp.status_code == 302
    user = User.query.filter_by(username="new.user").one()
    assert user.active is False and user.role == "viewer"
    assert user.email == "new.user@example.gov"
    assert user.branch_id == branches["anad"].id
    assert Notification.query.filter_by(recipient_id=users["admin"].id,
                                        related_entity_id=user.id).count() == 1
    assert AuditLog.query.filter_by(action="USER_SIGNUP", entity_id=user.id).count() == 1

    resp = web_login(web, "new.user", GOOD_PASSWORD)
    assert resp.status_code == 401 and b"awaiting administrator approval" in resp.data


@pytest.mark.parametrize("overrides, message", [
    ({"password": "short1!", "confirm_password": "short1!"}, b"at least 10"),
    ({"confirm_password": "Different-Pass1"}, b"do not match"),
    ({"username": "viewer"}, b"already taken"),
    ({"email": "VIEWER@example.gov"}, b"already exists"),
    ({"username": "a b"}, b"Username must be"),
    ({"password": "!!!!!!!!!!", "confirm_password": "!!!!!!!!!!"}, b"mix letters"),
])
def test_signup_validation(web, users, overrides, message):
    data = {"username": "someone", "email": "someone@example.gov",
            "password": GOOD_PASSWORD, "confirm_password": GOOD_PASSWORD, **overrides}
    resp = post(web, "/signup", **data)
    assert resp.status_code == 400 and message in resp.data
    assert User.query.filter_by(username="someone").count() == 0


def test_signup_can_be_disabled(app, client):
    app.config["ALLOW_SIGNUP"] = False
    assert client.get("/signup").status_code == 404


def _pending_user(db, branches=None):
    user = User(username="pending", email="pending@example.gov", role="viewer", active=False)
    user.set_password(GOOD_PASSWORD)
    db.session.add(user)
    db.session.commit()
    return user


def test_admin_approves_with_role_and_branch(web, db, users, branches):
    pending = _pending_user(db)
    web_login(web, "admin")
    resp = post(web, f"/admin/users/{pending.id}/activate", role="branch_head", branch_id="")
    assert resp.status_code == 302
    assert db.session.get(User, pending.id).active is False  # branch required

    post(web, f"/admin/users/{pending.id}/activate", role="branch_head",
         branch_id=str(branches["hrma"].id))
    user = db.session.get(User, pending.id)
    assert user.active and user.role == "branch_head" and user.branch_id == branches["hrma"].id
    assert AuditLog.query.filter_by(action="USER_ACTIVATED", entity_id=user.id).count() == 1


def test_admin_rejects_pending_account(web, db, users):
    pending = _pending_user(db)
    web_login(web, "admin")
    post(web, f"/admin/users/{pending.id}/reject")
    assert db.session.get(User, pending.id) is None
    assert AuditLog.query.filter_by(action="USER_REJECTED", entity_id=pending.id).count() == 1


def test_activate_endpoint_rejects_non_pending_accounts(web, db, users):
    # /activate must only ever apply to accounts awaiting approval, or it
    # could be used to bypass admin_edit_user's last-admin/self-role guards.
    web_login(web, "admin")
    active_user = users["viewer"]
    resp = post(web, f"/admin/users/{active_user.id}/activate", role="admin")
    assert resp.status_code == 302
    assert db.session.get(User, active_user.id).role == "viewer"
    assert AuditLog.query.filter_by(action="USER_ACTIVATED", entity_id=active_user.id).count() == 0

    post(web, f"/admin/users/{active_user.id}/disable")
    resp = post(web, f"/admin/users/{active_user.id}/activate", role="admin")
    assert resp.status_code == 302
    disabled = db.session.get(User, active_user.id)
    assert not disabled.active and disabled.role == "viewer"


def test_non_admin_cannot_manage_users(web, db, users):
    pending = _pending_user(db)
    web_login(web, "director_finance")
    assert web.get("/admin/users").status_code == 403
    assert post(web, f"/admin/users/{pending.id}/activate", role="admin").status_code == 403
    assert db.session.get(User, pending.id).active is False


def test_admin_edits_user_and_audits_changed_fields(web, db, users, branches):
    target = users["branch_head_hrma"]
    branches["hrma"].head_user_id = target.id
    db.session.commit()
    web_login(web, "admin")
    resp = post(web, f"/admin/users/{target.id}/edit", username="bh_renamed",
                email="BH@Example.gov", role="branch_head",
                branch_id=str(branches["anad"].id))
    assert resp.status_code == 302
    user = db.session.get(User, target.id)
    assert (user.username, user.email, user.branch_id) == (
        "bh_renamed", "bh@example.gov", branches["anad"].id)
    entry = AuditLog.query.filter_by(action="USER_UPDATED", entity_id=target.id).one()
    assert entry.actor_id == users["admin"].id
    assert entry.before == {"branch_id": branches["hrma"].id, "email": "branch_head_hrma@example.gov",
                            "username": "branch_head_hrma"}
    assert entry.after["username"] == "bh_renamed"
    # Moving to another branch releases the old head assignment, audited.
    assert db.session.get(Branch, branches["hrma"].id).head_user_id is None
    assert AuditLog.query.filter_by(action="BRANCH_UPDATED", entity_id=branches["hrma"].id).count() == 1


def test_admin_edit_user_validation(web, db, users, branches):
    target = users["viewer"]
    web_login(web, "admin")
    post(web, f"/admin/users/{target.id}/edit", username="viewer",
         email="admin@example.gov", role="viewer", branch_id="")  # duplicate email
    post(web, f"/admin/users/{target.id}/edit", username="viewer",
         email="viewer@example.gov", role="branch_head", branch_id="")  # branch required
    post(web, f"/admin/users/{users['admin'].id}/edit", username="admin",
         email="admin@example.gov", role="viewer", branch_id="")  # own role
    assert db.session.get(User, target.id).email == "viewer@example.gov"
    assert db.session.get(User, target.id).role == "viewer"
    assert db.session.get(User, users["admin"].id).role == "admin"
    assert AuditLog.query.filter_by(action="USER_UPDATED").count() == 0


def test_admin_disables_and_reenables_user(web, db, users, branches):
    target = users["branch_head_anad"]
    branches["anad"].head_user_id = target.id
    db.session.commit()

    # The fixture's app context is shared by every request, so Flask-Login's
    # per-request user cache in `g` must be cleared when switching clients.
    def switch():
        g.pop("_login_user", None)

    other = web.application.test_client()
    with other.session_transaction() as sess:
        sess["_csrf_token"] = CSRF
    web_login(other, "branch_head_anad")
    assert other.get("/dashboard").status_code == 200

    switch()
    web_login(web, "admin")
    post(web, f"/admin/users/{target.id}/disable")
    user = db.session.get(User, target.id)
    assert not user.active and user.disabled_at is not None and not user.is_pending
    assert db.session.get(Branch, branches["anad"].id).head_user_id is None
    assert AuditLog.query.filter_by(action="USER_DISABLED", entity_id=target.id,
                                    actor_id=users["admin"].id).count() == 1
    # Existing session ends and sign-in is refused.
    switch()
    assert other.get("/dashboard").status_code == 302
    assert web_login(other, "branch_head_anad").status_code == 401
    switch()
    # Disabled accounts are not "pending", so they cannot be rejected.
    post(web, f"/admin/users/{target.id}/reject")
    assert db.session.get(User, target.id) is not None

    post(web, f"/admin/users/{target.id}/enable")
    user = db.session.get(User, target.id)
    assert user.active and user.disabled_at is None
    assert AuditLog.query.filter_by(action="USER_ENABLED", entity_id=target.id).count() == 1
    # The pre-disable session cookie must stay dead even after re-enabling:
    # the session generation bumped on disable never rolls back.
    switch()
    assert other.get("/dashboard").status_code == 302
    assert web_login(other, "branch_head_anad").status_code == 302
    assert other.get("/dashboard").status_code == 200


def test_admin_cannot_disable_or_delete_self(web, db, users):
    admin = users["admin"]
    web_login(web, "admin")
    post(web, f"/admin/users/{admin.id}/disable")
    post(web, f"/admin/users/{admin.id}/delete")
    assert db.session.get(User, admin.id).active
    assert AuditLog.query.filter(AuditLog.action.in_(["USER_DISABLED", "USER_DELETED"])).count() == 0


def test_admin_deletes_user_without_activity(web, db, users):
    target = users["viewer"]
    db.session.add(Notification(recipient_id=target.id, type="admin_change", message="hi"))
    db.session.commit()
    web_login(web, "admin")
    post(web, f"/admin/users/{target.id}/delete")
    assert db.session.get(User, target.id) is None
    assert Notification.query.filter_by(recipient_id=target.id).count() == 0
    entry = AuditLog.query.filter_by(action="USER_DELETED", entity_id=target.id).one()
    assert entry.actor_id == users["admin"].id and entry.before["username"] == "viewer"


def test_user_with_activity_cannot_be_deleted(web, db, users):
    target = users["viewer"]
    db.session.add(AuditLog(actor_id=target.id, action="PASSWORD_RESET",
                            entity_type="User", entity_id=target.id))
    db.session.commit()
    web_login(web, "admin")
    post(web, f"/admin/users/{target.id}/delete")
    assert db.session.get(User, target.id) is not None
    assert AuditLog.query.filter_by(action="USER_DELETED").count() == 0


def test_non_admin_cannot_edit_disable_or_delete_users(web, db, users):
    target = users["viewer"]
    web_login(web, "director_finance")
    assert post(web, f"/admin/users/{target.id}/edit", username="x1x", email="x@example.gov",
                role="admin", branch_id="").status_code == 403
    assert post(web, f"/admin/users/{target.id}/disable").status_code == 403
    assert post(web, f"/admin/users/{target.id}/delete").status_code == 403
    user = db.session.get(User, target.id)
    assert user is not None and user.active and user.role == "viewer"


def test_forgot_password_without_smtp_notifies_admins_without_enumeration(web, users):
    known = post(web, "/forgot-password", identifier="viewer")
    unknown = post(web, "/forgot-password", identifier="nobody")
    assert known.status_code == unknown.status_code == 302
    assert Notification.query.filter_by(recipient_id=users["admin"].id,
                                        related_entity_id=users["viewer"].id).count() == 1


def test_forgot_password_emails_link_when_smtp_configured(app, web, users, monkeypatch):
    sent = []
    app.config["SMTP_HOST"] = "smtp.example.gov"
    app.config["BASE_URL"] = "http://fms.example.gov:8088"
    monkeypatch.setattr("fms.web.routes.send_mail",
                        lambda to, subject, body: sent.append((to, body)) or True)
    post(web, "/forgot-password", identifier="viewer@example.gov")
    assert len(sent) == 1 and sent[0][0] == "viewer@example.gov"
    link = re.search(r"http://fms\.example\.gov:8088(/reset-password/\S+)", sent[0][1]).group(1)
    assert web.get(link).status_code == 200


def test_reset_password_is_single_use(web, users):
    url = f"/reset-password/{make_reset_token(users['viewer'])}"
    assert web.get(url).status_code == 200
    resp = post(web, url, password="weak", confirm_password="weak")
    assert resp.status_code == 400

    resp = post(web, url, password=GOOD_PASSWORD, confirm_password=GOOD_PASSWORD)
    assert resp.status_code == 302
    assert web_login(web, "viewer", GOOD_PASSWORD).status_code == 302
    post(web, "/logout")
    assert web.get(url).status_code == 400  # token tied to the old password hash
    assert web_login(web, "viewer").status_code == 401


def test_reset_token_rejected_when_tampered_or_expired(app, web, users):
    token = make_reset_token(users["viewer"])
    assert web.get(f"/reset-password/{token}x").status_code == 400
    app.config["PASSWORD_RESET_MAX_AGE"] = -1
    assert web.get(f"/reset-password/{token}").status_code == 400


def test_admin_issues_reset_link(web, users):
    web_login(web, "admin")
    resp = post(web, f"/admin/users/{users['viewer'].id}/reset-link")
    assert resp.status_code == 200 and b"/reset-password/" in resp.data
    assert AuditLog.query.filter_by(action="PASSWORD_RESET_LINK_ISSUED").count() == 1


def test_admin_can_add_view_edit_and_delete_branches(web, db, users, branches):
    web_login(web, "admin")

    resp = web.get("/admin/branches")
    assert resp.status_code == 200 and b"HRM&amp;A" in resp.data
    assert b"Import yearly budget ceiling" in resp.data

    resp = post(web, "/admin/branches", name="Executive Branch", code="exec")
    assert resp.status_code == 302
    branch = Branch.query.filter_by(code="EXEC").one()
    assert branch.name == "Executive Branch"
    assert AuditLog.query.filter_by(action="BRANCH_CREATED", entity_id=branch.id).count() == 1

    resp = post(web, f"/admin/branches/{branch.id}/edit", name="Executive",
                code="exec", head_user_id=str(users["branch_head_anad"].id))
    assert resp.status_code == 302
    updated = db.session.get(Branch, branch.id)
    assert updated.name == "Executive" and updated.head_user_id == users["branch_head_anad"].id
    assert db.session.get(User, users["branch_head_anad"].id).branch_id == branch.id
    assert AuditLog.query.filter_by(action="BRANCH_UPDATED", entity_id=branch.id).count() == 1

    # A branch with a member (the assigned head) cannot be deleted yet.
    resp = post(web, f"/admin/branches/{branch.id}/delete")
    assert resp.status_code == 302
    assert db.session.get(Branch, branch.id) is not None

    # Unassign the head/member, then deletion succeeds.
    post(web, f"/admin/branches/{branch.id}/edit", name="Executive", code="exec",
         head_user_id="")
    db.session.get(User, users["branch_head_anad"].id).branch_id = None
    db.session.commit()
    resp = post(web, f"/admin/branches/{branch.id}/delete")
    assert resp.status_code == 302
    assert db.session.get(Branch, branch.id) is None
    assert AuditLog.query.filter_by(action="BRANCH_DELETED", entity_id=branch.id).count() == 1


def test_admin_branches_page_handles_missing_budget_reference_migration(
    web, db, users, branches
):
    from io import BytesIO
    from fms.models import DepartmentBudgetReference

    web_login(web, "admin")
    DepartmentBudgetReference.__table__.drop(db.engine)

    resp = web.get("/admin/branches")
    assert resp.status_code == 200
    assert b"HRM&amp;A" in resp.data
    assert b"Yearly ceiling imports are unavailable" in resp.data
    assert b'name="workbook"' in resp.data
    assert b'required disabled' in resp.data

    resp = post(web, "/admin/budgets/import", workbook=(BytesIO(b""), "budget.xlsx"))
    assert resp.status_code == 302
    assert b"latest migrations" in web.get(resp.location).data


def test_admin_branches_page_handles_incomplete_budget_reference_schema(
    web, db, users, branches
):
    from sqlalchemy import text
    from fms.models import DepartmentBudgetReference, DepartmentBudgetReferenceLine

    web_login(web, "admin")
    DepartmentBudgetReferenceLine.__table__.drop(db.engine)
    DepartmentBudgetReference.__table__.drop(db.engine)
    db.session.execute(
        text("CREATE TABLE department_budget_references (id INTEGER PRIMARY KEY)")
    )
    db.session.commit()

    resp = web.get("/admin/branches")

    assert resp.status_code == 200
    assert b"HRM&amp;A" in resp.data
    assert b"Yearly ceiling imports are unavailable" in resp.data


def test_admin_can_import_department_yearly_reference(web, db, users, branches):
    from io import BytesIO
    import openpyxl
    from fms.models import (
        BudgetSubmission,
        ChartOfAccount,
        DepartmentBudgetReference,
    )

    web_login(web, "admin")
    workbook = openpyxl.Workbook()
    ws = workbook.active
    ws["E1"] = 42035
    ws["E2"] = "Department of Government Chemist - FY 2027-2028"
    ws.append(["Obj", "S1", "S2", "S3", "DESCRIPTION", "Budget", *["Month"] * 12])
    ws.append([2, 1, 0, 0, "COMPENSATION", 100, *([0] * 12)])
    ws.append([2, 1, 1, 1, "Salaries", 100, *([10] * 12)])

    def upload(filename):
        payload = BytesIO()
        workbook.save(payload)
        payload.seek(0)
        return web.post(
            "/admin/budgets/import",
            data={
                "csrf_token": CSRF,
                "workbook": (payload, filename),
            },
            content_type="multipart/form-data",
        )

    assert upload("cash-flow.xlsx").status_code == 302
    reference = DepartmentBudgetReference.query.filter_by(
        fiscal_year="2027-2028"
    ).one()
    assert reference.head_number == "42035"
    assert reference.document_title == "Department of Government Chemist - FY 2027-2028"
    assert len(reference.line_items) == 1
    line = reference.line_items[0]
    assert line.account.code == "21.1.1"
    assert float(line.annual_amount) == 100
    assert len(line.monthly_amounts) == 12

    account = ChartOfAccount.query.filter_by(code="21.1.1").one()
    assert account.description == "Salaries"
    assert AuditLog.query.filter_by(action="DEPARTMENT_BUDGET_IMPORTED").count() == 1

    # Admins can update the reference until a branch submits against it.
    assert upload("revised-reference.xlsx").status_code == 302
    assert reference.source_filename == "revised-reference.xlsx"
    assert AuditLog.query.filter_by(action="DEPARTMENT_BUDGET_IMPORTED").count() == 2

    db.session.add(BudgetSubmission(
        branch_id=branches["anad"].id,
        period_type="yearly",
        fiscal_year="2027-2028",
        period_index=0,
        state="submitted",
        submitted_by_id=users["branch_head_anad"].id,
    ))
    db.session.commit()
    assert upload("locked-reference.xlsx").status_code == 302
    assert reference.source_filename == "revised-reference.xlsx"

    assert BudgetSubmission.query.filter_by(
        branch_id=branches["anad"].id
    ).count() == 1


def test_branch_delete_blocked_when_it_has_members(web, users, branches):
    web_login(web, "admin")
    resp = post(web, f"/admin/branches/{branches['hrma'].id}/delete")
    assert resp.status_code == 302
    assert Branch.query.filter_by(id=branches["hrma"].id).first() is not None


def test_branch_create_rejects_invalid_code(web, users):
    web_login(web, "admin")
    resp = post(web, "/admin/branches", name="Bad Branch", code="!!")
    assert resp.status_code == 302
    assert Branch.query.filter_by(name="Bad Branch").count() == 0


def test_non_admin_cannot_manage_branches(web, users, branches):
    web_login(web, "director_finance")
    assert web.get("/admin/branches").status_code == 403
    assert post(web, "/admin/branches", name="X", code="XX").status_code == 403


def test_dashboard_shows_role_appropriate_sections(web, users, branches):
    web_login(web, "admin")
    resp = web.get("/dashboard")
    assert resp.status_code == 200
    assert b"Branches" in resp.data and b"Accounts awaiting approval" in resp.data
    post(web, "/logout")

    web_login(web, "government_chemist")
    resp = web.get("/dashboard")
    assert b"Budget submissions across all branches" in resp.data
    assert b"Accounts awaiting approval" not in resp.data
    post(web, "/logout")

    web_login(web, "branch_head_hrma")
    resp = web.get("/dashboard")
    assert b"Your branch's budget submissions" in resp.data
    assert b"Budget submissions across all branches" not in resp.data
    post(web, "/logout")

    web_login(web, "viewer")
    resp = web.get("/dashboard")
    assert b"Budget submissions across all branches" in resp.data
    assert b"Your branch's budget submissions" not in resp.data



def test_legacy_id_only_cookie_valid_only_at_first_generation(app, db, users):
    load = app.login_manager._user_callback
    user = users["viewer"]
    assert load(str(user.id)) is user
    user.session_generation = 2
    db.session.commit()
    assert load(str(user.id)) is None
    assert load(f"{user.id}.1") is None
    assert load(f"{user.id}.2") is user


def test_last_admin_guard_holds_sqlite_write_lock(tmp_path):
    import sqlite3

    from fms import create_app
    from fms.config import TestConfig
    from fms.extensions import db
    from fms.web.routes import _is_last_active_admin

    db_path = tmp_path / "fms.db"

    class FileConfig(TestConfig):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{db_path}"

    app = create_app(FileConfig)
    with app.app_context():
        db.create_all()
        admin = User(username="admin", email="admin@example.gov", role="admin")
        admin.set_password("Sup3rSecret!")
        db.session.add(admin)
        db.session.commit()

        assert _is_last_active_admin(admin)
        other = sqlite3.connect(db_path, timeout=0)
        try:
            # A concurrent guard can't start its own write until this commits.
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                other.execute("BEGIN IMMEDIATE")
            db.session.commit()
            other.execute("BEGIN IMMEDIATE")
            other.rollback()
        finally:
            other.close()
            db.session.remove()
            db.drop_all()
