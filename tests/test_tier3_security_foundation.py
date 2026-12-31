import io
import json
import logging
from unittest.mock import patch

from PIL import Image

from app.core.config import settings
from app.core.rate_limit import rate_limiter


def _make_jpeg_bytes(color=(30, 120, 200), size=(64, 64)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color=color).save(buf, format="JPEG")
    return buf.getvalue()


def test_server_side_revocable_sessions_and_per_device_revocation(client, monkeypatch):
    monkeypatch.setattr(settings, "WIMS_AUTH_MODE", "pin")
    monkeypatch.setattr(settings, "WIMS_ACCESS_PIN", "pin-revoke-1234")
    monkeypatch.setattr(settings, "WIMS_AUTH_BYPASS_LOCALHOST", False)
    rate_limiter.reset()

    # Device 1 login
    r1 = client.post(
        "/api/v1/auth/login",
        json={"pin": "pin-revoke-1234"},
        headers={"User-Agent": "DeviceOne/1.0"},
    )
    assert r1.status_code == 200
    cookie1 = r1.cookies.get("wims_session")
    assert cookie1

    # Device 2 login
    client.cookies.clear()
    r2 = client.post(
        "/api/v1/auth/login",
        json={"pin": "pin-revoke-1234"},
        headers={"User-Agent": "DeviceTwo/2.0"},
    )
    assert r2.status_code == 200
    cookie2 = r2.cookies.get("wims_session")
    assert cookie2 and cookie2 != cookie1

    # Listing sessions as Device 1 shows both active sessions
    client.cookies.clear()
    sess_resp = client.get("/api/v1/auth/sessions", headers={"Cookie": f"wims_session={cookie1}"})
    assert sess_resp.status_code == 200
    sessions = sess_resp.json()["sessions"]
    assert len(sessions) == 2
    current_list = [s for s in sessions if s["current"]]
    other_list = [s for s in sessions if not s["current"]]
    assert len(current_list) == 1
    assert len(other_list) == 1
    assert "DeviceOne" in (current_list[0]["user_agent"] or "")
    assert "DeviceTwo" in (other_list[0]["user_agent"] or "")

    # Revoke Device 2 via DELETE /api/v1/auth/sessions/{id}
    origin_hdr = {"Origin": "http://testserver"}
    del_resp = client.delete(
        f"/api/v1/auth/sessions/{other_list[0]['id']}",
        headers={**origin_hdr, "Cookie": f"wims_session={cookie1}"},
    )
    assert del_resp.status_code == 200

    # Replaying Device 2's cookie must fail with 401; Device 1 stays valid
    assert client.get("/api/v1/items", headers={"Cookie": f"wims_session={cookie2}"}).status_code == 401
    assert client.get("/api/v1/items", headers={"Cookie": f"wims_session={cookie1}"}).status_code == 200

    # Logout revokes Device 1 cookie server-side (replay must return 401)
    assert client.post("/api/v1/auth/logout", headers={**origin_hdr, "Cookie": f"wims_session={cookie1}"}).status_code == 200
    assert client.get("/api/v1/items", headers={"Cookie": f"wims_session={cookie1}"}).status_code == 401

    # Revoke-all invalidates all remaining active cookies
    r3 = client.post("/api/v1/auth/login", json={"pin": "pin-revoke-1234"})
    cookie3 = r3.cookies.get("wims_session")
    assert client.get("/api/v1/items", headers={"Cookie": f"wims_session={cookie3}"}).status_code == 200
    assert client.post("/api/v1/auth/sessions/revoke-all", headers={**origin_hdr, "Cookie": f"wims_session={cookie3}"}).status_code == 200
    assert client.get("/api/v1/items", headers={"Cookie": f"wims_session={cookie3}"}).status_code == 401


def test_accounts_mode_registration_scrypt_and_admin_rbac(client, db_session, monkeypatch):
    from app.models.session import UserRecord

    monkeypatch.setattr(settings, "WIMS_AUTH_MODE", "accounts")
    monkeypatch.setattr(settings, "ALLOW_SELF_REGISTRATION", False)
    monkeypatch.setattr(settings, "WIMS_ACCESS_PIN", None)
    rate_limiter.reset()

    # Unauthenticated access is blocked in accounts mode even without a PIN
    assert client.get("/api/v1/items").status_code == 401

    # First user registration succeeds and becomes admin
    reg1 = client.post(
        "/api/v1/auth/register",
        json={"username": "ron_admin", "password": "StrongAdminPassword123!"},
    )
    assert reg1.status_code == 201
    assert reg1.json()["role"] == "admin"

    # Password is stored as a salted scrypt hash (never plaintext)
    user_row = db_session.query(UserRecord).filter(UserRecord.username == "ron_admin").one()
    assert user_row.password_hash.startswith("scrypt$")
    assert "StrongAdminPassword123!" not in user_row.password_hash

    # Second unauthenticated registration is blocked when ALLOW_SELF_REGISTRATION=False
    client.cookies.clear()
    reg_blocked = client.post(
        "/api/v1/auth/register",
        json={"username": "bob_member", "password": "MemberPassword123!"},
    )
    assert reg_blocked.status_code == 403

    # Self-registration enabled creates a non-admin member user
    monkeypatch.setattr(settings, "ALLOW_SELF_REGISTRATION", True)
    reg2 = client.post(
        "/api/v1/auth/register",
        json={"username": "bob_member", "password": "MemberPassword123!"},
    )
    assert reg2.status_code == 201
    assert reg2.json()["role"] == "member"

    # Login as member
    client.cookies.clear()
    login_mem = client.post(
        "/api/v1/auth/login",
        json={"username": "bob_member", "password": "MemberPassword123!"},
    )
    assert login_mem.status_code == 200
    me_mem = client.get("/api/v1/auth/me")
    assert me_mem.status_code == 200
    assert me_mem.json()["username"] == "bob_member"
    assert me_mem.json()["role"] == "member"

    # Member can access inventory APIs but is forbidden (403) on /api/v1/system/*
    assert client.get("/api/v1/items").status_code == 200
    assert client.get("/api/v1/system/backups").status_code == 403
    assert client.post("/api/v1/system/backup").status_code == 403
    assert client.post("/api/v1/system/cleanup-unused-crops").status_code == 403

    # Admin login succeeds on /api/v1/system/backups
    client.cookies.clear()
    login_admin = client.post(
        "/api/v1/auth/login",
        json={"username": "ron_admin", "password": "StrongAdminPassword123!"},
    )
    assert login_admin.status_code == 200
    assert client.get("/api/v1/system/backups").status_code == 200


def test_allow_local_ollama_toggle_and_security_audit_logging(client, monkeypatch, caplog):
    from app.core.logging_config import log_security_event

    monkeypatch.setattr(settings, "ALLOW_LOCAL_OLLAMA", False)
    with patch("app.services.vision_service.httpx.AsyncClient") as mock_http:
        prov = client.get("/api/v1/photos/vision-providers")
        assert prov.status_code == 200
        assert prov.json()["providers"]["local"]["available"] is False
        mock_http.assert_not_called()

    # Security audit event emits valid JSON without secrets
    sec_logger = logging.getLogger("wims.security")
    prev_prop = sec_logger.propagate
    sec_logger.propagate = True
    try:
        with caplog.at_level(logging.INFO, logger="wims.security"):
            log_security_event("auth_login_failed", client_ip="100.87.1.74", reason="invalid_pin")
    finally:
        sec_logger.propagate = prev_prop

    sec_records = [r for r in caplog.records if r.name == "wims.security"]
    assert sec_records
    payload = json.loads(sec_records[-1].getMessage())
    assert payload["event"] == "auth_login_failed"
    assert payload["client_ip"] == "100.87.1.74"
    assert "request_id" in payload
