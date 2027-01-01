"""Phase 10 Batch 4 PERF-01 & PERF-05: Node 22 behavioral tests for scoped state & catalog pagination."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run_node_esm(script: str) -> dict:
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


def test_perf01_scoped_bootstrap_incremental_counts_and_coalescing():
    script = r"""
const calls = [];
let resolveSubtree;
let subtreeGate = new Promise((r) => { resolveSubtree = r; });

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
  createElement: () => ({
    style: {},
    classList: { add() {}, remove() {}, toggle() {} },
    setAttribute() {},
    removeAttribute() {},
    append() {},
    appendChild() {},
    addEventListener() {},
    querySelector: () => null,
  }),
};
globalThis.localStorage = { getItem: () => null, setItem: () => {} };
globalThis.fetch = async (url) => {
  calls.push(String(url));
  if (url.startsWith('/api/v1/locations/tree')) {
    return new Response(JSON.stringify([
      {
        id: 1, name: 'Lab', location_type: 'room', parent_id: null,
        item_count: 1, total_item_count: 3,
        children: [
          { id: 2, name: 'Drawer A', location_type: 'drawer', parent_id: 1, item_count: 2, total_item_count: 2, children: [] }
        ]
      }
    ]), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }
  if (url === '/api/v1/items/summary') {
    return new Response(JSON.stringify({
      total_items: 10000,
      categories: [{ name: 'Resistors', count: 500 }, { name: 'ICs', count: 200 }]
    }), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }
  if (url.startsWith('/api/v1/items/page?location_id=2')) {
    await subtreeGate;
    return new Response(JSON.stringify({
      items: [{ id: 10, name: '10k resistor', location_id: 2, category: 'Resistors' }],
      total: null, next_cursor: null, has_more: false
    }), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }
  if (url.startsWith('/api/v1/items/page?location_id=')) {
    const m = url.match(/location_id=(\d+)/);
    const lid = Number(m[1]);
    return new Response(JSON.stringify({
      items: [{ id: 1000 + lid, name: `Item ${lid}`, location_id: lid, category: 'ICs' }],
      total: null, next_cursor: null, has_more: false
    }), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }
  throw new Error('Unexpected fetch: ' + url);
};

const mod = await import('./app/static/js/state.js');
const {
  state, bootstrapInventory, loadAllData, ensureSubtreeItemsLoaded,
  upsertItemInState, removeItemFromState, clearInventoryState
} = mod;

// 1) Initial loadAllData() on Home uses ONLY 2 requests (no full /items/page sweep!)
await loadAllData();
const afterBootCalls = [...calls];
const afterBootTotal = state.itemsTotal;
const afterBootItemsLen = state.items.length;

// 2) Coalesce two concurrent subtree loads for the same location into ONE request
const p1 = ensureSubtreeItemsLoaded(2);
const p2 = ensureSubtreeItemsLoaded(2);
resolveSubtree();
await Promise.all([p1, p2]);
const loc2Fetches = calls.filter((u) => u.startsWith('/api/v1/items/page?location_id=2')).length;

// 3) Incremental upsert / move / remove updates counts without extra GETs
const beforeCrudCalls = calls.length;
upsertItemInState({ id: 99, name: 'ESP32-S3', location_id: 2, category: 'ICs' }, { isNew: true });
const totalAfterAdd = state.itemsTotal;
const drawerTotalAfterAdd = state.locationMap.get(2).total_item_count;
const labTotalAfterAdd = state.locationMap.get(1).total_item_count;

upsertItemInState({ id: 99, name: 'ESP32-S3', location_id: 1, category: 'Microcontrollers' }, { oldLocationId: 2, oldCategory: 'ICs', isNew: false });
const drawerTotalAfterMove = state.locationMap.get(2).total_item_count;
const labDirectAfterMove = state.locationMap.get(1).item_count;

removeItemFromState(99, { locationId: 1, category: 'Microcontrollers' });
const totalAfterRemove = state.itemsTotal;
const afterCrudCalls = calls.length;

// 4) Stale response discarded after clearInventoryState() bumps epoch
let releaseStale;
subtreeGate = new Promise((r) => { releaseStale = r; });
const staleReq = ensureSubtreeItemsLoaded(2, { force: true });
clearInventoryState();
releaseStale();
await staleReq;
const itemsAfterClear = state.items.length;
const totalAfterClear = state.itemsTotal;

console.log(JSON.stringify({
  afterBootCalls,
  afterBootTotal,
  afterBootItemsLen,
  loc2Fetches,
  totalAfterAdd,
  drawerTotalAfterAdd,
  labTotalAfterAdd,
  drawerTotalAfterMove,
  labDirectAfterMove,
  totalAfterRemove,
  crudExtraFetches: afterCrudCalls - beforeCrudCalls,
  itemsAfterClear,
  totalAfterClear,
}));
"""
    res = _run_node_esm(script)
    assert len(res["afterBootCalls"]) == 2
    assert "/api/v1/locations/tree?include_breadcrumbs=false" in res["afterBootCalls"]
    assert "/api/v1/items/summary" in res["afterBootCalls"]
    assert res["afterBootTotal"] == 10000
    assert res["afterBootItemsLen"] == 0
    assert res["loc2Fetches"] == 1
    assert res["totalAfterAdd"] == 10001
    assert res["drawerTotalAfterAdd"] == 3
    assert res["labTotalAfterAdd"] == 4
    assert res["drawerTotalAfterMove"] == 2
    assert res["labDirectAfterMove"] == 2
    assert res["totalAfterRemove"] == 10000
    assert res["crudExtraFetches"] == 0
    assert res["itemsAfterClear"] == 0
    assert res["totalAfterClear"] == 0


def test_perf05_catalog_cursor_stack_and_stale_response_rejection():
    script = r"""
const resolvers = [];
let fetchCount = 0;

globalThis.window = {
  location: { hash: '#/items', host: 'localhost:8000', pathname: '/' },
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
globalThis.fetch = (url, opts) => {
  fetchCount += 1;
  const idx = fetchCount;
  return new Promise((resolve, reject) => {
    if (opts?.signal) {
      opts.signal.addEventListener('abort', () => {
        const err = new Error('aborted');
        err.name = 'AbortError';
        reject(err);
      });
    }
    resolvers.push({ idx, url: String(url), resolve });
  });
};

const { state } = await import('./app/static/js/state.js');
const { fetchCatalogPage } = await import('./app/static/js/catalog-view.js');

// Fire two overlapping requests: req1 (old) and req2 (newer)
state.itemsSearchQuery = 'old';
const p1 = fetchCatalogPage({ reset: true });
state.itemsSearchQuery = 'new';
const p2 = fetchCatalogPage({ reset: true });

// Resolve req2 FIRST with newer results
resolvers[1].resolve(new Response(JSON.stringify({
  items: [{ id: 2, name: 'New Match', location_id: null }],
  total: 1, next_cursor: 'CUR_PAGE_2', has_more: true
}), { status: 200, headers: { 'Content-Type': 'application/json' } }));
await p2;

// Now attempt to resolve req1 (if not aborted, sequence guard still ignores it)
try {
  resolvers[0].resolve(new Response(JSON.stringify({
    items: [{ id: 1, name: 'Stale Old Match', location_id: null }],
    total: 1, next_cursor: null, has_more: false
  }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
} catch {}
await p1;

console.log(JSON.stringify({
  resultNames: state.catalogPage.items.map((it) => it.name),
  hasMore: state.catalogPage.hasMore,
  nextCursor: state.catalogPage.nextCursor,
  error: state.catalogPage.error,
}));
"""
    res = _run_node_esm(script)
    assert res["resultNames"] == ["New Match"]
    assert res["hasMore"] is True
    assert res["nextCursor"] == "CUR_PAGE_2"
    assert res["error"] == ""
