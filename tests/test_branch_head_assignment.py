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
