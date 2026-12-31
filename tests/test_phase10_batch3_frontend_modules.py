"""Phase 10 Batch 3 TEST-03: direct Node smoke execution for the 8 previously unexecuted JS modules."""
from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

JS_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "js"

PREVIOUSLY_UNEXECUTED = (
    "photo-compress.js",
    "theme-init.js",
    "icons.js",
    "capture-page.js",
    "label-capture-page.js",
    "mobile-unit-setup.js",
    "document-studio.js",
    "unit-setup-wizard.js",
)


def _node() -> str:
    exe = shutil.which("node")
    if not exe:
        pytest.skip("node not installed")
    return exe


def test_test03_photo_compress_theme_init_and_icons_in_node():
    node = _node()
    script = f"""
import assert from 'node:assert/strict';

const store = new Map();
const docEl = {{
  attrs: {{}},
  setAttribute(k, v) {{ this.attrs[k] = v; }},
  getAttribute(k) {{ return this.attrs[k]; }},
}};
globalThis.localStorage = {{
  getItem: (k) => store.has(k) ? store.get(k) : null,
  setItem: (k, v) => store.set(k, String(v)),
}};
globalThis.document = {{
  documentElement: docEl,
  querySelectorAll: () => [],
  createElement: () => ({{ getContext: () => null, width: 0, height: 0 }}),
}};
globalThis.window = {{ matchMedia: () => ({{ matches: true }}) }};
globalThis.Image = class {{
  set src(_v) {{ queueMicrotask(() => this.onerror && this.onerror(new Error('no-img'))); }}
}};

await import({(JS_DIR / 'theme-init.js').as_uri()!r});
assert.equal(docEl.attrs['data-theme'], 'dark');

const iconsMod = await import({(JS_DIR / 'icons.js').as_uri()!r});
assert.equal(typeof iconsMod.lucideIcon, 'function');
const svg = iconsMod.lucideIcon('box');
assert.ok(typeof svg === 'string' && svg.includes('<svg'));

const compMod = await import({(JS_DIR / 'photo-compress.js').as_uri()!r});
assert.equal(typeof compMod.compressImageFile, 'function');
const nonImg = new File([new Uint8Array([1, 2, 3])], 'note.txt', {{ type: 'text/plain' }});
const out = await compMod.compressImageFile(nonImg);
assert.equal(out, nonImg, 'Non-image file must pass through untouched');
console.log('OK_CORE_3');
process.exit(0);
"""
    proc = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    assert "OK_CORE_3" in proc.stdout


@pytest.mark.parametrize(
    "filename",
    [
        "capture-page.js",
        "label-capture-page.js",
        "mobile-unit-setup.js",
        "document-studio.js",
        "unit-setup-wizard.js",
    ],
)
def test_test03_standalone_and_wizard_js_modules_load_cleanly_in_node(filename: str):
    node = _node()
    target_uri = (JS_DIR / filename).as_uri()
    script = f"""
const noop = () => {{}};
function makeEl(id = '') {{
  return {{
    id,
    value: '',
    textContent: '',
    innerHTML: '',
    style: {{ setProperty: noop, removeProperty: noop }},
    dataset: {{}},
    className: '',
    classList: {{ add: noop, remove: noop, toggle: noop, contains: () => false }},
    setAttribute: noop,
    getAttribute: () => null,
    removeAttribute: noop,
    addEventListener: noop,
    removeEventListener: noop,
    appendChild: noop,
    querySelector: () => null,
    querySelectorAll: () => [],
    closest: () => null,
    focus: noop,
    click: noop,
    select: noop,
    getBoundingClientRect: () => ({{ left: 0, top: 0, width: 100, height: 100, right: 100, bottom: 100 }}),
  }};
}}
const elMap = new Map();
const doc = {{
  documentElement: makeEl('html'),
  body: makeEl('body'),
  head: makeEl('head'),
  activeElement: null,
  readyState: 'loading',
  getElementById: (id) => {{ if (!elMap.has(id)) elMap.set(id, makeEl(id)); return elMap.get(id); }},
  querySelector: () => makeEl('qs'),
  querySelectorAll: () => [],
  createElement: (tag) => makeEl(tag),
  createElementNS: (_ns, tag) => makeEl(tag),
  createDocumentFragment: () => ({{ appendChild: noop }}),
  addEventListener: noop,
  removeEventListener: noop,
}};
globalThis.document = doc;
globalThis.window = globalThis;
globalThis.location = {{ origin: 'http://localhost:8000', href: 'http://localhost:8000/', pathname: '/', search: '', hash: '' }};
Object.defineProperty(globalThis, 'navigator', {{ value: {{ onLine: true, serviceWorker: {{ register: async () => ({{}}), addEventListener: noop }}, clipboard: {{ writeText: async () => {{}} }} }}, configurable: true }});
globalThis.localStorage = {{ getItem: () => null, setItem: noop, removeItem: noop }};
globalThis.sessionStorage = {{ getItem: () => null, setItem: noop, removeItem: noop }};
globalThis.matchMedia = () => ({{ matches: false, addEventListener: noop }});
globalThis.addEventListener = noop;
globalThis.removeEventListener = noop;
globalThis.history = {{ replaceState: noop, pushState: noop }};
globalThis.URL = globalThis.URL;
globalThis.URL.createObjectURL = () => 'blob:mock';
globalThis.URL.revokeObjectURL = noop;
globalThis.requestAnimationFrame = (cb) => setTimeout(cb, 0);
globalThis.cancelAnimationFrame = noop;
globalThis.fetch = async () => ({{ ok: true, status: 200, headers: new Headers({{'content-type': 'application/json'}}), json: async () => ({{}}), text: async () => '{{}}' }});

const mod = await import({target_uri!r});
if (!mod) throw new Error('module failed to load');
console.log('LOADED:' + {filename!r});
process.exit(0);
"""
    proc = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"{filename} failed to load:\nstderr={proc.stderr}\nstdout={proc.stdout}"
    assert f"LOADED:{filename}" in proc.stdout
