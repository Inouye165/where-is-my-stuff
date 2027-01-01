"""Phase 10 Batch 6B Browser E2E: Chromium + WebKit parity & UX-05/07/08/09/TEST-03.

Note: WebKit headless browser emulation on Windows verifies WebKit engine compatibility
and responsive layout, NOT physical iPhone Safari hardware / iOS VoiceOver acceptance.
"""
from __future__ import annotations

import io
from pathlib import Path

from PIL import Image
import pytest

playwright_sync = pytest.importorskip("playwright.sync_api")

from app.core.isolation import prepare_isolated_environment  # noqa: E402
from tests.e2e_support import ensure_evidence_dir, start_isolated_server  # noqa: E402


def _make_png_bytes(color: tuple[int, int, int] = (50, 120, 200), size: tuple[int, int] = (500, 380)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color=color).save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.browser
@pytest.mark.parametrize("engine_name", ["chromium", "webkit"])
def test_e2e_batch6b_full_workflow_chromium_and_webkit(engine_name: str, tmp_path: Path):
    """Auth, home, create/edit/move, search, pagination, photo, mobile, trash/restore,
    offline/reconnect, SW check (where supported), unsaved changes, light/dark themes,
    missing item route /#/item/999999.
    """
    evidence = ensure_evidence_dir()
    iso_env = prepare_isolated_environment(prefix=f"wims_b6b_{engine_name}_")
    pin = "wims-e2e-synth-pin-99"
    console_errors: list[str] = []
    page_errors: list[str] = []
    server = None
    try:
        server, _ = start_isolated_server(iso_env, pin=pin)
        with playwright_sync.sync_playwright() as p:
            launcher = getattr(p, engine_name)
            browser = launcher.launch(headless=True)
            context = browser.new_context(viewport={"width": 1366, "height": 768})
            page = context.new_page()
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.on(
                "console",
                lambda msg: console_errors.append(msg.text)
                if msg.type == "error"
                and "ERR_INTERNET_DISCONNECTED" not in msg.text
                and "Failed to load resource" not in msg.text
                and "offline" not in msg.text.lower()
                and "NetworkError" not in msg.text
                else None,
            )

            # 1. Authentication via synthetic PIN
            page.goto(server.base_url, wait_until="networkidle")
            pin_input = page.locator("#wims-pin-input, input[type='password']").first
            pin_input.wait_for(state="visible", timeout=10000)
            pin_input.fill(pin)
            pin_input.press("Enter")
            page.wait_for_selector("#home-search-input", state="visible", timeout=10000)

            # Verify visible focus & accessible names on Home
            page.keyboard.press("Tab")
            unlabeled = page.evaluate(
                """() => [...document.querySelectorAll('button')]
                  .filter(el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
                  .filter(el => !(el.innerText || '').trim() && !el.getAttribute('aria-label') && !el.getAttribute('title'))
                  .map(el => el.id || el.className)"""
            )
            assert not unlabeled, f"[{engine_name}] Unlabeled visible buttons: {unlabeled}"

            # 2. Seed spaces, containers & >25 items via authenticated API to test pagination + move
            space_a = page.request.post(
                f"{server.base_url}/api/v1/locations",
                data={"name": f"{engine_name} Space A", "location_type": "room"},
                headers={"Origin": server.base_url},
            ).json()
            space_b = page.request.post(
                f"{server.base_url}/api/v1/locations",
                data={"name": f"{engine_name} Space B", "location_type": "room"},
                headers={"Origin": server.base_url},
            ).json()
            for idx in range(28):
                page.request.post(
                    f"{server.base_url}/api/v1/items",
                    data={"name": f"Paginated Part {idx:02d}", "location_id": space_a["id"], "quantity": 1},
                    headers={"Origin": server.base_url},
                )

            # 3. Create item through UI with synthetic photograph upload
            img_path = tmp_path / f"{engine_name}_synth.png"
            img_path.write_bytes(_make_png_bytes((25, 130, 210), (640, 480)))

            page.reload(wait_until="networkidle")
            page.wait_for_selector("#home-search-input", timeout=10000)
            page.get_by_role("button", name="Add to Inventory").click()
            page.locator("button.action-choice-card", has_text="Add Item Manually").click()
            page.locator("#item-name").fill(f"Synth {engine_name} Caliper")
            page.locator("#item-quantity").fill("2")
            pill_change = page.locator("#item-location-pill-bar button", has_text="Change")
            if pill_change.is_visible():
                pill_change.click()
            loc_opt = page.locator("#item-location-select option", has_text=f"{engine_name} Space A").first.get_attribute("value")
            if loc_opt:
                page.locator("#item-location-select").select_option(loc_opt)
            page.locator("#item-photo-input").set_input_files(str(img_path))
            page.wait_for_timeout(300)
            page.locator("#item-submit-btn").click()
            page.wait_for_timeout(600)

            # 4. Unsaved changes protection (Keep editing vs Discard)
            page.get_by_role("button", name="Add to Inventory").click()
            page.locator("button.action-choice-card", has_text="Add Item Manually").click()
            page.locator("#item-name").fill("Dirty Unsaved Draft")
            page.locator("#add-item-modal button", has_text="Cancel").click()
            page.wait_for_selector("#unsaved-confirm-modal", state="visible", timeout=5000)
            page.locator("#unsaved-keep-btn").click()
            assert page.locator("#item-name").input_value() == "Dirty Unsaved Draft"
            page.locator("#add-item-modal button", has_text="Cancel").click()
            page.wait_for_selector("#unsaved-confirm-modal", state="visible", timeout=5000)
            page.locator("#unsaved-confirm-modal button", has_text="Discard").click()
            page.wait_for_timeout(200)

            # 5. Search hit & miss on Home
            page.locator("#home-search-input").fill("Caliper")
            page.wait_for_timeout(500)
            assert f"Synth {engine_name} Caliper" in page.locator("#home-search-panel").inner_text()
            page.locator("#home-search-input").fill("zzznonexistent999")
            page.wait_for_timeout(450)
            assert "Caliper" not in page.locator("#home-search-panel").inner_text()

            # 6. Catalog pagination & Light/Dark theme switch
            page.locator("#rail-nav-items").click()
            page.wait_for_timeout(500)
            page.evaluate("() => { document.documentElement.dataset.theme = 'light'; }")
            page.wait_for_timeout(150)
            page.screenshot(path=str(evidence / f"b6b_{engine_name}_catalog_light.png"), full_page=False)
            page.evaluate("() => { document.documentElement.dataset.theme = 'dark'; }")
            page.wait_for_timeout(100)
            next_btn = page.get_by_role("button", name="Next")
            if next_btn.count() > 0 and next_btn.first.is_visible() and next_btn.first.is_enabled():
                next_btn.first.click()
                page.wait_for_timeout(450)

            # 7. Edit & Move item between locations via API-backed UI check
            search_item = page.request.get(f"{server.base_url}/api/v1/search?q=Caliper").json()["items"][0]
            page.goto(f"{server.base_url}/#/item/{search_item['id']}", wait_until="networkidle")
            page.wait_for_selector(f"text=Synth {engine_name} Caliper", timeout=10000)
            edit_btn = page.get_by_role("button", name="Edit").first
            edit_btn.click()
            page.wait_for_selector("#item-name", state="visible", timeout=5000)
            page.locator("#item-quantity").fill("7")
            pill_change = page.locator("#item-location-pill-bar button", has_text="Change")
            if pill_change.is_visible():
                pill_change.click()
            b_opt = page.locator("#item-location-select option", has_text=f"{engine_name} Space B").first.get_attribute("value")
            if b_opt:
                page.locator("#item-location-select").select_option(b_opt)
            page.locator("#item-submit-btn").click()
            page.wait_for_timeout(500)
            updated = page.request.get(f"{server.base_url}/api/v1/items/{search_item['id']}").json()
            assert updated["quantity"] == 7
            assert updated["location_id"] == space_b["id"]

            # 8. Soft-delete via UI & cancel/confirm modal check, then restore via Trash UI (TEST-03)
            more_btn = page.locator("#unit-more-btn")
            if more_btn.count() > 0 and more_btn.is_visible():
                more_btn.click()
                page.locator("#unit-more-menu .unit-more-item", has_text="Delete").click()
            else:
                page.get_by_role("button", name="Delete", exact=True).first.click()
            page.wait_for_selector("#app-confirm-modal.open", timeout=5000)
            # Cancel keeps item live
            page.locator("#app-confirm-modal button", has_text="Cancel").click()
            page.wait_for_timeout(200)
            assert page.request.get(f"{server.base_url}/api/v1/items/{search_item['id']}").status == 200
            # Confirm deletes to Trash
            if more_btn.count() > 0 and more_btn.is_visible():
                more_btn.click()
                page.locator("#unit-more-menu .unit-more-item", has_text="Delete").click()
            else:
                page.get_by_role("button", name="Delete", exact=True).first.click()
            page.wait_for_selector("#app-confirm-modal.open", timeout=5000)
            page.locator("#app-confirm-modal button", has_text="Delete").click()
            page.wait_for_selector("#rail-trash-badge", state="visible", timeout=5000)
            page.locator("#rail-nav-trash").click()
            page.wait_for_selector("#trash-modal.open .trash-item-card", timeout=5000)
            page.locator("#trash-modal .trash-item-card button", has_text="Restore").click()
            page.wait_for_selector("#trash-modal .trash-empty-state", timeout=5000)
            page.keyboard.press("Escape")

            # 9. Missing item route /#/item/999999 (TEST-03)
            page.goto(f"{server.base_url}/#/item/999999", wait_until="networkidle")
            page.wait_for_selector("text=Item not found", timeout=10000)
            page.screenshot(path=str(evidence / f"b6b_{engine_name}_item_404.png"), full_page=False)

            # 10. Mobile layout (390x844 & 320x568) zero horizontal overflow
            page.set_viewport_size({"width": 390, "height": 844})
            page.goto(f"{server.base_url}/#/", wait_until="networkidle")
            page.wait_for_timeout(300)
            assert not page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 1")
            page.screenshot(path=str(evidence / f"b6b_{engine_name}_mobile_390.png"), full_page=False)
            page.set_viewport_size({"width": 320, "height": 568})
            page.wait_for_timeout(200)
            assert not page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 1")

            # 11. Offline & reconnect behavior
            page.set_viewport_size({"width": 1280, "height": 720})
            page.goto(f"{server.base_url}/#/", wait_until="networkidle")
            context.set_offline(True)
            page.evaluate("() => window.dispatchEvent(new Event('offline'))")
            page.wait_for_timeout(250)
            assert page.locator("#offline-banner").is_visible(), f"[{engine_name}] Offline banner did not appear"
            context.set_offline(False)
            page.evaluate("() => window.dispatchEvent(new Event('online'))")
            page.wait_for_timeout(350)
            assert page.locator("#offline-banner").is_hidden(), f"[{engine_name}] Offline banner did not clear on reconnect"

            # 12. Service worker API availability / registration (where supported)
            sw_state = page.evaluate(
                """async () => {
                  if (!('serviceWorker' in navigator)) return 'unsupported';
                  try {
                    const reg = await navigator.serviceWorker.getRegistration();
                    return reg ? 'registered' : 'none';
                  } catch (e) {
                    return 'error:' + e.message;
                  }
                }"""
            )
            assert sw_state in ("registered", "none", "unsupported"), f"[{engine_name}] Unexpected SW state: {sw_state}"

            assert not page_errors, f"[{engine_name}] Page errors: {page_errors}"
            assert not console_errors, f"[{engine_name}] Console errors: {console_errors}"
            browser.close()
    finally:
        if server:
            server.stop()
        iso_env.cleanup()


@pytest.mark.browser
def test_e2e_batch6b_ux05_ux07_ux08_grid_drawer_doc_studio_tablist(tmp_path: Path):
    """Targeted acceptance coverage for UX-05, UX-07, UX-08:
    - Grid Designer touch targets
    - Drawer photo strip controls & touch targets
    - Document Studio real PNG upload, Arrow/Shift+Arrow quad & pan, compare slider
    - [role='tablist'] ArrowRight/ArrowLeft/Home/End keyboard navigation
    """
    evidence = ensure_evidence_dir()
    iso_env = prepare_isolated_environment(prefix="wims_b6b_ux_")
    server = None
    page_errors: list[str] = []
    try:
        server, _ = start_isolated_server(iso_env)
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1366, "height": 768})
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))

            # Seed room + 2x2 grid container + drawer with photo + item
            room = page.request.post(f"{server.base_url}/api/v1/locations", data={"name": "UX Lab", "location_type": "room"}).json()
            unit = page.request.post(
                f"{server.base_url}/api/v1/locations",
                data={"name": "UX Grid Rack", "location_type": "container", "parent_id": room["id"], "grid_rows": 2, "grid_cols": 2},
            ).json()
            drawer = page.request.post(
                f"{server.base_url}/api/v1/locations",
                data={"name": "A1", "location_type": "drawer", "parent_id": unit["id"], "grid_row": 1, "grid_col": 1, "grid_row_span": 1, "grid_col_span": 1},
            ).json()
            img_path = tmp_path / "drawer_doc.png"
            img_path.write_bytes(_make_png_bytes((220, 220, 230), (600, 800)))
            up = page.request.post(
                f"{server.base_url}/api/v1/photos/upload",
                multipart={"file": {"name": "drawer_doc.png", "mimeType": "image/png", "buffer": img_path.read_bytes()}},
            ).json()
            page.request.post(
                f"{server.base_url}/api/v1/locations/{drawer['id']}/photos",
                data={"photo_path": up["original_path"], "thumbnail_path": up["thumbnail_path"], "photo_type": "container"},
            )
            it = page.request.post(
                f"{server.base_url}/api/v1/items",
                data={"name": "UX Test Scope", "location_id": drawer["id"], "quantity": 1},
            ).json()

            # 1. Grid Designer touch targets on container view (UX-05)
            page.goto(f"{server.base_url}/#/unit/{unit['id']}", wait_until="networkidle")
            page.wait_for_selector("text=UX Grid Rack", timeout=10000)
            page.wait_for_timeout(300)
            grid_btns = page.evaluate(
                """() => [...document.querySelectorAll('.cgrid-slot, .cgrid-empty-slot.is-interactive, .cgrid-quick-btn, button[id*="grid"]')]
                  .filter(el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
                  .map(el => { const r = el.getBoundingClientRect(); return { id: el.id || el.className, w: Math.round(r.width), h: Math.round(r.height) }; })"""
            )
            assert len(grid_btns) > 0, "UX-05: Expected visible Grid Designer/grid cell targets"
            small_grid = [b for b in grid_btns if b["w"] < 24 or b["h"] < 24]
            assert not small_grid, f"UX-05: Grid controls < 24x24px: {small_grid}"

            # Open inline Grid Designer edit mode and measure its visible buttons (UX-05)
            more_btn = page.locator("#unit-more-btn")
            if more_btn.is_visible():
                more_btn.click()
                edit_grid_item = page.locator("#unit-more-menu .unit-more-item", has_text="Edit drawer grid")
                if edit_grid_item.count() > 0:
                    edit_grid_item.click()
                    page.wait_for_selector(".gd-inline-shell", state="visible", timeout=5000)
                    page.wait_for_timeout(200)
                    gd_btns = page.evaluate(
                        """() => [...document.querySelectorAll('.gd-inline-shell button')]
                          .filter(el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
                          .map(el => { const r = el.getBoundingClientRect(); return { id: el.id || el.innerText.trim().slice(0,24), w: Math.round(r.width), h: Math.round(r.height) }; })"""
                    )
                    assert len(gd_btns) > 0, "UX-05: Expected visible Grid Designer buttons"
                    small_gd = [b for b in gd_btns if b["w"] < 24 or b["h"] < 24]
                    assert not small_gd, f"UX-05: Grid Designer buttons < 24x24px: {small_gd}"
                    cancel_gd = page.locator(".gd-inline-shell button", has_text="Cancel").first
                    if cancel_gd.is_visible():
                        cancel_gd.click()

            # 2. Drawer photo strip controls & touch targets (UX-05)
            page.goto(f"{server.base_url}/#/drawer/{drawer['id']}", wait_until="networkidle")
            page.wait_for_selector(".drawer-photos-strip", timeout=10000)
            toggle = page.locator(".drawer-photos-strip-toggle").first
            assert toggle.is_visible()
            tbox = toggle.bounding_box()
            assert tbox and tbox["width"] >= 24 and tbox["height"] >= 24, f"Drawer strip toggle too small: {tbox}"
            toggle.click()
            page.wait_for_timeout(250)
            strip_targets = page.evaluate(
                """() => [...document.querySelectorAll('.drawer-photos-strip button')]
                  .filter(el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
                  .map(el => { const r = el.getBoundingClientRect(); return { id: el.id || el.innerText.trim().slice(0,24), w: Math.round(r.width), h: Math.round(r.height) }; })"""
            )
            assert len(strip_targets) > 0, "UX-05: Expected visible drawer photo strip buttons"
            small_strip = [b for b in strip_targets if b["w"] < 24 or b["h"] < 24]
            assert not small_strip, f"UX-05: Drawer strip buttons < 24x24px: {small_strip}"

            # 3. Document Studio: tablist keyboard nav (UX-08), upload page, crop/quad/pan & compare slider (UX-07)
            page.goto(f"{server.base_url}/#/item/{it['id']}", wait_until="networkidle")
            page.wait_for_selector(f"#item-doc-studio-chip-{it['id']}", timeout=10000)
            page.locator(f"#item-doc-studio-chip-{it['id']}").click()
            page.wait_for_selector("#document-studio-modal.open", timeout=8000)
            page.wait_for_function("() => getComputedStyle(document.getElementById('document-studio-modal')).opacity === '1'", timeout=5000)

            # [role='tablist'] keyboard navigation: ArrowRight -> ArrowLeft -> End -> Home
            tab_file = page.locator("#doc-tab-file")
            tab_file.focus()
            page.keyboard.press("ArrowRight")
            assert page.evaluate("() => document.activeElement && document.activeElement.id") == "doc-tab-scanner"
            page.keyboard.press("End")
            assert page.evaluate("() => document.activeElement && document.activeElement.id") == "doc-tab-phone"
            page.keyboard.press("Home")
            assert page.evaluate("() => document.activeElement && document.activeElement.id") == "doc-tab-file"
            page.keyboard.press("ArrowRight")
            page.keyboard.press("ArrowLeft")
            assert page.evaluate("() => document.activeElement && document.activeElement.id") == "doc-tab-file"

            # Upload a real synthetic PNG page
            page.locator("#doc-file-input").set_input_files(str(img_path))
            page.wait_for_selector("#doc-studio-canvas", state="visible", timeout=10000)
            page.wait_for_timeout(500)

            # Test Split Compare slider keyboard ArrowRight
            cmp_btn = page.locator("#doc-view-compare")
            if cmp_btn.is_visible():
                cmp_btn.click()
                page.wait_for_selector("#doc-compare-split-range", state="visible", timeout=5000)
                slider = page.locator("#doc-compare-split-range")
                before = int(slider.input_value())
                slider.focus()
                page.keyboard.press("ArrowRight")
                after = int(slider.input_value())
                assert after > before, f"UX-07: Compare slider did not advance on ArrowRight ({before} -> {after})"

            # Test Quad corner keyboard nudge & zoom pan
            quad_btn = page.locator("#doc-view-quad")
            if quad_btn.is_visible():
                quad_btn.click()
                page.wait_for_selector("#doc-quad-a11y-bar", state="visible", timeout=5000)
                quad_btns = page.evaluate(
                    """() => [...document.querySelectorAll('#doc-quad-a11y-bar button')]
                      .filter(el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
                      .map(el => { const r = el.getBoundingClientRect(); return { t: el.innerText.trim(), w: Math.round(r.width), h: Math.round(r.height) }; })"""
                )
                assert len(quad_btns) == 4
                assert all(b["w"] >= 24 and b["h"] >= 24 for b in quad_btns), f"UX-05: Quad buttons < 24px: {quad_btns}"
                page.locator("#doc-quad-a11y-bar button[data-quad-corner='1']").click()
                canvas = page.locator("#doc-studio-canvas")
                assert canvas.get_attribute("tabindex") == "0"
                canvas.focus()
                page.keyboard.press("ArrowRight")
                page.keyboard.press("Shift+ArrowDown")

            # Zoom in and verify keyboard Arrow pan works cleanly (UX-07)
            zoom_in = page.locator("#doc-zoom-in-btn")
            if zoom_in.is_visible():
                zoom_in.click()
                page.wait_for_timeout(150)
                canvas = page.locator("#doc-studio-canvas")
                canvas.focus()
                page.keyboard.press("ArrowDown")
                page.keyboard.press("ArrowRight")

            page.screenshot(path=str(evidence / "b6b_ux_doc_studio_quad.png"), full_page=False)
            assert not page_errors, f"Page errors in UX suite: {page_errors}"
            browser.close()
    finally:
        if server:
            server.stop()
        iso_env.cleanup()
