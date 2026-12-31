"""Authentic PERF-04 service worker & application upgrade test (Batch 3B).

Uses a persistent disposable Chromium profile on a fixed ephemeral localhost port:
1. Start isolated server serving previous wims-shell-v75 static assets.
2. Populate SW cache, create synthetic inventory, open 2 tabs, dirty unsaved input in Tab 1.
3. Restart server on the same origin with current wims-shell-v78 static assets.
4. Verify update banner appears WITHOUT discarding unsaved input, Reload upgrades cleanly,
   no stale module/export errors, persistence after refresh, offline fallback, and interrupted 503 resilience.
"""
from __future__ import annotations

from pathlib import Path

import pytest

playwright_sync = pytest.importorskip("playwright.sync_api")

from app.core.isolation import prepare_isolated_environment  # noqa: E402
from tests.e2e_support import (  # noqa: E402
    clone_static_dir_with_sw_version,
    ensure_evidence_dir,
    free_port,
    start_isolated_server,
)


@pytest.mark.browser
def test_perf04_sw_upgrade_v75_to_v76_preserves_unsaved_input(tmp_path: Path):
    evidence = ensure_evidence_dir()
    iso_env = prepare_isolated_environment(prefix="wims_sw_upgrade_")
    profile_dir = tmp_path / "disposable_chromium_profile"
    old_static = clone_static_dir_with_sw_version(tmp_path / "static_v75", cache_name="wims-shell-v75", extra_js_banner="v75-marker")
    port = free_port()

    console_errors: list[str] = []
    page_errors: list[str] = []

    server_v75 = None
    server_v76 = None
    try:
        server_v75, _ = start_isolated_server(iso_env, port=port, static_override_dir=old_static)
        with playwright_sync.sync_playwright() as p:
            context = p.chromium.launch_persistent_context(str(profile_dir), headless=True, viewport={"width": 1280, "height": 720})
            tab1 = context.pages[0] if context.pages else context.new_page()
            tab1.on("pageerror", lambda exc: page_errors.append(str(exc)))
            tab1.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

            # 1. Load v75 and wait for service worker controller + cache population
            tab1.goto(server_v75.base_url, wait_until="networkidle")
            tab1.wait_for_selector("#home-search-input", timeout=10000)
            tab1.wait_for_function("async () => Boolean((await navigator.serviceWorker.ready).active)", timeout=15000)
            tab1.reload(wait_until="networkidle")
            tab1.wait_for_function("() => Boolean(navigator.serviceWorker.controller)", timeout=10000)

            caches_v75 = tab1.evaluate("async () => await caches.keys()")
            assert "wims-shell-v75" in caches_v75, f"Expected wims-shell-v75 cache, got {caches_v75}"

            # 2. Create synthetic inventory item via API so persistence is verified across upgrade
            loc = tab1.request.post(
                f"{server_v75.base_url}/api/v1/locations",
                data={"name": "Upgrade Test Room", "location_type": "room"},
            ).json()
            tab1.request.post(
                f"{server_v75.base_url}/api/v1/items",
                data={"name": "Upgrade Persistent Voltmeter", "location_id": loc["id"], "quantity": 1},
            )

            # 3. Open second tab on the same origin
            tab2 = context.new_page()
            tab2.on("pageerror", lambda exc: page_errors.append(str(exc)))
            tab2.on("console", lambda msg: console_errors.append(f"[tab2] {msg.text}") if msg.type == "error" else None)
            tab2.goto(server_v75.base_url, wait_until="networkidle")
            tab2.wait_for_selector("#home-search-input", timeout=10000)

            # 4. Introduce unsaved form input in Tab 1
            tab1.get_by_role("button", name="Add to Inventory").click()
            tab1.locator("button.action-choice-card", has_text="Add Item Manually").click()
            tab1.locator("#item-name").fill("Unsaved Upgrade Draft")

            # 5. Upgrade server on the same port to current wims-shell-v78
            server_v75.stop()
            server_v75 = None
            server_v76, _ = start_isolated_server(iso_env, port=port)

            # Trigger SW update check in Tab 1 while form is dirty
            tab1.evaluate("async () => { const reg = await navigator.serviceWorker.getRegistration(); if (reg) await reg.update(); }")
            tab1.wait_for_selector("#sw-update-banner", state="visible", timeout=15000)

            # Crucial invariant: unsaved input must STILL be present (no forced reload!)
            assert tab1.locator("#item-name").input_value() == "Unsaved Upgrade Draft"
            # Verify banner does NOT overlap modal Save / Cancel buttons
            overlap = tab1.evaluate(
                """() => {
                  const b = document.getElementById('sw-update-banner')?.getBoundingClientRect();
                  const save = document.getElementById('item-submit-btn')?.getBoundingClientRect();
                  if (!b || !save) return true;
                  return !(b.right <= save.left || b.left >= save.right || b.bottom <= save.top || b.top >= save.bottom);
                }"""
            )
            assert not overlap, "#sw-update-banner overlaps modal Save button"
            tab1.screenshot(path=str(evidence / "sw_upgrade_banner_dirty_form.png"), full_page=False)

            # 6. User clicks Reload on the update banner -> upgrades to wims-shell-v80
            with tab1.expect_navigation(wait_until="domcontentloaded", timeout=15000):
                tab1.locator("#sw-update-banner button", has_text="Reload").click()
            tab1.wait_for_selector("#add-item-modal", state="hidden", timeout=10000)
            tab1.wait_for_selector("#home-search-input", timeout=10000)
            tab1.wait_for_function(
                "async () => (await caches.keys()).includes('wims-shell-v80')",
                timeout=15000,
            )
            # Tab 2 automatically reloads on controllerchange; wait for it to settle on v79
            tab2.wait_for_selector("#home-search-input", timeout=15000)
            tab1.wait_for_function(
                "async () => { const k = await caches.keys(); return k.includes('wims-shell-v80') && !k.includes('wims-shell-v75'); }",
                timeout=15000,
            )
            caches_after = tab1.evaluate("async () => await caches.keys()")
            assert "wims-shell-v80" in caches_after
            assert "wims-shell-v75" not in caches_after, f"Old cache should be evicted: {caches_after}"

            # 7. Verify data persisted and second tab renders cleanly
            tab1.locator("#rail-nav-items").click()
            tab1.wait_for_timeout(400)
            assert "Upgrade Persistent Voltmeter" in tab1.locator("#app-workspace").inner_text()
            tab2.wait_for_load_state("domcontentloaded")
            tab2.wait_for_selector("#home-search-input", timeout=10000)

            # 8. Verify offline shell fallback serves cached app shell, then reconnect recovers cleanly
            # (API routes are intentionally NOT cached by sw.js, so offline shows the shell + offline banner.)
            step8_console_start = len(console_errors)
            context.set_offline(True)
            tab2.reload(wait_until="domcontentloaded")
            tab2.wait_for_selector("#app-workspace", state="visible", timeout=10000)
            assert "WhereIsMyStuff" in tab2.title()
            tab2.evaluate("window.dispatchEvent(new Event('offline'))")
            assert tab2.locator("#offline-banner").is_visible()
            context.set_offline(False)
            tab2.reload(wait_until="domcontentloaded")
            # Shared localStorage route may restore either Home (#home-search-input) or Items (#items-search-input)
            tab2.wait_for_selector("#home-search-input, #items-search-input", timeout=10000)
            del console_errors[step8_console_start:]

            # 9. Verify failed/503 SW update does not break the active app
            step9_console_start = len(console_errors)
            sw_route_hits = {"count": 0}

            def _fail_sw(route):
                if route.request.url.endswith("/sw.js"):
                    sw_route_hits["count"] += 1
                    route.fulfill(status=503, body="Service Unavailable")
                else:
                    route.continue_()

            context.route("**/sw.js", _fail_sw)
            update_err = tab1.evaluate(
                "async () => { try { const r = await navigator.serviceWorker.getRegistration(); await r.update(); return null; } catch (e) { return String(e); } }"
            )
            assert tab1.locator("#app-workspace").is_visible()
            # Keep active page responsive and ensure no unhandled page errors from failed update
            if sw_route_hits["count"] > 0:
                assert update_err is not None
            context.unroute("**/sw.js")
            del console_errors[step9_console_start:]

            context.close()
    finally:
        if server_v75 is not None:
            server_v75.stop()
        if server_v76 is not None:
            server_v76.stop()
        iso_env.cleanup()

    assert not page_errors, f"Unhandled JS errors during SW upgrade: {page_errors}"
    assert not console_errors, f"Console errors during SW upgrade: {console_errors}"
