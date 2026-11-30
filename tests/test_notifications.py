from .conftest import login


def test_notifications_are_recipient_scoped_and_markable_as_read(client, users, branches, account):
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
    own_notes = client.get("/api/notifications").get_json()
    assert any(n["type"] == "submission" for n in own_notes)
    note_id = next(n["id"] for n in own_notes if n["type"] == "submission")
    assert own_notes[0]["is_read"] is False

    mark = client.post(f"/api/notifications/{note_id}/read")
    assert mark.status_code == 200
    assert mark.get_json()["is_read"] is True
    client.post("/api/auth/logout")

    login(client, "branch_head_hrma")
    hrma_notes = client.get("/api/notifications").get_json()
    assert all(n["id"] != note_id for n in hrma_notes)


def test_cannot_mark_other_users_notification_as_read(client, users, branches, account):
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
    note_id = next(
        n["id"] for n in client.get("/api/notifications").get_json() if n["type"] == "submission"
    )
    client.post("/api/auth/logout")

    login(client, "branch_head_hrma")
    resp = client.post(f"/api/notifications/{note_id}/read")
    assert resp.status_code == 403
