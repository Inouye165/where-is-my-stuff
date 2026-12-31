import io
from unittest.mock import patch

from PIL import Image


def _make_jpeg_bytes(color=(60, 120, 180), size=(120, 90)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color=color).save(buf, format="JPEG")
    return buf.getvalue()


def test_auth_disabled_by_default(client):
    res = client.get("/api/v1/auth/status")
    assert res.status_code == 200
    body = res.json()
    assert body["auth_enabled"] is False
    assert body["authenticated"] is True


def test_pin_auth_protects_api_and_uploads_with_cookie_and_bearer(client, monkeypatch):
    from app.core.config import settings

    # Seed an upload while auth is off so we can test /uploads/ access control once enabled
    up = client.post(
        "/api/v1/photos/upload",
        files={"file": ("seed.jpg", _make_jpeg_bytes(), "image/jpeg")},
    )
    assert up.status_code == 200
    upload_url = up.json()["original_path"]

    monkeypatch.setattr(settings, "WIMS_ACCESS_PIN", "4829")
    monkeypatch.setattr(settings, "WIMS_AUTH_BYPASS_LOCALHOST", False)

    # Public routes stay reachable
    assert client.get("/api/v1/health").status_code == 200
    assert client.get("/").status_code == 200
    status_unauth = client.get("/api/v1/auth/status")
    assert status_unauth.status_code == 200
    assert status_unauth.json()["auth_enabled"] is True
    assert status_unauth.json()["authenticated"] is False

    # Protected API & uploads return 401 with X-Request-ID and structured error envelope
    r_items = client.get("/api/v1/items", headers={"X-Request-ID": "auth-check-1"})
    assert r_items.status_code == 401
    assert r_items.headers.get("X-Request-ID") == "auth-check-1"
    assert r_items.json()["error"]["code"] == "unauthorized"

    assert client.post("/api/v1/locations", json={"name": "Blocked", "location_type": "room"}).status_code == 401
    assert client.get(upload_url).status_code == 401

    # Wrong PIN fails with 401
    bad_login = client.post("/api/v1/auth/login", json={"pin": "0000"})
    assert bad_login.status_code == 401
    assert bad_login.json()["error"]["code"] == "invalid_credentials"

    # Correct PIN sets HttpOnly wims_session cookie and grants access
    good_login = client.post("/api/v1/auth/login", json={"pin": "4829"})
    assert good_login.status_code == 200
    assert good_login.json()["authenticated"] is True
    set_cookie = good_login.headers.get("set-cookie", "").lower()
    assert "wims_session=" in set_cookie
    assert "httponly" in set_cookie

    assert client.get("/api/v1/items").status_code == 200
    assert client.get(upload_url).status_code == 200

    # Rotating PIN invalidates existing cookie immediately
    monkeypatch.setattr(settings, "WIMS_ACCESS_PIN", "9999")
    assert client.get("/api/v1/items").status_code == 401

    # Bearer token works without cookies
    client.cookies.clear()
    bearer_res = client.get("/api/v1/items", headers={"Authorization": "Bearer 9999"})
    assert bearer_res.status_code == 200

    # Logout clears cookie
    client.post("/api/v1/auth/login", json={"pin": "9999"})
    assert client.get("/api/v1/items").status_code == 200
    logout_res = client.post("/api/v1/auth/logout", headers={"Origin": "http://testserver"})
    assert logout_res.status_code == 200
    assert client.get("/api/v1/items").status_code == 401


def test_localhost_bypass_and_scoped_qr_phone_handoffs(client, monkeypatch):
    from app.core.config import settings
    from app.core.security import is_request_authenticated
    from starlette.datastructures import Headers

    monkeypatch.setattr(settings, "WIMS_ACCESS_PIN", "4829")
    monkeypatch.setattr(settings, "WIMS_AUTH_BYPASS_LOCALHOST", True)

    assert is_request_authenticated(Headers({}), "127.0.0.1") is True
    assert is_request_authenticated(Headers({}), "::1") is True
    assert is_request_authenticated(Headers({}), "192.168.1.44") is False

    # Disable localhost bypass to verify QR phone flows work when phone is on LAN
    monkeypatch.setattr(settings, "WIMS_AUTH_BYPASS_LOCALHOST", False)

    # Authenticated desktop creates capture session & unit-setup session
    headers = {"Authorization": "Bearer 4829"}
    cap = client.post("/api/v1/photos/capture-sessions", json={"label": "Bin A"}, headers=headers)
    assert cap.status_code == 201
    cap_token = cap.json()["token"]

    unit_sess = client.post("/api/v1/unit-setup/sessions", json={}, headers=headers)
    assert unit_sess.status_code == 201
    setup_token = unit_sess.json()["token"]

    # Phone (unauthenticated client) can upload to active capture session
    client.cookies.clear()
    phone_up = client.post(
        f"/api/v1/photos/capture-sessions/{cap_token}/upload",
        files={"file": ("phone.jpg", _make_jpeg_bytes(), "image/jpeg")},
    )
    assert phone_up.status_code == 200

    # Phone connecting to active unit-setup session gets scoped session cookie for drawer uploads
    conn = client.post(f"/api/v1/unit-setup/sessions/{setup_token}/connect")
    assert conn.status_code == 200
    assert "wims_session=" in conn.headers.get("set-cookie", "").lower()

    created_unit = client.post(
        f"/api/v1/unit-setup/sessions/{setup_token}/unit",
        json={"name": "LAN Shelf", "compartment_count": 2, "grid_cols": 1},
        headers={"Origin": "http://testserver"},
    )
    assert created_unit.status_code == 201
    drawer_id = created_unit.json()["drawers"][0]["id"]

    drawer_photo = client.post(
        f"/api/v1/locations/{drawer_id}/photos",
        files={"file": ("drawer.jpg", _make_jpeg_bytes(), "image/jpeg")},
        headers={"Origin": "http://testserver"},
    )
    assert drawer_photo.status_code == 201


def test_per_ip_sliding_window_rate_limits(client, monkeypatch):
    from app.core.config import settings
    from app.core.rate_limit import rate_limiter

    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_AUTH_PER_MIN", 2)
    monkeypatch.setattr(settings, "RATE_LIMIT_SYSTEM_PER_MIN", 2)
    monkeypatch.setattr(settings, "RATE_LIMIT_VISION_PER_MIN", 2)
    monkeypatch.setattr(settings, "WIMS_ACCESS_PIN", "4829")
    rate_limiter.reset()

    # Auth login rate limit
    assert client.post("/api/v1/auth/login", json={"pin": "1111"}).status_code == 401
    assert client.post("/api/v1/auth/login", json={"pin": "1111"}).status_code == 401
    blocked_auth = client.post("/api/v1/auth/login", json={"pin": "4829"})
    assert blocked_auth.status_code == 429
    assert blocked_auth.headers.get("Retry-After") is not None
    assert blocked_auth.json()["error"]["code"] == "rate_limited"

    # System endpoint rate limit (reset unified auth bucket exhausted by failed logins above)
    rate_limiter.reset()
    headers = {"Authorization": "Bearer 4829"}
    assert client.post("/api/v1/system/cleanup-unused-crops", headers=headers).status_code == 200
    assert client.post("/api/v1/system/cleanup-unused-crops", headers=headers).status_code == 200
    blocked_sys = client.post("/api/v1/system/cleanup-unused-crops", headers=headers)
    assert blocked_sys.status_code == 429

    # Vision search rate limit
    with patch(
        "app.services.vision_service.vision_service.extract_search_query",
        return_value=("screw", False),
    ):
        for _ in range(2):
            r = client.post(
                "/api/v1/search/photo",
                files={"file": ("q.jpg", _make_jpeg_bytes(), "image/jpeg")},
                headers=headers,
            )
            assert r.status_code == 200
        blocked_vis = client.post(
            "/api/v1/search/photo",
            files={"file": ("q.jpg", _make_jpeg_bytes(), "image/jpeg")},
            headers=headers,
        )
        assert blocked_vis.status_code == 429


def test_unit_setup_active_requires_auth_and_setup_cookie_is_narrowly_scoped(client, monkeypatch):
    from app.core.config import settings

    room = client.post("/api/v1/locations", json={"name": "Test Garage", "location_type": "room"})
    assert room.status_code == 201
    room_id = room.json()["id"]

    monkeypatch.setattr(settings, "WIMS_ACCESS_PIN", "test-strong-pin-12345")
    monkeypatch.setattr(settings, "WIMS_AUTH_BYPASS_LOCALHOST", False)

    auth_headers = {"Authorization": "Bearer test-strong-pin-12345"}
    sess = client.post("/api/v1/unit-setup/sessions", json={"room_id": room_id}, headers=auth_headers)
    assert sess.status_code == 201
    token = sess.json()["token"]

    # Unauthenticated client must NOT see /sessions/active or /active
    client.cookies.clear()
    assert client.get("/api/v1/unit-setup/sessions/active").status_code == 401
    assert client.get("/api/v1/unit-setup/active").status_code == 401

    # Connecting with the valid QR token grants a narrowly scoped setup cookie
    conn = client.post(f"/api/v1/unit-setup/sessions/{token}/connect")
    assert conn.status_code == 200
    assert "wims_session=setup." in conn.headers.get("set-cookie", "").lower()

    # Allowed unit-setup operations succeed with the setup-scoped cookie
    origin_hdr = {"Origin": "http://testserver"}
    created_unit = client.post(
        f"/api/v1/unit-setup/sessions/{token}/unit",
        json={"name": "Rack A", "compartment_count": 2, "grid_cols": 1},
        headers=origin_hdr,
    )
    assert created_unit.status_code == 201
    drawer_id = created_unit.json()["drawers"][0]["id"]

    photo_res = client.post(
        f"/api/v1/locations/{drawer_id}/photos",
        files={"file": ("drawer.jpg", _make_jpeg_bytes(), "image/jpeg")},
        headers=origin_hdr,
    )
    assert photo_res.status_code == 201
    photo_id = photo_res.json()["id"]
    photo_url = photo_res.json()["photo_path"]

    assert client.get(photo_url).status_code == 200
    assert client.patch(f"/api/v1/locations/{drawer_id}", json={"name": "Drawer A1"}, headers=origin_hdr).status_code == 200
    assert client.delete(f"/api/v1/locations/{drawer_id}/photos/{photo_id}", headers=origin_hdr).status_code == 204

    # Restricted endpoints must remain DENIED (401) with a setup-scoped cookie
    assert client.get("/api/v1/items").status_code == 401
    assert client.post("/api/v1/items", json={"name": "Bolt", "location_id": drawer_id}, headers=origin_hdr).status_code == 401
    assert client.get("/api/v1/system/backups").status_code == 401
    assert client.post("/api/v1/system/backup", headers=origin_hdr).status_code == 401
    assert client.delete(f"/api/v1/locations/{drawer_id}", headers=origin_hdr).status_code == 401
    assert client.get("/api/v1/locations/tree").status_code == 401
    assert client.get("/api/v1/unit-setup/sessions/active").status_code == 401
    assert client.post("/api/v1/unit-setup/sessions", json={}, headers=origin_hdr).status_code == 401

    auth_status = client.get("/api/v1/auth/status")
    assert auth_status.status_code == 200
    assert auth_status.json()["authenticated"] is False


def test_bearer_and_x_wims_token_brute_force_is_rate_limited(client, monkeypatch):
    from app.core.config import settings
    from app.core.rate_limit import rate_limiter

    monkeypatch.setattr(settings, "WIMS_ACCESS_PIN", "secret-pin-9999")
    monkeypatch.setattr(settings, "WIMS_AUTH_BYPASS_LOCALHOST", False)
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_AUTH_PER_MIN", 2)

    rate_limiter.reset()
    assert client.get("/api/v1/items", headers={"Authorization": "Bearer wrong1"}).status_code == 401
    assert client.get("/api/v1/items", headers={"Authorization": "Bearer wrong2"}).status_code == 401
    blocked_bearer = client.get("/api/v1/items", headers={"Authorization": "Bearer wrong3"})
    assert blocked_bearer.status_code == 429
    assert blocked_bearer.headers.get("Retry-After") is not None
    assert blocked_bearer.json()["error"]["code"] == "rate_limited"

    rate_limiter.reset()
    assert client.get("/api/v1/items", headers={"X-WIMS-Token": "wrong1"}).status_code == 401
    assert client.get("/api/v1/items", headers={"X-WIMS-Token": "wrong2"}).status_code == 401
    blocked_xtoken = client.get("/api/v1/items", headers={"X-WIMS-Token": "wrong3"})
    assert blocked_xtoken.status_code == 429
    assert blocked_xtoken.headers.get("Retry-After") is not None

    rate_limiter.reset()
    assert client.get("/api/v1/auth/status", headers={"Authorization": "Bearer wrong1"}).status_code == 200
    assert client.get("/api/v1/auth/status", headers={"Authorization": "Bearer wrong2"}).status_code == 200
    assert client.get("/api/v1/auth/status", headers={"Authorization": "Bearer wrong3"}).status_code == 429

    rate_limiter.reset()
    for _ in range(5):
        ok = client.get("/api/v1/items", headers={"Authorization": "Bearer secret-pin-9999"})
        assert ok.status_code == 200


def test_proxy_headers_prevent_localhost_bypass_enable_secure_cookie_and_split_rate_limit_ip(client, monkeypatch):
    from fastapi.testclient import TestClient
    from starlette.datastructures import Headers
    from app.core.config import settings
    from app.core.security import is_effective_https, is_request_authenticated, resolve_client_ip
    from app.main import app

    monkeypatch.setattr(settings, "WIMS_ACCESS_PIN", "secret-pin-9999")
    monkeypatch.setattr(settings, "WIMS_AUTH_BYPASS_LOCALHOST", True)

    assert is_request_authenticated(Headers({}), "127.0.0.1") is True
    assert is_request_authenticated(Headers({"x-forwarded-for": "100.87.1.74"}), "127.0.0.1") is False
    assert is_request_authenticated(Headers({"tailscale-user-login": "user@example.com"}), "127.0.0.1") is False

    monkeypatch.setattr(settings, "WIMS_AUTH_BYPASS_LOCALHOST", False)
    monkeypatch.setattr(settings, "TRUST_LOCAL_PROXY_HEADERS", True)

    with TestClient(app, client=("127.0.0.1", 50000)) as loopback_client:
        login_proxied = loopback_client.post(
            "/api/v1/auth/login",
            json={"pin": "secret-pin-9999"},
            headers={"X-Forwarded-Proto": "https", "X-Forwarded-For": "100.87.1.74"},
        )
        assert login_proxied.status_code == 200
        assert "secure" in login_proxied.headers.get("set-cookie", "").lower()

    assert is_effective_https("http", Headers({"x-forwarded-proto": "https"}), "127.0.0.1") is True
    assert is_effective_https("http", Headers({"x-forwarded-proto": "https"}), "10.0.0.50") is False
    assert resolve_client_ip("127.0.0.1", Headers({"x-forwarded-for": "100.87.1.74"})) == "100.87.1.74"
    assert resolve_client_ip("10.0.0.50", Headers({"x-forwarded-for": "1.2.3.4"})) == "10.0.0.50"
