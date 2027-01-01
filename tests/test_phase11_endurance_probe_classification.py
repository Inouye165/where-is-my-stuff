"""Regression tests for endurance Chromium probe HTTP 401 classification (Phase 11)."""
from __future__ import annotations

import pytest

from app.core.isolation import prepare_isolated_environment
from scripts.endurance_browser_probe import (
    classify_browser_probe_events,
    probe_browser_rss_and_console,
)


def test_legitimate_pre_auth_401s_are_classified_ok():
    res = classify_browser_probe_events(
        auth_required=True,
        pre_auth_responses=[
            (200, "http://127.0.0.1:8000/"),
            (401, "http://127.0.0.1:8000/api/v1/locations/tree?include_breadcrumbs=false"),
            (401, "http://127.0.0.1:8000/api/v1/items/summary"),
        ],
        post_auth_responses=[
            (200, "http://127.0.0.1:8000/api/v1/search?q=10k"),
        ],
        pre_auth_console_errors=[
            "Failed to load resource: the server responded with a status of 401 (Unauthorized)",
            "Failed to load resource: the server responded with a status of 401 (Unauthorized)",
        ],
        post_auth_console_errors=[],
        page_errors=[],
    )
    assert res["ok"] is True
    assert res["expected_pre_auth_401_count"] == 2
    assert res["expected_console_401_count"] == 2
    assert res["unexpected_auth_errors"] == []
    assert res["unexpected_http_errors"] == []
    assert res["unexpected_console_errors"] == []


def test_post_auth_401_fails_classification():
    res = classify_browser_probe_events(
        auth_required=True,
        pre_auth_responses=[
            (401, "http://127.0.0.1:8000/api/v1/locations/tree"),
        ],
        post_auth_responses=[
            (401, "http://127.0.0.1:8000/api/v1/search?q=10k"),
        ],
        pre_auth_console_errors=[
            "Failed to load resource: the server responded with a status of 401 (Unauthorized)",
        ],
        post_auth_console_errors=[
            "Failed to load resource: the server responded with a status of 401 (Unauthorized)",
        ],
        page_errors=[],
    )
    assert res["ok"] is False
    assert any("post_auth:401:/api/v1/search" in e for e in res["unexpected_auth_errors"])


def test_pre_auth_401_when_auth_not_required_fails():
    res = classify_browser_probe_events(
        auth_required=False,
        pre_auth_responses=[(401, "http://127.0.0.1:8000/api/v1/locations/tree")],
        post_auth_responses=[],
        pre_auth_console_errors=[
            "Failed to load resource: the server responded with a status of 401 (Unauthorized)",
        ],
        post_auth_console_errors=[],
        page_errors=[],
    )
    assert res["ok"] is False
    assert any("auth_not_required" in e for e in res["unexpected_auth_errors"])


def test_pre_auth_401_on_non_allowlisted_path_fails():
    res = classify_browser_probe_events(
        auth_required=True,
        pre_auth_responses=[(401, "http://127.0.0.1:8000/api/v1/health")],
        post_auth_responses=[],
        pre_auth_console_errors=[],
        post_auth_console_errors=[],
        page_errors=[],
    )
    assert res["ok"] is False
    assert any("path_not_allowlisted" in e for e in res["unexpected_auth_errors"])


def test_excess_console_401_and_http_500_and_pageerror_fail():
    res = classify_browser_probe_events(
        auth_required=True,
        pre_auth_responses=[
            (401, "http://127.0.0.1:8000/api/v1/items/summary"),
            (500, "http://127.0.0.1:8000/api/v1/health"),
        ],
        post_auth_responses=[(403, "http://127.0.0.1:8000/api/v1/items/page")],
        pre_auth_console_errors=[
            "Failed to load resource: the server responded with a status of 401 (Unauthorized)",
            "Failed to load resource: the server responded with a status of 401 (Unauthorized)",
        ],
        post_auth_console_errors=["Boom runtime error"],
        page_errors=["ReferenceError: x is not defined"],
    )
    assert res["ok"] is False
    assert any("unmatched" in e for e in res["unexpected_auth_errors"])
    assert any("500" in e for e in res["unexpected_http_errors"])
    assert any("403" in e for e in res["unexpected_http_errors"])
    assert any("Boom runtime error" in e for e in res["unexpected_console_errors"])
    assert len(res["page_errors"]) == 1


@pytest.mark.browser
def test_live_endurance_probe_accepts_valid_pin_and_rejects_wrong_pin():
    pytest.importorskip("playwright.sync_api")
    from tests.e2e_support import start_isolated_server

    iso = prepare_isolated_environment(prefix="wims_p11_probe_")
    pin = "wims-p11-synth-pin-2026"
    srv = None
    try:
        srv, _ = start_isolated_server(iso, pin=pin)
        good = probe_browser_rss_and_console(srv.base_url, pin=pin)
        assert good["ok"] is True, f"Valid PIN probe failed: {good}"
        assert good["auth_required"] is True
        assert good["login_ok"] is True
        assert good["expected_pre_auth_401_count"] == 2
        assert good["unexpected_auth_errors"] == []
        assert good["unexpected_http_errors"] == []
        assert good["unexpected_console_errors"] == []
        assert good["page_errors"] == []
        assert good["browser_mem"] is not None and good["browser_mem"]["process_count"] >= 1

        bad = probe_browser_rss_and_console(srv.base_url, pin="wrong-pin-should-fail")
        assert bad["ok"] is False, f"Wrong PIN probe unexpectedly passed: {bad}"
        assert bad["login_ok"] is False
        assert bad["unexpected_auth_errors"]
    finally:
        if srv is not None:
            srv.stop()
        iso.cleanup()
