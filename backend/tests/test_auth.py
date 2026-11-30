import pytest
from fastapi.testclient import TestClient

from backend.services import auth as auth_module
from backend.services import auth_database
from backend.services.auth import AuthService, DEFAULT_ADMIN_PASSWORD
from backend.main import app


# Loopback peer: the admin signs in with the built-in password, which only the RobotControl
# computer may use (remote refusal: backend/e2e/auth_storage_check.py).
# Programs sign in like the page: the request header on every unsafe request, the token from
# the rc_access cookie, then Bearer.
client = TestClient(app, client=("127.0.0.1", 50000), headers={"X-Requested-With": "RobotControl"})


@pytest.fixture(autouse=True)
def reset_auth_service(tmp_path, monkeypatch):
    monkeypatch.setenv("ROBOTCONTROL_AUTH_DB_FILENAME", str(tmp_path / "auth.db"))
    # Keys from the environment, so no key file is written to the real data folder.
    monkeypatch.setenv("ROBOTCONTROL_ACCESS_TOKEN_SECRET", "test-access-key-" + "a" * 48)
    monkeypatch.setenv("ROBOTCONTROL_REFRESH_TOKEN_SECRET", "test-refresh-key-" + "b" * 48)
    monkeypatch.setattr(auth_module, "_token_secrets", None)
    client.cookies.clear()
    monkeypatch.setattr(auth_module, "_auth_service", None)
    monkeypatch.setattr(auth_database, "_auth_db_instance", None)
    yield


def get_service() -> AuthService:
    return AuthService()


def test_existing_bcrypt_hash_survives_database_reopen(monkeypatch):
    service = get_service()
    legacy_hash = "$2b$12$abcdefghijklmnopqrstuutT3xCB5/lSB26wlKAKdS6Do78LGdmui"
    service.db.create_user("legacy", "legacy@example.com", legacy_hash, "user")
    monkeypatch.setattr(auth_database, "_auth_db_instance", None)
    reopened = get_service()
    assert reopened.login("legacy", "LegacyPass!123") is not None
    assert reopened.login("legacy", "WrongPassword!") is None
    assert reopened.db.get_user_by_username("legacy")["password_hash"] == legacy_hash


def test_register_and_login_flow():
    service = get_service()
    user = service.register_user("alice", "alice@example.com", "SecurePass!1")
    assert user.username == "alice"
    result = service.login("alice", "SecurePass!1")
    assert result is not None
    assert "access_token" in result
    assert result["user"]["username"] == "alice"


def test_duplicate_registration_rejected():
    service = get_service()
    service.register_user("bob", "bob@example.com", "SecurePass!1")
    with pytest.raises(ValueError):
        service.register_user("bob", "another@example.com", "OtherPass!2")
    with pytest.raises(ValueError):
        service.register_user("bobby", "bob@example.com", "OtherPass!2")


def test_change_password_requires_current_password():
    service = get_service()
    service.register_user("carol", "carol@example.com", "SecurePass!1")
    user = service.authenticate_user("carol", "SecurePass!1")
    assert user is not None
    assert service.change_password(str(user.id), "wrong", "NewPass!1") is False
    assert service.change_password(str(user.id), "SecurePass!1", "NewPass!1") is True
    assert service.login("carol", "NewPass!1") is not None


def test_refresh_token_cycle():
    service = get_service()
    service.register_user("dave", "dave@example.com", "SecurePass!1")
    login_payload = service.login("dave", "SecurePass!1")
    assert login_payload is not None
    refresh_token = login_payload["refresh_token"]
    new_access_token = service.refresh_access_token(refresh_token)
    assert isinstance(new_access_token, str)
    # Revoke the refresh token and ensure it no longer works
    service.revoke_refresh_token(refresh_token)
    assert service.refresh_access_token(refresh_token) is None


def test_api_registration_and_login():
    payload = {
        "username": "erin",
        "email": "erin@example.com",
        "password": "SecurePass!1",
    }
    register_response = client.post("/api/auth/register", json=payload)
    assert register_response.status_code == 201
    data = register_response.json()
    assert data["success"] is True
    assert data["data"]["user"]["username"] == "erin"

    login_response = client.post(
        "/api/auth/login",
        json={"username": "erin", "password": "SecurePass!1"},
    )
    assert login_response.status_code == 200
    login_data = login_response.json()
    assert login_data["success"] is True
    assert login_data["data"]["user"]["username"] == "erin"
    # The tokens travel only in HttpOnly cookies, never in the body page scripts read.
    assert "access_token" not in login_data["data"] and "refresh_token" not in login_data["data"]
    assert login_response.cookies.get("rc_access") and login_response.cookies.get("rc_refresh")


@pytest.mark.parametrize(("peer", "headers"), [
    ("192.168.1.50", {}),
    ("127.0.0.1", {"cf-connecting-ip": "203.0.113.5"}),
], ids=["lan", "tunnel"])
def test_remote_registration_refused(peer, headers):
    remote = TestClient(app, client=(peer, 50000), headers={"X-Requested-With": "RobotControl", **headers})
    payload = {"username": "visitor", "email": "visitor@example.com", "password": "SecurePass!1"}
    response = remote.post("/api/auth/register", json=payload)
    assert response.status_code == 403
    assert response.json()["message"] == "Accounts are created at the lab PC."
    assert get_service().db.get_user_by_username("visitor") is None


@pytest.mark.parametrize(("peer", "headers", "allowed"), [
    ("127.0.0.1", {}, True),
    ("192.168.1.50", {}, False),
    ("127.0.0.1", {"cf-connecting-ip": "203.0.113.5"}, False),
], ids=["local", "lan", "tunnel"])
def test_public_sign_up_availability(peer, headers, allowed):
    visitor = TestClient(app, client=(peer, 50000), headers=headers)
    response = visitor.get("/api/auth/sign-up")
    assert response.status_code == 200
    assert response.json() == {"success": True, "message": "Success", "data": {"allowed": allowed}}


def test_api_change_password_and_refresh():
    register_response = client.post(
        "/api/auth/register",
        json={
            "username": "frank",
            "email": "frank@example.com",
            "password": "SecurePass!1",
        },
    )
    assert register_response.status_code == 201
    access, refresh = register_response.cookies["rc_access"], register_response.cookies["rc_refresh"]
    client.cookies.clear()

    headers = {"Authorization": f"Bearer {access}"}

    # A wrong current password is a form error, not an expired session: 401 would
    # make the frontend sign the user out.
    wrong_response = client.post(
        "/api/auth/change-password",
        json={"current_password": "WrongPass!1", "new_password": "NewPass!2"},
        headers=headers,
    )
    assert wrong_response.status_code == 400
    assert wrong_response.json()["error"]["message"] == "Current password is incorrect"

    # A missing or invalid token still means the session is gone.
    no_session_response = client.post(
        "/api/auth/change-password",
        json={"current_password": "SecurePass!1", "new_password": "NewPass!2"},
    )
    assert no_session_response.status_code == 401

    change_response = client.post(
        "/api/auth/change-password",
        json={"current_password": "SecurePass!1", "new_password": "NewPass!2"},
        headers=headers,
    )
    assert change_response.status_code == 200

    # Existing refresh token should be invalidated
    refresh_response = client.post("/api/auth/refresh", headers={"Cookie": f"rc_refresh={refresh}"})
    assert refresh_response.status_code == 401

    # Login with new password works
    login_response = client.post(
        "/api/auth/login",
        json={"username": "frank", "password": "NewPass!2"},
    )
    assert login_response.status_code == 200


def test_password_reset_request_flow():
    service = get_service()
    service.register_user("gina", "gina@example.com", "SecurePass!1")

    request_response = client.post(
        "/api/auth/password-reset/request",
        json={"username": "gina", "note": "forgot password"},
    )
    assert request_response.status_code == 202
    payload = request_response.json()
    assert payload["success"] is True

    # Authenticate as admin to inspect and resolve the request
    admin_login = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": DEFAULT_ADMIN_PASSWORD},
    )
    assert admin_login.status_code == 200
    admin_token = admin_login.cookies["rc_access"]
    admin_headers = {"Authorization": f"Bearer {admin_token}"}

    list_response = client.get(
        "/api/admin/password-reset/requests",
        headers=admin_headers,
    )
    assert list_response.status_code == 200
    request_list = list_response.json()["data"]
    assert len(request_list) == 1
    request_entry = request_list[0]
    assert request_entry["username"] == "gina"
    assert request_entry["status"] == "pending"

    resolve_response = client.post(
        f"/api/admin/password-reset/requests/{request_entry['id']}/resolve",
        json={"resolution_note": "Reset completed"},
        headers=admin_headers,
    )
    assert resolve_response.status_code == 200
    resolved_payload = resolve_response.json()["data"]
    assert resolved_payload["status"] == "resolved"
