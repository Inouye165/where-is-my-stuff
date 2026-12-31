"""Real Chromium E2E workflow tests using Playwright + isolated WIMS server (Batch 3B).

Every test runs against a fresh disposable DATA_DIR/LOG_DIR/SQLite DB and saves
curated screenshots to audit/browser_evidence/. Zero personal browser profiles.
"""
from __future__ import annotations

import os
import time

import pytest

playwright_sync = pytest.importorskip("playwright.sync_api")

from tests.e2e_support import (  # noqa: E402
    ensure_evidence_dir,
    make_synthetic_jpeg_bytes,
    start_isolated_server,
)


def _assert_clean_runtime(console_errors: list[str], page_errors: list[str], bad_responses: list[str]) -> None:
    assert not page_errors, f"Unhandled JS exceptions: {page_errors}"
    assert not console_errors, f"Browser console errors: {console_errors}"
    assert not bad_responses, f"Unexpected HTTP >=400 responses: {bad_responses}"


@pytest.mark.browser
def test_e2e_full_inventory_workflow_and_persistence(tmp_path):
    evidence = ensure_evidence_dir()
    server, owns_env = start_isolated_server()
    console_errors: list[str] = []
    page_errors: list[str] = []
    bad_responses: list[str] = []
    allowed_error_paths: set[str] = set()

    try:
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1366, "height": 768})
            page = context.new_page()

            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.on(
                "console",
                lambda msg: console_errors.append(msg.text)
                if msg.type == "error" and not any(ap in msg.text for ap in allowed_error_paths)
                else None,
            )
            page.on(
                "response",
                lambda resp: bad_responses.append(f"{resp.status} {resp.url}")
                if resp.status >= 400 and not any(ap in resp.url for ap in allowed_error_paths)
                else None,
            )

            # 1. Startup & empty state
            page.goto(server.base_url, wait_until="networkidle")
            page.wait_for_selector("#home-search-input", timeout=10000)
            assert page.locator("#offline-banner").is_hidden()
            page.screenshot(path=str(evidence / "e2e_01_home_empty.png"), full_page=False)

            # 2. Create a Space ("Space Alpha")
            page.get_by_role("button", name="Add to Inventory").click()
            page.wait_for_selector("#add-action-sheet.open, #add-action-sheet.show, #add-action-sheet", state="visible")
            page.locator("button.action-choice-card", has_text="New Space or Container").click()
            page.locator("#seg-room").click()
            page.locator("#storage-name").fill("Space Alpha")
            page.locator("#storage-submit-btn").click()
            page.wait_for_timeout(400)
            assert "Space Alpha" in page.content()

            # 3. Create nested Container ("Unit Rack A") inside Space Alpha via API-backed UI
            page.get_by_role("button", name="Add to Inventory").click()
            page.locator("button.action-choice-card", has_text="New Space or Container").click()
            page.locator("#seg-unit").click()
            page.locator("#storage-name").fill("Unit Rack A")
            sp_change = page.locator("#storage-parent-pill-bar button", has_text="Change")
            if sp_change.is_visible():
                sp_change.click()
            parent_select = page.locator("#storage-parent-select")
            if parent_select.is_visible():
                option_val = parent_select.locator("option", has_text="Space Alpha").first.get_attribute("value")
                parent_select.select_option(option_val or "")
            page.locator("#storage-submit-btn").click()
            page.wait_for_timeout(400)

            # 4. Create a Box ("Box Red 1") inside Space Alpha and verify via API
            page.get_by_role("button", name="Add to Inventory").click()
            page.locator("button.action-choice-card", has_text="New Space or Container").click()
            page.locator("#seg-box").click()
            page.locator("#storage-name").fill("Box Red 1")
            sp_change = page.locator("#storage-parent-pill-bar button", has_text="Change")
            if sp_change.is_visible():
                sp_change.click()
            if page.locator("#storage-parent-select").is_visible():
                option_val = page.locator("#storage-parent-select option", has_text="Space Alpha").first.get_attribute("value")
                page.locator("#storage-parent-select").select_option(option_val or "")
            page.locator("#storage-submit-btn").click()
            page.wait_for_timeout(400)

            # 5. Add an item manually with a synthetic photo upload
            img_path = tmp_path / "synthetic_item.jpg"
            img_path.write_bytes(make_synthetic_jpeg_bytes((20, 140, 220), (800, 600)))

            page.get_by_role("button", name="Add to Inventory").click()
            page.locator("button.action-choice-card", has_text="Add Item Manually").click()
            page.locator("#item-name").fill("Torque Wrench 3/8")
            pill_change = page.locator("#item-location-pill-bar button", has_text="Change")
            if pill_change.is_visible():
                pill_change.click()
            page.wait_for_selector("#item-location-select", state="visible", timeout=5000)
            loc_select = page.locator("#item-location-select")
            box_opt = loc_select.locator("option", has_text="Box Red 1").first.get_attribute("value")
            assert box_opt, "Box Red 1 missing from item location picker"
            loc_select.select_option(box_opt)
            page.locator("#item-quantity").fill("2")
            page.locator("#item-photo-input").set_input_files(str(img_path))
            page.wait_for_timeout(300)
            page.locator("#item-submit-btn").click()
            page.wait_for_timeout(600)

            # 6. Verify Unsaved Changes protection when editing and canceling
            page.locator("#rail-nav-items").click()
            page.wait_for_timeout(400)
            assert "Torque Wrench 3/8" in page.content()
            page.screenshot(path=str(evidence / "e2e_02_catalog_with_item.png"), full_page=False)

            # Open add item modal, type dirty input, click Cancel -> unsaved modal appears
            page.get_by_role("button", name="Add to Inventory").click()
            page.locator("button.action-choice-card", has_text="Add Item Manually").click()
            page.locator("#item-name").fill("Unsaved Draft Item")
            page.locator("#add-item-modal button", has_text="Cancel").click()
            page.wait_for_selector("#unsaved-confirm-modal", state="visible", timeout=5000)
            # Keep editing preserves input
            page.locator("#unsaved-keep-btn").click()
            assert page.locator("#item-name").input_value() == "Unsaved Draft Item"
            # Cancel again and discard
            page.locator("#add-item-modal button", has_text="Cancel").click()
            page.wait_for_selector("#unsaved-confirm-modal", state="visible", timeout=5000)
            page.locator("#unsaved-confirm-modal button", has_text="Discard").click()
            page.wait_for_timeout(200)

            # 7. Search on Home and verify result & thumbnail (PERF-07)
            page.locator("#rail-nav-places").click()
            page.wait_for_selector("#home-search-input", timeout=5000)
            page.locator("#home-search-input").fill("Torque")
            page.wait_for_timeout(500)
            assert "Torque Wrench 3/8" in page.locator("#home-search-panel").inner_text()
            thumb_imgs = page.locator("#home-search-panel img[src*='/uploads/thumbnails/']")
            assert thumb_imgs.count() >= 1, "Expected thumbnail URL on home search result card"
            assert thumb_imgs.first.evaluate("el => el.complete && el.naturalWidth > 0")
            page.screenshot(path=str(evidence / "e2e_03_home_search.png"), full_page=False)

            # 8. Open item detail via search click, edit quantity & move to Unit Rack A, check Document Studio
            page.locator("#home-search-panel", has_text="Torque Wrench 3/8").locator("button, a, .search-result-row, .search-card").first.click()
            page.wait_for_timeout(500)
            # Click image to view original photo in lightbox if present
            orig_trigger = page.locator("img[src*='/uploads/originals/'], img[src*='/uploads/thumbnails/']").first
            if orig_trigger.count() > 0:
                orig_trigger.click()
                page.wait_for_timeout(300)
                if page.locator("#lightbox-modal.open, #lightbox-overlay.open, .lightbox.open").count() > 0:
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(200)

            # Open Edit modal & move to Unit Rack A
            edit_btn = page.get_by_role("button", name="Edit").first
            if edit_btn.is_visible():
                edit_btn.click()
                page.wait_for_selector("#item-name", state="visible")
                page.locator("#item-quantity").fill("5")
                pill_change = page.locator("#item-location-pill-bar button", has_text="Change")
                if pill_change.is_visible():
                    pill_change.click()
                rack_opt = page.locator("#item-location-select option", has_text="Unit Rack A").first.get_attribute("value")
                if rack_opt:
                    page.locator("#item-location-select").select_option(rack_opt)
                page.locator("#item-submit-btn").click()
                page.wait_for_timeout(500)

            # Verify Document Studio opens cleanly and wait for fade-in before screenshot (UX-07)
            doc_btn = page.locator("button[id^='item-doc-studio-chip-']").first
            doc_btn.wait_for(state="visible", timeout=5000)
            doc_btn.click()
            page.wait_for_selector("#document-studio-modal", state="visible", timeout=5000)
            page.wait_for_function("() => getComputedStyle(document.getElementById('document-studio-modal')).opacity === '1'", timeout=5000)
            page.screenshot(path=str(evidence / "e2e_04_doc_studio.png"), full_page=False)
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)

            # 9. Verify persistence after full browser reload
            page.reload(wait_until="domcontentloaded")
            page.wait_for_selector("#rail-nav-items", timeout=10000)
            page.locator("#rail-nav-items").click()
            page.wait_for_timeout(500)
            catalog_text = page.locator("#app-workspace").inner_text()
            assert "Torque Wrench 3/8" in catalog_text
            assert "5" in catalog_text

            # 10. Simulate offline / reconnection banner
            context.set_offline(True)
            page.evaluate("window.dispatchEvent(new Event('offline'))")
            page.wait_for_timeout(200)
            assert page.locator("#offline-banner").is_visible()
            context.set_offline(False)
            page.evaluate("window.dispatchEvent(new Event('online'))")
            page.wait_for_timeout(200)
            assert page.locator("#offline-banner").is_hidden()

            # 11. Verify graceful error handling on missing item route
            allowed_error_paths.add("/api/v1/items/999999")
            resp_404 = page.request.get(f"{server.base_url}/api/v1/items/999999")
            assert resp_404.status == 404

            # 12. Verify moved location_id AND quantity via API, then delete and confirm removal
            locs_tree = page.request.get(f"{server.base_url}/api/v1/locations/tree").json()
            rack_id = next(
                (child["id"] for r in locs_tree for child in r.get("children", []) if child["name"] == "Unit Rack A"),
                None,
            )
            items_res = page.request.get(f"{server.base_url}/api/v1/items/page?limit=50").json()
            wrench = next(it for it in items_res["items"] if it["name"] == "Torque Wrench 3/8")
            assert wrench["quantity"] == 5
            if rack_id is not None:
                assert wrench["location_id"] == rack_id, f"Expected move to Unit Rack A ({rack_id}), got {wrench['location_id']}"

            tid = wrench["id"]
            del_resp = page.request.delete(f"{server.base_url}/api/v1/items/{tid}")
            assert del_resp.status == 204
            page.reload(wait_until="domcontentloaded")
            page.wait_for_timeout(500)
            page.locator("#rail-nav-items").click()
            page.wait_for_timeout(300)
            assert "Torque Wrench 3/8" not in page.locator("#app-workspace").inner_text()

            browser.close()
    finally:
        server.stop()
        if owns_env:
            server.env.cleanup()

    _assert_clean_runtime(console_errors, page_errors, bad_responses)


@pytest.mark.browser
def test_e2e_pin_auth_login_and_logout():
    pin = "test-strong-passphrase-12345"
    server, owns_env = start_isolated_server(pin=pin)
    console_errors: list[str] = []
    page_errors: list[str] = []
    try:
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1280, "height": 720})
            page = context.new_page()
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.on(
                "console",
                lambda msg: console_errors.append(msg.text)
                if msg.type == "error" and "401" not in msg.text
                else None,
            )

            page.goto(server.base_url, wait_until="domcontentloaded")
            # PIN overlay should appear when auth is enabled
            pin_input = page.locator("#wims-pin-input, input[type='password']").first
            pin_input.wait_for(state="visible", timeout=10000)

            # Wrong PIN stays locked
            pin_input.fill("wrong-pin")
            pin_input.press("Enter")
            page.wait_for_timeout(400)
            assert pin_input.is_visible()

            # Correct PIN unlocks workspace
            pin_input.fill(pin)
            pin_input.press("Enter")
            page.wait_for_selector("#home-search-input", timeout=10000)

            # Logout from More modal
            page.locator("#rail-nav-more").click()
            page.wait_for_selector("#more-security-section", state="visible", timeout=5000)
            page.locator("#more-security-section button", has_text="Sign Out").first.click()
            page.wait_for_selector("input[type='password']", state="visible", timeout=10000)
            browser.close()
    finally:
        server.stop()
        if owns_env:
            server.env.cleanup()

    assert not page_errors, f"Unhandled JS errors: {page_errors}"
    assert not console_errors, f"Unexpected console errors: {console_errors}"


@pytest.mark.browser
def test_e2e_no_env_pin_leakage_note():
    # Sanity guard: E2E child process must never inherit a real .env PIN
    assert os.getenv("WIMS_ISOLATED_MODE") == "1"
    assert os.getenv("WIMS_SKIP_DOTENV") == "1"
    time.sleep(0)
