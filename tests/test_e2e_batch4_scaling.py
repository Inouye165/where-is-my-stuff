"""Phase 10 Batch 4: Real Chromium E2E scaling, pagination, scoped reload & race tests."""
from __future__ import annotations

import pytest

playwright_sync = pytest.importorskip("playwright.sync_api")

from tests.e2e_support import ensure_evidence_dir, start_isolated_server  # noqa: E402


def _seed_multipage_inventory(api_request, base_url: str, count: int = 65) -> dict:
    room = api_request.post(f"{base_url}/api/v1/locations", data={"name": "Scale Lab", "location_type": "room"}).json()
    unit = api_request.post(
        f"{base_url}/api/v1/locations",
        data={"name": "Rack Alpha", "location_type": "container", "parent_id": room["id"]},
    ).json()
    drawer = api_request.post(
        f"{base_url}/api/v1/locations",
        data={"name": "Drawer 1", "location_type": "drawer", "parent_id": unit["id"]},
    ).json()
    item_ids: list[int] = []
    for i in range(count):
        name = "UNIQUE_RACE_ITEM" if i == count - 1 else f"Scale Widget {i:03d}"
        r = api_request.post(
            f"{base_url}/api/v1/items",
            data={"name": name, "location_id": drawer["id"], "category": "Electronics" if i % 2 == 0 else "Tools", "quantity": 1},
        )
        assert r.status == 201
        item_ids.append(r.json()["id"])
    return {"room": room, "unit": unit, "drawer": drawer, "item_ids": item_ids}


@pytest.mark.browser
def test_e2e_batch4_scoped_load_zero_reload_edit_and_catalog_pagination():
    evidence = ensure_evidence_dir()
    server, owns_env = start_isolated_server()
    page_errors: list[str] = []
    req_log: list[str] = []

    try:
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1366, "height": 768})
            page = context.new_page()
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.on(
                "request",
                lambda req: req_log.append(f"{req.method} {req.url.replace(server.base_url, '')}")
                if "/api/v1/" in req.url
                else None,
            )

            seeded = _seed_multipage_inventory(page.request, server.base_url, count=65)
            req_log.clear()

            # 1) Initial Home load must NOT sweep /api/v1/items/page?limit=200
            page.goto(f"{server.base_url}/#/", wait_until="networkidle")
            page.wait_for_selector("#home-search-input", timeout=10000)
            page.wait_for_timeout(300)

            boot_gets = [r for r in req_log if r.startswith("GET ")]
            assert any("/api/v1/locations/tree" in r for r in boot_gets), boot_gets
            assert any("/api/v1/items/summary" in r for r in boot_gets), boot_gets
            assert not any("limit=200" in r for r in boot_gets), f"Home swept full inventory: {boot_gets}"
            assert len(boot_gets) <= 3, f"Expected <=3 inventory GETs on Home boot, got {boot_gets}"

            # Capture real browser timing + memory if Chromium exposes it
            perf_metrics = page.evaluate(
                """() => {
                  const nav = performance.getEntriesByType('navigation')[0];
                  const mem = performance.memory ? {
                    usedJSHeapMB: Number((performance.memory.usedJSHeapSize / 1048576).toFixed(2)),
                    totalJSHeapMB: Number((performance.memory.totalJSHeapSize / 1048576).toFixed(2))
                  } : null;
                  return {
                    domContentLoadedMs: nav ? Math.round(nav.domContentLoadedEventEnd) : null,
                    loadEventMs: nav ? Math.round(nav.loadEventEnd) : null,
                    memory: mem
                  };
                }"""
            )
            assert perf_metrics["domContentLoadedMs"] is not None

            # 2) Catalog server-side pagination (65 items -> Page 1 has 50, Page 2 has 15)
            page.locator("#rail-nav-items").click()
            page.wait_for_selector("nav[aria-label='Catalog pages']", timeout=10000)
            assert page.locator(".item-card").count() == 50
            assert "Showing 1–50 of 65 items" in page.locator("#items-catalog-results").inner_text()
            page.screenshot(path=str(evidence / "batch4_01_catalog_page1.png"), full_page=False)

            page.locator("nav[aria-label='Catalog pages'] button:has-text('Next')").click()
            page.wait_for_function("() => document.querySelectorAll('.item-card').length === 15", timeout=10000)
            assert "Showing 51–65 of 65 items" in page.locator("#items-catalog-results").inner_text()

            page.locator("nav[aria-label='Catalog pages'] button:has-text('Previous')").click()
            page.wait_for_function("() => document.querySelectorAll('.item-card').length === 50", timeout=10000)

            # 3) Rapid search input race settles on latest query
            s_input = page.locator("#items-search-input")
            s_input.fill("Scale Widget 00")
            page.wait_for_timeout(40)
            s_input.fill("UNIQUE_RACE_ITEM")
            page.wait_for_function(
                "() => document.querySelectorAll('.item-card').length === 1 && document.body.innerText.includes('UNIQUE_RACE_ITEM')",
                timeout=10000,
            )

            # 4) Single-item rename makes ZERO full GET reloads and persists across refresh
            target_id = seeded["item_ids"][0]
            page.goto(f"{server.base_url}/#/item/{target_id}", wait_until="networkidle")
            rename_btn = page.locator("button[data-action='toggleItemRenameEdit']").first
            rename_btn.wait_for(state="visible", timeout=10000)
            req_log.clear()
            rename_btn.click()
            r_input = page.locator(f"#item-rename-input-{target_id}")
            r_input.fill("Renamed Zero Reload Widget")
            r_input.press("Enter")
            page.wait_for_function(
                "() => document.body.innerText.includes('Renamed Zero Reload Widget')",
                timeout=10000,
            )
            page.wait_for_timeout(200)
            edit_gets = [r for r in req_log if r.startswith("GET ") and ("/items/page" in r or "/locations/tree" in r)]
            assert not edit_gets, f"Single-item rename triggered reload GETs: {edit_gets}"

            page.reload(wait_until="networkidle")
            page.wait_for_function(
                "() => document.body.innerText.includes('Renamed Zero Reload Widget')",
                timeout=10000,
            )

            # 5) Delete confirmation modal removes item cleanly (via More item actions menu)
            page.locator("button[aria-label='More item actions']").click()
            page.locator("button[role='menuitem']:has-text('Delete item')").click()
            page.wait_for_selector("#app-confirm-modal.open", timeout=5000)
            page.locator("#app-confirm-ok-btn").click()
            page.wait_for_timeout(500)
            check_gone = page.request.get(f"{server.base_url}/api/v1/items/{target_id}")
            assert check_gone.status == 404

            # 6) Missing item route shows clean empty state without JS errors
            page.goto(f"{server.base_url}/#/item/999999", wait_until="networkidle")
            page.wait_for_function("() => document.body.innerText.includes('Item not found')", timeout=10000)

            browser.close()
    finally:
        server.stop()
        if owns_env:
            server.env.cleanup()

    assert not page_errors, f"Unhandled JS errors during Batch 4 scaling E2E: {page_errors}"


@pytest.mark.browser
def test_e2e_batch4_expired_session_clears_state_and_prompts_pin():
    server, owns_env = start_isolated_server(extra_env={"WIMS_ACCESS_PIN": "4321"})
    page_errors: list[str] = []
    try:
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1280, "height": 720})
            page = context.new_page()
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))

            # Navigate while unauthenticated -> app receives 401 -> clears state & shows PIN modal
            page.goto(f"{server.base_url}/#/", wait_until="domcontentloaded")
            page.wait_for_selector("#wims-pin-unlock-overlay", timeout=10000)
            page.locator("#wims-pin-unlock-overlay input[type='password']").fill("4321")
            page.locator("#wims-pin-unlock-overlay button[type='submit']").click()
            page.wait_for_selector("#home-search-input", timeout=10000)

            # Clear cookies to simulate expired session and trigger an API call -> PIN modal returns
            context.clear_cookies()
            page.locator("#rail-nav-items").click()
            page.wait_for_selector("#wims-pin-unlock-overlay", timeout=10000)
            browser.close()
    finally:
        server.stop()
        if owns_env:
            server.env.cleanup()

    assert not page_errors, f"Unhandled JS errors during auth expiry E2E: {page_errors}"
