"""Phase 10 Batch 3 TDD tests for SEC-02, SEC-03, SEC-07, SEC-08, and SEC-09."""
from __future__ import annotations

import logging
from fastapi.testclient import TestClient
from starlette.datastructures import Headers

from app.core.config import settings
from app.core.network import is_allowed_local_host
from app.core.rate_limit import match_rate_limit_bucket, rate_limiter
from app.core.security import is_effective_https, is_same_origin_mutation, resolve_client_ip
from app.main import app


def test_sec02_startup_warns_on_short_pin(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(settings, "WIMS_AUTH_MODE", "pin")
    monkeypatch.setattr(settings, "WIMS_ACCESS_PIN", "1234")
    monkeypatch.setattr(settings, "AUTO_BACKUP_ENABLED", False)
    with caplog.at_level(logging.WARNING, logger="wims"):
        with TestClient(app):
            pass
    assert any("WIMS_ACCESS_PIN" in rec.message and "short" in rec.message.lower() for rec in caplog.records)


def test_sec03_proxy_ip_validation_and_xfp_last_hop(monkeypatch):
    monkeypatch.setattr(settings, "TRUST_LOCAL_PROXY_HEADERS", True)
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", None)

    # Valid last-hop IP extracted; malformed values ignored.
    assert resolve_client_ip("127.0.0.1", Headers({"x-forwarded-for": "1.2.3.4, 100.64.1.2"})) == "100.64.1.2"
    assert resolve_client_ip("127.0.0.1", Headers({"x-forwarded-for": "not-an-ip"})) == "127.0.0.1"
    assert resolve_client_ip("127.0.0.1", Headers({"x-real-ip": "bad;header"})) == "127.0.0.1"
    assert resolve_client_ip("127.0.0.1", Headers({"x-real-ip": "100.64.9.8"})) == "100.64.9.8"

    # Non-loopback peer cannot spoof proxy headers.
    assert resolve_client_ip("192.168.1.50", Headers({"x-forwarded-for": "1.2.3.4"})) == "192.168.1.50"

    # Multi-line XFF/XFP headers parsed across all lines (last hop wins).
    ml_hdrs = Headers(raw=[(b"x-forwarded-for", b"1.2.3.4"), (b"x-forwarded-for", b"100.64.1.9")])
    assert resolve_client_ip("127.0.0.1", ml_hdrs) == "100.64.1.9"
    ml_xfp = Headers(raw=[(b"x-forwarded-proto", b"https"), (b"x-forwarded-proto", b"http")])
    assert is_effective_https("http", ml_xfp, "127.0.0.1") is False

    # Invalid XFF last hop does NOT fall through to X-Real-IP.
    assert resolve_client_ip(
        "127.0.0.1",
        Headers({"x-forwarded-for": "not-an-ip", "x-real-ip": "100.64.9.8"}),
    ) == "127.0.0.1"

    # IPv4-mapped IPv6 unwrapped; %zone rejected.
    assert resolve_client_ip("127.0.0.1", Headers({"x-forwarded-for": "::ffff:100.64.2.3"})) == "100.64.2.3"
    assert resolve_client_ip("127.0.0.1", Headers({"x-forwarded-for": "fe80::1%eth0"})) == "127.0.0.1"

    # X-Forwarded-Proto parses the last hop (matching XFF last-hop semantics).
    assert is_effective_https("http", Headers({"x-forwarded-proto": "https, http"}), "127.0.0.1") is False
    assert is_effective_https("http", Headers({"x-forwarded-proto": "http, https"}), "127.0.0.1") is True


def test_sec07_csrf_cookie_mutation_requires_origin_or_same_origin(monkeypatch):
    monkeypatch.setattr(settings, "CORS_ALLOWED_ORIGINS", [])
    cookie_hdr = {"host": "mybox.local:8000", "cookie": "wims_session=dummy"}

    # Missing both Origin and Sec-Fetch-Site rejected for cookie-authenticated mutations.
    assert is_same_origin_mutation(Headers(cookie_hdr), "http", "127.0.0.1") is False

    # Sec-Fetch-Site: same-site or none without Origin rejected for cookie-authenticated mutations.
    assert is_same_origin_mutation(
        Headers({**cookie_hdr, "sec-fetch-site": "same-site"}), "http", "127.0.0.1"
    ) is False
    assert is_same_origin_mutation(
        Headers({**cookie_hdr, "sec-fetch-site": "none"}), "http", "127.0.0.1"
    ) is False

    # Exact matching Origin passes.
    assert is_same_origin_mutation(
        Headers({**cookie_hdr, "sec-fetch-site": "same-site", "origin": "http://mybox.local:8000"}),
        "http",
        "127.0.0.1",
    ) is True

    # Sec-Fetch-Site: same-origin passes.
    assert is_same_origin_mutation(
        Headers({**cookie_hdr, "sec-fetch-site": "same-origin"}), "http", "127.0.0.1"
    ) is True

    # Non-cookie Bearer/API clients remain exempt when no cross-origin headers are sent.
    assert is_same_origin_mutation(
        Headers({"host": "mybox.local:8000", "authorization": "Bearer secret"}), "http", "127.0.0.1"
    ) is True


def test_sec08_all_openapi_ops_covered_except_health_and_enforcement(client, monkeypatch):
    schema = app.openapi()
    uncovered = []
    for path, methods in schema["paths"].items():
        for method in methods:
            upper = method.upper()
            if upper not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                continue
            sample_path = (
                path.replace("{item_id}", "1")
                .replace("{location_id}", "1")
                .replace("{photo_id}", "1")
                .replace("{attachment_id}", "1")
                .replace("{session_id}", "1")
                .replace("{token}", "abc12345")
                .replace("{filename}", "backup.zip")
            )
            bucket = match_rate_limit_bucket(upper, sample_path)
            if sample_path == "/api/v1/health":
                assert bucket is None, "Health endpoint must remain unthrottled"
            elif bucket is None:
                uncovered.append(f"{upper} {sample_path}")
    assert uncovered == [], f"Uncovered OpenAPI operations: {uncovered}"

    # Verify backup download bucket enforces 429 + Retry-After and recovers cleanly.
    rate_limiter.reset()
    monkeypatch.setattr(settings, "RATE_LIMIT_BACKUP_DOWNLOAD_PER_MIN", 2)
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    r1 = client.get("/api/v1/system/backups/inventory_full_backup_20261201T000000Z_abcdef.zip")
    r2 = client.get("/api/v1/system/backups/inventory_full_backup_20261201T000000Z_abcdef.zip")
    r3 = client.get("/api/v1/system/backups/inventory_full_backup_20261201T000000Z_abcdef.zip")
    assert r1.status_code == 404
    assert r2.status_code == 404
    assert r3.status_code == 429
    assert "retry-after" in {k.lower() for k in r3.headers}
    rate_limiter.reset()
    assert client.get("/api/v1/system/backups/inventory_full_backup_20261201T000000Z_abcdef.zip").status_code == 404

    # Normal legitimate search/item workflow is generous and not blocked by tight limits.
    for i in range(10):
        resp = client.get(f"/api/v1/search?q=item{i}")
        assert resp.status_code == 200


def test_sec09_docs_csp_hsts_network_info_host_and_tsnet_pinning(client, monkeypatch):
    # /docs and /redoc emit Content-Security-Policy.
    for doc_path in ("/docs", "/redoc"):
        resp = client.get(doc_path)
        assert resp.status_code == 200
        assert "content-security-policy" in {k.lower() for k in resp.headers}

    # HSTS emitted when effective HTTPS is True (via loopback proxy), omitted on plain HTTP.
    monkeypatch.setattr(settings, "TRUST_LOCAL_PROXY_HEADERS", True)
    with TestClient(app, client=("127.0.0.1", 50000)) as loopback_client:
        http_resp = loopback_client.get("/api/v1/health")
        assert "strict-transport-security" not in {k.lower() for k in http_resp.headers}
        https_resp = loopback_client.get("/api/v1/health", headers={"X-Forwarded-Proto": "https"})
        hsts = https_resp.headers.get("strict-transport-security", "")
        assert "max-age=" in hsts

    # /api/v1/locations/network-info no longer exempt from Host allowlist check.
    bad_host = client.get("/api/v1/locations/network-info", headers={"Host": "evil.example"})
    assert bad_host.status_code == 400

    # *.ts.net pinned to configured PUBLIC_BASE_URL host when set (even non-ts.net).
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "https://my-host.tail1234.ts.net")
    assert is_allowed_local_host("my-host.tail1234.ts.net") is True
    assert is_allowed_local_host("other-host.tail9999.ts.net") is False
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "https://inventory.example.com")
    assert is_allowed_local_host("inventory.example.com") is True
    assert is_allowed_local_host("other-host.tail9999.ts.net") is False

    # Wildcard *.ts.net remains allowed when PUBLIC_BASE_URL is unset.
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", None)
    assert is_allowed_local_host("other-host.tail9999.ts.net") is True
