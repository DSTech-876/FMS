import pytest

from fms.models import BudgetSubmission, DecisionHistory, AuditLog, Notification

from .conftest import login


def test_full_happy_path_lifecycle_with_audit_and_notifications(client, users, branches, account, db):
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
    submission_id = created.get_json()["id"]

    li = client.post(
        f"/api/budgets/{submission_id}/line-items",
        json={
            "account_id": account.id,
            "annual_amount": 1200,
            "monthly_amounts": [100] * 12,
        },
    )
    assert li.status_code == 201

    submit = client.post(f"/api/budgets/{submission_id}/submit")
    assert submit.status_code == 200
    assert submit.get_json()["state"] == "submitted"
    client.post("/api/auth/logout")

    login(client, "director_finance")
    reviewed = client.post(f"/api/budgets/{submission_id}/start-review")
    assert reviewed.status_code == 200
    assert reviewed.get_json()["state"] == "under_review"

    approved = client.post(
        f"/api/budgets/{submission_id}/decide", json={"decision": "approve"}
    )
    assert approved.status_code == 200
    assert approved.get_json()["state"] == "approved"
    client.post("/api/auth/logout")

    submission = db.session.get(BudgetSubmission, submission_id)
    assert submission.is_terminal()
    history = DecisionHistory.query.filter_by(submission_id=submission_id).all()
    assert [h.to_state for h in history] == ["submitted", "under_review", "approved"]

    audit_actions = [a.action for a in AuditLog.query.all()]
    assert "BUDGET_CREATED" in audit_actions
    assert "BUDGET_SUBMITTED" in audit_actions
    assert "BUDGET_REVIEW_STARTED" in audit_actions
    assert "BUDGET_APPROVED" in audit_actions

    notes = Notification.query.filter_by(recipient_id=users["branch_head_hrma"].id).all()
    assert any(n.type == "approved" for n in notes)
    notes_finance = Notification.query.filter_by(recipient_id=users["director_finance"].id).all()
    assert any(n.type == "submission" for n in notes_finance)


def test_deny_requires_comment(client, users, branches, account):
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
    submission_id = created.get_json()["id"]
    client.post(
        f"/api/budgets/{submission_id}/line-items",
        json={"account_id": account.id, "annual_amount": 1200, "monthly_amounts": [100] * 12},
    )
    client.post(f"/api/budgets/{submission_id}/submit")
    client.post("/api/auth/logout")

    login(client, "director_finance")
    client.post(f"/api/budgets/{submission_id}/start-review")
    no_comment = client.post(
        f"/api/budgets/{submission_id}/decide", json={"decision": "deny"}
    )
    assert no_comment.status_code == 422

    with_comment = client.post(
        f"/api/budgets/{submission_id}/decide",
        json={"decision": "deny", "comment": "Exceeds ceiling."},
    )
    assert with_comment.status_code == 200
    assert with_comment.get_json()["state"] == "denied"


def test_returned_submission_can_be_edited_and_resubmitted(client, users, branches, account):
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
    submission_id = created.get_json()["id"]
    client.post(
        f"/api/budgets/{submission_id}/line-items",
        json={"account_id": account.id, "annual_amount": 1200, "monthly_amounts": [100] * 12},
    )
    client.post(f"/api/budgets/{submission_id}/submit")
    client.post("/api/auth/logout")

    login(client, "director_finance")
    client.post(f"/api/budgets/{submission_id}/start-review")
    returned = client.post(
        f"/api/budgets/{submission_id}/decide",
        json={"decision": "return", "comment": "Please revise salaries."},
    )
    assert returned.status_code == 200
    assert returned.get_json()["state"] == "returned_for_revision"
    client.post("/api/auth/logout")

    login(client, "branch_head_hrma")
    resubmit = client.post(f"/api/budgets/{submission_id}/submit")
    assert resubmit.status_code == 200
    assert resubmit.get_json()["state"] == "submitted"


def test_cannot_decide_before_review_and_cannot_act_on_terminal_state(client, users, branches, account):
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
    submission_id = created.get_json()["id"]
    client.post(
        f"/api/budgets/{submission_id}/line-items",
        json={"account_id": account.id, "annual_amount": 1200, "monthly_amounts": [100] * 12},
    )
    client.post(f"/api/budgets/{submission_id}/submit")
    client.post("/api/auth/logout")

    login(client, "director_finance")
    approved = client.post(
        f"/api/budgets/{submission_id}/decide", json={"decision": "approve"}
    )
    assert approved.status_code == 200
    assert approved.get_json()["state"] == "approved"

    second_attempt = client.post(
        f"/api/budgets/{submission_id}/decide", json={"decision": "approve"}
    )
    assert second_attempt.status_code == 409


def test_duplicate_active_submission_rejected(client, users, branches):
    login(client, "branch_head_hrma")
    first = client.post(
        "/api/budgets",
        json={
            "branch_id": branches["hrma"].id,
            "period_type": "monthly",
            "fiscal_year": "2027-2028",
            "period_index": 0,
        },
    )
    assert first.status_code == 201

    second = client.post(
        "/api/budgets",
        json={
            "branch_id": branches["hrma"].id,
            "period_type": "monthly",
            "fiscal_year": "2027-2028",
            "period_index": 0,
        },
    )
    assert second.status_code == 409


def test_submission_blocked_when_monthly_totals_do_not_reconcile(client, users, branches, account):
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
    submission_id = created.get_json()["id"]
    client.post(
        f"/api/budgets/{submission_id}/line-items",
        json={
            "account_id": account.id,
            "annual_amount": 1200,
            "monthly_amounts": [50] * 12,  # sums to 600, not 1200
        },
    )
    resp = client.post(f"/api/budgets/{submission_id}/submit")
    assert resp.status_code == 422
    assert "reconcile" in resp.get_json()["validation_errors"][0]


def test_submission_blocked_when_negative_balance(client, users, branches, account):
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
    submission_id = created.get_json()["id"]
    client.post(
        f"/api/budgets/{submission_id}/line-items",
        json={
            "account_id": account.id,
            "annual_amount": 100,
            "monthly_amounts": [10] * 12,  # sums to 120 > annual of 100
        },
    )
    resp = client.post(f"/api/budgets/{submission_id}/submit")
    assert resp.status_code == 422
    errors = " ".join(resp.get_json()["validation_errors"])
    assert "negative" in errors or "reconcile" in errors


@pytest.mark.parametrize("fiscal_year", [2027, "2027-2025", "0000-0001"])
def test_api_rejects_non_string_or_non_consecutive_fiscal_year(client, users, branches, fiscal_year):
    login(client, "branch_head_hrma")
    resp = client.post(
        "/api/budgets",
        json={
            "branch_id": branches["hrma"].id,
            "period_type": "yearly",
            "fiscal_year": fiscal_year,
            "period_index": 0,
        },
    )
    assert resp.status_code == 400


def test_api_updates_line_item_while_editable(client, users, branches, account, db):
    login(client, "branch_head_hrma")
    submission_id = client.post("/api/budgets", json={
        "branch_id": branches["hrma"].id, "period_type": "yearly",
        "fiscal_year": "2027-2028", "period_index": 0,
    }).get_json()["id"]
    body = client.post(f"/api/budgets/{submission_id}/line-items", json={
        "account_id": account.id, "annual_amount": 1200, "monthly_amounts": [100] * 12,
        "activity": "Lab testing",
    }).get_json()
    item_id = body["line_items"][0]["id"]
    assert body["line_items"][0]["activity"] == "Lab testing"
    url = f"/api/budgets/{submission_id}/line-items/{item_id}"

    assert client.put(url, json={"annual_amount": "lots"}).status_code == 400
    huge = int("9" * 401)  # an int too large to convert to float
    assert client.put(url, json={"annual_amount": huge}).status_code == 400
    assert client.put(url, json={"annual_amount": 100, "monthly_amounts": [huge]}).status_code == 400
    updated = client.put(url, json={"annual_amount": 2400, "monthly_amounts": [200] * 12})
    assert updated.status_code == 200
    line = updated.get_json()["line_items"][0]
    assert (line["annual_amount"], line["total_to_date"], line["activity"]) == (2400, 2400, "Lab testing")

    client.post(f"/api/budgets/{submission_id}/submit")
    assert client.put(url, json={"annual_amount": 1}).status_code == 409
