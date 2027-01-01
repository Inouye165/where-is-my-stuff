"""Browser probe & HTTP/console 401 classification helper for endurance tests.

Separates legitimate pre-authentication bootstrap HTTP 401 responses (only when
``auth_required=True`` and strictly on allowlisted protected API paths) from any
unexpected 401s, post-login errors, non-401 HTTP >=400 responses, excess console
401 entries, or unhandled JS page errors.
"""
from __future__ import annotations

import os
import time
from typing import Any
from urllib.parse import urlparse

from scripts.win_process_telemetry import (
    get_descendant_pids,
    get_process_metrics,
    snapshot_process_table,
)

EXPECTED_PRE_AUTH_401_PATHS: frozenset[str] = frozenset(
    {
        "/api/v1/locations/tree",
        "/api/v1/items/summary",
        "/api/v1/items",
        "/api/v1/locations",
        "/api/v1/items/trash",
        "/api/v1/auth/sessions",
    }
)


def _normalize_path(url_or_path: str) -> str:
    parsed = urlparse(url_or_path)
    return parsed.path or url_or_path


def _is_console_401_message(msg: str) -> bool:
    low = msg.lower()
    return "status of 401" in low or "401 (unauthorized)" in low


def classify_browser_probe_events(
    *,
    auth_required: bool,
    pre_auth_responses: list[tuple[int, str]],
    post_auth_responses: list[tuple[int, str]],
    pre_auth_console_errors: list[str],
    post_auth_console_errors: list[str],
    page_errors: list[str],
) -> dict[str, Any]:
    """Classify browser probe events without suppressing unexpected auth or HTTP errors."""
    expected_pre_auth_401_paths: list[str] = []
    unexpected_auth_errors: list[str] = []
    unexpected_http_errors: list[str] = []
    unexpected_console_errors: list[str] = []

    for status, url in pre_auth_responses:
        path = _normalize_path(url)
        if status == 401:
            if auth_required and path in EXPECTED_PRE_AUTH_401_PATHS:
                expected_pre_auth_401_paths.append(path)
            else:
                reason = "auth_not_required" if not auth_required else "path_not_allowlisted"
                unexpected_auth_errors.append(f"pre_auth:401:{path}:{reason}")
        elif status >= 400:
            unexpected_http_errors.append(f"pre_auth:{status}:{path}")

    for status, url in post_auth_responses:
        path = _normalize_path(url)
        if status == 401:
            unexpected_auth_errors.append(f"post_auth:401:{path}")
        elif status >= 400:
            unexpected_http_errors.append(f"post_auth:{status}:{path}")

    # Chromium console "status of 401" messages during pre-auth are only forgiven
    # up to the exact count of allowlisted expected pre-auth 401 responses.
    remaining_expected_401 = len(expected_pre_auth_401_paths)
    expected_console_401_count = 0
    for msg in pre_auth_console_errors:
        if _is_console_401_message(msg) and remaining_expected_401 > 0:
            remaining_expected_401 -= 1
            expected_console_401_count += 1
        elif _is_console_401_message(msg):
            unexpected_auth_errors.append(f"pre_auth_console_401_unmatched:{msg[:160]}")
        else:
            unexpected_console_errors.append(f"pre_auth:{msg[:200]}")

    for msg in post_auth_console_errors:
        if _is_console_401_message(msg):
            unexpected_auth_errors.append(f"post_auth_console_401:{msg[:160]}")
        else:
            unexpected_console_errors.append(f"post_auth:{msg[:200]}")

    ok = (
        not unexpected_auth_errors
        and not unexpected_http_errors
        and not unexpected_console_errors
        and not page_errors
    )
    return {
        "ok": ok,
        "expected_pre_auth_401_count": len(expected_pre_auth_401_paths),
        "expected_pre_auth_401_paths": expected_pre_auth_401_paths,
        "expected_console_401_count": expected_console_401_count,
        "unexpected_auth_errors": unexpected_auth_errors,
        "unexpected_http_errors": unexpected_http_errors,
        "unexpected_console_errors": unexpected_console_errors,
        "page_errors": [str(e)[:200] for e in page_errors],
    }


def probe_browser_rss_and_console(base_url: str, pin: str = "") -> dict[str, Any]:
    """Run an isolated Chromium check with two-phase (pre-auth / post-auth) classification."""
    try:
        from playwright.sync_api import sync_playwright

        phase_box = {"name": "pre_auth"}
        pre_auth_responses: list[tuple[int, str]] = []
        post_auth_responses: list[tuple[int, str]] = []
        pre_auth_console_errors: list[str] = []
        post_auth_console_errors: list[str] = []
        page_errors: list[str] = []
        login_statuses: list[int] = []

        t0 = time.perf_counter()
        browser_mem: dict[str, Any] = {"process_count": 0, "rss_sum_mb": None, "private_sum_mb": None}
        before_pids = set(get_descendant_pids(os.getpid()))
        auth_required = False

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            page = ctx.new_page()

            def _on_response(resp: Any) -> None:
                status = int(resp.status)
                url = str(resp.url)
                path = _normalize_path(url)
                if path == "/api/v1/auth/login":
                    login_statuses.append(status)
                    if status >= 400:
                        post_auth_responses.append((status, url))
                    return
                if phase_box["name"] == "pre_auth":
                    pre_auth_responses.append((status, url))
                else:
                    post_auth_responses.append((status, url))

            def _on_console(msg: Any) -> None:
                if msg.type != "error":
                    return
                txt = str(msg.text)
                if phase_box["name"] == "pre_auth":
                    pre_auth_console_errors.append(txt)
                else:
                    post_auth_console_errors.append(txt)

            page.on("response", _on_response)
            page.on("console", _on_console)
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))

            page.goto(base_url, wait_until="networkidle", timeout=25000)
            pin_input = page.locator("#wims-pin-input, input[type='password']").first
            if pin_input.count() > 0 and pin_input.is_visible():
                auth_required = True
                pin_input.fill(pin)
                pin_input.press("Enter")
                # Wait briefly for login API outcome
                page.wait_for_timeout(400)
                if not login_statuses or login_statuses[-1] != 200:
                    # Login failed (e.g. wrong PIN) — MUST fail loudly
                    ctx.close()
                    browser.close()
                    return {
                        "ok": False,
                        "auth_required": True,
                        "login_ok": False,
                        "load_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                        "expected_pre_auth_401_count": 0,
                        "unexpected_auth_errors": [f"login_failed:statuses={login_statuses}"],
                        "unexpected_http_errors": [],
                        "unexpected_console_errors": pre_auth_console_errors[:5],
                        "page_errors": page_errors[:5],
                        "console_errors": (pre_auth_console_errors + post_auth_console_errors)[:5],
                        "browser_mem": browser_mem,
                    }
                page.wait_for_selector("#home-search-input", timeout=15000)
                page.wait_for_load_state("networkidle", timeout=15000)
            else:
                page.wait_for_selector("#home-search-input", timeout=15000)

            # Transition to post_auth strictly after login + initial authenticated load settle.
            phase_box["name"] = "post_auth"
            page.locator("#home-search-input").fill("10k")
            page.wait_for_timeout(450)
            page.wait_for_load_state("networkidle", timeout=10000)

            table = snapshot_process_table()
            new_pids = [pid for pid in get_descendant_pids(os.getpid(), table) if pid not in before_pids]
            rss_vals: list[float] = []
            priv_vals: list[float] = []
            alive_browser_procs = 0
            for pid in new_pids:
                entry = table.get(pid)
                if entry and any(tok in entry.exe_name.lower() for tok in ("chrom", "headless")):
                    m = get_process_metrics(pid, table)
                    if m.alive:
                        alive_browser_procs += 1
                        if m.rss_mb is not None:
                            rss_vals.append(m.rss_mb)
                        if m.private_mb is not None:
                            priv_vals.append(m.private_mb)
            browser_mem = {
                "process_count": alive_browser_procs,
                "rss_sum_mb": round(sum(rss_vals), 2) if rss_vals else None,
                "private_sum_mb": round(sum(priv_vals), 2) if priv_vals else None,
            }
            ctx.close()
            browser.close()

        classified = classify_browser_probe_events(
            auth_required=auth_required,
            pre_auth_responses=pre_auth_responses,
            post_auth_responses=post_auth_responses,
            pre_auth_console_errors=pre_auth_console_errors,
            post_auth_console_errors=post_auth_console_errors,
            page_errors=page_errors,
        )
        return {
            **classified,
            "auth_required": auth_required,
            "login_ok": True,
            "load_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            "console_errors": (
                classified["unexpected_auth_errors"]
                + classified["unexpected_http_errors"]
                + classified["unexpected_console_errors"]
            )[:10],
            "browser_mem": browser_mem,
        }
    except Exception as exc:
        return {
            "ok": False,
            "auth_required": None,
            "login_ok": False,
            "load_ms": 0.0,
            "expected_pre_auth_401_count": 0,
            "unexpected_auth_errors": [],
            "unexpected_http_errors": [],
            "unexpected_console_errors": [repr(exc)[:200]],
            "page_errors": [],
            "console_errors": [repr(exc)[:200]],
            "browser_mem": None,
        }
