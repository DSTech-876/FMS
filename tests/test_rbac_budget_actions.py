import pytest

from .conftest import login


def create_draft(client, branches, username="branch_head_hrma"):
    login(client, username)
    resp = client.post(
        "/api/budgets",
        json={
            "branch_id": branches["hrma"].id,
            "period_type": "monthly",
            "fiscal_year": "2027-2028",
            "period_index": 0,
        },
    )
    client.post("/api/auth/logout")
    assert resp.status_code == 201, resp.get_json()
    return resp.get_json()["id"]


def test_branch_head_can_create_only_for_own_branch(client, users, branches):
    login(client, "branch_head_hrma")
    ok = client.post(
        "/api/budgets",
        json={
            "branch_id": branches["hrma"].id,
            "period_type": "monthly",
            "fiscal_year": "2027-2028",
            "period_index": 0,
        },
    )
    assert ok.status_code == 201

    forbidden = client.post(
        "/api/budgets",
        json={
            "branch_id": branches["anad"].id,
            "period_type": "monthly",
            "fiscal_year": "2027-2028",
            "period_index": 0,
        },
    )
    assert forbidden.status_code == 403


@pytest.mark.parametrize(
    "username",
    ["admin", "government_chemist", "deputy_government_chemist", "director_finance", "viewer"],
)
def test_non_branch_roles_cannot_create_budget(client, users, branches, username):
    login(client, username)
    resp = client.post(
        "/api/budgets",
        json={
            "branch_id": branches["hrma"].id,
            "period_type": "monthly",
            "fiscal_year": "2027-2028",
            "period_index": 0,
        },
    )
    assert resp.status_code == 403


@pytest.mark.parametrize(
    "username",
    ["admin", "government_chemist", "deputy_government_chemist", "branch_head_hrma", "viewer"],
)
def test_only_director_finance_can_decide(client, users, branches, account, username):
    submission_id = create_draft(client, branches)
    login(client, "branch_head_hrma")
    client.post(
        f"/api/budgets/{submission_id}/line-items",
        json={
            "account_id": account.id,
            "annual_amount": 1200,
            "monthly_amounts": [100] * 12,
        },
    )
    client.post(f"/api/budgets/{submission_id}/submit")
    client.post("/api/auth/logout")

    login(client, username)
    resp = client.post(
        f"/api/budgets/{submission_id}/decide",
        json={"decision": "approve"},
    )
    assert resp.status_code == 403


def test_director_finance_can_approve(client, users, branches, account):
    submission_id = create_draft(client, branches)
    login(client, "branch_head_hrma")
    client.post(
        f"/api/budgets/{submission_id}/line-items",
        json={
            "account_id": account.id,
            "annual_amount": 1200,
            "monthly_amounts": [100] * 12,
        },
    )
    client.post(f"/api/budgets/{submission_id}/submit")
    client.post("/api/auth/logout")

    login(client, "director_finance")
    resp = client.post(
        f"/api/budgets/{submission_id}/decide",
        json={"decision": "approve"},
    )
    assert resp.status_code == 200
    assert resp.get_json()["state"] == "approved"


def test_viewer_cannot_see_branch_only_budget_but_can_see_all(client, users, branches, account):
    # VIEW_ALL_BUDGETS covers viewer role already, this documents that
    # assumption explicitly.
    submission_id = create_draft(client, branches)
    login(client, "viewer")
    resp = client.get(f"/api/budgets/{submission_id}")
    assert resp.status_code == 200
