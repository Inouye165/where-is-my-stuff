"""PR 5B accessibility verification: #16 WCAG 2.1 AA contrast, #17 keyboard/ARIA/touch."""
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "app" / "static"
JS_DIR = STATIC_DIR / "js"
JS_POSIX = JS_DIR.as_posix()
CSS_PATH = STATIC_DIR / "css" / "app.css"
UNIT_CSS_PATH = STATIC_DIR / "css" / "unit-setup.css"


# ---------------------------------------------------------------------------
# WCAG 2.1 Relative Luminance & Contrast Helpers
# ---------------------------------------------------------------------------

def _parse_css_vars(css: str, selector_pattern: str) -> dict[str, str]:
    match = re.search(rf"{selector_pattern}\s*\{{([^}}]+)\}}", css, re.MULTILINE)
    assert match, f"Could not find CSS block matching {selector_pattern}"
    vars_map: dict[str, str] = {}
    for prop, val in re.findall(r"(--[a-zA-Z0-9-]+)\s*:\s*([^;]+);", match.group(1)):
        vars_map[prop.strip()] = val.strip()
    return vars_map


def _hex_to_rgb(value: str) -> tuple[int, int, int]:
    h = value.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _resolve_color(value: str, bg_rgb: tuple[int, int, int] = (255, 255, 255)) -> tuple[int, int, int]:
    v = value.strip()
    if v.startswith("#"):
        return _hex_to_rgb(v)
    rgba_match = re.match(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([0-9.]+))?\s*\)", v)
    assert rgba_match, f"Unsupported color syntax: {value}"
    r, g, b = int(rgba_match.group(1)), int(rgba_match.group(2)), int(rgba_match.group(3))
    alpha = float(rgba_match.group(4)) if rgba_match.group(4) is not None else 1.0
    return (
        round(r * alpha + bg_rgb[0] * (1.0 - alpha)),
        round(g * alpha + bg_rgb[1] * (1.0 - alpha)),
        round(b * alpha + bg_rgb[2] * (1.0 - alpha)),
    )


def _rel_luminance(rgb: tuple[int, int, int]) -> float:
    def _ch(v: int) -> float:
        s = v / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    return 0.2126 * _ch(rgb[0]) + 0.7152 * _ch(rgb[1]) + 0.0722 * _ch(rgb[2])


def _contrast_ratio(fg: tuple[int, int, int], bg: tuple[int, int, int]) -> float:
    l1, l2 = _rel_luminance(fg), _rel_luminance(bg)
    if l2 > l1:
        l1, l2 = l2, l1
    return (l1 + 0.05) / (l2 + 0.05)


# ---------------------------------------------------------------------------
# #16 — WCAG 2.1 AA Contrast Ratios (>= 4.5:1)
# ---------------------------------------------------------------------------

def test_wcag_aa_contrast_ratios_in_app_and_unit_setup_css():
    app_css = CSS_PATH.read_text(encoding="utf-8")
    dark_vars = _parse_css_vars(app_css, r"^:root")
    light_vars = _parse_css_vars(app_css, r'^\[data-theme="light"\]')
    white = (255, 255, 255)

    dark_surface_card = _resolve_color(dark_vars["--surface-card"])
    light_surface_card = _resolve_color(light_vars["--surface-card"])

    checks = {
        "dark --accent-primary vs #fff": (
            white,
            _resolve_color(dark_vars["--accent-primary"]),
        ),
        "light --accent-primary vs #fff": (
            white,
            _resolve_color(light_vars["--accent-primary"]),
        ),
        "light --amber-pill-fg on --amber-pill-bg": (
            _resolve_color(light_vars["--amber-pill-fg"]),
            _resolve_color(light_vars["--amber-pill-bg"]),
        ),
        "light .btn-verify": (
            _resolve_color(light_vars["--success-500"]),
            _resolve_color(light_vars["--success-bg"], light_surface_card),
        ),
        "light .btn-danger": (
            _resolve_color(light_vars["--danger-500"]),
            _resolve_color(light_vars["--danger-bg"], light_surface_card),
        ),
        "dark .btn-danger": (
            _resolve_color(dark_vars["--danger-500"]),
            _resolve_color(dark_vars["--danger-bg"], dark_surface_card),
        ),
    }

    for label, (fg, bg) in checks.items():
        ratio = _contrast_ratio(fg, bg)
        assert ratio >= 4.5, f"{label} contrast ratio is {ratio:.2f}:1 (< 4.5:1)"

    unit_css = UNIT_CSS_PATH.read_text(encoding="utf-8")
    unit_dark = _parse_css_vars(unit_css, r"^:root")
    unit_light = _parse_css_vars(unit_css, r'^\[data-theme="light"\]')
    assert _contrast_ratio(white, _resolve_color(unit_dark["--accent-primary"])) >= 4.5
    assert _contrast_ratio(white, _resolve_color(unit_light["--accent-primary"])) >= 4.5
    assert _contrast_ratio(_resolve_color(unit_light["--danger"]), _resolve_color(unit_light["--danger-bg"], light_surface_card)) >= 4.5
    assert _contrast_ratio(_resolve_color(unit_dark["--danger"]), _resolve_color(unit_dark["--danger-bg"], dark_surface_card)) >= 4.5


# ---------------------------------------------------------------------------
# #17 — Keyboard file inputs, Document Studio tabs, live regions, hover fallback
# ---------------------------------------------------------------------------

def test_no_display_none_file_inputs_in_html_or_js():
    display_none_re = re.compile(r'style\s*=\s*["\'][^"\']*display\s*:\s*none', re.IGNORECASE)
    files = [*sorted(STATIC_DIR.glob("*.html")), *sorted(JS_DIR.glob("*.js"))]
    offenders: list[str] = []
    for path in files:
        src = path.read_text(encoding="utf-8")
        for m in re.finditer(r"<input\b[^>]*>", src, re.IGNORECASE | re.DOTALL):
            tag = m.group(0)
            if 'type="file"' in tag.lower() and display_none_re.search(tag):
                line = src[: m.start()].count("\n") + 1
                offenders.append(f"{path.name}:{line}: {tag[:120]}")
    assert not offenders, f"File inputs still using display:none:\n" + "\n".join(offenders)


def test_document_studio_tabs_have_aria_selected_and_aria_controls():
    index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    all_ids = set(re.findall(r'\bid="([^"]+)"', index_html))
    tab_hits = list(re.finditer(r'<button\b[^>]*\brole="tab"[^>]*>', index_html))
    assert len(tab_hits) == 6, f"Expected 6 Document Studio role=tab buttons, found {len(tab_hits)}"
    for m in tab_hits:
        tag = m.group(0)
        assert re.search(r'\baria-selected="(true|false)"', tag), f"Missing aria-selected on tab: {tag}"
        ctrl = re.search(r'\baria-controls="([^"]+)"', tag)
        assert ctrl and ctrl.group(1) in all_ids, f"Missing/invalid aria-controls on tab: {tag}"

    doc_studio_js = (JS_DIR / "document-studio.js").read_text(encoding="utf-8")
    assert "setAttribute?.('aria-selected'" in doc_studio_js


def test_live_regions_touch_hover_fallback_and_no_clickable_imgs():
    index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    for live_id in (
        "rapid-vision-status",
        "bundle-vision-status",
        "phone-photo-status",
        "doc-scanner-status",
        "doc-camera-status",
        "doc-phone-qr-status",
        "doc-stitch-status",
        "doc-studio-page-meta",
    ):
        m = re.search(rf'<[^>]*id="{live_id}"[^>]*>', index_html)
        assert m and 'aria-live="polite"' in m.group(0), f"#{live_id} missing aria-live='polite'"

    for html_name in ("capture.html", "label-capture.html"):
        html = (STATIC_DIR / html_name).read_text(encoding="utf-8")
        m = re.search(r'<div[^>]*id="status-area"[^>]*>', html)
        assert m and 'aria-live="polite"' in m.group(0), f"{html_name} #status-area missing aria-live='polite'"

    for js_name, el_id in (
        ("home-view.js", "home-search-panel"),
        ("catalog-view.js", "items-catalog-results"),
        ("unit-view.js", "unit-quick-search-results"),
        ("mobile-views.js", "mobile-find-results"),
    ):
        src = (JS_DIR / js_name).read_text(encoding="utf-8")
        m = re.search(rf'<div[^>]*id="{el_id}"[^>]*>', src)
        assert m and 'aria-live="polite"' in m.group(0), f"{js_name} #{el_id} missing aria-live='polite'"

    app_css = CSS_PATH.read_text(encoding="utf-8")
    hover_none_blocks = re.findall(r"@media\s*\(\s*hover\s*:\s*none\s*\)\s*\{((?:[^{}]*\{[^{}]*\})*[^{}]*)\}", app_css, re.DOTALL)
    assert hover_none_blocks, "Missing @media (hover: none) block in app.css"
    combined_hover_none = "\n".join(hover_none_blocks)
    assert ".item-saved-photo-hover-bar" in combined_hover_none
    assert "opacity: 1" in combined_hover_none

    # Zero <img> tags directly carry data-action="openLightbox" or setBundleMainImage
    for js_file in sorted(JS_DIR.glob("*.js")):
        src = js_file.read_text(encoding="utf-8")
        for m in re.finditer(r"<img\b[^>]*>", src, re.DOTALL):
            tag = m.group(0)
            assert 'data-action="openLightbox"' not in tag, f"Clickable <img> remains in {js_file.name}: {tag[:120]}"
            assert 'data-action="setBundleMainImage"' not in tag, f"Clickable <img> remains in {js_file.name}: {tag[:120]}"


class _NestedInteractiveChecker(HTMLParser):
    VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[tuple[str, bool]] = []
        self.violations: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k: (v or "") for k, v in attrs}
        in_role_button = any(rb for _, rb in self.stack)
        if in_role_button and tag in {"button", "input", "select", "textarea"}:
            self.violations.append(f"Nested <{tag}> inside role='button': {attr_map}")
        is_role_button = attr_map.get("role") == "button"
        if tag not in self.VOID_TAGS:
            self.stack.append((tag, is_role_button))

    def handle_endtag(self, tag: str) -> None:
        for idx in range(len(self.stack) - 1, -1, -1):
            if self.stack[idx][0] == tag:
                self.stack = self.stack[:idx]
                break


def test_rendered_cards_have_no_nested_interactive_controls_in_role_button():
    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not installed")

    script = f"""
globalThis.localStorage = {{ getItem: () => null, setItem() {{}}, removeItem() {{}} }};
globalThis.BroadcastChannel = undefined;
globalThis.requestAnimationFrame = () => 1;
globalThis.window = {{
  location: {{ host: 'localhost:8000', hash: '#/', origin: 'http://localhost:8000', protocol: 'http:' }},
  innerWidth: 1440,
  innerHeight: 900,
  addEventListener() {{}},
  matchMedia: () => ({{ matches: false, addEventListener() {{}} }}),
}};
Object.defineProperty(globalThis, 'navigator', {{
  value: {{ userAgent: 'Mozilla/5.0 Windows NT 10.0', maxTouchPoints: 0 }},
  configurable: true,
}});
globalThis.history = {{ replaceState() {{}}, pushState() {{}} }};

const els = {{}};
function makeEl(id) {{
  const cls = new Set();
  return {{
    id, value: '', textContent: '', innerHTML: '', style: {{}}, dataset: {{}}, scrollTop: 0,
    classList: {{
      add: (...c) => c.forEach(x => cls.add(x)),
      remove: (...c) => c.forEach(x => cls.delete(x)),
      toggle: (c, f) => (f === undefined ? (cls.has(c) ? (cls.delete(c), false) : (cls.add(c), true)) : (f ? cls.add(c) : cls.delete(c), f)),
      contains: (c) => cls.has(c),
    }},
    setAttribute() {{}}, getAttribute() {{ return null; }}, removeAttribute() {{}},
    querySelector: () => null, querySelectorAll: () => [], addEventListener() {{}},
  }};
}}
const el = (id) => (els[id] ||= makeEl(id));
globalThis.document = {{
  readyState: 'complete',
  activeElement: null,
  documentElement: {{ setAttribute() {{}}, classList: {{ toggle() {{}} }} }},
  getElementById: el,
  querySelector: () => null,
  querySelectorAll: () => [],
  addEventListener() {{}},
  createElement: (tag) => makeEl(tag),
}};
globalThis.fetch = async () => ({{ ok: true, status: 200, json: async () => ({{}}) }});

const stateMod = await import('file://{JS_POSIX}/state.js');
const catalog = await import('file://{JS_POSIX}/catalog-view.js');
const home = await import('file://{JS_POSIX}/home-view.js');
const drawerView = await import('file://{JS_POSIX}/drawer-view.js');
const unitView = await import('file://{JS_POSIX}/unit-view.js');
const grid = await import('file://{JS_POSIX}/grid-designer.js');
const shared = await import('file://{JS_POSIX}/views-shared.js');

const drawer = {{ id: 101, name: 'Drawer 1', location_type: 'drawer', parent_id: 10, grid_row: 1, grid_col: 1, grid_row_span: 1, grid_col_span: 1, total_item_count: 1, photos: [{{ id: 1, photo_path: '/uploads/originals/d.jpg', thumbnail_path: '/uploads/thumbnails/d.webp' }}], children: [] }};
const box = {{ id: 102, name: 'M3 Kit', location_type: 'box', parent_id: 101, children: [], photos: [], total_item_count: 1 }};
drawer.children = [box];
const unit = {{ id: 10, name: 'Tool Chest', location_type: 'container', parent_id: 1, grid_rows: 2, grid_cols: 2, total_item_count: 1, children: [drawer], container_photo: '' }};
const room = {{ id: 1, name: 'Office', location_type: 'room', parent_id: null, children: [unit], total_item_count: 1 }};
stateMod.state.locations = [room];
stateMod.indexLocations();
stateMod.state.items = [{{ id: 7, name: 'Caliper', location_id: 101, quantity: 1, unit: 'pcs', item_photo: '/uploads/originals/i.jpg' }}];

home.renderHomePlacesView();
const homeHtml = el('home-stage-body').innerHTML;
unitView.renderRoomView(1);
const roomHtml = el('app-workspace').innerHTML;
const outputs = {{
  itemCard: catalog.renderItemCard(stateMod.state.items[0]),
  homeHtml,
  roomHtml,
  drawerCard: drawerView.renderDrawerCard(drawer),
  subBoxCard: drawerView.renderExpandableSubBoxCard(box),
  gridHtml: grid.renderContainerGridHtml(unit, {{ highlightDrawerId: 101 }}),
  cabinetThumb: shared.renderCabinetHighlightVisual(unit, drawer, {{ compact: true }}),
}};

// Also verify aria-current="page" toggling on primary nav items
stateMod.state.activeTab = 'items';
const navEls = {{
  'rail-nav-places': makeEl('rail-nav-places'),
  'rail-nav-items': makeEl('rail-nav-items'),
  'mobile-nav-places': makeEl('mobile-nav-places'),
  'mobile-nav-capture': makeEl('mobile-nav-capture'),
}};
const navAttrs = {{}};
for (const [k, v] of Object.entries(navEls)) {{
  navAttrs[k] = {{}};
  v.setAttribute = (a, val) => {{ navAttrs[k][a] = val; }};
  v.removeAttribute = (a) => {{ delete navAttrs[k][a]; }};
  els[k] = v;
}}
stateMod.updateNavStateAndCounts();
if (navAttrs['rail-nav-items']['aria-current'] !== 'page' || navAttrs['rail-nav-places']['aria-current']) {{
  throw new Error('Expected aria-current=page on #rail-nav-items only: ' + JSON.stringify(navAttrs));
}}

console.log(JSON.stringify(outputs));
"""
    proc = subprocess.run([node_exe, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=20)
    assert proc.returncode == 0, proc.stderr or proc.stdout
    outputs = json.loads(proc.stdout)
    for name, html in outputs.items():
        checker = _NestedInteractiveChecker()
        checker.feed(html)
        assert not checker.violations, f"{name} has nested interactive control(s) inside role='button':\n" + "\n".join(checker.violations)


def test_app_js_closes_open_dropdown_menu_on_escape_and_restores_focus():
    app_js = (JS_DIR / "app.js").read_text(encoding="utf-8")
    assert ".unit-more-menu:not([hidden]), .drawer-row-menu:not([hidden])" in app_js
    assert "openMenu.hidden = true" in app_js
    assert "trigger.setAttribute?.('aria-expanded', 'false')" in app_js
    assert "trigger.focus?.()" in app_js
