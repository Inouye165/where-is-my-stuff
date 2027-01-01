import http.server
import io
import threading
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from PIL import Image
import pytest

from app.core.config import settings
from app.core.rate_limit import rate_limiter


def _make_jpeg_bytes(color=(40, 110, 180), size=(64, 64)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color=color).save(buf, format="JPEG")
    return buf.getvalue()


def test_host_header_and_csrf_origin_checks_reject_untrusted_requests(client, monkeypatch):
    monkeypatch.setattr(settings, "WIMS_ACCESS_PIN", None)
    monkeypatch.setattr(settings, "CORS_ALLOWED_ORIGINS", [])

    # Untrusted Host header (DNS rebinding) rejected on API and mutations
    bad_host_get = client.get("/api/v1/items", headers={"Host": "evil.example"})
    assert bad_host_get.status_code == 400
    assert bad_host_get.json()["error"]["code"] == "invalid_host"

    bad_host_post = client.post("/api/v1/system/backup", headers={"Host": "evil.example"})
    assert bad_host_post.status_code == 400
    assert bad_host_post.json()["error"]["code"] == "invalid_host"

    # Cross-origin / null / cross-site mutations rejected
    r_bad_origin = client.post(
        "/api/v1/locations",
        json={"name": "Blocked", "location_type": "room"},
        headers={"Host": "localhost:8000", "Origin": "https://evil.example"},
    )
    assert r_bad_origin.status_code == 403
    assert r_bad_origin.json()["error"]["code"] == "csrf_rejected"

    r_null_origin = client.post(
        "/api/v1/locations",
        json={"name": "Blocked", "location_type": "room"},
        headers={"Host": "localhost:8000", "Origin": "null"},
    )
    assert r_null_origin.status_code == 403
    assert r_null_origin.json()["error"]["code"] == "csrf_rejected"

    r_cross_site = client.post(
        "/api/v1/locations",
        json={"name": "Blocked", "location_type": "room"},
        headers={"Host": "localhost:8000", "Sec-Fetch-Site": "cross-site"},
    )
    assert r_cross_site.status_code == 403
    assert r_cross_site.json()["error"]["code"] == "csrf_rejected"

    # Same-origin mutation succeeds
    r_ok = client.post(
        "/api/v1/locations",
        json={"name": "Safe Room", "location_type": "room"},
        headers={
            "Host": "localhost:8000",
            "Origin": "http://localhost:8000",
            "Sec-Fetch-Site": "same-origin",
        },
    )
    assert r_ok.status_code == 201

    # Configured CORS origin is permitted on mutation
    monkeypatch.setattr(settings, "CORS_ALLOWED_ORIGINS", ["https://app.example.com"])
    r_cors = client.post(
        "/api/v1/locations",
        json={"name": "Cors Room", "location_type": "room"},
        headers={"Host": "localhost:8000", "Origin": "https://app.example.com"},
    )
    assert r_cors.status_code == 201

    # /phone shortcut still safely ignores spoofed Host and redirects to local IP
    monkeypatch.setattr("app.core.network.get_lan_ip", lambda: "192.168.1.42")
    redir = client.get("/phone", headers={"Host": "evil.com"}, follow_redirects=False)
    assert redir.status_code == 302
    assert "evil.com" not in redir.headers["location"]


@pytest.mark.asyncio
async def test_ssrf_server_addr_fail_closed_and_pre_connect_ip_pinning(monkeypatch):
    from app.services.image_lookup_service import new_public_http_transport, verify_response_peer_is_public
    from app.services.item_bundle_service import _is_safe_public_url

    # 1. Real httpx stream against 127.0.0.1 must be detected as non-public via server_addr
    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *args):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        async with httpx.AsyncClient() as plain_client:
            async with plain_client.stream("GET", f"http://127.0.0.1:{srv.server_port}/") as resp:
                assert verify_response_peer_is_public(resp) is False

        # 2. PinnedPublicNetworkBackend refuses connecting to a host resolving to 127.0.0.1 before socket connect
        monkeypatch.setattr(
            "app.services.image_lookup_service.socket.getaddrinfo",
            lambda *_args, **_kwargs: [(2, 1, 6, "", ("127.0.0.1", srv.server_port))],
        )
        async with httpx.AsyncClient(transport=new_public_http_transport()) as pinned_client:
            with pytest.raises(httpx.ConnectError):
                await pinned_client.get(f"http://rebind.example:{srv.server_port}/")
    finally:
        srv.shutdown()
        srv.server_close()

    # 3. Fail-closed when network_stream exists in extensions but gives no peer info
    opaque_resp = SimpleNamespace(
        extensions={"network_stream": SimpleNamespace(get_extra_info=lambda _k: None)}
    )
    assert verify_response_peer_is_public(opaque_resp) is False

    # 4. Bundle URL port restriction (only 80/443 allowed)
    monkeypatch.setattr(
        "app.services.item_bundle_service.socket.getaddrinfo",
        lambda *_args, **_kwargs: [(2, 1, 6, "", ("93.184.216.34", 443))],
    )
    assert _is_safe_public_url("https://93.184.216.34/docs") is True
    assert _is_safe_public_url("http://93.184.216.34:80/docs") is True
    assert _is_safe_public_url("http://93.184.216.34:11434/api/tags") is False
    assert _is_safe_public_url("https://93.184.216.34:8080/admin") is False


def test_scanner_disabled_rate_limited_and_sanitized_errors(client, monkeypatch):
    monkeypatch.setattr(settings, "SCANNER_ENABLED", False)
    r_list = client.get("/api/v1/documents/scanners")
    assert r_list.status_code == 403
    assert r_list.json()["error"]["code"] == "scanner_disabled"

    r_scan = client.post("/api/v1/documents/scan", json={})
    assert r_scan.status_code == 403
    assert r_scan.json()["error"]["code"] == "scanner_disabled"

    monkeypatch.setattr(settings, "SCANNER_ENABLED", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_SYSTEM_PER_MIN", 2)
    rate_limiter.reset()

    with patch(
        "app.services.scanner_service.scanner_service.list_scanners",
        return_value={"available": False, "platform": "Windows", "backend": "wia", "devices": [], "message": None},
    ):
        assert client.get("/api/v1/documents/scanners").status_code == 200
        assert client.get("/api/v1/documents/scanners").status_code == 200
        blocked = client.get("/api/v1/documents/scanners")
        assert blocked.status_code == 429

    # PowerShell stderr must not be leaked in AppError.detail
    from app.core.exceptions import AppError
    from app.services.scanner_service import scanner_service

    fake_proc = SimpleNamespace(returncode=1, stderr="SECRET_INTERNAL_STACKTRACE_PATH_C:\\Users\\Ron", stdout="")
    with patch("app.services.scanner_service.shutil.which", return_value="powershell"), patch(
        "app.services.scanner_service.subprocess.run", return_value=fake_proc
    ):
        with pytest.raises(AppError) as exc_info:
            scanner_service._run_powershell_json("Write-Output 1")
        assert "SECRET_INTERNAL_STACKTRACE_PATH" not in exc_info.value.detail


def test_docs_auth_gate_log_redaction_svg_disposition_and_upload_quota(client, monkeypatch):
    from app.core.middleware import redact_log_path

    # 1. Log path redaction
    assert (
        redact_log_path("/api/v1/photos/capture-sessions/secretToken123456/upload")
        == "/api/v1/photos/capture-sessions/<redacted>/upload"
    )
    assert (
        redact_log_path("/api/v1/unit-setup/sessions/secretToken123456/connect")
        == "/api/v1/unit-setup/sessions/<redacted>/connect"
    )
    assert (
        redact_log_path("/api/v1/label-scan/sessions/secretToken123456/qr")
        == "/api/v1/label-scan/sessions/<redacted>/qr"
    )
    assert redact_log_path("/api/v1/unit-setup/sessions/active") == "/api/v1/unit-setup/sessions/active"

    # 2. SVG Content-Disposition: attachment + sandbox CSP
    loc = client.post("/api/v1/locations", json={"name": "Docs Space", "location_type": "room"}).json()
    item = client.post("/api/v1/items", json={"name": "Part", "location_id": loc["id"]}).json()
    svg_up = client.post(
        f"/api/v1/items/{item['id']}/attachments",
        files={"file": ("diag.svg", b"<svg xmlns='http://www.w3.org/2000/svg'><rect width='10' height='10'/></svg>", "image/svg+xml")},
    )
    assert svg_up.status_code == 201
    svg_get = client.get(svg_up.json()["file_path"])
    assert svg_get.status_code == 200
    assert svg_get.headers.get("content-disposition") == "attachment"
    assert "sandbox" in (svg_get.headers.get("content-security-policy") or "")

    # 3. Upload quota enforcement
    monkeypatch.setattr(settings, "MAX_TOTAL_UPLOADS_MB", 1)
    with patch("app.services.photo_service.PhotoService._current_uploads_bytes", return_value=1024 * 1024):
        over = client.post(
            "/api/v1/photos/upload",
            files={"file": ("too_big.jpg", _make_jpeg_bytes(), "image/jpeg")},
        )
        assert over.status_code == 413

    # 4. OpenAPI docs gated behind auth when WIMS_ACCESS_PIN is enabled
    monkeypatch.setattr(settings, "WIMS_ACCESS_PIN", "test-pin-8888")
    monkeypatch.setattr(settings, "WIMS_AUTH_BYPASS_LOCALHOST", False)
    client.cookies.clear()
    assert client.get("/docs").status_code == 401
    assert client.get("/redoc").status_code == 401
    assert client.get("/openapi.json").status_code == 401

    auth_headers = {"Authorization": "Bearer test-pin-8888"}
    assert client.get("/docs", headers=auth_headers).status_code == 200
    assert client.get("/openapi.json", headers=auth_headers).status_code == 200
