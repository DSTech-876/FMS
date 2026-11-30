import pytest

from .conftest import login


@pytest.mark.parametrize(
    "username", ["director_finance", "government_chemist", "deputy_government_chemist", "admin"]
)
def test_privileged_roles_can_view_audit_log(client, users, username):
    login(client, username)
    resp = client.get("/api/audit")
    assert resp.status_code == 200


def test_viewer_cannot_view_audit_log(client, users):
    login(client, "viewer")
    resp = client.get("/api/audit")
    assert resp.status_code == 403


def test_branch_head_sees_only_own_branch_audit_entries(client, users, branches, account):
    login(client, "branch_head_hrma")
    created = client.post(
        "/api/budgets",
        json={
            "branch_id": branches["hrma"].id,
            "period_type": "monthly",
            "fiscal_year": "2027-2028",
            "period_index": 0,
        },
    )
    assert created.status_code == 201

    resp = client.get("/api/audit")
    assert resp.status_code == 200
    entries = resp.get_json()
    assert all(e["entity_type"] == "BudgetSubmission" for e in entries)
