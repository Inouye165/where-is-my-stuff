"""Real Chromium accessibility, reflow, zoom, contrast & mobile tests (Batch 3B).

Covers UX-05, UX-07, UX-08, UX-09, and TEST-03 using actual rendered browser geometry
and computed styles (note: Chromium emulation != physical iPhone Safari hardware).
"""
from __future__ import annotations

import pytest

playwright_sync = pytest.importorskip("playwright.sync_api")

from tests.e2e_support import ensure_evidence_dir, start_isolated_server  # noqa: E402


_CONTRAST_JS = """
() => {
  function parseRgb(str) {
    const m = str && str.match(/rgba?\\((\\d+),\\s*(\\d+),\\s*(\\d+)(?:,\\s*([\\d.]+))?\\)/);
    if (!m) return null;
    return [Number(m[1]), Number(m[2]), Number(m[3]), m[4] === undefined ? 1 : Number(m[4])];
  }
  function lum([r, g, b]) {
    const a = [r, g, b].map((v) => {
      v /= 255;
      return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * a[0] + 0.7152 * a[1] + 0.0722 * a[2];
  }
  function ratio(fg, bg) {
    const l1 = lum(fg), l2 = lum(bg);
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  }
  function effectiveBg(el) {
    let cur = el;
    while (cur) {
      const c = parseRgb(getComputedStyle(cur).backgroundColor);
      if (c && c[3] >= 0.9) return c;
      cur = cur.parentElement;
    }
    return [11, 17, 32, 1];
  }
  const issues = [];
  const candidates = document.querySelectorAll('h1, h2, h3, button, a, label, .nav-link, .rail-link-text');
  for (const el of candidates) {
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) continue;
    const text = (el.innerText || '').trim();
    if (!text) continue;
    const st = getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none') continue;
    const fg = parseRgb(st.color);
    const bg = effectiveBg(el);
    if (!fg || !bg) continue;
    const cr = ratio(fg, bg);
    const fs = parseFloat(st.fontSize) || 14;
    const isLarge = fs >= 24 || (fs >= 18.66 && Number(st.fontWeight) >= 700);
    const minReq = isLarge ? 3.0 : 4.5;
    if (cr < minReq) {
      issues.push({ tag: el.tagName, text: text.slice(0, 40), ratio: Number(cr.toFixed(2)), required: minReq });
    }
  }
  return issues;
}
"""


@pytest.mark.browser
def test_e2e_a11y_desktop_mobile_reflow_zoom_and_keyboard():
    evidence = ensure_evidence_dir()
    server, owns_env = start_isolated_server()
    page_errors: list[str] = []

    try:
        # Seed a small synthetic dataset so heading hierarchy, cards, pagination, and controls render
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1366, "height": 768})
            page = context.new_page()
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))

            room = page.request.post(
                f"{server.base_url}/api/v1/locations",
                data={"name": "A11y Space", "location_type": "room"},
            ).json()
            unit = page.request.post(
                f"{server.base_url}/api/v1/locations",
                data={"name": "A11y Unit", "location_type": "container", "parent_id": room["id"]},
            ).json()
            page.request.post(
                f"{server.base_url}/api/v1/items",
                data={"name": "A11y Hammer", "location_id": unit["id"], "quantity": 1},
            )

            # 1. Desktop (1366x768) headings, landmarks, contrast, keyboard focus
            page.goto(server.base_url, wait_until="networkidle")
            page.wait_for_selector("#home-search-input", timeout=10000)

            h1_count = page.locator("h1").count()
            assert h1_count >= 1, "UX-09: Home view must expose an <h1> landmark"

            # Check no skipped heading levels on visible headings
            headings = page.evaluate(
                """() => [...document.querySelectorAll('h1,h2,h3,h4,h5,h6')]
                  .filter(el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
                  .map(el => Number(el.tagName[1]))"""
            )
            for prev, cur in zip(headings, headings[1:], strict=False):
                assert cur <= prev + 1, f"UX-09: Skipped heading level h{prev} -> h{cur} in {headings}"

            # Check accessible names on visible buttons
            unlabeled_buttons = page.evaluate(
                """() => [...document.querySelectorAll('button')]
                  .filter(el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
                  .filter(el => !(el.innerText || '').trim() && !el.getAttribute('aria-label') && !el.getAttribute('title'))
                  .map(el => el.id || el.className)"""
            )
            assert not unlabeled_buttons, f"Unlabeled visible buttons: {unlabeled_buttons}"

            # Contrast check (record any violations clearly)
            contrast_issues = page.evaluate(_CONTRAST_JS)
            assert not contrast_issues, f"WCAG contrast issues on desktop Home: {contrast_issues}"

            # Keyboard Tab focus indicator & focus-not-obscured check
            page.keyboard.press("Tab")
            focused_info = page.evaluate(
                """() => {
                  const el = document.activeElement;
                  if (!el) return null;
                  const r = el.getBoundingClientRect();
                  const st = getComputedStyle(el);
                  return {
                    tag: el.tagName,
                    outlineWidth: st.outlineWidth,
                    boxShadow: st.boxShadow,
                    inViewport: r.top >= 0 && r.bottom <= window.innerHeight && r.left >= 0 && r.right <= window.innerWidth,
                  };
                }"""
            )
            assert focused_info and focused_info["inViewport"], f"Focus obscured or missing: {focused_info}"
            has_visible_focus = (
                focused_info["outlineWidth"] not in ("0px", "", None)
                or (focused_info["boxShadow"] not in ("none", "", None))
            )
            assert has_visible_focus, f"Focus indicator not visible: {focused_info}"

            # Modal focus containment & restoration (UX-10)
            opener = page.get_by_role("button", name="Add to Inventory")
            opener.focus()
            opener.press("Enter")
            page.wait_for_selector("#add-action-sheet", state="visible", timeout=5000)
            inside_modal = page.evaluate("() => Boolean(document.activeElement && document.activeElement.closest('#add-action-sheet'))")
            assert inside_modal, "Focus should move inside opened modal dialog"
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            restored = page.evaluate("() => document.activeElement && document.activeElement.getAttribute('aria-label')")
            assert restored == "Add to Inventory", f"Focus not restored to opener (got {restored!r})"

            # 2. Catalog view heading hierarchy, controls & light/dark contrast
            page.locator("#rail-nav-items").click()
            page.wait_for_timeout(400)
            assert page.locator("h1").count() >= 1, "UX-09: Catalog view must expose an <h1> landmark"
            cat_contrast_dark = page.evaluate(_CONTRAST_JS)
            assert not cat_contrast_dark, f"WCAG contrast issues on Catalog (dark): {cat_contrast_dark}"
            page.evaluate("() => { document.documentElement.dataset.theme = 'light'; }")
            page.wait_for_timeout(150)
            cat_contrast_light = page.evaluate(_CONTRAST_JS)
            assert not cat_contrast_light, f"WCAG contrast issues on Catalog (light): {cat_contrast_light}"
            page.evaluate("() => { document.documentElement.dataset.theme = 'dark'; }")
            page.wait_for_timeout(100)

            # 2a. Multi-page Home pagination <nav aria-label='Spaces pages'> (UX-08) & light-mode Home contrast
            for idx in range(13):
                page.request.post(
                    f"{server.base_url}/api/v1/locations",
                    data={"name": f"A11y Space {idx + 2}", "location_type": "room"},
                )
            page.goto(f"{server.base_url}/#/", wait_until="domcontentloaded")
            page.reload(wait_until="networkidle")
            page.wait_for_selector("nav.home-page-dots[aria-label='Spaces pages']", timeout=10000)
            assert page.locator("nav.home-page-dots[aria-label='Spaces pages'] [aria-current='page']").count() == 1
            page.evaluate("() => { document.documentElement.dataset.theme = 'light'; }")
            page.wait_for_timeout(150)
            home_contrast_light = page.evaluate(_CONTRAST_JS)
            assert not home_contrast_light, f"WCAG contrast issues on Home (light): {home_contrast_light}"
            page.evaluate("() => { document.documentElement.dataset.theme = 'dark'; }")
            page.wait_for_timeout(100)

            # 2b. UX-07 & UX-08: Verify Document Studio keyboard controls & Escape close on item view
            item_id = page.request.get(f"{server.base_url}/api/v1/items/page?limit=5").json()["items"][0]["id"]
            page.goto(f"{server.base_url}/#/item/{item_id}", wait_until="networkidle")
            page.wait_for_timeout(400)
            # Item Detail contrast check (dark theme)
            detail_contrast_dark = page.evaluate(_CONTRAST_JS)
            assert not detail_contrast_dark, f"WCAG contrast issues on Item Detail (dark): {detail_contrast_dark}"

            # Light theme contrast check on Home & Item Detail
            page.evaluate("() => { document.documentElement.dataset.theme = 'light'; localStorage.setItem('wims_theme_pref', 'light'); }")
            page.wait_for_timeout(150)
            detail_contrast_light = page.evaluate(_CONTRAST_JS)
            assert not detail_contrast_light, f"WCAG contrast issues on Item Detail (light): {detail_contrast_light}"
            page.evaluate("() => { document.documentElement.dataset.theme = 'dark'; localStorage.setItem('wims_theme_pref', 'dark'); }")
            page.wait_for_timeout(100)

            # Check overflow menu keyboard nav (UX-08) when present
            more_menu_btn = page.locator("button[aria-haspopup='menu']").first
            if more_menu_btn.count() > 0 and more_menu_btn.is_visible():
                more_menu_btn.focus()
                more_menu_btn.press("Enter")
                page.wait_for_timeout(150)
                if page.locator("[role='menu']").first.is_visible():
                    page.keyboard.press("ArrowDown")
                    page.wait_for_timeout(100)
                    active_role = page.evaluate("() => document.activeElement && document.activeElement.getAttribute('role')")
                    assert active_role == "menuitem", f"UX-08: ArrowDown should focus menuitem, got {active_role!r}"
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(150)

            # Open Document Studio directly (UX-07) and wait for fade-in
            attach_btn = page.locator("button[id^='item-doc-studio-chip-']").first
            attach_btn.wait_for(state="visible", timeout=5000)
            attach_btn.click()
            page.wait_for_selector("#document-studio-modal", state="visible", timeout=5000)
            page.wait_for_function("() => getComputedStyle(document.getElementById('document-studio-modal')).opacity === '1'", timeout=5000)
            canvas_tabindex = page.locator("#doc-studio-canvas").get_attribute("tabindex")
            assert canvas_tabindex == "0", "UX-07: Document Studio canvas must be keyboard focusable"
            page.screenshot(path=str(evidence / "a11y_03_doc_studio.png"), full_page=False)
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)

            # 3. 200% zoom simulation (683x384 effective CSS px at DPR 2 — triggers mobile layout <768px)
            page.evaluate("() => localStorage.removeItem('wims_last_route')")
            page.set_viewport_size({"width": 683, "height": 384})
            page.goto(f"{server.base_url}/#/", wait_until="domcontentloaded")
            page.wait_for_selector("#mobile-find-input, #home-search-input", timeout=10000)
            overflow_200 = page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 1")
            assert not overflow_200, "Horizontal overflow detected at 200% zoom (683px CSS viewport)"

            # 4. 320px viewport reflow check
            page.set_viewport_size({"width": 320, "height": 568})
            page.wait_for_timeout(250)
            overflow_320 = page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 1")
            page.screenshot(path=str(evidence / "a11y_01_reflow_320px.png"), full_page=False)
            assert not overflow_320, "Horizontal overflow detected at 320px CSS viewport reflow"

            # 5. Mobile emulation with touch enabled (390x844) + real visible touch target check (UX-05)
            mctx = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True)
            mpage = mctx.new_page()
            mpage.on("pageerror", lambda exc: page_errors.append(str(exc)))
            mpage.goto(f"{server.base_url}/#/", wait_until="domcontentloaded")
            mpage.wait_for_selector("#mobile-find-input", timeout=10000)
            # Fill search so #mobile-find-clear-btn becomes visible & measurable
            mpage.locator("#mobile-find-input").fill("Hammer")
            mpage.wait_for_timeout(200)
            mpage.screenshot(path=str(evidence / "a11y_02_mobile_390x844.png"), full_page=False)
            checked_targets = mpage.evaluate(
                """() => [...document.querySelectorAll('button, #mobile-find-clear-btn')]
                  .filter(el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
                  .map(el => { const r = el.getBoundingClientRect(); return { id: el.id || el.innerText.trim().slice(0, 24), w: Math.round(r.width), h: Math.round(r.height) }; })"""
            )
            assert len(checked_targets) > 0, "UX-05: must measure at least one visible mobile target"
            small_targets = [t for t in checked_targets if t["w"] < 24 or t["h"] < 24]
            assert not small_targets, f"UX-05: Touch targets below 24x24px minimum: {small_targets}"
            mctx.close()

            browser.close()
    finally:
        server.stop()
        if owns_env:
            server.env.cleanup()

    assert not page_errors, f"Unhandled JS errors during a11y test: {page_errors}"
