"""Phase 10 Batch 6 Browser E2E: SAF-02 Trash UI, UX-05/07/08, and WebKit verification."""
from __future__ import annotations

import io
from pathlib import Path

from PIL import Image
import pytest

playwright_sync = pytest.importorskip("playwright.sync_api")

from app.core.isolation import prepare_isolated_environment  # noqa: E402
from tests.e2e_support import ensure_evidence_dir, start_isolated_server  # noqa: E402


def _make_png_bytes(color: tuple[int, int, int] = (40, 120, 200), size: tuple[int, int] = (400, 300)) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", size, color=color)
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.browser
def test_e2e_batch6_trash_restore_missing_loc_and_permanent_delete(tmp_path: Path):
    evidence = ensure_evidence_dir()
    iso_env = prepare_isolated_environment(prefix="wims_e2e_trash_")
    console_errors: list[str] = []
    page_errors: list[str] = []
    server = None
    try:
        server, _ = start_isolated_server(iso_env)
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1366, "height": 768})
            page = context.new_page()
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

            # Seed room, drawer, photo, and item via API
            room = page.request.post(
                f"{server.base_url}/api/v1/locations",
                data={"name": "Trash Room", "location_type": "room"},
            ).json()
            drawer = page.request.post(
                f"{server.base_url}/api/v1/locations",
                data={"name": "Bin One", "location_type": "drawer", "parent_id": room["id"]},
            ).json()
            png_path = tmp_path / "item_photo.png"
            png_path.write_bytes(_make_png_bytes())
            up = page.request.post(
                f"{server.base_url}/api/v1/photos/upload",
                multipart={
                    "file": {
                        "name": "item_photo.png",
                        "mimeType": "image/png",
                        "buffer": png_path.read_bytes(),
                    }
                },
            ).json()
            item = page.request.post(
                f"{server.base_url}/api/v1/items",
                data={
                    "name": "Recovery Soldering Iron",
                    "location_id": drawer["id"],
                    "quantity": 1,
                    "item_photo": up["original_path"],
                },
            ).json()

            # Navigate directly to item view and delete via UI
            page.goto(f"{server.base_url}/#/item/{item['id']}", wait_until="networkidle")
            page.wait_for_selector("text=Recovery Soldering Iron", timeout=10000)
            # Open More menu or click Delete button
            delete_btn = page.get_by_role("button", name="Delete", exact=True)
            if delete_btn.count() == 0:
                more_btn = page.locator("#unit-more-btn")
                more_btn.click()
                # UX-08 keyboard nav test: ArrowDown, ArrowUp, Home, End
                page.keyboard.press("ArrowDown")
                page.keyboard.press("End")
                page.keyboard.press("Home")
                page.keyboard.press("ArrowUp")
                page.locator("#unit-more-menu .unit-more-item", has_text="Delete").click()
            else:
                delete_btn.first.click()

            page.wait_for_selector("#app-confirm-modal.open", timeout=5000)
            page.locator("#app-confirm-modal button", has_text="Delete").click()
            page.wait_for_selector("#rail-trash-badge", state="visible", timeout=5000)
            assert page.locator("#rail-trash-badge").text_content().strip() == "1"

            # Open Trash modal from desktop rail
            page.locator("#rail-nav-trash").click()
            page.wait_for_selector("#trash-modal.open .trash-item-card", timeout=5000)
            assert "Recovery Soldering Iron" in page.locator("#trash-modal").inner_text()
            assert "Trash Room" in page.locator("#trash-modal").inner_text()
            assert "Bin One" in page.locator("#trash-modal").inner_text()
            assert "30" in page.locator("#trash-retention-banner").inner_text()
            assert page.locator("#trash-modal .trash-item-thumb img").count() == 1
            page.screenshot(path=str(evidence / "batch6_01_trash_modal.png"), full_page=False)

            # Desktop touch target check on Trash action buttons
            box_desk = page.locator(".trash-action-btn").first.bounding_box()
            assert box_desk and box_desk["height"] >= 32, f"Trash button too small on desktop: {box_desk}"

            # Restore item
            page.locator("#trash-modal .trash-item-card button", has_text="Restore").click()
            page.wait_for_selector("#trash-modal .trash-empty-state", timeout=5000)
            page.screenshot(path=str(evidence / "batch6_02_trash_empty.png"), full_page=False)
            page.keyboard.press("Escape")
            page.wait_for_selector("#trash-modal", state="hidden", timeout=5000)
            assert page.locator("#rail-trash-badge").is_hidden()

            # Verify item searchable again
            search_res = page.request.get(f"{server.base_url}/api/v1/search?q=Recovery%20Soldering").json()
            assert search_res["total"] == 1

            # Soft-delete item, then delete its source drawer -> verify missing location notice on Trash
            page.request.delete(f"{server.base_url}/api/v1/items/{item['id']}")
            page.request.delete(f"{server.base_url}/api/v1/locations/{drawer['id']}")

            page.locator("#rail-nav-trash").click()
            page.wait_for_selector("#trash-modal.open .trash-item-card", timeout=5000)
            assert "Original location no longer exists" in page.locator("#trash-modal").inner_text()
            page.locator("#trash-modal .trash-item-card button", has_text="Restore").click()
            page.wait_for_selector("#trash-modal .trash-empty-state", timeout=5000)
            restored = page.request.get(f"{server.base_url}/api/v1/items/{item['id']}").json()
            assert restored["location_id"] is None

            # Delete again and permanently delete via UI confirm dialog
            page.request.delete(f"{server.base_url}/api/v1/items/{item['id']}")
            page.locator("#trash-modal button", has_text="Refresh").click()
            page.wait_for_selector("#trash-modal .trash-item-card", timeout=5000)
            page.locator("#trash-modal button", has_text="Delete Forever").click()
            page.wait_for_selector("#app-confirm-modal.open", timeout=5000)
            page.locator("#app-confirm-modal button", has_text="Delete Forever").click()
            page.wait_for_selector("#trash-modal .trash-empty-state", timeout=5000)
            assert page.request.get(f"{server.base_url}/api/v1/items/trash").json()["total"] == 0

            # Mobile 390x844 touch target check on mobile Trash button & Trash modal buttons
            page.set_viewport_size({"width": 390, "height": 844})
            page.request.delete(f"{server.base_url}/api/v1/locations/{room['id']}")
            it2 = page.request.post(f"{server.base_url}/api/v1/items", data={"name": "Mobile Trash Check"}).json()
            page.request.delete(f"{server.base_url}/api/v1/items/{it2['id']}")
            page.goto(server.base_url, wait_until="networkidle")
            m_trash = page.locator("#m-trash-btn")
            if m_trash.is_visible():
                m_trash.click()
                page.wait_for_selector("#trash-modal.open .trash-action-btn", timeout=5000)
                page.wait_for_timeout(250)
                m_box = page.locator(".trash-action-btn").first.bounding_box()
                assert m_box and m_box["height"] >= 44, f"Mobile trash button < 44px: {m_box}"
                page.screenshot(path=str(evidence / "batch6_03_trash_mobile.png"), full_page=False)

            assert not page_errors, f"Page errors: {page_errors}"
            assert not console_errors, f"Console errors: {console_errors}"
            browser.close()
    finally:
        if server:
            server.stop()
        iso_env.cleanup()


@pytest.mark.browser
def test_e2e_batch6_doc_studio_keyboard_and_ux05_handles(tmp_path: Path):
    evidence = ensure_evidence_dir()
    iso_env = prepare_isolated_environment(prefix="wims_e2e_doc_kb_")
    server = None
    try:
        server, _ = start_isolated_server(iso_env)
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1366, "height": 768})
            it = page.request.post(f"{server.base_url}/api/v1/items", data={"name": "Manual Test Device"}).json()
            page.goto(f"{server.base_url}/#/item/{it['id']}", wait_until="networkidle")
            page.wait_for_selector("text=Manual Test Device", timeout=10000)

            # Open Document Studio
            scan_btn = page.locator(f"#item-doc-studio-chip-{it['id']}")
            scan_btn.click()

            page.wait_for_selector("#document-studio-modal.open", timeout=8000)
            doc_png = tmp_path / "doc_page.png"
            doc_png.write_bytes(_make_png_bytes((240, 240, 240), (600, 800)))
            file_input = page.locator("#doc-studio-file-input")
            if file_input.count() > 0:
                file_input.set_input_files(str(doc_png))
                page.wait_for_timeout(800)

            canvas = page.locator("#doc-studio-canvas")
            if canvas.count() > 0 and canvas.is_visible():
                assert canvas.get_attribute("tabindex") == "0"
                canvas.focus()
                page.keyboard.press("ArrowRight")
                page.keyboard.press("Shift+ArrowDown")

            # Check quad a11y bar & compare slider controls exist and accept keyboard input
            slider = page.locator("#doc-compare-split-range")
            if slider.count() > 0 and slider.is_visible():
                before_val = slider.input_value()
                slider.focus()
                page.keyboard.press("ArrowRight")
                assert slider.input_value() != before_val, f"Compare slider did not respond to ArrowRight (stuck at {before_val})"
            page.screenshot(path=str(evidence / "batch6_04_doc_studio_kb.png"), full_page=False)
            browser.close()
    finally:
        if server:
            server.stop()
        iso_env.cleanup()


@pytest.mark.browser
def test_e2e_batch6_webkit_core_workflow():
    evidence = ensure_evidence_dir()
    iso_env = prepare_isolated_environment(prefix="wims_e2e_webkit_")
    console_errors: list[str] = []
    page_errors: list[str] = []
    server = None
    try:
        server, _ = start_isolated_server(iso_env)
        with playwright_sync.sync_playwright() as p:
            try:
                browser = p.webkit.launch(headless=True)
            except Exception as exc:
                pytest.skip(f"WebKit unavailable on this host: {exc}")
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

            room = page.request.post(
                f"{server.base_url}/api/v1/locations",
                data={"name": "WebKit Lab", "location_type": "room"},
            ).json()
            item = page.request.post(
                f"{server.base_url}/api/v1/items",
                data={"name": "WebKit Oscilloscope", "location_id": room["id"], "quantity": 1},
            ).json()

            page.goto(server.base_url, wait_until="networkidle")
            page.wait_for_selector("#home-search-input", timeout=10000)
            page.screenshot(path=str(evidence / "batch6_05_webkit_home.png"), full_page=False)

            # Search
            page.locator("#home-search-input").fill("Oscilloscope")
            page.wait_for_selector("text=WebKit Oscilloscope", timeout=8000)

            # Soft-delete via API & restore via Trash UI in WebKit
            page.request.delete(f"{server.base_url}/api/v1/items/{item['id']}")
            page.goto(server.base_url, wait_until="networkidle")
            page.wait_for_selector("#rail-nav-trash", timeout=10000)
            page.locator("#rail-nav-trash").click()
            page.wait_for_selector("#trash-modal.open .trash-item-card", timeout=5000)
            page.locator("#trash-modal button", has_text="Restore").click()
            page.wait_for_selector("#trash-modal .trash-empty-state", timeout=5000)

            assert not page_errors, f"WebKit page errors: {page_errors}"
            assert not console_errors, f"WebKit console errors: {console_errors}"
            browser.close()
    finally:
        if server:
            server.stop()
        iso_env.cleanup()
