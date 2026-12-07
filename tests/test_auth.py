def test_login_success_and_me(client, users):
    resp = client.post(
        "/api/auth/login", json={"username": "branch_head_hrma", "password": "Sup3rSecret!"}
    )
    assert resp.status_code == 200
    assert resp.get_json()["role"] == "branch_head"

    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.get_json()["username"] == "branch_head_hrma"


def test_login_wrong_password_rejected(client, users):
    resp = client.post(
        "/api/auth/login", json={"username": "branch_head_hrma", "password": "wrong"}
    )
    assert resp.status_code == 401


def test_login_inactive_user_rejected(client, db, users):
    users["viewer"].active = False
    db.session.commit()
    resp = client.post(
        "/api/auth/login", json={"username": "viewer", "password": "Sup3rSecret!"}
    )
    assert resp.status_code == 401


def test_unauthenticated_requests_are_rejected(client):
    resp = client.get("/api/auth/me")
    assert resp.status_code == 401

    resp = client.get("/api/budgets")
    assert resp.status_code == 401


def test_root_index_is_public_and_lists_api(client):
    resp = client.get("/")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["status"] == "ok"
    assert "/api/auth/login" in body["endpoints"]
