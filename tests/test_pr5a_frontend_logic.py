"""PR 5A frontend verification: #15 blob leaks, #19 API storms/re-renders, #20 UX safety/toast/theme."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "app" / "static"
JS_DIR = STATIC_DIR / "js"
JS_POSIX = JS_DIR.as_posix()
CSS_PATH = STATIC_DIR / "css" / "app.css"

DOM_PRELUDE = """
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
globalThis.BroadcastChannel = undefined;

const revokedUrls = [];
let blobSeq = 0;
globalThis.createdUrls = [];
globalThis.revokedUrls = revokedUrls;
globalThis.URL = {
  createObjectURL: () => {
    const u = `blob:http://localhost:8000/mock-${++blobSeq}`;
    globalThis.createdUrls.push(u);
    return u;
  },
  revokeObjectURL: (u) => {
    revokedUrls.push(u);
  },
};

globalThis.window = {
  location: { host: 'localhost:8000', hash: '#/', origin: 'http://localhost:8000', protocol: 'http:', search: '' },
  addEventListener() {},
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  confirm: () => false,
  innerWidth: 1280,
  innerHeight: 800,
};
Object.defineProperty(globalThis, 'navigator', {
  value: { userAgent: 'Mozilla/5.0 Windows NT 10.0', maxTouchPoints: 0 },
  configurable: true,
});
globalThis.window.navigator = globalThis.navigator;
globalThis.history = { replaceState() {}, pushState() {}, back() {} };

function makeEl(id) {
  const classes = new Set();
  const attrs = {};
  const listeners = {};
  return {
    id,
    tagName: 'DIV',
    value: '',
    textContent: '',
    innerHTML: '',
    open: false,
    hidden: false,
    checked: false,
    disabled: false,
    scrollTop: 0,
    style: { display: '', opacity: '' },
    dataset: {},
    children: [],
    className: '',
    parentElement: null,
    get options() { return this.children; },
    classList: {
      add(...c) { c.forEach(x => classes.add(x)); },
      remove(...c) { c.forEach(x => classes.delete(x)); },
      toggle(c, force) {
        const on = force === undefined ? !classes.has(c) : Boolean(force);
        if (on) classes.add(c); else classes.delete(c);
        return on;
      },
      contains(c) { return classes.has(c); },
    },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return k in attrs ? attrs[k] : null; },
    removeAttribute(k) { delete attrs[k]; },
    appendChild(child) { this.children.push(child); if (child) child.parentElement = this; return child; },
    append(...kids) { kids.forEach(k => this.appendChild(k)); },
    remove() { this._removed = true; },
    addEventListener(type, fn) { (listeners[type] ||= []).push(fn); },
    dispatch(type, ev = {}) { (listeners[type] || []).forEach(fn => fn(ev)); },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    scrollIntoView() {},
    focus() {},
    select() {},
    click() { this._clicked = (this._clicked || 0) + 1; },
  };
}

const elements = {};
globalThis.elements = elements;
globalThis.el = (id) => (elements[id] ||= makeEl(id));
globalThis.document = {
  readyState: 'complete',
  documentElement: { setAttribute() {}, classList: { toggle() {} } },
  activeElement: null,
  getElementById: (id) => globalThis.el(id),
  querySelector: () => null,
  querySelectorAll: () => [],
  addEventListener() {},
  createElement: (tag) => {
    const e = makeEl(tag);
    e.tagName = tag.toUpperCase();
    return e;
  },
};
globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => ({}) });
globalThis.requestAnimationFrame = (cb) => {
  globalThis._rafQueue.push(cb);
  return globalThis._rafQueue.length;
};
globalThis._rafQueue = [];

function assert(cond, msg) { if (!cond) throw new Error(msg); }
"""


def run_node(body: str) -> None:
    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not installed")
    script = (
        DOM_PRELUDE
        + "\n(async () => {\n"
        + body
        + "\nprocess.exit(0);\n})().catch(e => { console.error(e.stack || e); process.exit(1); });\n"
    )
    proc = subprocess.run([node_exe, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=20)
    assert proc.returncode == 0, proc.stderr or proc.stdout


# ---------------------------------------------------------------------------
# #15 — Blob URL lifecycle & force-close hooks
# ---------------------------------------------------------------------------

def test_item_bundle_revokes_blob_on_multi_scan_overwrite_and_force_close():
    run_node(f"""
    globalThis.fetch = async (url) => {{
      const u = String(url);
      if (u.includes('/vision-providers')) {{
        return {{
          ok: true,
          status: 200,
          json: async () => ({{ default_provider: 'local', providers: {{ local: {{ available: true, model: 'test-vl' }} }} }}),
        }};
      }}
      if (u.includes('/items/analyze-bundle')) {{
        return {{
          ok: true,
          status: 200,
          json: async () => ({{
            status: 'success',
            name: 'M3 Bolt',
            saved_images: [{{
              file_path: '/uploads/originals/bolt.jpg',
              thumbnail_path: '/uploads/thumbnails/bolt.webp',
              filename: 'bolt.jpg',
            }}],
          }}),
        }};
      }}
      return {{ ok: true, status: 200, json: async () => ({{}}) }};
    }};

    const dom = await import('file://{JS_POSIX}/dom.js');
    const bundle = await import('file://{JS_POSIX}/item-bundle.js');

    await bundle.openItemBundleModal(null, 'multi');
    bundle.handleBundleFilesSelected({{
      target: {{ files: [new File(['img'], 'a.png', {{ type: 'image/png' }})], value: '' }},
    }});
    const firstBlob = globalThis.createdUrls[0];
    assert(firstBlob && firstBlob.startsWith('blob:'), 'expected blob preview URL to be created');

    await bundle.runItemBundleScan();
    assert(globalThis.revokedUrls.includes(firstBlob), 'runMultiItemScan must revoke prior blob URL before overwriting previewUrl');

    // Stage another blob and force-close the modal
    bundle.handleBundleFilesSelected({{
      target: {{ files: [new File(['img'], 'b.png', {{ type: 'image/png' }})], value: '' }},
    }});
    const secondBlob = globalThis.createdUrls[1];
    assert(secondBlob && !globalThis.revokedUrls.includes(secondBlob), 'second blob should be active before force-close');

    dom.forceCloseModal('item-bundle-modal');
    assert(globalThis.revokedUrls.includes(secondBlob), 'forceCloseModal(item-bundle-modal) must revoke active blob URLs');
    """)


def test_modal_force_close_hooks_revoke_active_blob_urls():
    run_node(f"""
    const dom = await import('file://{JS_POSIX}/dom.js');
    const rapid = await import('file://{JS_POSIX}/rapid-entry-modal.js');
    const itemStorage = await import('file://{JS_POSIX}/item-storage-modals.js');
    const util = await import('file://{JS_POSIX}/utility-modals.js');

    // 1. rapid-entry-modal.js
    rapid.handleRapidPhotoSelected({{
      target: {{ files: [{{ name: 'r.png', type: 'image/png', size: 512 }}] }},
    }});
    const rapidBlob = globalThis.createdUrls[0];
    dom.forceCloseModal('drawer-rapid-entry-modal');
    assert(globalThis.revokedUrls.includes(rapidBlob), 'drawer-rapid-entry-modal force-close must revoke blob URL');

    // 2. item-storage-modals.js (add-item-modal)
    itemStorage.handleItemPhotoPreview({{
      target: {{ files: [{{ name: 'i.png', type: 'image/png', size: 512 }}], dataset: {{}} }},
    }});
    const itemBlob = globalThis.createdUrls[1];
    dom.forceCloseModal('add-item-modal');
    assert(globalThis.revokedUrls.includes(itemBlob), 'add-item-modal force-close must revoke blob URL');

    // 3. utility-modals.js (quick-photo-modal)
    util.handleQuickPhotoSelected({{
      target: {{ files: [{{ name: 'q.png', type: 'image/png', size: 512 }}] }},
    }});
    const quickBlob = globalThis.createdUrls[2];
    dom.forceCloseModal('quick-photo-modal');
    assert(globalThis.revokedUrls.includes(quickBlob), 'quick-photo-modal force-close must revoke blob URL');
    """)


def test_mobile_unit_setup_revokes_uploaded_blobs_and_cleans_up_on_pagehide():
    src = (JS_DIR / "mobile-unit-setup.js").read_text(encoding="utf-8")
    assert "sanitizePhotoUrl(saved?.thumbnail_path || saved?.photo_path || '')" in src
    assert re.search(r"if\s*\(\s*oldBlobUrl\s*&&\s*\(serverUrl\s*\|\|\s*shotEntry\.deleted\)\s*\)\s*\{\s*try\s*\{\s*URL\.revokeObjectURL\(oldBlobUrl\)", src)
    assert "function revokeAllSetupBlobUrls()" in src
    assert re.search(r"addEventListener\('pagehide',[\s\S]*?stopLiveCamera\(\);[\s\S]*?revokeAllSetupBlobUrls\(\);", src)


# ---------------------------------------------------------------------------
# #19 — API storms, local sub-container updates, debounce, rAF coalescing, lazy imgs
# ---------------------------------------------------------------------------

def test_item_detail_pdf_and_parts_toggles_update_locally_with_zero_fetches():
    run_node(f"""
    const fetchCalls = [];
    globalThis.fetch = async (url, opts = {{}}) => {{
      fetchCalls.push({{ url: String(url), method: opts.method || 'GET' }});
      return {{ ok: true, status: 200, json: async () => ({{ id: 42, audit_logs: [] }}) }};
    }};

    const stateMod = await import('file://{JS_POSIX}/state.js');
    const detail = await import('file://{JS_POSIX}/item-detail-view.js');

    stateMod.state.locationMap.set(10, {{
      id: 10,
      name: 'Bin 10',
      location_type: 'bin',
      photos: [
        {{ id: 1, photo_path: '/uploads/originals/p1.jpg', thumbnail_path: '/uploads/thumbnails/p1.webp' }},
        {{ id: 2, photo_path: '/uploads/originals/p2.jpg', thumbnail_path: '/uploads/thumbnails/p2.webp' }},
      ],
      children: [],
    }});
    stateMod.state.items = [{{
      id: 42,
      name: 'Power Supply',
      location_id: 10,
      item_photo: '/uploads/originals/p1.jpg',
      quantity: 1,
      unit: 'pcs',
      description: 'Parts List:\\n• 2x Cable [C1]',
    }}];

    // Mount workspace and local sub-containers so local refresh path runs
    detail.renderItemView(42);
    const initialWorkspace = el('app-workspace').innerHTML;
    el('app-workspace').innerHTML = 'SENTINEL_FULL_RENDER';
    el('item-saved-photos-section-42').innerHTML = '';
    el('item-parts-container-42').innerHTML = '';
    el('item-parts-chip-slot-42').innerHTML = '';
    el('item-part-quick-add-42').value = '3x Fuse';
    fetchCalls.length = 0;

    detail.toggleItemPdfSelectMode(42, true);
    detail.toggleItemPdfPhotoSelection(42, '/uploads/originals/p1.jpg', true);
    detail.selectAllItemPdfPhotos(42, true);
    detail.selectAllItemPdfPhotos(42, false);
    detail.toggleItemPartsEditor(42, true);
    detail.addItemPartToEditor(42);
    detail.removeItemPartFromEditor(42, 0);
    detail.toggleItemPartsEditor(42, false);

    assert(fetchCalls.length === 0, `Expected 0 network calls during local toggles, got ${{JSON.stringify(fetchCalls)}}`);
    assert(el('app-workspace').innerHTML === 'SENTINEL_FULL_RENDER', 'Local toggles must not re-render full #app-workspace');
    assert(el('item-saved-photos-section-42').innerHTML.includes('item-pdf-title-42'), 'PDF section should have updated locally');
    assert(el('item-parts-container-42').innerHTML.includes('Parts in Container'), 'Parts container should have updated locally');
    assert(initialWorkspace.includes('item-saved-photos-section-42'), 'renderItemView must emit #item-saved-photos-section-42');
    assert(initialWorkspace.includes('item-parts-container-42'), 'renderItemView must emit #item-parts-container-42');
    """)


def test_no_duplicate_load_item_attachments_and_delete_navigates_before_reload():
    src = (JS_DIR / "item-detail-view.js").read_text(encoding="utf-8")
    assert not re.search(r"loadAllData\(\);\s*(?:await\s+)?loadItemAttachmentsIntoView\(", src)
    assert not re.search(r"loadItemAttachmentsIntoView\([^)]*\);\s*(?:await\s+)?loadAllData\(\);", src)

    run_node(f"""
    const order = [];
    globalThis.window.confirm = () => true;
    globalThis.history.back = () => order.push('back');
    globalThis.fetch = async (url, opts = {{}}) => {{
      const u = String(url);
      const m = (opts.method || 'GET').toUpperCase();
      if (m === 'DELETE' && u.endsWith('/api/v1/items/99')) {{
        order.push('delete');
        return {{ ok: true, status: 204, json: async () => ({{}}) }};
      }}
      if (u.includes('/items/page') || u.includes('/locations/tree')) {{
        order.push('loadAllData');
        return {{ ok: true, status: 200, json: async () => (u.includes('/items/page') ? {{ items: [], total: 0, has_more: false }} : []) }};
      }}
      return {{ ok: true, status: 200, json: async () => ({{}}) }};
    }};

    const stateMod = await import('file://{JS_POSIX}/state.js');
    const detail = await import('file://{JS_POSIX}/item-detail-view.js');
    stateMod.state.items = [{{ id: 99, name: 'Old Cord', location_id: null, quantity: 1 }}];
    stateMod.state.historyStack = [
      {{ tab: 'places', view: 'home' }},
      {{ tab: 'places', view: 'item', locationId: 99 }},
    ];

    await detail.deleteItemFromView(99);
    const backIdx = order.indexOf('back');
    const loadIdx = order.indexOf('loadAllData');
    assert(backIdx !== -1 && loadIdx !== -1, `Expected back and loadAllData in order, got ${{JSON.stringify(order)}}`);
    assert(backIdx < loadIdx, `Expected navigation back before loadAllData, got ${{JSON.stringify(order)}}`);
    """)


def test_print_qr_base_change_is_debounced_300ms():
    run_node(f"""
    const util = await import('file://{JS_POSIX}/utility-modals.js');
    const stateMod = await import('file://{JS_POSIX}/state.js');
    stateMod.state.locationMap.set(1, {{ id: 1, name: 'Bin 1', full_path: 'Bin 1', location_type: 'bin' }});
    await util.openPrintQrModal(1);

    const sheet = el('print-qr-sheet-body');
    let writes = 0;
    let currentHtml = sheet.innerHTML;
    Object.defineProperty(sheet, 'innerHTML', {{
      get: () => currentHtml,
      set: (v) => {{ writes += 1; currentHtml = v; }},
    }});

    el('print-qr-base-input').value = 'http://192.168.1.10:8000';
    util.handlePrintQrBaseChange();
    el('print-qr-base-input').value = 'http://192.168.1.101:8000';
    util.handlePrintQrBaseChange();
    el('print-qr-base-input').value = 'http://192.168.1.102:8000';
    util.handlePrintQrBaseChange();

    assert(writes === 0, `Expected 0 immediate QR sheet renders, got ${{writes}}`);
    await new Promise(r => setTimeout(r, 380));
    assert(writes === 1, `Expected exactly 1 debounced QR sheet render after 300ms, got ${{writes}}`);
    assert(currentHtml.includes('192.168.1.102'), 'Debounced render should use latest base URL');
    """)


def test_drawer_grid_batches_carousel_sync_into_single_raf():
    run_node(f"""
    const stateMod = await import('file://{JS_POSIX}/state.js');
    const unitView = await import('file://{JS_POSIX}/unit-view.js');
    const drawerView = await import('file://{JS_POSIX}/drawer-view.js');

    const bins = Array.from({{ length: 10 }}, (_, i) => ({{
      id: 100 + i,
      name: `Box ${{i + 1}}`,
      location_type: 'box',
      parent_id: 50,
      children: [],
      photos: [],
    }}));
    stateMod.state.locationMap.set(50, {{
      id: 50,
      name: 'Office',
      location_type: 'room',
      children: bins,
    }});
    bins.forEach(b => stateMod.state.locationMap.set(b.id, b));

    globalThis._rafQueue.length = 0;
    bins.forEach(b => drawerView.renderDrawerCard(b));
    assert(globalThis._rafQueue.length === 0, `renderDrawerCard must not schedule per-card rAF, got ${{globalThis._rafQueue.length}}`);

    unitView.renderRoomView(50);
    assert(globalThis._rafQueue.length === 1, `Expected exactly 1 rAF scheduled after rendering room with 10 boxes, got ${{globalThis._rafQueue.length}}`);
    """)


def test_non_hero_img_templates_use_lazy_loading():
    checks = {
        "drawer-view.js": ['class="subbox-expand-thumb"', 'drawer.name)} sits"'],
        "item-detail-view.js": ['class="item-attachment-thumb"'],
        "mobile-views.js": ['class="m-cab-mini-thumb"', 'drawer.name)} sits"'],
        "utility-modals.js": ['class="group-box-item-thumb"', 'p.thumb'],
        "rapid-entry-modal.js": ['class="ai-editable-thumb"'],
        "item-bundle.js": ['class="bundle-multi-item-thumb"'],
        "mobile-unit-setup.js": ['drawer.name)} photo"'],
    }
    for filename, markers in checks.items():
        content = (JS_DIR / filename).read_text(encoding="utf-8")
        for marker in markers:
            for m in re.finditer(r"<img\b[^>]*>", content):
                tag = m.group(0)
                if marker in tag:
                    assert 'loading="lazy"' in tag, f"Missing loading=\"lazy\" on {filename}: {tag}"


# ---------------------------------------------------------------------------
# #20 — Unsaved guard, toast info/error, PIN modal tokens, delete confirmations
# ---------------------------------------------------------------------------

def test_unsaved_guard_tracks_bundle_modal_and_uses_modal_bottom():
    src = (JS_DIR / "unsaved-guard.js").read_text(encoding="utf-8")
    assert ".modal-footer" not in src
    assert ".modal-bottom .btn-primary" in src

    run_node(f"""
    const guard = await import('file://{JS_POSIX}/unsaved-guard.js');

    const bundleModal = el('item-bundle-modal');
    bundleModal.classList.add('open');
    bundleModal.dataset.dirty = 'true';
    assert(guard.hasAnyUnsavedChanges() === true, 'item-bundle-modal must be tracked by hasAnyUnsavedChanges()');

    // Mock save button lookup using .modal-bottom .btn-primary
    let hiddenClicks = 0;
    let visibleClicks = 0;
    const hiddenBtn = {{ style: {{ display: 'none' }}, hidden: false, click() {{ hiddenClicks += 1; }} }};
    const visibleBtn = {{ style: {{ display: '' }}, hidden: false, click() {{ visibleClicks += 1; }} }};
    bundleModal.querySelector = (sel) => (sel === '.modal-bottom .btn-primary' ? visibleBtn : null);
    bundleModal.querySelectorAll = (sel) => (sel === '.modal-bottom .btn-primary' ? [hiddenBtn, visibleBtn] : []);

    const promptPromise = guard.guardModalClose('item-bundle-modal', () => {{}});
    guard.resolveUnsavedPrompt('save');
    await promptPromise;
    assert(hiddenClicks === 0 && visibleClicks === 1, 'Expected visible .modal-bottom .btn-primary button to be clicked on Save');
    """)


def test_toast_info_style_and_error_toast_dismiss_and_duration():
    css = CSS_PATH.read_text(encoding="utf-8")
    assert re.search(r"\.toast-info\s*\{[^}]*border-left-color:\s*var\(--accent-primary\)", css)

    run_node(f"""
    const dom = await import('file://{JS_POSIX}/dom.js');
    const shelf = el('toast-shelf');

    const delays = [];
    const origSetTimeout = globalThis.setTimeout;
    globalThis.setTimeout = (fn, ms) => {{
      delays.push(ms);
      return origSetTimeout(() => {{}}, 0);
    }};

    dom.showToast('Heads up', 'info');
    const infoToast = shelf.children[0];
    assert(infoToast.className.includes('toast-info'), `Expected toast-info class, got ${{infoToast.className}}`);
    assert(!infoToast.className.includes('toast-success'), 'info toast must not use toast-success');

    dom.showToast('Something failed', 'error');
    const errToast = shelf.children[1];
    assert(errToast.className.includes('toast-error'), `Expected toast-error class, got ${{errToast.className}}`);
    assert(delays[1] >= 6000, `Error toast duration must be >= 6000ms, got ${{delays[1]}}`);
    const dismissBtn = errToast.children.find(c => String(c.className || '').includes('toast-dismiss-btn'));
    assert(dismissBtn, 'Error toast must include a dismiss button (.toast-dismiss-btn)');
    dismissBtn.dispatch('click');
    assert(errToast.style.opacity === '0', 'Clicking dismiss button must dismiss the error toast');

    globalThis.setTimeout = origSetTimeout;
    """)


def test_pin_unlock_modal_uses_valid_theme_tokens():
    app_js = (JS_DIR / "app.js").read_text(encoding="utf-8")
    css = CSS_PATH.read_text(encoding="utf-8")

    assert "--surface-1" not in app_js and "--surface-1" not in css
    assert "--text-1" not in app_js and "--text-1" not in css
    assert "--surface-card" in app_js
    assert "--text-primary" in app_js
    assert "--surface-input" in app_js


def test_photo_and_attachment_delete_handlers_require_confirm_action():
    run_node(f"""
    const mutatingCalls = [];
    globalThis.window.confirm = () => false;
    globalThis.document.getElementById = (id) => (id === 'app-confirm-modal' ? null : globalThis.el(id));
    globalThis.fetch = async (url, opts = {{}}) => {{
      const m = (opts.method || 'GET').toUpperCase();
      if (m === 'DELETE' || m === 'PATCH') {{
        mutatingCalls.push({{ method: m, url: String(url) }});
      }}
      return {{ ok: true, status: 200, json: async () => ({{}}) }};
    }};

    const stateMod = await import('file://{JS_POSIX}/state.js');
    const detail = await import('file://{JS_POSIX}/item-detail-view.js');
    const unitView = await import('file://{JS_POSIX}/unit-view.js');
    const drawerView = await import('file://{JS_POSIX}/drawer-view.js');
    const mobileViews = await import('file://{JS_POSIX}/mobile-views.js');

    stateMod.state.locationMap.set(5, {{
      id: 5,
      name: 'Bin 5',
      location_type: 'container',
      container_photo: '/uploads/originals/c.jpg',
      photos: [{{ id: 77, photo_path: '/uploads/originals/d.jpg', thumbnail_path: '/uploads/thumbnails/d.webp' }}],
      children: [],
    }});

    await detail.deleteItemAttachment(1, 2);
    unitView.openUnitPhotoViewer(5);
    await unitView.unitViewerRemovePhoto();
    await drawerView.deleteDrawerPhoto(5, 77);
    drawerView.openOverallPhotoViewer(5, 0);
    await drawerView.overallViewerRemovePhoto();
    await mobileViews.deleteTouchDrawerPhoto(5, 77);

    assert(mutatingCalls.length === 0, `Expected 0 DELETE/PATCH calls when confirmAction cancelled, got ${{JSON.stringify(mutatingCalls)}}`);
    """)
