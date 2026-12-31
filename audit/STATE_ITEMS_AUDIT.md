# `state.items` Dependency Audit (Phase 10 – Batch 5)

Following Batch 4's scoped bootstrap (`bootstrapInventory()` leaves `state.items = []` until a view requests a scope), every remaining reader of `state.items` across `app/static/js/*.js` was audited to prevent underreported counts, missed duplicates, or false empty states.

| Module | Usage | Batch 5 Disposition |
|---|---|---|
| `state.js` | Cache store, `getSubtreeItems()`, `getUnassignedLooseItems()`, `upsertItemInState()`, `removeItemFromState()`, `updateNavStateAndCounts()` | **Authoritative cache layer** (`state.itemsTotal` used for global totals; `MAX_STATE_ITEMS_CACHE = 2500` prunes `_loadedScopes` on eviction). |
| `catalog-view.js` | Uses `state.catalogPage.items` + `state.itemsTotal` (fallback `state.items.length`) | **Safe** — server-paginated, never assumes `state.items` holds the whole catalog. |
| `home-view.js` | `state.itemsTotal`, `getNeedsHomeCounts()`, `state.recentItems` | **Fixed (Batch 5)** — `renderNeedsHomeView()` and `quickMoveContainerToRoom()` now use `getNeedsHomeCounts()` instead of `getUnassignedLooseItems().length === 0`. |
| `unit-view.js` | `deleteContainerFromMenu()` (`affectedItems`), room/unit direct item lists | **Fixed (Batch 5)** — walks `state.locationMap.values()` for nested children and reads authoritative `unit.total_item_count` instead of `state.items.filter(...)`. Room/unit renderers trigger `ensureSubtreeItemsLoaded()` via `router.js`. |
| `grid-designer.js` | `saveGridDesigner()` (`movedItems` warning) | **Fixed (Batch 5)** — sums `loc.total_item_count` across removed compartments (fallback `state.items` only if count missing). |
| `utility-modals.js` | `openGroupIntoBoxModal()` loose-items checklist | **Fixed (Batch 5)** — triggers `ensureSubtreeItemsLoaded(parentId)` and refreshes the checklist if uncached items arrive. |
| `compartment-actions.js` | `quickAddItemsToCompartment()` JSON duplicate detection | **Fixed (Batch 5)** — `await ensureSubtreeItemsLoaded(safeId)` before checking duplicates. |
| `rapid-entry-modal.js` | `renderRapidAiResults()` duplicate detection | **Fixed (Batch 5)** — compares cached count vs `locNode.item_count`, triggers `ensureSubtreeItemsLoaded(targetLocId)`, and re-runs duplicate flagging once loaded. |
| `router.js` | `navToItem()`, `handleGlobalBack()`, subtree nav loaders | **Safe** — lazily calls `ensureItemLoaded(id)` / `ensureSubtreeItemsLoaded(id)` and re-renders. |
| `item-detail-view.js` | Single-item mutations & read | **Safe** — `upsertItemInState(updated, { isNew: false })` keeps `updated_at` in sync across rename/verify/parts/photo/qty adjust. |
| `drawer-view.js` | Direct/subtree drawer contents | **Safe** — `router.js` calls `ensureSubtreeItemsLoaded(drawerId)`; qty adjust/remove call `upsertItemInState` / `removeItemFromState`. |
| `mobile-views.js` | Uses `state.itemsTotal` for hint count; calls `ensureSubtreeItemsLoaded` via `router.js` | **Safe** — mobile search calls server `/api/v1/search`. |
| `item-storage-modals.js` | `handleItemFormSubmit()` optimistic concurrency lookup | **Safe** — uses cached item when present, returns 409 safely on conflict. |
| `box-actions.js` | `convertItemToBox()` item lookup | **Safe** — only invoked from active loaded item view. |
| `document-studio.js` | Item lookup for open Document Studio modal | **Safe** — only invoked from active loaded item view. |
| `unit-setup-wizard.js` | Uses local `drawerState.items` (unrelated to global `state.items`) | **N/A** — local wizard array. |
