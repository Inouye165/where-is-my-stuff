# `loadAllData()` Caller Disposition (`PERF-01` — Phase 10 Batch 4)

## Executive Summary
Before Batch 4, `loadAllData()` in `app/static/js/state.js` swept **every item in the database** via `/api/v1/items/page?limit=200` (51 requests / 203 SQL / ~6.46 MB decoded / ~870 ms at 10,000 items). Across `app/static/js/*.js` there were **71 occurrences** of `loadAllData(` (1 definition + 2 internal retry/boot calls in `state.js`, plus 68 call sites across 17 other modules).

Batch 4 resolves `PERF-01` in two complementary layers:
1. **Direct migration of single-item and location-only mutations** to zero-reload incremental state updates (`upsertItemInState`, `removeItemFromState`, `refreshLocationsTree`, `refreshSummary`). Editing, renaming, verifying, updating quantity, changing photo/parts, or deleting a single item now makes **0 extra GET reloads**.
2. **Scoped `loadAllData({ forceFull = false })` default**: All remaining callers (bulk imports, multi-location grid/wizard operations, cross-tab sync, auth unlock, recovery paths) now run `bootstrapInventory()` (**2 requests**: `locations/tree?include_breadcrumbs=false` + `items/summary`) plus **at most 1 scoped refresh** of the currently active view (`ensureSubtreeItemsLoaded`, `ensureItemLoaded`, or `onCatalogRefresh`). Full inventory sweeping only occurs if `forceFull: true` is explicitly passed.

---

## Complete Inventory of All 71 Original Occurrences (18 Files)

| File | Original Count | Classification | Batch 4 Disposition |
|---|---:|---|---|
| `state.js` | 3 | Definition (L720), boot retry button (L685), transient network retry timer (L794) | **Rewritten** to scoped `bootstrapInventory()` + active-view refresh; `forceFull` opt-in retained. |
| `item-storage-modals.js` | 3 | Item create/edit (L332), storage create/edit (L757), storage delete (L783) | **Migrated** to `upsertItemInState()` (0 extra GETs), `refreshLocationsTree()`, and `refreshLocationsTree() + refreshSummary()`. Scoped `loadAllData()` retained only as defensive fallback. |
| `item-detail-view.js` | 13 | Single-item rename (L1860), verify (L1827), delete (L1881), parts save (L1761), main photo (L401), qty error recovery (L1816), plus attachments/photos/PDF (L83, L98, L163, L244, L273, L435, L656) | **5 hot single-item mutations migrated** to `upsertItemInState()` / `removeItemFromState()`; remaining attachment/photo/PDF and error-recovery callers use scoped `loadAllData()` (refreshes only active item + summary). |
| `drawer-view.js` | 10 | Single-item qty adjust (L1208, L1212), single-item remove (L1223), plus bin/photo/batch actions (L181, L230, L244, L420, L1022, L1077, L1128) | **Qty adjust & delete migrated** to `upsertItemInState()` / `removeItemFromState()`; remaining bin/photo/batch callers use scoped `loadAllData()` (refreshes only active drawer subtree). |
| `box-actions.js` | 2 | Convert item to box (L115), move box (L188) | **Move box migrated** to `refreshLocationsTree()`; convert-to-box uses scoped `loadAllData()` (creates new location + updates item). |
| `app.js` | 3 | PIN unlock submit (L971), cross-tab sync (L1124), initial app bootstrap (L1127) | **Scoped bootstrap** (`bootstrapInventory()` + active view; 0 full-inventory sweeps). Sign-out, revoke-all, and `wims:auth-required` additionally invoke `clearInventoryState()`. |
| `unit-view.js` | 6 | Room/container/drawer edits, deletes, moves, photo actions | **Scoped `loadAllData()`** (location tree + summary + active unit subtree only). |
| `compartment-actions.js` | 6 | Grid slot quick-add, rename, upload/scan, PDF attach | **Scoped `loadAllData()`** (location tree + summary + active unit subtree only). |
| `rapid-entry-modal.js` | 5 | Bulk rapid item entry, JSON/PDF/AI import | **Scoped `loadAllData()`** (justified bulk mutation path; refreshes summary + active scope). |
| `mobile-views.js` | 4 | Mobile touch capture & quick edits | **Scoped `loadAllData()`** (refreshes summary + active mobile scope; `state.itemsTotal` used for counts). |
| `item-bundle.js` | 3 | Multi-item photo bundle import | **Scoped `loadAllData()`** (justified multi-item creation path). |
| `document-studio.js` | 3 | Multi-page PDF/scan save & attachment replacement | **Scoped `loadAllData()`** (refreshes active item/drawer + summary). |
| `utility-modals.js` | 3 | Quick photo, delete/merge container helpers | **Scoped `loadAllData()`** (multi-record container changes). |
| `grid-designer.js` | 2 | Grid layout save & cell removal/reassignment | **Scoped `loadAllData()`** (multi-location structural change). |
| `views-shared.js` | 2 | Shared quick-create room & move/edit helpers | **Scoped `loadAllData()`** (refreshes tree + active view). |
| `home-view.js` | 1 | Quick-move container to room (L1008) | **Scoped `loadAllData()`** (tree + summary; Home renders from `itemsTotal` + `getNeedsHomeCounts()` + lazy 6-item `loadRecentItems()`). |
| `label-scan.js` | 1 | Label scan batch commit (L854) | **Scoped `loadAllData()`** (justified bulk AI scan commit). |
| `unit-setup-wizard.js` | 1 | Guided phone unit setup commit (L689) | **Scoped `loadAllData()`** (justified multi-drawer/multi-item creation). |

**Total accounted for:** `3 + 3 + 13 + 10 + 2 + 3 + 6 + 6 + 5 + 4 + 3 + 3 + 3 + 2 + 2 + 1 + 1 + 1 = 71` occurrences across **18** files.

---

## Remaining Notes
- Full-inventory sweeping (`loadAllData({ forceFull: true })`) is preserved strictly as an explicit opt-in escape hatch and is never invoked during normal startup, navigation, search, pagination, or CRUD.
- Bounded LRU scope caching (`MAX_SCOPE_CACHE = 40`, `MAX_STATE_ITEMS_CACHE = 2500`) prevents unbounded memory growth during long browsing sessions.
- Every async helper captures `stateEpoch` and discards stale responses after `clearInventoryState()` (logout, session revocation, or HTTP 401).
