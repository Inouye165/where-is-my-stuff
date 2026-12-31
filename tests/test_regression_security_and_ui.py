"""Security, auth, scoping & frontend UX regressions (split from test_regression.py; TEST-08)."""
import pytest
from app.models.location import Location
from http_mocks import make_http_client
from app.models.item import Item

def test_html_inline_handlers_exist_in_js():
    import re
    from pathlib import Path

    html_path = Path(__file__).resolve().parent.parent / "app" / "static" / "index.html"
    js_path = Path(__file__).resolve().parent.parent / "app" / "static" / "js" / "app.js"
    assert html_path.exists()
    assert js_path.exists()

    html = html_path.read_text(encoding="utf-8")
    js = js_path.read_text(encoding="utf-8")

    # Inline event attributes must all be migrated to delegated data-*-action handlers
    inline_handlers = re.findall(r'(?:^|[\s<])on[a-z]+\s*=', html, re.IGNORECASE)
    assert not inline_handlers, f"Unexpected inline event handlers remain in index.html: {inline_handlers}"

    actions = set(re.findall(r'data-(?:[a-z]+-)?action=["\x27]([a-zA-Z0-9_]+)["\x27]', html))
    assert len(actions) > 0, "No delegated data-*-action handlers found in index.html"

    app_actions_match = re.search(r"export const APP_ACTIONS = \{(.*?)\n\};", js, re.DOTALL)
    assert app_actions_match, "APP_ACTIONS registry missing from app.js"
    registered = set(re.findall(r"^\s*([a-zA-Z0-9_]+)\s*(?::|,)", app_actions_match.group(1), re.MULTILINE))

    missing = sorted(actions - registered)
    assert not missing, f"Delegated data-action handlers in index.html missing from APP_ACTIONS: {missing}"


def test_qr_lan_ip_resolution_and_override(client, monkeypatch):
    from app.core.network import get_lan_ip, resolve_effective_base_url

    lan_ip = get_lan_ip()
    assert lan_ip != ""

    # Test resolution when request host is localhost
    resolved = resolve_effective_base_url(host_header="localhost:8000")
    assert "localhost" not in resolved
    assert lan_ip in resolved

    # Test explicit base_url param
    custom = resolve_effective_base_url(base_url_param="http://workshop-pi:8000")
    assert custom == "http://workshop-pi:8000"

    # Test network-info endpoint
    net_resp = client.get("/api/v1/locations/network-info")
    assert net_resp.status_code == 200
    net_data = net_resp.json()
    assert "lan_ip" in net_data
    assert "base_url" in net_data

    # Test QR endpoint with custom base_url
    loc = client.post("/api/v1/locations", json={"name": "Network Bin"}).json()
    qr_custom = client.get(f"/api/v1/locations/{loc['id']}/qr?base_url=http://192.168.1.150:8000")
    assert qr_custom.status_code == 200
    assert qr_custom.headers["content-type"] == "image/png"


def test_consumer_ux_navigation_and_jargon_free_markup():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "app" / "static"
    html = (root / "index.html").read_text(encoding="utf-8")
    css = (root / "css" / "app.css").read_text(encoding="utf-8")
    js = (root / "js" / "app.js").read_text(encoding="utf-8")

    # 1. Unified '+' sheet & Navigation slots
    assert "Add to Inventory" in html
    assert "Scan with Camera" in html
    assert "Add Item Manually" in html
    assert "New Space or Container" in html
    for slot in ("Spaces", "Items", "More"):
        assert slot in html, f"Missing navigation slot '{slot}' in index.html"
    assert "In Use" not in html
    assert "Out right now" not in html

    # 2. Zero-scroll 100dvh shell + responsive 3x2 / 2x3 room grid + Needs a home
    assert "100dvh" in css
    assert "What are you looking for?" in html or "What are you looking for?" in js
    assert "Needs a home" in js
    assert "prefers-color-scheme" in js

    # 3. Scrubbed system/warehouse jargon from static HTML
    forbidden_html_phrases = [
        "+ Add Storage",
        "Storage Units",
        "Snap Cover",
        "Bin Exterior",
        "Locate in Unit",
        "Pull to Workbench",
        "QTY: UNKNOWN",
    ]
    for phrase in forbidden_html_phrases:
        assert phrase not in html, f"Deprecated jargon '{phrase}' still present in index.html"

    # 4. Zero inline on*= handlers remain in index.html (strict script-src 'self' CSP invariant)
    import re
    html_handlers = re.findall(r'\bon[a-z]+\s*=\s*["\x27]', html, re.IGNORECASE)
    assert html_handlers == [], f"Unexpected inline event handlers in index.html: {html_handlers}"


def test_landing_page_v2_ux_invariants():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "app" / "static"
    html = (root / "index.html").read_text(encoding="utf-8")
    css = (root / "css" / "app.css").read_text(encoding="utf-8")
    views_js = "\n".join(
        (root / "js" / fn).read_text(encoding="utf-8")
        for fn in ("views.js", "views-shared.js", "home-view.js", "unit-view.js", "drawer-view.js", "item-detail-view.js", "catalog-view.js")
    )
    router_js = (root / "js" / "router.js").read_text(encoding="utf-8")
    app_js = (root / "js" / "app.js").read_text(encoding="utf-8")
    api_js = (root / "js" / "api.js").read_text(encoding="utf-8")

    # 1. Consistent Lucide line icons, Items tab does NOT use magnifier
    assert "lucide" in views_js.lower() or "stroke-width" in views_js
    assert 'id="rail-nav-items"' in html
    items_btn_idx = html.index('id="rail-nav-items"')
    items_btn_snippet = html[items_btn_idx:items_btn_idx + 350]
    assert 'cx="11" cy="11"' not in items_btn_snippet, "Items tab must use a list or box icon, not a magnifier"

    # 2. Empty look & tile content
    assert "Nothing here yet" in views_js
    assert "Where does this live?" in views_js
    assert "Add a photo" in views_js
    assert "Empty — tap to add" not in views_js
    assert "Empty - tap to add" not in views_js
    assert "Out right now" not in views_js
    assert "renderInUseView" not in views_js

    # 3. Wide screen right column & reduced motion & cross-tab sync & dynamic title
    assert "Recently added" in views_js
    assert "min-width: 1401px" in css or "min-width: 1400px" in css
    assert "prefers-reduced-motion" in css
    assert "BroadcastChannel" in app_js or "BroadcastChannel" in api_js
    assert "document.title" in router_js


def test_frontend_concurrency_offline_shell_and_runtime_guards():
    import re
    import shutil
    import subprocess
    from pathlib import Path
    import pytest

    static_dir = Path(__file__).resolve().parent.parent / "app" / "static"
    js_dir = static_dir / "js"

    # 1. No undeclared rapidSelectedFile assignment in rapid-entry-modal.js
    modals_src = (js_dir / "rapid-entry-modal.js").read_text(encoding="utf-8")
    assert "rapidSelectedFile " not in modals_src and "rapidSelectedFile=" not in modals_src

    # 2. Every /js/*.js module imported by static JS files is cached in sw.js APP_SHELL_URLS
    sw_src = (static_dir / "sw.js").read_text(encoding="utf-8")
    for js_file in js_dir.glob("*.js"):
        src = js_file.read_text(encoding="utf-8")
        for rel_import in re.findall(r"from\s+['\"]\.\/([a-zA-Z0-9_-]+\.js)['\"]", src):
            expected_url = f"/js/{rel_import}"
            assert expected_url in sw_src, f"{expected_url} imported by {js_file.name} missing from sw.js APP_SHELL_URLS"

    # 3. Every literal icon requested via lucideIcon('name') exists in icons.js
    icons_src = (js_dir / "icons.js").read_text(encoding="utf-8")
    defined_icons = set(re.findall(r"^\s*([a-zA-Z0-9_]+)\s*:\s*'", icons_src, re.MULTILINE))
    for js_file in js_dir.glob("*.js"):
        src = js_file.read_text(encoding="utf-8")
        for icon_name in re.findall(r"lucideIcon\(\s*['\"]([a-zA-Z0-9_]+)['\"]", src):
            assert icon_name in defined_icons, f"Icon '{icon_name}' used in {js_file.name} missing from icons.js"

    # 4. Behavioral Node ESM test for unsaved-guard promise resolution & single cross-tab sync firing
    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not installed")

    unsaved_url = (js_dir / "unsaved-guard.js").as_uri()
    api_url = (js_dir / "api.js").as_uri()
    script = f"""
    const listeners = {{}};
    let bcHandler = null;
    globalThis.window = {{
      addEventListener(ev, fn) {{ (listeners[ev] ||= []).push(fn); }},
      confirm: () => true,
    }};
    globalThis.localStorage = {{
      setItem(k, v) {{
        for (const fn of (listeners['storage'] || [])) fn({{ key: k, newValue: v }});
      }},
    }};
    globalThis.BroadcastChannel = class {{
      addEventListener(ev, fn) {{ if (ev === 'message') bcHandler = fn; }}
      postMessage(data) {{ if (bcHandler) bcHandler({{ data }}); }}
    }};
    const modalEl = {{
      classList: {{ add() {{}}, remove() {{}}, contains: () => true }},
      dataset: {{}},
    }};
    globalThis.document = {{
      getElementById(id) {{
        if (id === 'unsaved-confirm-modal') return modalEl;
        if (id === 'unsaved-confirm-msg') return {{ textContent: '' }};
        return null;
      }},
    }};

    const guard = await import({unsaved_url!r});
    const p1 = guard.showUnsavedPrompt('First');
    const p2 = guard.showUnsavedPrompt('Second');
    guard.resolveUnsavedPrompt('discard');
    const [r1, r2] = await Promise.race([
      Promise.all([p1, p2]),
      new Promise((_, rej) => setTimeout(() => rej(new Error('First unsaved prompt hung forever')), 250)),
    ]);
    if (r1 !== 'cancel' || r2 !== 'discard') {{
      throw new Error('Unexpected prompt resolutions: ' + r1 + ', ' + r2);
    }}

    const api = await import({api_url!r});
    let syncCount = 0;
    api.onCrossTabSync(() => {{ syncCount += 1; }});
    api.notifyCrossTabSync();
    await new Promise(r => setTimeout(r, 120));
    if (syncCount !== 1) {{
      throw new Error('Expected exactly 1 cross-tab sync callback, got ' + syncCount);
    }}
    """
    proc = subprocess.run([node_exe, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"Frontend concurrency test failed:\n{proc.stderr}"


def test_dead_code_and_redundancies_eliminated():
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    static_dir = root / "app" / "static"
    js_dir = static_dir / "js"

    html = (static_dir / "index.html").read_text(encoding="utf-8")
    capture_html = (static_dir / "capture.html").read_text(encoding="utf-8")
    views_js = "\n".join(
        (js_dir / fn).read_text(encoding="utf-8")
        for fn in ("views.js", "views-shared.js", "home-view.js", "unit-view.js", "drawer-view.js", "item-detail-view.js", "catalog-view.js")
    )
    modals_js = "\n".join(
        (js_dir / fn).read_text(encoding="utf-8")
        for fn in ("modals.js", "rapid-entry-modal.js", "utility-modals.js", "item-storage-modals.js")
    )
    grid_js = (js_dir / "grid-designer.js").read_text(encoding="utf-8")

    # Dead modals/drawers/buttons removed from HTML
    assert 'id="grid-designer-modal"' not in html
    assert 'id="item-slide-drawer"' not in html
    assert 'id="retake-btn"' not in capture_html

    # No duplicate static IDs in index.html, and no collision with inline grid designer IDs
    html_ids = re.findall(r'\bid="([^"$]+)"', html)
    assert len(html_ids) == len(set(html_ids)), f"Duplicate IDs in index.html: {[x for x in html_ids if html_ids.count(x) > 1]}"
    inline_gd_ids = set(re.findall(r'\bid="([^"$]+)"', grid_js))
    overlap = set(html_ids) & inline_gd_ids
    assert not overlap, f"Inline grid designer IDs collide with index.html: {overlap}"

    # Overall photo viewer remove button is wired in index.html & views.js, and duplicated client synonym table is gone
    assert "deleteDrawerPhoto(" in views_js
    assert re.search(r'data-action="overallViewerRemovePhoto"', html), "overallViewerRemovePhoto must be wired to UI button"
    assert "drawer-compact-slide-del" not in views_js
    assert "SEARCH_STOP_WORDS" not in views_js
    assert "SEARCH_SYNONYMS" not in views_js

    # Upload flows in modals.js and views.js use apiUpload instead of raw fetch POST
    assert "fetch(`/api/v1/locations/${locId}/photos`" not in modals_js
    assert "fetch(`/api/v1/locations/${locId}/analyze-photo`" not in modals_js
    assert "fetch(`/api/v1/locations/${drawerId}/photos`" not in views_js
    assert "fetch(`/api/v1/items/${itemId}/attachments`" not in views_js


def test_concurrent_health_checks_use_distinct_probe_files(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from pathlib import Path
    from app.api.system import _check_uploads_writable
    from app.core.config import settings

    seen_probes = []
    orig_write_bytes = Path.write_bytes

    def tracking_write_bytes(self: Path, data: bytes):
        if self.name.startswith(".health_probe_"):
            seen_probes.append(self.name)
        return orig_write_bytes(self, data)

    monkeypatch.setattr(Path, "write_bytes", tracking_write_bytes)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: _check_uploads_writable(), range(12)))

    assert all(results)
    assert len(seen_probes) == 12
    assert len(set(seen_probes)) == 12, f"Health check reused shared probe filenames across concurrent calls: {seen_probes}"
    assert list(settings.UPLOAD_DIR.glob(".health_probe_*")) == []


def test_network_ipv6_loopback_resolution():
    from app.core.network import get_lan_ip, resolve_effective_base_url

    lan_ip = get_lan_ip()
    resolved_v6 = resolve_effective_base_url(host_header="[::1]:8000")
    assert resolved_v6 == f"http://{lan_ip}:8000"


def test_frontend_unsaved_guard_escape_polling_and_rapid_modal_regressions():
    import shutil
    import subprocess
    from pathlib import Path
    import pytest

    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not installed")

    js_dir = (Path(__file__).resolve().parent.parent / "app" / "static" / "js").as_posix()
    modals_src = (Path(__file__).resolve().parent.parent / "app" / "static" / "js" / "rapid-entry-modal.js").read_text(
        encoding="utf-8"
    )
    # Verify AI scan passes extended timeout (>=120s) to apiUpload
    assert "timeoutMs" in modals_src

    script = f"""
    const createdBlobUrls = [];
    const revokedBlobUrls = [];
    let blobSeq = 0;
    globalThis.URL.createObjectURL = () => {{
      const u = `blob:test-${{++blobSeq}}`;
      createdBlobUrls.push(u);
      return u;
    }};
    globalThis.URL.revokeObjectURL = (u) => {{
      revokedBlobUrls.push(u);
    }};
    globalThis.BroadcastChannel = undefined;
    globalThis.localStorage = {{ getItem: () => null, setItem() {{}} }};

    const windowListeners = {{}};
    globalThis.window = {{
      location: {{ host: 'localhost:8000', hash: '#/', origin: 'http://localhost:8000' }},
      addEventListener(ev, fn) {{ (windowListeners[ev] ||= []).push(fn); }},
      matchMedia: () => ({{ matches: false, addEventListener() {{}} }}),
      confirm: () => true,
    }};
    Object.defineProperty(globalThis, 'navigator', {{
      value: {{ userAgent: 'Mozilla/5.0 Windows NT 10.0', maxTouchPoints: 0 }},
      configurable: true,
    }});
    globalThis.window.navigator = globalThis.navigator;

    function makeEl(id, extra = {{}}) {{
      const classes = new Set();
      return {{
        id,
        value: '',
        textContent: '',
        innerHTML: '',
        style: {{ display: '' }},
        dataset: {{}},
        disabled: false,
        checked: false,
        classList: {{
          add(...c) {{ c.forEach(x => classes.add(x)); }},
          remove(...c) {{ c.forEach(x => classes.delete(x)); }},
          toggle(c, force) {{
            if (force === undefined) {{
              if (classes.has(c)) {{ classes.delete(c); return false; }}
              classes.add(c); return true;
            }}
            if (force) classes.add(c); else classes.delete(c);
            return Boolean(force);
          }},
          contains(c) {{ return classes.has(c); }},
        }},
        appendChild() {{}},
        removeAttribute() {{}},
        addEventListener() {{}},
        querySelector() {{ return null; }},
        ...extra,
      }};
    }}

    let rapidSubmitClicked = 0;
    const rapidSubmitBtn = makeEl('rapid-submit-btn', {{
      click() {{ rapidSubmitClicked += 1; }},
    }});
    const rapidModal = makeEl('drawer-rapid-entry-modal', {{
      querySelector(sel) {{
        if (sel.includes('form')) return null;
        if (sel.includes('rapid-submit-btn')) return rapidSubmitBtn;
        return null;
      }},
    }});
    const unsavedModal = makeEl('unsaved-confirm-modal');
    const addItemModal = makeEl('add-item-modal');

    const elements = {{
      'unsaved-confirm-modal': unsavedModal,
      'unsaved-confirm-msg': makeEl('unsaved-confirm-msg'),
      'drawer-rapid-entry-modal': rapidModal,
      'rapid-submit-btn': rapidSubmitBtn,
      'rapid-location-select': makeEl('rapid-location-select', {{ value: '7' }}),
      'rapid-items-text': makeEl('rapid-items-text', {{ value: '' }}),
      'rapid-category-input': makeEl('rapid-category-input', {{ value: '' }}),
      'rapid-photo-filename': makeEl('rapid-photo-filename'),
      'rapid-photo-preview-wrap': makeEl('rapid-photo-preview-wrap'),
      'rapid-photo-input': makeEl('rapid-photo-input'),
      'rapid-ai-results': makeEl('rapid-ai-results'),
      'add-item-modal': addItemModal,
      'item-modal-title': makeEl('item-modal-title'),
      'item-submit-btn': makeEl('item-submit-btn'),
      'edit-item-id': makeEl('edit-item-id'),
      'item-name': makeEl('item-name'),
      'item-quantity': makeEl('item-quantity'),
      'item-unit': makeEl('item-unit'),
      'item-category': makeEl('item-category'),
      'item-serial': makeEl('item-serial'),
      'item-tags': makeEl('item-tags'),
      'item-description': makeEl('item-description'),
      'item-photo-input': makeEl('item-photo-input'),
      'item-photo-input-label': makeEl('item-photo-input-label'),
      'item-location-select': makeEl('item-location-select'),
      'phone-photo-modal': makeEl('phone-photo-modal'),
      'phone-photo-title': makeEl('phone-photo-title'),
      'phone-photo-qr-img': makeEl('phone-photo-qr-img'),
      'phone-photo-status': makeEl('phone-photo-status'),
      'phone-photo-retry-btn': makeEl('phone-photo-retry-btn'),
      'phone-photo-url-hint': makeEl('phone-photo-url-hint'),
      'phone-photo-computer-btn': makeEl('phone-photo-computer-btn'),
      'phone-photo-cancel-btn': makeEl('phone-photo-cancel-btn'),
      'phone-photo-done-btn': makeEl('phone-photo-done-btn'),
      'phone-photo-scan-btn': makeEl('phone-photo-scan-btn'),
      'phone-photo-received-wrap': makeEl('phone-photo-received-wrap'),
      'phone-photo-received-count': makeEl('phone-photo-received-count'),
      'phone-photo-received-thumbs': makeEl('phone-photo-received-thumbs'),
      'toast-shelf': makeEl('toast-shelf'),
    }};

    globalThis.document = {{
      readyState: 'complete',
      documentElement: {{ setAttribute() {{}} }},
      activeElement: null,
      fullscreenElement: null,
      getElementById: (id) => elements[id] || null,
      querySelector: (sel) => {{
        if (sel === '#drawer-rapid-entry-modal form') return null;
        return null;
      }},
      querySelectorAll: (sel) => {{
        if (sel.includes('.modal-scrim.open')) {{
          return [unsavedModal, rapidModal, addItemModal].filter(m => m.classList.contains('open'));
        }}
        return [];
      }},
      addEventListener() {{}},
      createElement: (tag) => makeEl(tag),
    }};

    // 1. Test guardModalClose('drawer-rapid-entry-modal') with 'save' triggers rapid-submit-btn
    const guard = await import('file://{js_dir}/unsaved-guard.js');
    rapidModal.classList.add('open');
    rapidModal.dataset.dirty = 'true';
    const closePromise = guard.guardModalClose('drawer-rapid-entry-modal', () => {{
      rapidModal.classList.remove('open');
    }});
    await new Promise(r => setTimeout(r, 10));
    guard.resolveUnsavedPrompt('save');
    const saveHandled = await closePromise;
    if (!saveHandled || rapidSubmitClicked !== 1) {{
      throw new Error(`Expected Save on rapid modal to click #rapid-submit-btn, got saveHandled=${{saveHandled}}, clicks=${{rapidSubmitClicked}}`);
    }}

    // 2. Test apiUpload forwards custom timeoutMs
    let abortSignalAborted = false;
    globalThis.fetch = async (_url, opts) => {{
      await new Promise((resolve, reject) => {{
        const t = setTimeout(resolve, 60);
        opts.signal.addEventListener('abort', () => {{
          clearTimeout(t);
          abortSignalAborted = true;
          const e = new Error('Aborted');
          e.name = 'AbortError';
          reject(e);
        }});
      }});
      return {{ ok: true, status: 200, json: async () => ({{ ok: true }}) }};
    }};
    const api = await import('file://{js_dir}/api.js');
    let timedOutShort = false;
    try {{
      await api.apiUpload('/api/v1/test', new FormData(), 'err', {{ timeoutMs: 15 }});
    }} catch {{
      timedOutShort = true;
    }}
    if (!timedOutShort || !abortSignalAborted) {{
      throw new Error('Expected apiUpload to honor custom options.timeoutMs');
    }}

    // 3. Test multi-photo blob URL cleanup in modals.js
    const stateMod = await import('file://{js_dir}/state.js');
    const modals = await import('file://{js_dir}/modals.js');
    modals.handleRapidPhotoSelected({{ target: {{ files: [{{ name: 'a.jpg' }}, {{ name: 'b.jpg' }}, {{ name: 'c.jpg' }}] }} }});
    modals.handleRapidPhotoSelected({{ target: {{ files: [{{ name: 'd.jpg' }}] }} }});
    if (revokedBlobUrls.length < 3) {{
      throw new Error(`Expected all 3 previous blob URLs to be revoked, only revoked ${{revokedBlobUrls.length}}: ${{revokedBlobUrls}}`);
    }}

    // 4. Test chooseAddAction('manual') when viewing an item uses item.location_id instead of item.id
    stateMod.state.locationMap.set(7, {{ id: 7, name: 'Bin 7', full_path: 'Room > Bin 7', location_type: 'bin' }});
    stateMod.state.locationMap.set(42, {{ id: 42, name: 'Wrong Room 42', full_path: 'Wrong Room 42', location_type: 'room' }});
    stateMod.state.items = [{{ id: 42, name: 'Caliper', location_id: 7 }}];
    stateMod.state.currentView = 'item';
    stateMod.state.currentLocationId = 42;
    modals.chooseAddAction('manual');
    if (elements['item-location-select'].value !== '7') {{
      throw new Error(`Expected item-location-select to prefill item's location_id '7', got '${{elements['item-location-select'].value}}'`);
    }}
    addItemModal.classList.remove('open');

    // 5. Test phone-capture.js does not overlap concurrent poll requests when response > 800ms
    let concurrentPolls = 0;
    let maxConcurrentPolls = 0;
    globalThis.fetch = async (url, _opts) => {{
      if (String(url).endsWith('/capture-sessions')) {{
        return {{
          ok: true,
          status: 201,
          json: async () => ({{ token: 'tok-overlap', qr_url: '/qr', capture_url: 'http://x/c' }}),
        }};
      }}
      concurrentPolls += 1;
      if (concurrentPolls > maxConcurrentPolls) maxConcurrentPolls = concurrentPolls;
      await new Promise(r => setTimeout(r, 1100));
      concurrentPolls -= 1;
      return {{
        ok: true,
        status: 200,
        json: async () => ({{ token: 'tok-overlap', status: 'pending', photos: [] }}),
      }};
    }};
    const phoneCapture = await import('file://{js_dir}/phone-capture.js');
    await phoneCapture.openPhonePhotoModal({{ inputId: 'rapid-photo-input', label: 'Scan' }});
    await new Promise(r => setTimeout(r, 1950));
    phoneCapture.closePhonePhotoModal();
    if (maxConcurrentPolls > 1) {{
      throw new Error(`Expected at most 1 in-flight poll request, saw maxConcurrentPolls=${{maxConcurrentPolls}}`);
    }}

    // 6. Test desktop handoff on rapid-photo-input attaches rapidRemotePhotoPath on submitRapidEntry
    let attachedLocations = [];
    globalThis.Image = class {{
      constructor() {{ this.naturalWidth = 100; this.naturalHeight = 100; }}
      set src(_v) {{ if (this.onload) this.onload(); }}
    }};
    elements['photo-editor-modal'] = makeEl('photo-editor-modal');
    elements['photo-editor-title'] = makeEl('photo-editor-title');
    globalThis.fetch = async (url, opts) => {{
      const u = String(url);
      if (u.endsWith('/capture-sessions')) {{
        return {{
          ok: true,
          status: 201,
          json: async () => ({{ token: 'tok-rapid', qr_url: '/qr', capture_url: 'http://x/c' }}),
        }};
      }}
      if (u.includes('/capture-sessions/tok-rapid')) {{
        return {{
          ok: true,
          status: 200,
          json: async () => ({{
            token: 'tok-rapid',
            status: 'uploaded',
            photo: {{ original_path: '/uploads/originals/phone.jpg', thumbnail_path: '/uploads/thumbnails/phone_thumb.webp', filename: 'phone.jpg' }},
            photos: [{{ original_path: '/uploads/originals/phone.jpg', thumbnail_path: '/uploads/thumbnails/phone_thumb.webp', filename: 'phone.jpg' }}],
          }}),
        }};
      }}
      if (u.includes('/photos/attach')) {{
        attachedLocations.push({{ url: u, body: JSON.parse(opts.body) }});
        return {{ ok: true, status: 201, json: async () => ({{ id: 99, photo_path: '/uploads/originals/phone.jpg' }}) }};
      }}
      return {{ ok: true, status: 200, json: async () => [] }};
    }};
    phoneCapture.requestPhotoForInput('rapid-photo-input');
    await new Promise(r => setTimeout(r, 900));
    const photoEditor = await import('file://{js_dir}/photo-editor.js');
    await photoEditor.applyPhotoEditor();
    elements['rapid-items-text'].value = '';
    elements['rapid-location-select'].value = '7';
    rapidModal.classList.add('open');
    await modals.submitRapidEntry();
    if (attachedLocations.length !== 1 || attachedLocations[0].body.photo_path !== '/uploads/originals/phone.jpg') {{
      throw new Error(`Expected submitRapidEntry to attach rapidRemotePhotoPath, got ${{JSON.stringify(attachedLocations)}}`);
    }}

    // 7. Test Escape key cancels unsaved-confirm-modal instead of bypassing guard and wiping dirty modal
    await import('file://{js_dir}/app.js');
    addItemModal.classList.add('open');
    addItemModal.dataset.dirty = 'true';
    const escPrompt = guard.showUnsavedPrompt('Unsaved?');
    for (const fn of (windowListeners['keydown'] || [])) {{
      fn({{ key: 'Escape', preventDefault() {{}} }});
    }}
    const escResult = await Promise.race([
      escPrompt,
      new Promise((_, rej) => setTimeout(() => rej(new Error('Escape left showUnsavedPrompt hanging!')), 200)),
    ]);
    if (escResult !== 'cancel' || !addItemModal.classList.contains('open')) {{
      throw new Error(`Expected Escape on unsaved prompt to resolve 'cancel' and keep dirty modal open, got ${{escResult}}`);
    }}
    process.exit(0);
    """
    proc = subprocess.run([node_exe, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=20)
    assert proc.returncode == 0, f"Frontend regression test failed:\n{proc.stderr}"


def test_mobile_and_tablet_limited_item_and_touch_capture_views(client):
    import io
    from pathlib import Path
    from PIL import Image

    static_dir = Path(__file__).resolve().parent.parent / "app" / "static"
    mobile_js = (static_dir / "js" / "mobile-views.js").read_text(encoding="utf-8")
    views_js = "\n".join(
        (static_dir / "js" / fn).read_text(encoding="utf-8")
        for fn in ("views.js", "home-view.js", "unit-view.js", "drawer-view.js", "item-detail-view.js")
    )
    router_js = (static_dir / "js" / "router.js").read_text(encoding="utf-8")
    css = (static_dir / "css" / "app.css").read_text(encoding="utf-8")
    html = (static_dir / "index.html").read_text(encoding="utf-8")

    # Frontend invariants for phone & tablet limited item view + cabinet diagram photo flow
    assert "renderMobileFindView" in mobile_js
    assert "renderMobileCabinetDiagram" in mobile_js
    assert "renderLimitedItemView" in mobile_js
    assert "shouldUseLimitedItemView" in views_js
    assert "shouldUseMobileCompanion" in views_js
    assert "navToTouchCapture" in router_js
    assert "saveTouchDrawerPhotos" in mobile_js
    assert "Save & Next" in mobile_js
    assert "mobile-nav-capture" in html
    assert "Find Item" in html
    assert "Add Photos" in html
    assert ".m-cabinet-frame" in css
    assert ".mobile-limited-grid" in css
    assert ".touch-split-body" in css
    assert ".touch-save-bar" in css

    # End-to-end API flow: Room -> Storage Method -> Drawer 1 & Drawer 2 photos + Item search
    room = client.post("/api/v1/locations", json={"name": "Kitchen", "location_type": "room"}).json()
    unit = client.post("/api/v1/locations", json={"name": "Kitchen Cabinet", "location_type": "container", "parent_id": room["id"]}).json()
    d1 = client.post("/api/v1/locations", json={"name": "Drawer 1", "location_type": "drawer", "parent_id": unit["id"]}).json()
    d2 = client.post("/api/v1/locations", json={"name": "Drawer 2", "location_type": "drawer", "parent_id": unit["id"]}).json()

    img = Image.new("RGB", (40, 40), color=(240, 180, 40))
    for drawer in (d1, d2):
        buf = io.BytesIO()
        img.save(buf, format="JPEG")
        buf.seek(0)
        up = client.post(
            f"/api/v1/locations/{drawer['id']}/photos",
            files={"file": (f"{drawer['name']}.jpg", buf, "image/jpeg")},
        )
        assert up.status_code == 201

    item = client.post("/api/v1/items", json={"name": "Measuring Spoons", "location_id": d1["id"], "quantity": 1}).json()
    search_res = client.get("/api/v1/search?q=Measuring")
    assert search_res.status_code == 200
    found = search_res.json()["items"]
    assert any(it["id"] == item["id"] for it in found)


def test_api_timestamps_are_serialized_as_utc(client):
    from datetime import datetime

    loc = client.post("/api/v1/locations", json={"name": "Shelf", "location_type": "shelf"}).json()
    item = client.post("/api/v1/items", json={"name": "Caliper", "location_id": loc["id"]}).json()
    detail = client.get(f"/api/v1/items/{item['id']}").json()

    stamps = [
        loc["created_at"], loc["updated_at"],
        detail["last_seen_at"], detail["created_at"], detail["updated_at"],
        detail["audit_logs"][0]["recorded_at"],
    ]
    for raw in stamps:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        assert parsed.utcoffset() is not None and parsed.utcoffset().total_seconds() == 0, raw


def test_compartment_grid_inline_and_page_workflow_behavioral():
    import re
    import shutil
    import subprocess
    from pathlib import Path
    import pytest

    static_dir = Path(__file__).resolve().parent.parent / "app" / "static"
    js_dir = static_dir / "js"
    comp_js_path = js_dir / "compartment-actions.js"
    assert comp_js_path.exists(), "Expected modular compartment-actions.js"

    sw_src = (static_dir / "sw.js").read_text(encoding="utf-8")
    assert "/js/compartment-actions.js" in sw_src

    # Verify every delegated data-*-action in compartment-actions, grid-designer, and split views is registered in APP_ACTIONS
    app_js = (js_dir / "app.js").read_text(encoding="utf-8")
    app_actions_match = re.search(r"export const APP_ACTIONS = \{(.*?)\n\};", app_js, re.DOTALL)
    assert app_actions_match
    registered_actions = set(re.findall(r"^\s*([a-zA-Z0-9_]+)\s*(?::|,)", app_actions_match.group(1), re.MULTILINE))
    assert "window.applyGlobalViewOptions = applyGlobalViewOptions" in app_js
    for fname in (
        "compartment-actions.js",
        "grid-designer.js",
        "views-shared.js",
        "home-view.js",
        "unit-view.js",
        "drawer-view.js",
        "item-detail-view.js",
        "catalog-view.js",
    ):
        src = (js_dir / fname).read_text(encoding="utf-8")
        inline_hits = re.findall(r'(?:^|\s)on(?:click|keydown|change|input|submit|dragstart|drop)=', src)
        assert not inline_hits, f"Inline event handler remains in {fname}: {inline_hits}"
        used = set(re.findall(r'data-(?:[a-z]+-)?action="([a-zA-Z0-9_]+)"', src))
        missing = used - registered_actions
        assert not missing, f"Delegated actions in {fname} not registered in APP_ACTIONS: {missing}"

    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not installed")

    js_posix = js_dir.as_posix()
    script = f"""
    globalThis.BroadcastChannel = undefined;
    globalThis.URL.createObjectURL = () => 'blob:test';
    globalThis.URL.revokeObjectURL = () => {{}};
    globalThis.localStorage = {{ getItem: () => null, setItem() {{}} }};
    globalThis.requestAnimationFrame = (fn) => fn && fn();

    const elements = {{}};
    function makeEl(id = '') {{
      return {{
        id,
        value: '',
        innerHTML: '',
        textContent: '',
        hidden: true,
        open: false,
        style: {{}},
        dataset: {{}},
        files: [],
        scrollTop: 0,
        classList: {{
          _s: new Set(),
          add(...c) {{ c.forEach(x => this._s.add(x)); }},
          remove(...c) {{ c.forEach(x => this._s.delete(x)); }},
          toggle(c, f) {{
            const on = f === undefined ? !this._s.has(c) : Boolean(f);
            if (on) this._s.add(c); else this._s.delete(c);
            return on;
          }},
          contains(c) {{ return this._s.has(c); }},
        }},
        setAttribute() {{}},
        appendChild() {{}},
        remove() {{}},
        focus() {{}},
        select() {{}},
        click() {{}},
        scrollIntoView() {{}},
        querySelector: () => null,
        querySelectorAll: () => [],
      }};
    }}
    function getEl(id) {{
      if (!elements[id]) elements[id] = makeEl(id);
      return elements[id];
    }}

    globalThis.window = {{
      location: {{ host: 'localhost:8000', hash: '#/unit/10', origin: 'http://localhost:8000' }},
      history: {{ pushState(_s, _t, h) {{ globalThis.window.location.hash = h; }} }},
      addEventListener() {{}},
      matchMedia: () => ({{ matches: false, addEventListener() {{}} }}),
      confirm: () => true,
    }};
    Object.defineProperty(globalThis, 'navigator', {{
      value: {{ userAgent: 'Mozilla/5.0 Windows NT 10.0', maxTouchPoints: 0 }},
      configurable: true,
    }});
    globalThis.window.navigator = globalThis.navigator;
    globalThis.history = globalThis.window.history;
    globalThis.document = {{
      getElementById: (id) => getEl(id),
      createElement: (tag) => makeEl(tag),
      body: makeEl('body'),
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener() {{}},
      documentElement: makeEl('html'),
      activeElement: null,
    }};

    let mockLocations = [
      {{
        id: 1,
        name: 'Office',
        location_type: 'room',
        parent_id: null,
        full_path: 'Office',
        total_item_count: 1,
        child_count: 1,
        photos: [],
        children: [
          {{
            id: 10,
            name: 'Yellow storage organizer',
            location_type: 'container',
            parent_id: 1,
            grid_rows: 2,
            grid_cols: 2,
            full_path: 'Office > Yellow storage organizer',
            total_item_count: 1,
            child_count: 1,
            photos: [],
            children: [
              {{
                id: 101,
                name: 'A1',
                location_type: 'compartment',
                parent_id: 10,
                grid_row: 1,
                grid_col: 1,
                grid_row_span: 1,
                grid_col_span: 1,
                full_path: 'Office > Yellow storage organizer > A1',
                total_item_count: 1,
                child_count: 0,
                photos: [],
                children: [],
              }},
            ],
          }},
        ],
      }},
    ];
    let mockItems = [
      {{ id: 500, name: 'Stepper Driver', quantity: 1, location_id: 101 }},
    ];

    const calls = [];
    globalThis.fetch = async (url, opts = {{}}) => {{
      const method = (opts.method || 'GET').toUpperCase();
      const u = String(url);
      calls.push({{ method, url: u, body: opts.body }});

      if (u.includes('/api/v1/locations/tree')) {{
        return {{ ok: true, status: 200, json: async () => mockLocations }};
      }}
      if (u.startsWith('/api/v1/items/page')) {{
        return {{ ok: true, status: 200, json: async () => ({{ items: mockItems, total: mockItems.length, limit: 200, next_cursor: null, has_more: false }}) }};
      }}
      if (u.startsWith('/api/v1/items?')) {{
        return {{ ok: true, status: 200, json: async () => mockItems }};
      }}
      if (u === '/api/v1/locations/10/grid/slot' && method === 'POST') {{
        const payload = JSON.parse(opts.body);
        const created = {{
          id: 102,
          name: 'B1',
          location_type: 'compartment',
          parent_id: 10,
          grid_row: payload.grid_row,
          grid_col: payload.grid_col,
          grid_row_span: 1,
          grid_col_span: 1,
          full_path: 'Office > Yellow storage organizer > B1',
          total_item_count: 0,
          child_count: 0,
          photos: [{{ id: 77, photo_path: '/uploads/originals/b1.jpg' }}],
          children: [],
        }};
        mockLocations[0].children[0].children.push(created);
        return {{ ok: true, status: 201, json: async () => created }};
      }}
      if (u.startsWith('/api/v1/locations/') && method === 'PATCH') {{
        const locId = Number(u.split('/').pop());
        const payload = JSON.parse(opts.body);
        const unitChildren = mockLocations[0].children[0].children;
        const found = unitChildren.find(c => c.id === locId);
        if (found && payload.name) found.name = payload.name;
        return {{ ok: true, status: 200, json: async () => found || {{ id: locId, ...payload }} }};
      }}
      if (u === '/api/v1/items/bulk' && method === 'POST') {{
        const payload = JSON.parse(opts.body);
        const created = [{{ id: 601, name: 'XL4015 Buck Module', quantity: 2, location_id: payload.location_id }}];
        mockItems.push(...created);
        return {{ ok: true, status: 201, json: async () => created }};
      }}
      if (u.includes('/analyze-photo') && method === 'POST') {{
        return {{
          ok: true,
          status: 200,
          json: async () => ({{
            status: 'success',
            message: 'Detected 1 item',
            suggested_group_name: 'Power Modules',
            items: [{{ name: 'MP1584EN Step Down', estimated_qty: 3, part_number: 'MP1584EN' }}],
          }}),
        }};
      }}
      if (u.includes('/vision-providers')) {{
        return {{ ok: true, status: 200, json: async () => ({{ default_provider: 'local', providers: [] }}) }};
      }}
      return {{ ok: true, status: 200, json: async () => ({{}}) }};
    }};

    const stateMod = await import('file://{js_posix}/state.js');
    const views = await import('file://{js_posix}/views.js');
    const gridMod = await import('file://{js_posix}/grid-designer.js');
    const comp = await import('file://{js_posix}/compartment-actions.js');
    const router = await import('file://{js_posix}/router.js');
    views.registerContainerGridRenderer(gridMod.renderContainerGridHtml);
    router.registerRouteViews({{
      renderCatalogView: views.renderCatalogView,
      renderDrawerView: views.renderDrawerView,
      renderHomePlacesView: views.renderHomePlacesView,
      renderNeedsHomeView: views.renderNeedsHomeView,
      renderItemView: views.renderItemView,
      renderRoomView: views.renderRoomView,
      renderStorageUnitView: views.renderStorageUnitView,
    }});
    globalThis.window.renderCurrentWorkspace = router.renderCurrentWorkspace;

    await stateMod.loadAllData();
    router.navToStorageUnit(10, false);
    const unitHtml = getEl('app-workspace').innerHTML;

    // 1. Empty coordinate B1 (row 1, col 2) is clickable to open/create compartment
    if (!unitHtml.includes('data-action="openOrCreateGridCompartment"') || !unitHtml.includes('data-args="[10,1,2]"')) {{
      throw new Error('Expected empty grid coordinate B1 to wire openOrCreateGridCompartment(10, 1, 2)');
    }}

    // 2. Placed compartment A1 (101) supports inline rename & inline quick-add directly from the grid screen
    if (!unitHtml.includes('data-action="startGridCellRename"') || !unitHtml.includes('data-action="startGridCellQuickAdd"')) {{
      throw new Error('Expected placed grid compartment A1 to expose inline rename and quick-add triggers');
    }}

    comp.startGridCellRename(101);
    getEl('grid-cell-rename-101').value = 'Stepper Drivers';
    await comp.saveGridCellRename(101);
    if (stateMod.state.locationMap.get(101).name !== 'Stepper Drivers') {{
      throw new Error('Inline grid rename did not update compartment 101 name');
    }}

    comp.startGridCellQuickAdd(101);
    getEl('grid-cell-add-101').value = '2x XL4015 Buck Module';
    await comp.submitGridCellQuickAdd(101);
    if (!mockItems.some(i => i.location_id === 101 && i.name === 'XL4015 Buck Module')) {{
      throw new Error('Inline grid quick-add did not create item in compartment 101');
    }}

    // 3. Clicking empty compartment B1 creates it & opens its Compartment Page
    await comp.openOrCreateGridCompartment(10, 1, 2);
    if (stateMod.state.currentView !== 'drawer' || stateMod.state.currentLocationId !== 102) {{
      throw new Error(`Expected navigation to new compartment 102 page, got view=${{stateMod.state.currentView}} id=${{stateMod.state.currentLocationId}}`);
    }}

    const compPageHtml = getEl('app-workspace').innerHTML;
    // Compartment page must expose visible rename, direct photo upload, and AI scan of photos
    if (!compPageHtml.includes('data-action="toggleDrawerLabelEdit"') || !compPageHtml.includes('[102,true]')) {{
      throw new Error('Expected visible rename button on compartment page');
    }}
    if (!compPageHtml.includes('data-action="triggerDrawerDirectPhotoUpload"') || !compPageHtml.includes('data-args="[102]"')) {{
      throw new Error('Expected direct photo upload button wired on compartment page');
    }}
    if (!compPageHtml.includes('data-action="scanCompartmentPhotosWithAi"')) {{
      throw new Error('Expected AI scan button wired on compartment page when photos exist');
    }}

    // 4. Triggering AI scan on compartment 102 scans its photo and defaults to 'separate' items in compartment 102
    await comp.scanCompartmentPhotosWithAi(102);
    const aiHtml = getEl('rapid-ai-results').innerHTML;
    if (!aiHtml.includes('MP1584EN Step Down')) {{
      throw new Error('Expected AI scan of compartment photo to populate detected items');
    }}
    if (!getEl('rapid-mode-separate').classList.contains('active')) {{
      throw new Error('Expected compartment AI scan to keep separate items mode active by default');
    }}

    process.exit(0);
    """
    proc = subprocess.run([node_exe, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=20)
    assert proc.returncode == 0, f"Compartment workflow behavioral test failed:\n{proc.stderr}"


def test_unmatched_api_route_returns_404_not_405_and_slot_fallback(client):
    import shutil
    import subprocess
    from pathlib import Path
    import pytest

    # 1. Unmatched /api/* POST routes must return 404 Not Found instead of falling through to StaticFiles (405)
    unknown_post = client.post("/api/v1/nonexistent-endpoint", json={"x": 1})
    assert unknown_post.status_code == 404

    # 2. If a stale backend instance returns 405/404 on /grid/slot, openOrCreateGridCompartment falls back cleanly to POST /api/v1/locations
    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not installed")

    js_posix = (Path(__file__).resolve().parent.parent / "app" / "static" / "js").as_posix()
    script = f"""
    globalThis.BroadcastChannel = undefined;
    globalThis.localStorage = {{ getItem: () => null, setItem() {{}} }};
    globalThis.requestAnimationFrame = () => {{}};

    function makeEl() {{
      return {{
        value: '',
        innerHTML: '',
        textContent: '',
        hidden: true,
        style: {{}},
        dataset: {{}},
        classList: {{ add() {{}}, remove() {{}}, toggle() {{}}, contains: () => false }},
        setAttribute() {{}},
        appendChild() {{}},
        remove() {{}},
        focus() {{}},
        select() {{}},
        querySelector: () => null,
        querySelectorAll: () => [],
      }};
    }}
    globalThis.window = {{
      location: {{ host: 'localhost:8000', hash: '#/unit/2', origin: 'http://localhost:8000' }},
      history: {{ pushState(_s, _t, h) {{ globalThis.window.location.hash = h; }} }},
      addEventListener() {{}},
      matchMedia: () => ({{ matches: false, addEventListener() {{}} }}),
    }};
    Object.defineProperty(globalThis, 'navigator', {{
      value: {{ userAgent: 'Mozilla/5.0 Windows NT 10.0', maxTouchPoints: 0 }},
      configurable: true,
    }});
    globalThis.window.navigator = globalThis.navigator;
    globalThis.history = globalThis.window.history;
    globalThis.document = {{
      getElementById: () => makeEl(),
      createElement: () => makeEl(),
      body: makeEl(),
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener() {{}},
      documentElement: makeEl(),
    }};

    const mockTree = [{{
      id: 2,
      name: 'Organizer',
      location_type: 'container',
      grid_rows: 4,
      grid_cols: 4,
      children: [],
    }}];
    let fallbackPostBody = null;
    globalThis.fetch = async (url, opts = {{}}) => {{
      const u = String(url);
      const m = (opts.method || 'GET').toUpperCase();
      if (u === '/api/v1/locations/2/grid/slot' && m === 'POST') {{
        return {{ ok: false, status: 405, json: async () => ({{ detail: 'Method Not Allowed' }}) }};
      }}
      if (u === '/api/v1/locations' && m === 'POST') {{
        fallbackPostBody = JSON.parse(opts.body);
        const created = {{ id: 205, ...fallbackPostBody, children: [], photos: [] }};
        mockTree[0].children.push(created);
        return {{ ok: true, status: 201, json: async () => created }};
      }}
      if (u.includes('/api/v1/locations/tree')) {{
        return {{ ok: true, status: 200, json: async () => mockTree }};
      }}
      if (u.startsWith('/api/v1/items/page')) {{
        return {{ ok: true, status: 200, json: async () => ({{ items: [], total: 0, limit: 200, next_cursor: null, has_more: false }}) }};
      }}
      if (u.startsWith('/api/v1/items?')) {{
        return {{ ok: true, status: 200, json: async () => [] }};
      }}
      return {{ ok: true, status: 200, json: async () => ({{}}) }};
    }};

    const stateMod = await import('file://{js_posix}/state.js');
    const comp = await import('file://{js_posix}/compartment-actions.js');
    await stateMod.loadAllData();
    const res = await comp.openOrCreateGridCompartment(2, 1, 2);
    if (!res || res.id !== 205 || !fallbackPostBody || fallbackPostBody.name !== 'B1' || fallbackPostBody.grid_row !== 1 || fallbackPostBody.grid_col !== 2) {{
      throw new Error(`Expected fallback POST /api/v1/locations for B1, got ${{JSON.stringify(fallbackPostBody)}}`);
    }}
    if (stateMod.state.currentView !== 'drawer' || stateMod.state.currentLocationId !== 205) {{
      throw new Error('Expected fallback to navigate into created compartment 205');
    }}
    process.exit(0);
    """
    proc = subprocess.run([node_exe, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"Slot 405 fallback test failed:\n{proc.stderr}"


def test_grid_view_drag_and_drop_renders_and_calls_move_endpoint():
    import shutil
    import subprocess
    from pathlib import Path

    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not installed")

    js_dir = (Path(__file__).resolve().parent.parent / "app" / "static" / "js").as_posix()
    script = f"""
    const calls = [];
    globalThis.window = {{ location: {{ origin: 'http://localhost' }}, renderCurrentWorkspace: () => {{}}, addEventListener: () => {{}} }};
    globalThis.document = {{
      getElementById: () => null,
      querySelectorAll: () => [],
      addEventListener: () => {{}},
    }};
    globalThis.fetch = async (url, opts = {{}}) => {{
      const u = String(url);
      const m = (opts.method || 'GET').toUpperCase();
      const body = opts.body ? JSON.parse(opts.body) : null;
      calls.push({{ u, m, body }});
      if (u.includes('/grid/move') && m === 'POST') {{
        return {{ ok: true, status: 200, json: async () => ({{ id: 10, children: [] }}) }};
      }}
      if (u.startsWith('/api/v1/locations') || u.startsWith('/api/v1/items')) {{
        return {{ ok: true, status: 200, json: async () => [] }};
      }}
      return {{ ok: true, status: 200, json: async () => ({{}}) }};
    }};

    const gridMod = await import('file://{js_dir}/grid-designer.js');
    const unit = {{
      id: 10,
      name: 'Organizer',
      grid_rows: 1,
      grid_cols: 2,
      grid_config: null,
      children: [
        {{ id: 101, name: 'A1', location_type: 'drawer', grid_row: 1, grid_col: 1, grid_row_span: 1, grid_col_span: 1, children: [] }},
      ],
    }};

    const fullHtml = gridMod.renderContainerGridHtml(unit);
    if (!fullHtml.includes('draggable="true"') || !fullHtml.includes('data-dragstart-action="handleGridSlotDragStart"') || !fullHtml.includes(',10,101]')) {{
      throw new Error('Expected normal grid view to render draggable slot with delegated dragstart handler');
    }}
    if (!fullHtml.includes('data-drop-action="handleGridSlotDropOnEmpty"') || !fullHtml.includes(',10,1,2]')) {{
      throw new Error('Expected normal grid view empty cell to render delegated drop handler');
    }}

    const compactHtml = gridMod.renderContainerGridHtml(unit, {{ compact: true }});
    if (compactHtml.includes('draggable="true"')) {{
      throw new Error('Compact grid view should not render draggable slots');
    }}

    const fakeEvent = {{
      preventDefault: () => {{}},
      dataTransfer: {{
        data: '',
        setData(k, v) {{ this.data = v; }},
        getData() {{ return this.data; }},
      }},
      currentTarget: {{ classList: {{ add() {{}}, remove() {{}} }}, closest: () => null }},
    }};

    gridMod.handleGridSlotDragStart(fakeEvent, 10, 101);
    await gridMod.handleGridSlotDropOnEmpty(fakeEvent, 10, 1, 2);

    const moveCall = calls.find(c => c.u === '/api/v1/locations/10/grid/move' && c.m === 'POST');
    if (!moveCall || moveCall.body.source_id !== 101 || moveCall.body.target_row !== 1 || moveCall.body.target_col !== 2) {{
      throw new Error(`Expected POST /grid/move to (1,2), got ${{JSON.stringify(moveCall)}}`);
    }}

    gridMod.handleGridSlotDragStart(fakeEvent, 10, 101);
    await gridMod.handleGridSlotDropOnSlot(fakeEvent, 10, 102);

    const swapCall = calls.filter(c => c.u === '/api/v1/locations/10/grid/move' && c.m === 'POST')[1];
    if (!swapCall || swapCall.body.source_id !== 101 || swapCall.body.target_id !== 102) {{
      throw new Error(`Expected POST /grid/move swap with 102, got ${{JSON.stringify(swapCall)}}`);
    }}
    process.exit(0);
    """
    proc = subprocess.run([node_exe, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"Grid view drag/drop JS test failed:\n{proc.stderr}"


def test_unit_setup_second_unit_creation_rejected(client):
    sess = client.post("/api/v1/unit-setup/sessions", json={}).json()
    url = f"/api/v1/unit-setup/sessions/{sess['token']}/unit"
    body = {"name": "Dresser", "compartment_count": 2}
    assert client.post(url, json=body).status_code == 201
    assert client.post(url, json=body).status_code == 400
    units = [l for l in client.get("/api/v1/locations").json() if l["name"] == "Dresser"]
    assert len(units) == 1


def test_unit_setup_reservation_blocks_concurrent_create(client, db_session):
    from app.models.session import UnitSetupSessionRecord

    sess = client.post("/api/v1/unit-setup/sessions", json={}).json()
    rec = db_session.get(UnitSetupSessionRecord, sess["token"])
    rec.unit_creating = True
    db_session.commit()
    resp = client.post(
        f"/api/v1/unit-setup/sessions/{sess['token']}/unit",
        json={"name": "Racer", "compartment_count": 1},
    )
    assert resp.status_code == 400
    assert not [l for l in client.get("/api/v1/locations").json() if l["name"] == "Racer"]


def test_malformed_host_header_port_does_not_crash(client):
    resp = client.get("/api/v1/locations/network-info", headers={"Host": "foo:abc"})
    assert resp.status_code == 400


def test_unit_setup_whitespace_name_rejected(client):
    sess = client.post("/api/v1/unit-setup/sessions", json={}).json()
    resp = client.post(f"/api/v1/unit-setup/sessions/{sess['token']}/unit", json={"name": "   ", "compartment_count": 1})
    assert resp.status_code == 422


def test_unit_quick_search_in_page_highlight_and_grid_zoom():
    import shutil
    import subprocess
    from pathlib import Path

    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not installed")

    js_dir = (Path(__file__).resolve().parent.parent / "app" / "static" / "js").as_posix()
    script = f"""
    globalThis.localStorage = {{ getItem: () => null, setItem() {{}} }};
    globalThis.requestAnimationFrame = (fn) => fn && fn();
    globalThis.window = {{
      location: {{ origin: 'http://localhost', hash: '#/unit/10', pathname: '/' }},
      innerHeight: 900,
      addEventListener() {{}},
      history: {{ pushState() {{}}, replaceState() {{}} }},
    }};
    globalThis.history = globalThis.window.history;

    function makeEl(id = '') {{
      const classes = new Set();
      return {{
        id,
        value: '',
        innerHTML: '',
        textContent: '',
        style: {{}},
        dataset: {{}},
        scrollWidth: 1200,
        scrollHeight: 1600,
        clientWidth: 900,
        scrolled: null,
        classList: {{
          add: (...c) => c.forEach(x => classes.add(x)),
          remove: (...c) => c.forEach(x => classes.delete(x)),
          toggle: (c, force) => (force === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : (force ? classes.add(c) : classes.delete(c))),
          contains: (c) => classes.has(c),
        }},
        scrollIntoView(opts) {{ this.scrolled = opts; }},
        getBoundingClientRect() {{ return {{ top: 240 }}; }},
      }};
    }}

    const elements = {{
      'app-workspace': makeEl('app-workspace'),
      'unit-quick-search-results': makeEl('unit-quick-search-results'),
      'unit-quick-search-clear': makeEl('unit-quick-search-clear'),
      'cgrid-wrap-10': makeEl('cgrid-wrap-10'),
      'cgrid-board-10': makeEl('cgrid-board-10'),
      'unit-zoom-fit-label-10': makeEl('unit-zoom-fit-label-10'),
      'drawer-card-102': makeEl('drawer-card-102'),
      'home-search-panel': makeEl('home-search-panel'),
    }};
    elements['drawer-card-102'].classList.add('cgrid-slot');

    globalThis.document = {{
      title: '',
      getElementById: (id) => elements[id] || null,
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener() {{}},
    }};

    const stateMod = await import('file://{js_dir}/state.js');
    const viewsMod = await import('file://{js_dir}/views.js');
    const routerMod = await import('file://{js_dir}/router.js');

    const unit = {{
      id: 10,
      name: 'Yellow storage organizer',
      location_type: 'container',
      parent_id: 1,
      grid_rows: 16,
      grid_cols: 8,
      total_item_count: 2,
      children: [
        {{ id: 101, name: 'RPI 2040 Mini-Zero', label: 'A1', location_type: 'drawer', parent_id: 10, grid_row: 1, grid_col: 1, grid_row_span: 1, grid_col_span: 1, total_item_count: 1, children: [] }},
        {{
          id: 102,
          name: 'ESP32 BATCH A',
          label: 'M2',
          location_type: 'drawer',
          parent_id: 10,
          grid_row: 12,
          grid_col: 4,
          grid_row_span: 1,
          grid_col_span: 1,
          total_item_count: 1,
          children: [
            {{ id: 103, name: 'Sub Box', label: 'SB9', location_type: 'box', parent_id: 102, total_item_count: 1, children: [] }}
          ],
        }},
      ],
    }};
    const room = {{ id: 1, name: 'Office', location_type: 'room', parent_id: null, children: [unit] }};
    stateMod.state.locations = [room];
    stateMod.indexLocations();
    stateMod.state.items = [
      {{ id: 501, name: 'ESP32-S3 DevKit', location_id: 103 }}
    ];

    // 1. Unit quick search finds by label, coordinate, and nested box label
    const byLabel = viewsMod.searchUnitContainerLabels(unit, 'M2');
    if (!byLabel.length || byLabel[0].loc.id !== 102 || byLabel[0].coord !== 'D12') {{
      throw new Error('Expected M2 label match for drawer 102 at D12: ' + JSON.stringify(byLabel));
    }}
    const byNested = viewsMod.searchUnitContainerLabels(unit, 'SB9');
    if (!byNested.length || byNested[0].loc.id !== 103 || byNested[0].targetDrawerId !== 102) {{
      throw new Error('Expected nested box SB9 to resolve targetDrawerId 102: ' + JSON.stringify(byNested));
    }}

    // 2. Render unit view includes quick search input and zoom controls
    stateMod.state.currentView = 'unit';
    stateMod.state.currentLocationId = 10;
    viewsMod.renderStorageUnitView(10);
    const html = elements['app-workspace'].innerHTML;
    if (!html.includes('unit-quick-search-input') || !html.includes('View all') || !html.includes('Width') || !html.includes('50%')) {{
      throw new Error('Unit view missing quick search or zoom controls');
    }}

    // 3. In-page locateDrawerInUnit highlights and scrolls into view without re-rendering
    const beforeHtml = elements['app-workspace'].innerHTML;
    routerMod.locateDrawerInUnit(10, 103);
    if (elements['app-workspace'].innerHTML !== beforeHtml) {{
      throw new Error('locateDrawerInUnit should not re-render when already on unit page');
    }}
    const card = elements['drawer-card-102'];
    if (!card.classList.contains('spotlight-highlight') || !card.classList.contains('is-highlighted')) {{
      throw new Error('Expected drawer-card-102 to be highlighted');
    }}
    if (!card.scrolled || card.scrolled.block !== 'center' || card.scrolled.inline !== 'center') {{
      throw new Error('Expected scrollIntoView centered on both axes: ' + JSON.stringify(card.scrolled));
    }}

    // 4. Zoom out and Fit all apply zoom and is-zoomed-out class
    viewsMod.setUnitGridZoom(10, '0.5');
    if (elements['cgrid-board-10'].style.zoom !== '0.5' || !elements['cgrid-wrap-10'].classList.contains('is-zoomed-out')) {{
      throw new Error('Expected 50% zoom to apply zoom=0.5 and is-zoomed-out');
    }}
    viewsMod.setUnitGridZoom(10, 'fit');
    const fitZoom = parseFloat(elements['cgrid-board-10'].style.zoom);
    if (!(fitZoom > 0.2 && fitZoom < 0.85)) {{
      throw new Error('Expected fit zoom to scale down large 8x16 board, got ' + fitZoom);
    }}

    // 5. Home search includes Locate link for drawer inside unit
    stateMod.state.homeSearchQuery = 'M2';
    stateMod.state.homeSearchResults = [];
    viewsMod.renderHomeSearchPanel();
    const homeHtml = elements['home-search-panel'].innerHTML;
    if (!homeHtml.includes('data-action="locateDrawerInUnit"') || !homeHtml.includes('data-args="[10,102]"')) {{
      throw new Error('Expected home search panel to include locateDrawerInUnit link');
    }}

    // 6. Uniform 2x2 row bands collapse into a single row header, while mixed 2x2 + 1x1 keeps separate rows
    const gridMod = await import('file://{js_dir}/grid-designer.js');
    const uniformBands = gridMod.computeUniformRowBands(2, 4, [
      {{ grid_row: 1, grid_col: 1, grid_row_span: 2, grid_col_span: 2 }},
      {{ grid_row: 1, grid_col: 3, grid_row_span: 2, grid_col_span: 2 }},
    ]);
    if (uniformBands.length !== 1 || uniformBands[0].label !== '1–2') {{
      throw new Error('Expected uniform 2x2 row to collapse into 1–2: ' + JSON.stringify(uniformBands));
    }}
    const mixedBands = gridMod.computeUniformRowBands(2, 4, [
      {{ grid_row: 1, grid_col: 1, grid_row_span: 2, grid_col_span: 2 }},
      {{ grid_row: 1, grid_col: 3, grid_row_span: 1, grid_col_span: 1 }},
      {{ grid_row: 2, grid_col: 3, grid_row_span: 1, grid_col_span: 1 }},
    ]);
    if (mixedBands.length !== 2 || mixedBands[0].label !== '1' || mixedBands[1].label !== '2') {{
      throw new Error('Expected mixed 2x2 + 1x1 rows to stay separate 1 and 2: ' + JSON.stringify(mixedBands));
    }}
    process.exit(0);
    """
    proc = subprocess.run([node_exe, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"Frontend unit quick search / zoom test failed:\n{proc.stderr}"


def test_phone_limited_search_container_drawer_item_and_tablet_desktop_views():
    import shutil
    import subprocess
    from pathlib import Path

    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not installed")

    static_dir = Path(__file__).resolve().parent.parent / "app" / "static"
    css = (static_dir / "css" / "app.css").read_text(encoding="utf-8")
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    assert "@media (min-width: 768px) and (max-width: 1060px)" in css
    assert "@media (max-width: 767px)" in css
    assert 'id="mobile-notes-modal"' in html

    js_dir = (static_dir / "js").as_posix()
    script = f"""
    globalThis.localStorage = {{ getItem: () => null, setItem() {{}} }};
    globalThis.requestAnimationFrame = (fn) => fn && fn();

    function makeEl(id = '') {{
      const classes = new Set();
      return {{
        id,
        value: '',
        innerHTML: '',
        textContent: '',
        hidden: false,
        style: {{}},
        dataset: {{}},
        scrollTop: 0,
        focus() {{}},
        scrollIntoView() {{}},
        classList: {{
          add: (...c) => c.forEach(x => classes.add(x)),
          remove: (...c) => c.forEach(x => classes.delete(x)),
          toggle: (c, force) => {{
            if (force === undefined) {{
              if (classes.has(c)) classes.delete(c); else classes.add(c);
            }} else if (force) classes.add(c);
            else classes.delete(c);
          }},
          contains: (c) => classes.has(c),
        }},
      }};
    }}

    const elements = {{
      'app-workspace': makeEl('app-workspace'),
      'mobile-find-input': makeEl('mobile-find-input'),
      'mobile-find-clear-btn': makeEl('mobile-find-clear-btn'),
      'mobile-find-results': makeEl('mobile-find-results'),
      'mobile-notes-modal': makeEl('mobile-notes-modal'),
      'mobile-notes-modal-title': makeEl('mobile-notes-modal-title'),
      'mobile-notes-modal-body': makeEl('mobile-notes-modal-body'),
    }};

    function getElById(id) {{
      if (elements[id]) return elements[id];
      const wsHtml = elements['app-workspace'].innerHTML || '';
      if (wsHtml.includes(`id="${{id}}"`) || wsHtml.includes(`id='${{id}}'`)) {{
        elements[id] = makeEl(id);
        return elements[id];
      }}
      return null;
    }}

    globalThis.document = {{
      title: '',
      documentElement: {{
        getAttribute: () => 'dark',
        setAttribute() {{}},
      }},
      getElementById: getElById,
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener() {{}},
    }};

    globalThis.window = {{
      location: {{ origin: 'http://localhost', hash: '#/', pathname: '/' }},
      innerWidth: 900,
      innerHeight: 1100,
      matchMedia: (q) => ({{ matches: q.includes('coarse') }}),
      addEventListener() {{}},
      history: {{ pushState() {{}}, replaceState() {{}} }},
    }};
    globalThis.history = globalThis.window.history;

    const searchQueries = [];
    globalThis.fetch = async (url) => {{
      const u = String(url);
      if (u.includes('/api/v1/search')) {{
        searchQueries.push(u);
        return {{
          ok: true,
          status: 200,
          json: async () => ({{
            query: 'buck',
            total: 1,
            items: [
              {{
                id: 1,
                name: 'Buck Converter',
                location_id: 101,
                quantity: 4,
                unit: 'pcs',
                serial_or_part_number: 'LM2596',
                item_photo: '/uploads/originals/buck.jpg',
                description: 'Input: 4V-40V\\nhttps://example.com/spec',
              }},
            ],
          }}),
        }};
      }}
      if (u.includes('/api/v1/items/1/attachments')) {{
        return {{
          ok: true,
          status: 200,
          json: async () => [
            {{
              id: 50,
              attachment_type: 'image',
              file_path: '/uploads/originals/buck_pinout.jpg',
              thumbnail_path: '/uploads/thumbnails/buck_pinout.webp',
              title: 'Pinout Diagram',
              filename: 'pinout.jpg',
            }},
            {{
              id: 51,
              attachment_type: 'pdf',
              file_path: '/uploads/originals/datasheet.pdf',
              title: 'LM2596 Datasheet',
              filename: 'lm2596.pdf',
              size_bytes: 204800,
            }},
          ],
        }};
      }}
      return {{ ok: true, status: 200, json: async () => ({{ audit_logs: [], attachments: [] }}) }};
    }};

    const stateMod = await import('file://{js_dir}/state.js');
    const viewsMod = await import('file://{js_dir}/views.js');
    const gridMod = await import('file://{js_dir}/grid-designer.js');
    const routerMod = await import('file://{js_dir}/router.js');
    const mobileMod = await import('file://{js_dir}/mobile-views.js');
    viewsMod.registerContainerGridRenderer(gridMod.renderContainerGridHtml);
    routerMod.registerRouteViews({{
      renderCatalogView: viewsMod.renderCatalogView,
      renderDrawerView: viewsMod.renderDrawerView,
      renderHomePlacesView: viewsMod.renderHomePlacesView,
      renderNeedsHomeView: viewsMod.renderNeedsHomeView,
      renderItemView: viewsMod.renderItemView,
      renderRoomView: viewsMod.renderRoomView,
      renderStorageUnitView: viewsMod.renderStorageUnitView,
      isPhoneViewport: mobileMod.isPhoneViewport,
      navToTouchCapture: mobileMod.navToTouchCapture,
      renderTouchCaptureView: mobileMod.renderTouchCaptureView,
      resetMobileFindState: mobileMod.resetMobileFindState,
    }});

    const boxInside = {{ id: 103, name: 'Resistor Kit', location_type: 'box', label: 'RK1', parent_id: 102, total_item_count: 1, children: [] }};
    const drawerA = {{
      id: 101, name: 'Drawer A', location_type: 'drawer', parent_id: 10,
      grid_row: 1, grid_col: 1, grid_row_span: 1, grid_col_span: 1,
      total_item_count: 1, photos: [{{ id: 7, photo_path: '/uploads/originals/drawera.jpg' }}], children: []
    }};
    const drawerB = {{
      id: 102, name: 'Drawer B', location_type: 'drawer', parent_id: 10,
      grid_row: 1, grid_col: 2, grid_row_span: 1, grid_col_span: 1,
      total_item_count: 2, photos: [{{ id: 8, photo_path: '/uploads/originals/drawerb.jpg' }}], children: [boxInside]
    }};
    const unit = {{
      id: 10, name: 'Parts Cabinet', location_type: 'container', parent_id: 1,
      container_photo: '/uploads/originals/cabinet.jpg', grid_rows: 1, grid_cols: 2,
      total_item_count: 3, children: [drawerA, drawerB]
    }};
    const room = {{ id: 1, name: 'Workshop', location_type: 'room', parent_id: null, children: [unit] }};

    stateMod.state.locations = [room];
    stateMod.indexLocations();
    stateMod.state.items = [
      {{
        id: 1, name: 'Buck Converter', location_id: 101, quantity: 4, unit: 'pcs',
        serial_or_part_number: 'LM2596', item_photo: '/uploads/originals/buck.jpg',
        description: 'Input: 4V-40V\\nhttps://example.com/spec',
      }},
      {{ id: 2, name: 'M3 Screws', location_id: 102, quantity: 50, unit: 'pcs' }},
      {{ id: 3, name: '10k Resistors', location_id: 103, quantity: 100, unit: 'pcs' }},
    ];

    // 1. Tablet (900px, coarse pointer) -> Desktop UI
    if (mobileMod.isPhoneViewport() || mobileMod.shouldUseMobileCompanion() || mobileMod.shouldUseLimitedItemView()) {{
      throw new Error('Tablet 900px should use desktop UI, not phone limited view');
    }}
    viewsMod.renderHomePlacesView();
    if (!elements['app-workspace'].innerHTML.includes('home-canvas-inner')) {{
      throw new Error('Tablet home view should render desktop home-canvas-inner');
    }}
    viewsMod.renderItemView(1);
    if (!elements['app-workspace'].innerHTML.includes('is-item-detail-page')) {{
      throw new Error('Tablet item view should render desktop is-item-detail-page');
    }}

    // 2. Phone (390px) -> Limited Search -> Container -> Drawer -> Item
    globalThis.window.innerWidth = 390;
    if (!mobileMod.isPhoneViewport() || !mobileMod.shouldUseMobileCompanion() || !mobileMod.shouldUseLimitedItemView()) {{
      throw new Error('Phone 390px should enable limited mobile views');
    }}

    // 2a. Search view (empty + active query)
    viewsMod.renderHomePlacesView();
    const emptySearchHtml = elements['app-workspace'].innerHTML + elements['mobile-find-results'].innerHTML;
    if (emptySearchHtml.includes('Add Photos to Drawers')) {{
      throw new Error('Phone search view should not show Add Photos to Drawers banner');
    }}
    mobileMod.handleMobileFindInput({{ target: {{ value: 'buck' }} }});
    await new Promise(r => setTimeout(r, 220));
    if (!searchQueries.some(q => q.includes('/api/v1/search?q=buck'))) {{
      throw new Error('Phone search did not call /api/v1/search: ' + JSON.stringify(searchQueries));
    }}
    const searchResultsHtml = elements['mobile-find-results'].innerHTML;
    for (const expected of ['Buck Converter', 'Workshop', 'Parts cabinet', 'data-action="locateDrawerInUnit"', 'data-args="[10,101]"', 'data-action="navToItem"', 'data-args="[1]"']) {{
      if (!searchResultsHtml.includes(expected)) {{
        throw new Error(`Phone search result missing "${{expected}}": ` + searchResultsHtml);
      }}
    }}

    // 2b. Click Storage Container -> Container view with Drawer A highlighted, Home+Back topbar, and accessible compartments
    routerMod.locateDrawerInUnit(10, 101);
    const unitHtml = elements['app-workspace'].innerHTML;
    for (const expected of ['aria-label="Page navigation"', 'class="m-back-btn"', 'class="m-home-btn"', 'data-action="navToHome"', 'Parts cabinet', 'Workshop', 'Drawer A', 'Here', 'is-highlighted', 'data-action="navToDrawer"', 'data-args="[101,true]"', 'data-args="[102,true]"', 'cabinet-highlight-box', 'm-view-toggle']) {{
      if (!unitHtml.includes(expected)) {{
        throw new Error(`Phone container view missing "${{expected}}": ` + unitHtml);
      }}
    }}

    // 2c. Click Drawer B -> Drawer contents view with items & nested boxes
    routerMod.navToDrawer(102, true);
    const drawerHtml = elements['app-workspace'].innerHTML;
    for (const expected of ['Drawer B', 'M3 Screws', 'data-action="navToItem"', 'data-args="[2,true]"', 'Resistor Kit', 'data-action="navToDrawer"', 'data-args="[103,true]"', '/uploads/originals/drawerb.jpg']) {{
      if (!drawerHtml.includes(expected)) {{
        throw new Error(`Phone drawer view missing "${{expected}}": ` + drawerHtml);
      }}
    }}

    // 2d. Click Item 1 -> Item Detail view (read-only, images, notes + Full View modal, PDF link)
    routerMod.navToItem(1, true);
    await new Promise(r => setTimeout(r, 60));
    const itemHtml = elements['app-workspace'].innerHTML;
    const imagesHtml = elements['mobile-item-images-section-1']?.innerHTML || '';
    const docsHtml = elements['mobile-item-docs-section-1']?.innerHTML || '';
    if (itemHtml.includes('startLimitedItemRename')) {{
      throw new Error('Phone item view should be read-only without Rename action');
    }}
    for (const expected of ['Buck Converter', 'data-action="locateDrawerInUnit"', 'data-args="[10,101]"', 'data-action="navToDrawer"', 'data-args="[101,true]"', '4V-40V', 'https://example.com/spec', 'data-action="openMobileNotesModal"', 'data-args="[1]"']) {{
      if (!itemHtml.includes(expected)) {{
        throw new Error(`Phone item view missing "${{expected}}": ` + itemHtml);
      }}
    }}
    for (const expected of ['/uploads/originals/buck.jpg', '/uploads/originals/buck_pinout.jpg', 'openLightbox']) {{
      if (!imagesHtml.includes(expected)) {{
        throw new Error(`Phone item images missing "${{expected}}": ` + imagesHtml);
      }}
    }}
    for (const expected of ['LM2596 Datasheet', '/uploads/originals/datasheet.pdf', 'PDF']) {{
      if (!docsHtml.includes(expected)) {{
        throw new Error(`Phone item docs missing "${{expected}}": ` + docsHtml);
      }}
    }}

    mobileMod.openMobileNotesModal(1);
    if (!elements['mobile-notes-modal'].classList.contains('open') || !elements['mobile-notes-modal-body'].innerHTML.includes('4V-40V')) {{
      throw new Error('openMobileNotesModal did not open modal with item notes');
    }}
    mobileMod.closeMobileNotesModal();
    if (elements['mobile-notes-modal'].classList.contains('open')) {{
      throw new Error('closeMobileNotesModal did not close modal');
    }}

    // 2e. Dense 4-column organizer defaults to List view with filter + Grid toggle, and Home resets search
    const denseUnit = {{
      id: 20,
      name: 'Yellow storage organizer',
      location_type: 'container',
      parent_id: 5,
      grid_rows: 2,
      grid_cols: 4,
      children: [
        {{ id: 201, name: 'Card Adapter', location_type: 'drawer', parent_id: 20, grid_row: 1, grid_col: 1, grid_row_span: 1, grid_col_span: 1, total_item_count: 1, children: [] }},
        {{ id: 202, name: 'HC-SR04P 3.7V', location_type: 'drawer', parent_id: 20, grid_row: 1, grid_col: 2, grid_row_span: 1, grid_col_span: 1, total_item_count: 1, children: [] }},
        {{ id: 203, name: 'Misc Buzzers', location_type: 'drawer', parent_id: 20, grid_row: 2, grid_col: 3, grid_row_span: 1, grid_col_span: 1, total_item_count: 0, children: [] }},
      ],
    }};
    stateMod.state.locationMap.set(20, denseUnit);
    for (const ch of denseUnit.children) stateMod.state.locationMap.set(ch.id, ch);
    routerMod.locateDrawerInUnit(20, 202);
    const denseListHtml = elements['app-workspace'].innerHTML;
    if (!denseListHtml.includes('class="m-comp-list"') || !denseListHtml.includes('m-unit-filter-input') || !denseListHtml.includes('aria-current="location"')) {{
      throw new Error('Dense >=3-col container should default to accessible List view with highlighted row');
    }}
    mobileMod.handleMobileUnitFilterInput({{ target: {{ value: 'B1' }} }}, 20);
    const filteredHtml = elements['m-unit-compartments-body'].innerHTML;
    if (!filteredHtml.includes('HC-SR04P 3.7V') || filteredHtml.includes('Misc Buzzers')) {{
      throw new Error('Unit compartment filter did not narrow list to matching slot B1');
    }}
    mobileMod.setMobileUnitViewMode(20, 'grid');
    const denseGridHtml = elements['app-workspace'].innerHTML;
    if (!denseGridHtml.includes('minmax(124px, 1fr)') || !denseGridHtml.includes('m-cab-row-hdr')) {{
      throw new Error('Mobile Grid view should use readable >=124px column tracks and sticky row headers');
    }}

    // True Home action resets search query and returns to initial Find an Item view
    routerMod.navToHome();
    if (mobileMod.touchCaptureState.findQuery !== '' || mobileMod.touchCaptureState.findResults !== null) {{
      throw new Error('navToHome must reset mobile findQuery and findResults');
    }}
    if (!elements['app-workspace'].innerHTML.includes('mobile-find-input')) {{
      throw new Error('navToHome must render initial Find an Item view');
    }}

    process.exit(0);
    """
    proc = subprocess.run([node_exe, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"Phone/tablet limited view test failed:\n{proc.stderr}"


def test_pwa_homescreen_standalone_installability(client):
    import io
    import shutil
    import subprocess
    from pathlib import Path
    from PIL import Image

    manifest_res = client.get("/manifest.webmanifest")
    assert manifest_res.status_code == 200
    assert "application/manifest+json" in manifest_res.headers.get("content-type", "")
    manifest = manifest_res.json()
    assert manifest["id"] == "/"
    assert manifest["start_url"] == "/"
    assert manifest["display"] == "standalone"
    assert len(manifest["icons"]) >= 3

    for icon_entry in manifest["icons"]:
        icon_res = client.get(icon_entry["src"])
        assert icon_res.status_code == 200
        assert icon_res.headers.get("content-type", "").startswith("image/png")

    apple_res = client.get("/icons/apple-touch-icon.png")
    assert apple_res.status_code == 200
    assert apple_res.headers.get("content-type", "").startswith("image/png")
    apple_img = Image.open(io.BytesIO(apple_res.content))
    assert apple_img.size == (180, 180)
    assert apple_img.mode == "RGB"

    home_res = client.get("/")
    assert home_res.status_code == 200
    home_html = home_res.text
    for expected in (
        'name="mobile-web-app-capable" content="yes"',
        'name="apple-mobile-web-app-capable" content="yes"',
        'name="apple-mobile-web-app-status-bar-style" content="black-translucent"',
        'name="apple-mobile-web-app-title" content="WhereIsMyStuff"',
        'rel="apple-touch-icon" sizes="180x180" href="/icons/apple-touch-icon.png"',
        'rel="manifest" href="/manifest.webmanifest"',
        'id="pwa-install-modal"',
    ):
        assert expected in home_html

    sw_res = client.get("/sw.js")
    assert sw_res.status_code == 200
    assert sw_res.headers.get("cache-control") == "no-cache"
    assert "/icons/apple-touch-icon.png" in sw_res.text

    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not installed")

    js_dir = (Path(__file__).resolve().parent.parent / "app" / "static" / "js").as_posix()
    script = f"""
    globalThis.localStorage = {{ getItem: () => null, setItem() {{}} }};
    function makeEl(id = '') {{
      const classes = new Set();
      return {{
        id,
        value: '',
        innerHTML: '',
        textContent: '',
        style: {{}},
        dataset: {{}},
        classList: {{
          add: (...c) => c.forEach(x => classes.add(x)),
          remove: (...c) => c.forEach(x => classes.delete(x)),
          toggle: (c, f) => (f ? classes.add(c) : classes.delete(c)),
          contains: (c) => classes.has(c),
        }},
      }};
    }}
    const workspace = makeEl('app-workspace');
    const results = makeEl('mobile-find-results');
    globalThis.document = {{
      title: '',
      documentElement: {{ getAttribute: () => 'dark', setAttribute() {{}} }},
      getElementById: (id) => (id === 'app-workspace' ? workspace : (id === 'mobile-find-results' ? results : null)),
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener() {{}},
    }};
    let standaloneMedia = false;
    globalThis.window = {{
      location: {{ origin: 'http://localhost', hash: '#/', pathname: '/' }},
      innerWidth: 390,
      innerHeight: 844,
      navigator: {{ standalone: false }},
      matchMedia: (q) => ({{ matches: q.includes('standalone') ? standaloneMedia : false }}),
      addEventListener() {{}},
      history: {{ pushState() {{}}, replaceState() {{}} }},
    }};

    const mobileMod = await import('file://{js_dir}/mobile-views.js');
    mobileMod.renderMobileFindView();
    if (!workspace.innerHTML.includes('id="m-install-app-btn"')) {{
      throw new Error('Expected Install button in browser mode: ' + workspace.innerHTML);
    }}

    globalThis.window.navigator.standalone = true;
    mobileMod.renderMobileFindView();
    if (workspace.innerHTML.includes('id="m-install-app-btn"')) {{
      throw new Error('Expected Install button hidden when navigator.standalone is true');
    }}

    globalThis.window.navigator.standalone = false;
    standaloneMedia = true;
    mobileMod.renderMobileFindView();
    if (workspace.innerHTML.includes('id="m-install-app-btn"')) {{
      throw new Error('Expected Install button hidden when display-mode: standalone matches');
    }}
    process.exit(0);
    """
    proc = subprocess.run([node_exe, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"PWA standalone UI test failed:\n{proc.stderr}"


def test_regression_revocation_cache_wipe_and_logout_rate_limit(client, monkeypatch):
    from app.core.config import settings
    from app.core.rate_limit import rate_limiter
    from app.services import auth_session_service as auth_svc

    monkeypatch.setattr(settings, "WIMS_AUTH_MODE", "pin")
    monkeypatch.setattr(settings, "WIMS_ACCESS_PIN", "pin-wipe-test-9999")
    monkeypatch.setattr(settings, "WIMS_AUTH_BYPASS_LOCALHOST", False)
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", False)
    monkeypatch.setattr(auth_svc, "_MAX_REVOKED_CACHE", 5)
    auth_svc.reset_revocation_cache()
    rate_limiter.reset()

    login_resp = client.post("/api/v1/auth/login", json={"pin": "pin-wipe-test-9999"})
    assert login_resp.status_code == 200
    victim_cookie = login_resp.cookies.get("wims_session")
    assert victim_cookie

    origin_hdr = {"Origin": "http://testserver"}
    victim_hdr = {"Cookie": f"wims_session={victim_cookie}", **origin_hdr}
    assert client.post("/api/v1/auth/logout", headers=victim_hdr).status_code == 200
    assert client.get("/api/v1/items", headers={"Cookie": f"wims_session={victim_cookie}"}).status_code == 401

    # Unauthenticated logout spam with dummy cookies must NOT evict real revocations
    for i in range(12):
        res = client.post("/api/v1/auth/logout", headers={"Cookie": f"wims_session=dummy-token-{i}", **origin_hdr})
        assert res.status_code == 200

    assert client.get("/api/v1/items", headers={"Cookie": f"wims_session={victim_cookie}"}).status_code == 401

    # Even when genuine revoked sessions exceed _MAX_REVOKED_CACHE, DB fallback keeps all revoked
    monkeypatch.setattr(auth_svc, "_MAX_REVOKED_CACHE", 3)
    revoked_cookies = [victim_cookie]
    for _ in range(5):
        client.cookies.clear()
        r = client.post("/api/v1/auth/login", json={"pin": "pin-wipe-test-9999"})
        assert r.status_code == 200
        ck = r.cookies.get("wims_session")
        assert ck
        assert client.post("/api/v1/auth/logout", headers={"Cookie": f"wims_session={ck}", **origin_hdr}).status_code == 200
        revoked_cookies.append(ck)

    for ck in revoked_cookies:
        assert client.get("/api/v1/items", headers={"Cookie": f"wims_session={ck}"}).status_code == 401

    # /api/v1/auth/logout must also be rate-limited under auth bucket
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_AUTH_PER_MIN", 2)
    rate_limiter.reset()
    assert client.post("/api/v1/auth/logout").status_code == 200
    assert client.post("/api/v1/auth/logout").status_code == 200
    assert client.post("/api/v1/auth/logout").status_code == 429


def test_regression_unit_setup_scope_and_completion_invalidation(client, monkeypatch):
    import io
    from PIL import Image
    from app.core.config import settings
    from app.core.rate_limit import rate_limiter

    def _jpeg() -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", (48, 48), color=(40, 120, 200)).save(buf, format="JPEG")
        return buf.getvalue()

    # Create two units and an item with a private PDF attachment while auth is off
    room = client.post("/api/v1/locations", json={"name": "Garage", "location_type": "room"}).json()
    unit_a = client.post(
        "/api/v1/locations",
        json={"name": "Unit A", "location_type": "container", "parent_id": room["id"]},
    ).json()
    drawer_a = client.post(
        "/api/v1/locations",
        json={"name": "Drawer A1", "location_type": "drawer", "parent_id": unit_a["id"]},
    ).json()
    unit_b = client.post(
        "/api/v1/locations",
        json={"name": "Unit B", "location_type": "container", "parent_id": room["id"]},
    ).json()
    drawer_b = client.post(
        "/api/v1/locations",
        json={"name": "Drawer B1", "location_type": "drawer", "parent_id": unit_b["id"]},
    ).json()
    photo_b = client.post(
        f"/api/v1/locations/{drawer_b['id']}/photos",
        files={"file": ("b.jpg", _jpeg(), "image/jpeg")},
    )
    assert photo_b.status_code == 201
    photo_b_id = photo_b.json()["id"]
    photo_b_url = photo_b.json()["photo_path"]

    secret_item = client.post(
        "/api/v1/items",
        json={"name": "Secret Item", "location_id": drawer_b["id"]},
    ).json()
    att = client.post(
        f"/api/v1/items/{secret_item['id']}/attachments",
        files={"file": ("secret.pdf", b"%PDF-1.4\n%secret\n", "application/pdf")},
    )
    assert att.status_code == 201
    secret_pdf_url = att.json()["file_path"]

    # Enable PIN auth and start a unit_setup session scoped to unit_a
    monkeypatch.setattr(settings, "WIMS_AUTH_MODE", "pin")
    monkeypatch.setattr(settings, "WIMS_ACCESS_PIN", "setup-scope-pin-777")
    monkeypatch.setattr(settings, "WIMS_AUTH_BYPASS_LOCALHOST", False)
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_AUTH_PER_MIN", 3)
    rate_limiter.reset()

    auth_headers = {"Authorization": "Bearer setup-scope-pin-777"}
    sess = client.post(
        "/api/v1/unit-setup/sessions",
        json={"room_id": room["id"], "unit_id": unit_a["id"]},
        headers=auth_headers,
    )
    assert sess.status_code == 201
    token = sess.json()["token"]

    client.cookies.clear()
    conn = client.post(f"/api/v1/unit-setup/sessions/{token}/connect")
    assert conn.status_code == 200
    setup_cookie = conn.cookies.get("wims_session")
    assert setup_cookie

    # Allowed on unit_a / drawer_a
    origin_hdr = {"Origin": "http://testserver"}
    setup_hdr = {"Cookie": f"wims_session={setup_cookie}", **origin_hdr}
    setup_get_hdr = {"Cookie": f"wims_session={setup_cookie}"}
    up_a = client.post(
        f"/api/v1/locations/{drawer_a['id']}/photos",
        files={"file": ("a.jpg", _jpeg(), "image/jpeg")},
        headers=setup_hdr,
    )
    assert up_a.status_code == 201
    photo_a_id = up_a.json()["id"]
    photo_a_url = up_a.json()["photo_path"]
    assert client.get(photo_a_url, headers=setup_get_hdr).status_code == 200
    assert (
        client.patch(
            f"/api/v1/locations/{drawer_a['id']}",
            json={"name": "Drawer A1 Renamed"},
            headers=setup_hdr,
        ).status_code
        == 200
    )

    # Disallowed: reparenting drawer_a via setup cookie
    assert (
        client.patch(
            f"/api/v1/locations/{drawer_a['id']}",
            json={"parent_id": unit_b["id"]},
            headers=setup_hdr,
        ).status_code
        == 403
    )

    # Disallowed: cross-unit locations & arbitrary /uploads/
    assert client.get(secret_pdf_url, headers=setup_get_hdr).status_code == 401
    assert client.get(photo_b_url, headers=setup_get_hdr).status_code == 401
    assert (
        client.post(
            f"/api/v1/locations/{drawer_b['id']}/photos",
            files={"file": ("evil.jpg", _jpeg(), "image/jpeg")},
            headers=setup_hdr,
        ).status_code
        == 401
    )
    assert (
        client.delete(
            f"/api/v1/locations/{drawer_b['id']}/photos/{photo_b_id}",
            headers=setup_hdr,
        ).status_code
        == 401
    )
    assert (
        client.patch(
            f"/api/v1/locations/{drawer_b['id']}",
            json={"name": "Hijacked"},
            headers=setup_hdr,
        ).status_code
        == 401
    )

    # Delete own photo on drawer_a works before completion
    assert (
        client.delete(
            f"/api/v1/locations/{drawer_a['id']}/photos/{photo_a_id}",
            headers=setup_hdr,
        ).status_code
        == 204
    )

    # Completing setup invalidates the setup cookie immediately
    comp = client.patch(
        f"/api/v1/unit-setup/sessions/{token}/progress",
        json={"status": "completed"},
        headers=setup_hdr,
    )
    assert comp.status_code == 200
    assert (
        client.patch(
            f"/api/v1/locations/{drawer_a['id']}",
            json={"name": "After Complete"},
            headers=setup_hdr,
        ).status_code
        == 401
    )
    assert client.get(photo_a_url, headers=setup_get_hdr).status_code == 401

    # Connect endpoint is rate-limited
    rate_limiter.reset()
    for _ in range(3):
        client.post(f"/api/v1/unit-setup/sessions/{token}/connect", headers=origin_hdr)
    assert client.post(f"/api/v1/unit-setup/sessions/{token}/connect", headers=origin_hdr).status_code == 429


def test_regression_delegated_event_handlers_ignore_dom_events():
    import shutil
    import subprocess
    from pathlib import Path

    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not installed")

    js_dir = (Path(__file__).resolve().parent.parent / "app" / "static" / "js").as_posix()
    script = f"""
    globalThis.BroadcastChannel = undefined;
    globalThis.window = {{
      location: {{ origin: 'http://localhost', hash: '#/' }},
      history: {{ replaceState() {{}}, pushState() {{}} }},
      matchMedia: () => ({{ matches: false }}),
      addEventListener() {{}},
      removeEventListener() {{}},
    }};
    globalThis.history = globalThis.window.history;
    globalThis.location = globalThis.window.location;
    const inputEl = {{ value: '20x M3 Screws', focus() {{}} }};
    const resultsEl = {{ innerHTML: '', style: {{}}, querySelectorAll: () => [] }};
    const msgEl = {{ textContent: '', style: {{}} }};
    const saveModeBox = {{ style: {{}} }};
    const workspaceEl = {{ innerHTML: '' }};
    const makeEl = () => ({{
      value: '',
      innerHTML: '',
      textContent: '',
      style: {{}},
      dataset: {{}},
      classList: {{ add() {{}}, remove() {{}}, toggle() {{}}, contains: () => false }},
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener() {{}},
      focus() {{}},
    }});
    globalThis.document = {{
      title: '',
      documentElement: {{ getAttribute: () => null }},
      getElementById(id) {{
        if (id === 'rapid-add-part-input') return inputEl;
        if (id === 'rapid-ai-results') return resultsEl;
        if (id === 'rapid-ai-message') return msgEl;
        if (id === 'rapid-save-mode-box') return saveModeBox;
        if (id === 'workspace') return workspaceEl;
        return makeEl();
      }},
      querySelector: () => makeEl(),
      querySelectorAll: () => [],
      addEventListener() {{}},
    }};

    const rapidMod = await import('file://{js_dir}/rapid-entry-modal.js');
    const mobileMod = await import('file://{js_dir}/mobile-views.js');
    const stateMod = await import('file://{js_dir}/state.js');

    // Simulate events.js calling addPartToRapidList(PointerEvent, buttonEl)
    const fakePointerEvent = {{ type: 'click', target: {{}}, toString: () => '[object PointerEvent]' }};
    const fakeBtn = {{ tagName: 'BUTTON' }};
    rapidMod.addPartToRapidList(fakePointerEvent, fakeBtn);
    if (inputEl.value !== '') {{
      throw new Error('Expected addPartToRapidList(PointerEvent) to read and clear #rapid-add-part-input');
    }}
    if (resultsEl.innerHTML.includes('PointerEvent') || resultsEl.innerHTML.includes('[object')) {{
      throw new Error('Expected addPartToRapidList(PointerEvent) not to add bogus [object PointerEvent] item');
    }}
    if (!resultsEl.innerHTML.includes('M3 Screws')) {{
      throw new Error('Expected addPartToRapidList(PointerEvent) to add "M3 Screws" from input');
    }}

    // Simulate events.js calling navToTouchCapture(MouseEvent, buttonEl)
    stateMod.state.historyStack = [];
    mobileMod.navToTouchCapture(fakePointerEvent, fakeBtn);
    const lastHist = stateMod.state.historyStack[stateMod.state.historyStack.length - 1];
    if (!lastHist || Number.isNaN(lastHist.roomId) || Number.isNaN(lastHist.unitId) || Number.isNaN(lastHist.drawerId)) {{
      throw new Error('Expected navToTouchCapture(MouseEvent) not to record NaN in historyStack');
    }}
    if (lastHist.roomId !== null || lastHist.unitId !== null || lastHist.drawerId !== null) {{
      throw new Error(`Expected null ids in historyStack, got ${{JSON.stringify(lastHist)}}`);
    }}
    process.exit(0);
    """
    proc = subprocess.run([node_exe, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"Node test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"


def test_regression_accounts_mode_user_lifecycle_and_non_ascii_cookie(client, db_session, monkeypatch):
    from app.core.config import settings
    from app.core.rate_limit import rate_limiter
    from app.models.session import UserRecord

    monkeypatch.setattr(settings, "WIMS_AUTH_MODE", "accounts")
    monkeypatch.setattr(settings, "ALLOW_SELF_REGISTRATION", False)
    monkeypatch.setattr(settings, "WIMS_ACCESS_PIN", None)
    rate_limiter.reset()

    reg = client.post(
        "/api/v1/auth/register",
        json={"username": "alice_admin", "password": "StrongAdminPassword123!"},
    )
    assert reg.status_code == 201
    login = client.post(
        "/api/v1/auth/login",
        json={"username": "alice_admin", "password": "StrongAdminPassword123!"},
    )
    assert login.status_code == 200
    cookie = login.cookies.get("wims_session")
    assert cookie

    # Non-ASCII cookie (Starlette decodes raw Cookie headers as latin-1) must return None/401, never UnicodeEncodeError
    from starlette.datastructures import Headers
    from app.core.security import get_session_identity, is_request_authenticated

    assert get_session_identity("9999999999.\xe9.sig") is None
    raw_headers = Headers(raw=[(b"cookie", b"wims_session=9999999999.\xe9.sig")])
    assert is_request_authenticated(raw_headers, "10.0.0.5") is False

    # Demoting admin to member immediately drops admin privileges on existing cookie
    user = db_session.query(UserRecord).filter(UserRecord.username == "alice_admin").one()
    user.role = "member"
    db_session.commit()

    user_hdr = {"Cookie": f"wims_session={cookie}"}
    assert client.get("/api/v1/system/backups", headers=user_hdr).status_code == 403
    me_demoted = client.get("/api/v1/auth/me", headers=user_hdr)
    assert me_demoted.status_code == 200
    assert me_demoted.json()["role"] == "member"

    # Deactivating user immediately invalidates existing cookie
    user.is_active = False
    db_session.commit()
    assert client.get("/api/v1/items", headers=user_hdr).status_code == 401
    assert client.get("/api/v1/auth/me", headers=user_hdr).status_code == 401

    # Deleting user (cascade deletes auth_sessions) also keeps existing cookie rejected
    user.is_active = True
    db_session.commit()
    assert client.get("/api/v1/items", headers=user_hdr).status_code == 200
    db_session.delete(user)
    db_session.commit()
    assert client.get("/api/v1/items", headers=user_hdr).status_code == 401
    assert client.get("/api/v1/auth/me", headers=user_hdr).status_code == 401

