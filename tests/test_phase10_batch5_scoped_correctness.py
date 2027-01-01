"""Phase 10 Batch 5: Node 22 behavioral tests for scoped state.items correctness."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run_node(script: str) -> dict:
    wrapped = "globalThis.BroadcastChannel = undefined;\n" + script + "\nprocess.exit(0);\n"
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", wrapped],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"Node test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_batch5_delete_container_uses_tree_counts_not_partial_state_items():
    script = r"""
let confirmedMsg = '';
globalThis.window = {
  location: { hash: '#/', host: 'localhost:8000', pathname: '/' },
  addEventListener: () => {},
  dispatchEvent: () => {},
  matchMedia: () => ({ matches: false }),
};
globalThis.document = {
  hidden: false,
  getElementById: (id) => {
    if (id === 'app-confirm-modal') {
      return {
        classList: { add() {}, remove() {}, contains() { return false; } },
        querySelector: () => null,
      };
    }
    return null;
  },
  querySelectorAll: () => [],
};
globalThis.localStorage = { getItem: () => null, setItem: () => {} };
globalThis.fetch = async () => new Response('{}', { status: 200 });

const stateMod = await import('./app/static/js/state.js');
const domMod = await import('./app/static/js/dom.js');
const unitMod = await import('./app/static/js/unit-view.js');

// Populate a nested container tree with 42 items reported by the server, while state.items = []
stateMod.state.locations = [
  {
    id: 1, name: 'Garage', location_type: 'room', parent_id: null, item_count: 0, total_item_count: 42,
    children: [
      {
        id: 10, name: 'Tall Cabinet', location_type: 'container', parent_id: 1, item_count: 0, total_item_count: 42,
        children: [
          {
            id: 11, name: 'Drawer 1', location_type: 'drawer', parent_id: 10, item_count: 0, total_item_count: 42,
            children: [
              { id: 12, name: 'Sub Box', location_type: 'box', parent_id: 11, item_count: 42, total_item_count: 42, children: [] }
            ]
          }
        ]
      }
    ]
  }
];
stateMod.state.items = [];
stateMod.indexLocations();

// Intercept confirm modal creation/text via confirmAction test stub by checking rendered HTML / msg
const origConfirm = domMod.confirmAction;
// Directly inspect confirmAction message by invoking deleteContainerFromMenu with a fake #app-confirm-msg
const msgEl = { textContent: '' };
const titleEl = { textContent: '' };
const okBtn = { textContent: '' };
const modalEl = {
  classList: {
    _s: new Set(),
    add(k) { this._s.add(k); },
    remove(k) { this._s.delete(k); },
    contains(k) { return this._s.has(k); },
  },
  querySelector: () => null,
};
globalThis.document.getElementById = (id) => {
  if (id === 'app-confirm-modal') return modalEl;
  if (id === 'app-confirm-msg') return msgEl;
  if (id === 'app-confirm-title') return titleEl;
  if (id === 'app-confirm-ok-btn') return okBtn;
  return null;
};

const p = unitMod.deleteContainerFromMenu(10);
confirmedMsg = msgEl.textContent;
domMod.resolveConfirmModal(false);
await p;

console.log(JSON.stringify({ confirmedMsg, origType: typeof origConfirm }));
"""
    res = _run_node(script)
    assert "42 items" in res["confirmedMsg"], res["confirmedMsg"]
    assert "1 drawer" in res["confirmedMsg"], res["confirmedMsg"]
    assert "1 nested box" in res["confirmedMsg"], res["confirmedMsg"]


def test_batch5_quick_add_fetches_uncached_bin_before_duplicate_check():
    script = r"""
const calls = [];
globalThis.window = {
  location: { hash: '#/', host: 'localhost:8000', pathname: '/' },
  addEventListener: () => {},
  dispatchEvent: () => {},
  matchMedia: () => ({ matches: false }),
};
globalThis.document = {
  hidden: false,
  getElementById: () => null,
  querySelectorAll: () => [],
};
globalThis.localStorage = { getItem: () => null, setItem: () => {} };
globalThis.fetch = async (url, opts) => {
  const u = String(url);
  calls.push(`${opts?.method || 'GET'} ${u}`);
  if (u.startsWith('/api/v1/items/page?location_id=77')) {
    return new Response(JSON.stringify({
      items: [{ id: 500, name: 'ESP32-S3 DevKit', serial_or_part_number: 'ESP32-S3', location_id: 77 }],
      total: null, next_cursor: null, has_more: false
    }), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }
  if (u === '/api/v1/locations/tree?include_breadcrumbs=false') {
    return new Response('[]', { status: 200, headers: { 'Content-Type': 'application/json' } });
  }
  if (u === '/api/v1/items/summary') {
    return new Response(JSON.stringify({ total_items: 1, categories: [] }), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }
  throw new Error('Unexpected fetch: ' + u);
};

const stateMod = await import('./app/static/js/state.js');
const compMod = await import('./app/static/js/compartment-actions.js');
stateMod.state.locations = [{ id: 77, name: 'Bin 77', location_type: 'bin', parent_id: null, item_count: 1, total_item_count: 1, children: [] }];
stateMod.state.items = [];
stateMod.indexLocations();

// Submit JSON containing a duplicate of the uncached item in Bin 77
const payload = JSON.stringify({ items: [{ name: 'ESP32-S3 DevKit', part_number: 'ESP32-S3', quantity: 1 }] });
await compMod.quickAddItemsToCompartment(77, payload);

const fetchedScope = calls.some((c) => c.startsWith('GET /api/v1/items/page?location_id=77'));
const postedDup = calls.some((c) => c.startsWith('POST /api/v1/items'));
console.log(JSON.stringify({ fetchedScope, postedDup, calls }));
"""
    res = _run_node(script)
    assert res["fetchedScope"] is True, res["calls"]
    assert res["postedDup"] is False, res["calls"]
