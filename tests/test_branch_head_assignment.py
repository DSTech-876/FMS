import pytest

from fms.models import AuditLog

from .conftest import login


def test_admin_can_assign_branch_head_and_audit_is_recorded(client, users, branches, db):
    login(client, "admin")
    resp = client.post(
        f"/api/branches/{branches['anad'].id}/head",
        json={"user_id": users["branch_head_anad"].id},
    )
    assert resp.status_code == 200
    assert resp.get_json()["head_user_id"] == users["branch_head_anad"].id

    entry = (
        AuditLog.query.filter_by(action="BRANCH_HEAD_ASSIGNED", entity_id=branches["anad"].id)
        .order_by(AuditLog.id.desc())
        .first()
    )
    assert entry is not None
    assert entry.after["head_user_id"] == users["branch_head_anad"].id


@pytest.mark.parametrize(
    "username",
    ["branch_head_hrma", "director_finance", "government_chemist", "viewer"],
)
def test_non_admin_cannot_assign_branch_head(client, users, branches, username):
    login(client, username)
    resp = client.post(
        f"/api/branches/{branches['anad'].id}/head",
        json={"user_id": users["branch_head_anad"].id},
    )
    assert resp.status_code == 403


def test_assign_head_rejects_inactive_user(client, users, branches, db):
    login(client, "admin")
    users["branch_head_anad"].active = False
    db.session.commit()
    resp = client.post(
        f"/api/branches/{branches['anad'].id}/head",
        json={"user_id": users["branch_head_anad"].id},
    )
    assert resp.status_code == 404
    assert db.session.get(type(branches["anad"]), branches["anad"].id).head_user_id is None


def test_assign_head_clears_stale_headship_on_other_branch(client, users, branches, db):
    login(client, "admin")
    user = users["branch_head_anad"]
    client.post(f"/api/branches/{branches['anad'].id}/head", json={"user_id": user.id})
    assert db.session.get(type(branches["anad"]), branches["anad"].id).head_user_id == user.id

    resp = client.post(f"/api/branches/{branches['hrma'].id}/head", json={"user_id": user.id})
    assert resp.status_code == 200
    db.session.expire_all()
    assert db.session.get(type(branches["anad"]), branches["anad"].id).head_user_id is None
    assert db.session.get(type(branches["hrma"]), branches["hrma"].id).head_user_id == user.id


def test_web_branch_edit_with_duplicate_name_and_head_shows_error(client, users, branches, db):
    from .test_web_auth import CSRF, post, web_login

    with client.session_transaction() as sess:
        sess["_csrf_token"] = CSRF
    web_login(client, "admin")
    resp = post(
        client, f"/admin/branches/{branches['anad'].id}/edit",
        name=branches["hrma"].name, code="ANAD",
        head_user_id=str(users["branch_head_anad"].id),
    )
    assert resp.status_code == 302
    assert b"already exists" in client.get("/admin/branches").data
