# Performance — Phase 2

## Scope & method
- Target: WIMS (`d:\inventory`) working tree at commit `942481f` + uncommitted frontend changes (audit-only; zero edits to app code, tests, config, or `.venv`).
- Isolated runtime: `run_isolated.py` on `127.0.0.1:8774`, auth off, AI/scanner off, auto-backup off, separate scratch `DATA_DIR` and `DATABASE_URL` (`app_1x`, `app_10x`). Real `d:\inventory\data\**` and ports `8000`/`443`/`8443` were never touched.
- Synthetic datasets via `seed_synthetic.py`:
  - **1x**: `locations=315` (3 sites, 12 rooms, 60 units, 240 drawers), `location_photos=60`, `items=2,000`, `audit_logs=4,063`, `photos=500` (DB size: `2,125,824 B` / `2.03 MB`).
  - **10x**: `locations=3,015` (3 sites, 12 rooms, 600 units, 2,400 drawers), `location_photos=600`, `items=20,000`, `audit_logs=40,030`, `photos=2,000` (DB size: `19,177,472 B` / `18.29 MB`).
- Latency benchmark: 3 rounds × 35 requests per endpoint (105 samples each) after warmup; reporting median of round p50 and round p95.
- SQL & query plan harness: in-process FastAPI `TestClient` with SQLAlchemy `before_cursor_execute` counter + raw `sqlite3` `EXPLAIN QUERY PLAN` on scratch DBs.
- Concurrency test (10x): 10 async `httpx` clients for 60s (actual runtime `64.31s` finishing in-flight requests), mixed read/write (`locations/tree`, `search`, `items/page`, `items/{id}`, `locations/{id}/items`, `unit-setup` poll, `verify`, `POST /items`, `PATCH /items`), cleaning up created items afterwards.
- Frontend bundle audit: parsed `/index.html`, ES module static/dynamic imports, stylesheet refs, and `sw.js` precache list, fetching every asset from the isolated server.
- Note on environment: other Phase 2 auditors may have shared host CPU/disk concurrently during runs. No stray server was left on port `8774` (`PORT_8774_CLEAN`).

## Checks run (command → result)
| Command | Result |
|---|---|
| `seed_synthetic.py --scale 1x --photos 500` | `SEED_OK scale=1x locations=315 drawers=240 location_photos=60 items=2000 audit_logs=4063 photos=500` |
| `seed_synthetic.py --scale 10x --photos 2000` | `SEED_OK scale=10x locations=3015 drawers=2400 location_photos=600 items=20000 audit_logs=40030 photos=2000` |
| `analyze_sql.py 1x` / `analyze_sql.py 10x` | Recorded exact SQL counts, payload bytes, `EXPLAIN QUERY PLAN`, and `PRAGMA index_list` (see tables below) |
| `check_extra_perf.py 1x` / `check_extra_perf.py 10x` | Payload field breakdown, deep cursor pages 1–100, `collect_all_referenced_upload_urls` (6 SQL, 17.16ms @10x), `count_photo_references` (6 SQL, 3.41ms @10x), gzip level-6 ratio (`tree`: 3.2%, `items_page_200`: 8.2%) |
| `bench_http.py 1x` | Frontend: 38 reqs / `1,440,710 B` (`js=34`, `1,026,932 B`; `css=1`, `275,783 B`; `sw.js` precache=49 URLs / `1,723,573 B`). RSS: `112.08 MB` idle → `122.41 MB` post-bench. Boot data: 11 reqs / `2,575,380 B` / `342.7 ms`. |
| `bench_http.py 10x --concurrency` | RSS: `112.09 MB` idle → `153.03 MB` post-latency → `184.58 MB` post-concurrency. Boot data: 101 reqs / `25,808,798 B` (`24.61 MB`) / `4,028.7 ms`. Concurrency (10 clients, `64.31s`): `558` reqs (`8.68 rps`), `p50=123.67ms`, `p95=4,978.36ms`, `max=6,521.09ms`, `0` errors, `0` `SQLITE_BUSY`. |

### Latency & Payload Summary (median of 3×35 reqs)
| Endpoint | 1x Bytes | 1x p50 (ms) | 1x p95 (ms) | 10x Bytes | 10x p50 (ms) | 10x p95 (ms) | SQL (1x / 10x) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `GET /api/v1/locations/tree` | 307,582 | 32.97 | 119.16 | 3,000,580 | **404.89** | **484.43** | 3 / 3 |
| `GET /api/v1/items` (default limit=100) | 113,111 | 13.93 | 16.26 | 113,889 | 14.36 | 16.41 | 3 / 3 |
| `GET /api/v1/items/page?limit=100` | 113,273 | 14.87 | 21.83 | 114,053 | 15.02 | 16.43 | 4 / 4 |
| `GET /api/v1/items/page?limit=200` | 226,466 | 20.75 | 46.31 | 228,089 | 23.80 | 92.40 | 4 / 4 |
| `GET /api/v1/search?q=capacitor` (common) | 56,640 | 12.87 | 14.66 | 56,959 | **156.01** | **190.07** | 4 / 4 |
| `GET /api/v1/search?q=SYNTH-PN-00010` (rare) | 1,167 | 11.13 | 15.68 | 1,167 | **145.13** | **165.76** | 4 / 4 |
| `GET /api/v1/search?q=nonexistent_xyz_999` | 52 | 9.34 | 12.99 | 52 | **149.12** | **177.79** | 2 / 2 |
| `GET /api/v1/items/{id}` | 1,299 | 5.92 | 7.14 | 1,437 | 5.37 | 6.31 | 5 / 5 |
| `GET /api/v1/locations/{unit_id}` | 1,146 | 6.15 | 8.15 | 1,146 | 5.25 | 6.08 | 5 / 5 |
| `GET /api/v1/locations/{drawer_id}/items` | 10,146 | 5.91 | 8.19 | 10,157 | 5.07 | 5.82 | 4 / 4 |
| `GET /api/v1/unit-setup/sessions/{token}` | 2,268 | 6.57 | 8.38 | 2,268 | 5.94 | 8.62 | 6 / 6 |
| `GET /index.html` | 133,950 | 3.58 | 4.54 | 133,950 | 3.19 | 3.76 | — |
| **Simulated SPA boot** (`tree` + all `items/page?limit=200`) | 2,575,380 | 342.67 | — | **25,808,798** | **4,028.74** | — | 11 / 101 reqs |

*(Additional in-process timings at 10x: `items/page?limit=200&sort=name_asc` = 34.18ms, `sort=qty_desc` = 106.87ms, `category=Fasteners&status=stored` = 55.56ms, `locations/{site_id}` = 26.36ms, `search?q=power%20cable` = 194.88ms, `search?q=` = 12.42ms.)*

### 10x Concurrency Breakdown (10 async clients, 64.31s, 558 reqs, 8.68 rps, 0 errors, 0 `SQLITE_BUSY`)
| Operation | Count | p50 (ms) | p95 (ms) | Max (ms) | Status |
|---|---:|---:|---:|---:|---|
| `locations_tree` | 89 | **4,461.00** | **5,605.20** | **6,521.09** | 200: 89 |
| `search_common` | 74 | **2,528.14** | **4,460.11** | **6,039.83** | 200: 74 |
| `search_rare` | 50 | **876.16** | **1,212.37** | **1,256.32** | 200: 50 |
| `items_page` | 81 | 239.66 | 950.29 | 2,167.75 | 200: 81 |
| `unit_setup_poll` | 59 | 17.83 | 353.35 | 1,680.97 | 200: 59 |
| `update_item_write` | 31 | 14.34 | 193.91 | 371.72 | 200: 31 |
| `verify_write` | 31 | 26.28 | 133.52 | 290.75 | 200: 31 |
| `create_item_write` | 31 | 16.58 | 66.04 | 74.26 | 201: 31 |
| `drawer_items` | 56 | 18.36 | 53.89 | 114.11 | 200: 56 |
| `item_detail` | 56 | 17.23 | 38.33 | 374.64 | 200: 56 |

*(Initial `bench_http.py` attempt hung due to an undrained 64KB `stdout=PIPE` buffer in the harness itself; fixed by redirecting server output to a scratch log file before collecting all numbers above.)*

## Findings

### PERF-01 SPA eagerly fetches the entire inventory on boot and after every mutation (69 callers)
- Severity: High
- Status: CONFIRMED
- Evidence:
  - [state.js](file:///d:/inventory/app/static/js/state.js#L680-L717): `loadAllItemsPaginated()` loops up to `pageIdx < 200` calling `/api/v1/items/page?limit=200&cursor=...` sequentially until all items are loaded into `state.items`, alongside `/api/v1/locations/tree`.
  - `Select-String "loadAllData\("` across `app/static/js/*.js` found **69 callers** across 17 modules (`drawer-view.js`, `item-detail-view.js`, `unit-view.js`, `compartment-actions.js`, `rapid-entry-modal.js`, `mobile-views.js`, `document-studio.js`, `item-bundle.js`, `item-storage-modals.js`, `box-actions.js`, `grid-designer.js`, `home-view.js`, `label-scan.js`, `unit-setup-wizard.js`, `utility-modals.js`, `views-shared.js`, `app.js`).
  - Measured boot transfer on loopback:
    - 1x (2,000 items): `11` requests (10 item pages + 1 tree), `2,575,380 B` (`2.46 MB`), `342.7 ms`.
    - 10x (20,000 items): `101` requests (100 item pages + 1 tree), `25,808,798 B` (`24.61 MB`), `4,028.7 ms` (loopback only; much worse over Tailscale/cellular).
  - Hard silent truncation ceiling: `pageIdx < 200` × `limit=200` = **40,000 items max**.
- Impact: Every edit, photo upload, status toggle, or move triggers a full catalog + tree re-download. Over a phone/Tailscale link, 2.5–25 MB per mutation wastes bandwidth, stalls UI refresh, and drains battery. Moderate-to-high likelihood as the household inventory grows past a few thousand items.
- Confidence: High
- Recommended fix: Update `state.items` / `state.locations` incrementally from mutation responses (which already return `ItemRead`/`LocationRead`), and switch the Items tab to server-side pagination/search (`/api/v1/items/page` + `/api/v1/search`) instead of holding the full catalog in memory. Keep `/locations/tree` refresh targeted (only on location mutations).
- Effort: L

### PERF-02 `GET /api/v1/locations/tree` spends ~478 ms in Python/Pydantic and collapses under 10x concurrency
- Severity: High
- Status: CONFIRMED
- Evidence:
  - [location_service.py](file:///d:/inventory/app/services/location_service.py#L583-L600): `_assemble_tree_map()` builds `read_model = snapshot.to_read(loc)` (full Pydantic validation), then calls `LocationTree(**read_model.model_dump(), children=[])` (full dict dump + **second** Pydantic validation) for every single location node.
  - Timing breakdown at 10x (3,015 nodes, `check_extra_perf.py 10x`):
    - `build_snapshot`: `118.9 ms`
    - `_assemble_tree_map`: **`294.0 ms`**
    - `model_dump+json`: `65.1 ms`
  - Single-client latency: 1x `p50=32.97ms / p95=119.16ms` (`307,582 B`); 10x `p50=404.89ms / p95=484.43ms` (`3,000,580 B`).
  - Under 10 concurrent clients at 10x: `locations_tree` degraded **11×** to **`p50=4,461.0ms / p95=5,605.2ms / max=6,521.1ms`**, dragging the whole server down to `8.68 rps` (even trivial `GET /items/{id}` rose from `5.4ms` to `17.2ms` p50 / `374.6ms` max due to GIL contention).
- Impact: Any concurrent browsing (e.g., owner on desktop + phone polling/browsing during a refresh) stalls all API endpoints for seconds once the location tree reaches low thousands of compartments (large organizer walls/bins).
- Confidence: High
- Recommended fix: Construct plain dicts (or `LocationTree.model_construct(...)`) directly in `_assemble_tree_map()` without the double `model_dump()` + re-validation round-trip. Add an in-process cached serialized tree JSON (invalidated on any location/item-count mutation) with `ETag`/`304 Not Modified`.
- Effort: S (construct directly) / M (add ETag + mutation-invalidated cache)

### PERF-03 Leading-wildcard `ILIKE '%...%'` search causes full table scans and 2.5–4.5s tail latency under concurrency
- Severity: High
- Status: CONFIRMED
- Evidence:
  - [item_repository.py](file:///d:/inventory/app/repositories/item_repository.py#L170-L195) builds `lower(col) LIKE lower('%tok%')` across 6 `items` columns (`name`, `description`, `category`, `tags`, `serial_or_part_number`, `placement`).
  - [location_repository.py](file:///d:/inventory/app/repositories/location_repository.py#L81-L97) builds `lower(col) LIKE lower('%tok%')` across 3 `locations` columns (`name`, `label`, `placement`).
  - `EXPLAIN QUERY PLAN` at 10x (`sql_10x.txt`):
    - `locations`: `SCAN locations`
    - `items`: `SCAN items USING INDEX ix_items_last_seen_at` (scans every row in descending `last_seen_at` order until 2,000 matches or end of table — rare/miss queries scan all 20,000 rows!).
  - Latency at 10x:
    - Single-client: `search_common` `156.01ms` p50 (`190.07ms` p95); `search_rare` `145.13ms` p50; `search_miss` `149.12ms` p50.
    - Multi-token `search?q=power%20cable`: `194.88ms` (in-process).
    - 10 concurrent clients: `search_common` **`p50=2,528.14ms / p95=4,460.11ms / max=6,039.83ms`**; `search_rare` **`p50=876.16ms / p95=1,212.37ms`**.
  - Note: [home-view.js](file:///d:/inventory/app/static/js/home-view.js#L136-L185) uses a 100ms debounce without `AbortController`, so superseded searches continue scanning SQLite on the server even though the client discards their response.
- Impact: Typing in the home search bar becomes sluggish at 10x scale and blocks other requests under concurrent load because both SQLite scanning and Python `_relevance()` ranking over up to `_CANDIDATE_POOL = 2000` rows hold CPU/GIL.
- Confidence: High
- Recommended fix: Add a SQLite FTS5 virtual table (`items_fts` + trigram or unicode61 tokenizer) kept in sync via triggers or service writes, and fall back to `LIKE` only for 1–2 char fragments. Cancel superseded fetches with `AbortController` and raise debounce to ~200ms. (Also check PERF-08 regarding unused B-tree text indexes.)
- Effort: M

### PERF-04 No HTTP compression (`GZipMiddleware`) and no static `Cache-Control`; SW uses network-first for all assets
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - [main.py](file:///d:/inventory/app/main.py#L134-L148) registers `SecurityAndRateLimitMiddleware`, `RequestContextMiddleware`, and optional `CORSMiddleware`, but no `GZipMiddleware`.
  - [middleware.py](file:///d:/inventory/app/core/middleware.py#L230-L231) sets `Cache-Control: no-cache` only on `/sw.js`; all other static assets return `cache-control: none` (observed in `bench_1x.json`).
  - `gzip_probe` sending `Accept-Encoding: gzip, deflate, br` returned `Content-Encoding: none` on every probed path:
    - `/index.html`: `133,950 B` uncompressed
    - `/css/app.css`: `275,783 B` uncompressed
    - `/js/app.js`: `49,676 B` uncompressed
    - `/api/v1/locations/tree` (10x): `3,000,580 B` → **gzip-6 = `95,874 B` (3.2%, 31× smaller)**
    - `/api/v1/items/page?limit=200` (10x): `228,089 B` → **gzip-6 = `18,752 B` (8.2%, 12× smaller)**
  - Frontend audit (`bench_1x.json`): initial page graph is `38` requests / `1,440,710 B` (`34` JS modules = `1,026,932 B`, `1` CSS = `275,783 B`). [sw.js](file:///d:/inventory/app/static/sw.js#L3-L53) precaches `49` URLs (`1,723,573 B`) on install (including phone-only pages and 512px icons), and [sw.js](file:///d:/inventory/app/static/sw.js#L71-L97) uses **network-first** on every static file fetch, meaning every reload re-requests all 38 uncompressed assets over Tailscale/LAN.
- Impact: Unnecessary 10–30× larger API payloads and 1.44 MB cold/warm asset fetches on every navigation — especially noticeable on phones over Tailscale cellular links.
- Confidence: High
- Recommended fix: Add `GZipMiddleware(minimum_size=1000)` in `app/main.py` (or confirm compression at Tailscale/reverse proxy, though in-app guarantees LAN/local parity). Add `Cache-Control: public, max-age=300` (or content-hashed query/filenames + `immutable` + stale-while-revalidate in `sw.js`) for JS/CSS/icons.
- Effort: S (GZip + Cache-Control) / M (versioned assets + SW SWR)

### PERF-05 Items catalog view renders all items synchronously into DOM with no pagination or input debounce
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - [catalog-view.js](file:///d:/inventory/app/static/js/catalog-view.js#L20-L56): copies `state.items`, runs substring match across 7 fields (calling `getLocationHierarchy()` per item), filters, and sorts with `localeCompare()` or `new Date(b.last_seen_at || 0)` inside the comparator (`O(n log n)` date parses / collator calls).
  - [catalog-view.js](file:///d:/inventory/app/static/js/catalog-view.js#L123-L130): recomputes category counts via `state.categories.map(cat => state.items.filter(...).length)` (`O(categories × items)`).
  - [catalog-view.js](file:///d:/inventory/app/static/js/catalog-view.js#L152-L157): injects the entire `filtered.map(renderItemCard).join('')` into `resultsEl.innerHTML` with zero pagination or virtualization.
  - [catalog-view.js](file:///d:/inventory/app/static/js/catalog-view.js#L161-L164): `handleItemsSearchInput` calls `renderCatalogView()` synchronously on every keystroke with no debounce.
- Impact: Even at 1x (2,000 items), typing in the Items tab rebuilds ~20k DOM nodes per keystroke; at 10x (20,000 items), ~200k DOM nodes per keystroke freezes the browser main thread (desktop and especially phone).
- Confidence: High (static code inspection; browser frame timings not measured — see Could not check).
- Recommended fix: Render at most one page (e.g., 50–100 cards) with "Load more" / pagination (ideally backed by `/api/v1/items/page` per PERF-01), debounce `#items-search-input` (150–200ms), compute category counts in a single pass, and pre-parse sort timestamps / reuse `Intl.Collator`.
- Effort: S–M

### PERF-06 Redundant `breadcrumbs` and `full_path` duplicate ~43% of `/locations/tree` and ~40% of `/items/page`
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - Measured payload breakdown (`check_extra_perf.py 10x`):
    - `/api/v1/locations/tree` (`3,000,580 B`): `breadcrumbs` = `1,071,685 B` (**35.7%**), `full_path` = `215,814 B` (**7.2%**), `photos` = `158,701 B` (**5.3%**).
    - `/api/v1/items/page?limit=200` (`228,089 B`): `location_breadcrumbs` = `75,403 B` (**33.1%**), `location_full_path` = `15,400 B` (**6.8%**), `location_photos` = `24,200 B` (**10.6%**).
  - Note: [location_service.py](file:///d:/inventory/app/services/location_service.py#L140-L150) already returns the nested hierarchy in `/locations/tree`, and the SPA already maintains `state.locationMap` and computes hierarchy client-side via `getLocationHierarchy()` ([state.js](file:///d:/inventory/app/static/js/state.js#L275-L293)).
  - Also note `location_photos` in `/items/page` returns `{"container_photo": null, "context_photo": null}` for every item (since `serialize_many` passes `include_photos=False` at [inventory_service.py](file:///d:/inventory/app/services/inventory_service.py#L69-L71)) — **10.6%** of every page is empty placeholder objects!
- Impact: ~40–50% of all API JSON bytes (and Pydantic serialization CPU) are redundant repeated strings/objects already known by the client or hardcoded null.
- Confidence: High
- Recommended fix: Add an optional `?include_breadcrumbs=false` / `?compact=true` query parameter for SPA list/tree calls (preserving full backward compatibility for API consumers), and omit empty `location_photos` objects when `include_photos=False`.
- Effort: S

### PERF-07 List and search UIs load full-resolution original photos instead of generated WebP thumbnails
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - `photo_service.process_and_save()` generates WebP thumbnails (`<uuid>_thumb.webp`) for every upload, but the `Item` model ([item.py](file:///d:/inventory/app/models/item.py#L24)) and `ItemRead` schema have no `thumbnail_path` field — only `item_photo` (the original JPEG/PNG up to `MAX_IMAGE_DIMENSION`).
  - Frontend views render `item.item_photo` directly for small list/search thumbnails: [home-view.js](file:///d:/inventory/app/static/js/home-view.js#L695-L701), [home-view.js](file:///d:/inventory/app/static/js/home-view.js#L769-L775), [drawer-view.js](file:///d:/inventory/app/static/js/drawer-view.js#L1314), [box-actions.js](file:///d:/inventory/app/static/js/box-actions.js#L65), [grid-designer.js](file:///d:/inventory/app/static/js/grid-designer.js#L92), [mobile-views.js](file:///d:/inventory/app/static/js/mobile-views.js#L961).
  - In [home-view.js](file:///d:/inventory/app/static/js/home-view.js#L903-L907), loose container cards check `c.container_photo` (original) **before** `c.photos[0]?.thumbnail_path`!
  - (Positive note: `loading="lazy"` is used consistently on `<img>` tags across views.)
- Impact: Search dropdowns, drawer lists, and grid cards download megabytes of original camera photos instead of ~10–30 KB WebP thumbnails, wasting bandwidth and image decode memory on mobile.
- Confidence: High
- Recommended fix: Expose `item_thumbnail` (derived from `item_photo` or stored on `items`) on `ItemRead`, prefer `thumbnail_path` in list/grid/search cards (keeping originals for zoom/lightbox), and flip the fallback order in `home-view.js:903`.
- Effort: S–M

### PERF-08 Query/index hygiene: redundant and unused indexes, per-page `COUNT(*)`, missing sort composite indexes
- Severity: Low
- Status: CONFIRMED
- Evidence (all from `analyze_sql.py 10x` and `check_extra_perf.py 10x`):
  1. **Per-page `COUNT(*)`**: [item_repository.py](file:///d:/inventory/app/repositories/item_repository.py#L120-L124) executes `SELECT count(items.id) FROM items` (`SCAN items USING COVERING INDEX`) on **every** paginated request even when `cursor` is provided.
  2. **Cursor scan instead of seek**: [item_repository.py](file:///d:/inventory/app/repositories/item_repository.py#L131-L132) uses `OR (last_seen_at = ? AND id < ?)` against single-column `ix_items_last_seen_at`, producing `SCAN items USING INDEX ix_items_last_seen_at` rather than a range seek (page 100 was `7.3ms` vs `4.9ms` page 10 at 10x).
  3. **Temp B-trees for sorts**:
     - `items/page?limit=200&sort=name_asc`: `SCAN items` + `USE TEMP B-TREE FOR ORDER BY` (`34.18ms` @10x).
     - `items/page?limit=200&sort=qty_desc`: `SCAN items` + `USE TEMP B-TREE FOR ORDER BY` (`106.87ms` @10x vs `16.52ms` default).
     - `location_photos` (`ORDER BY created_at DESC, id DESC`): `USE TEMP B-TREE FOR ORDER BY` on `/locations/tree`, `/locations/{id}`, and `/unit-setup/sessions/{token}`.
     - `item_attachments` (`ORDER BY created_at DESC, id DESC`): `USE TEMP B-TREE FOR ORDER BY` on `/items/{id}`.
  4. **8 redundant indexes** (`PRAGMA index_list`): `ix_items_id`, `ix_locations_id`, `ix_location_photos_id`, `ix_audit_logs_id`, `ix_item_attachments_id` duplicate `INTEGER PRIMARY KEY`; `ix_items_location_id`, `ix_audit_logs_item_id`, `ix_auth_sessions_revoked_at` are strict left prefixes of existing composite indexes (`ix_items_location_last_seen`, `ix_audit_logs_item_recorded`, `ix_auth_sessions_revoked_expires`).
  5. **8 unused text indexes** (never hit by `lower(col) LIKE '%...%'`): `ix_items_name`, `ix_items_tags`, `ix_items_category`, `ix_items_serial_or_part_number`, `ix_items_placement`, `ix_locations_name`, `ix_locations_label`, `ix_locations_placement`.
- Impact: Extra write amplification and DB bloat (12 indexes on `items`, 9 on `locations`) with slower non-default sorts (`qty_desc` ~6× slower than default).
- Confidence: High
- Recommended fix: Skip `COUNT(*)` when `cursor` is present (or make it opt-in); replace `OR` cursor clauses with SQLite row-value comparisons `(last_seen_at, id) < (?, ?)` backed by composite `(last_seen_at, id)`; add composite indexes for `location_photos(location_id, created_at, id)`, `item_attachments(item_id, created_at, id)`, and expression indexes if `name_asc`/`qty_desc` stay hot; drop redundant `ix_*_id` and shadowed prefix indexes in a migration.
- Effort: S–M

### PERF-09 Unnecessary threadpool hops on auth middleware and aggressive polling intervals
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - [middleware.py](file:///d:/inventory/app/core/middleware.py#L139-L143): calls `await anyio.to_thread.run_sync(resolve_request_identity, ...)` and then a second `await anyio.to_thread.run_sync(lambda: is_request_authorized(...))` on every authenticated request, even though PIN-mode token verification in [security.py](file:///d:/inventory/app/core/security.py#L148-L163) is pure in-memory HMAC (no DB hit unless `_REVOCATION_CACHE_OVERFLOW` is set).
  - Polling intervals observed: `unit-setup-wizard.js:19` (`850ms`), `phone-capture.js:82` (`800ms`), `document-studio.js:1158` (`900ms`), `label-capture-page.js:217` (`1500ms`). `GET /api/v1/unit-setup/sessions/{token}` executes 6 SQL queries every 850ms while the wizard is open.
- Impact: Minor overhead in PIN mode today (~few extra thread-hop microseconds per request and ~1.2 req/s per open QR wizard), noticeable only under concurrency or on low-power hosts. Note: polling stayed fast when idle (`5.94ms` p50) but spiked to `353ms` p95 / `1,681ms` max under 10x concurrent load.
- Confidence: Medium
- Recommended fix: Only dispatch to `to_thread` when accounts mode or `_REVOCATION_CACHE_OVERFLOW` or `unit_setup` scoped DB checks are required; combine the two checks into one helper. Consider backing off QR polling to `1500–2000ms` (or returning `304`/ETag or using SSE later if desired).
- Effort: S

### PERF-10 Memory footprint (RSS) and SQLite WAL lock behavior under 10x load
- Severity: Info
- Status: CONFIRMED
- Evidence:
  - `1x` server RSS (`Get-Process WorkingSet64` on listener PID `74568`): `112.08 MB` idle → `122.41 MB` after latency bench (~1,260 requests).
  - `10x` server RSS (listener PID `59176`): `112.09 MB` idle → `153.03 MB` after latency bench (including 105× 3MB tree responses) → `184.58 MB` after 60s 10-client mixed read/write load (`558` requests).
  - `sqlite_busy_count = 0`, `errors = 0`, all 31 created items persisted (`201`) and cleaned up (`204`).
- Impact: Positive baseline — SQLite WAL + `busy_timeout=5000` handles 10 concurrent mixed read/write clients with zero lock errors and bounded memory (<185 MB RSS). Memory growth (+31 MB during concurrency) tracks the concurrent 3MB tree serialization spikes; monitor RSS under longer soak tests after fixing PERF-02.
- Confidence: High
- Recommended fix: No immediate fix required beyond PERF-02 (reducing tree allocations will also lower peak RSS).
- Effort: S

## Could not check
- **Real browser Navigation Timing / LCP / CLS / INP / Frame drops**: This subagent does not have access to a browser subagent/DevTools, so actual DOM render time for `catalog-view.js` (PERF-05), LCP, and image decode overhead (PERF-07) were analyzed statically and via HTTP wire measurements rather than Chrome Performance traces.
- **Auth-enabled runtime overhead (PIN & accounts mode)**: `run_isolated.py` benchmarks ran with auth disabled per harness defaults; the `to_thread` hops and `get_active_user_role` DB lookup in accounts mode were verified by reading [middleware.py](file:///d:/inventory/app/core/middleware.py#L139-L143) and [security.py](file:///d:/inventory/app/core/security.py#L156-L162), not timed live.
- **Tailscale Serve compression & TLS latency**: Tailscale Serve (`*.ts.net`) cannot be probed under audit rules, so it is unknown whether Tailscale Serve applies gzip/brotli in front of WIMS in production. All payload figures reflect direct loopback HTTP from WIMS.
- **`dbstat` exact per-index byte sizes**: The bundled SQLite build in `.venv` does not have the `dbstat` virtual table enabled (`no such table: dbstat`).
- **AI / OCR / Document Studio CPU latency**: Out of scope and disabled per audit rules (no Ollama/cloud calls).
- **Photo/attachment upload throughput & disk cleanup at 10k+ real photos**: Only `collect_all_referenced_upload_urls` (`17.16ms` @10x, 2,600 refs) and `count_photo_references` (`3.41ms` @10x) were measured in-process.
- **Soak test (>2 min)**: Per audit load limits (≤2 minutes per scenario), long-term RSS leak behavior could not be verified.

## Redesign signal
**No full rewrite needed — targeted incremental refactors suffice**, with one architectural shift recommended if inventory grows toward 10x scale (~10–20k items, ~3k+ locations):
- **Targeted fixes (≤2 days total)** immediately eliminate ~90% of backend latency, bandwidth, and concurrency pain: enable `GZipMiddleware` + static `Cache-Control` (PERF-04), construct `/locations/tree` without double Pydantic validation + add ETag/invalidation cache (PERF-02), omit redundant breadcrumbs/empty `location_photos` on SPA requests (PERF-06), serve WebP thumbnails in lists (PERF-07), add FTS5 for search (PERF-03), and tidy indexes / skip per-page `COUNT(*)` (PERF-08).
- **One incremental architectural shift (L effort)** is needed on the frontend data-loading model: moving away from the "sync entire DB into browser `state.items` via `loadAllData()` after every mutation" pattern (PERF-01) and rendering all items synchronously (PERF-05) toward server-side pagination/search and incremental client cache updates. Even a single household with a few thousand parts will hit sluggishness and a hard 40,000-item ceiling if that pattern remains.
- SQLite itself (WAL mode, 0 `SQLITE_BUSY` at 10 concurrent mixed read/write clients, ~18 MB DB at 10x) is **not** the bottleneck and does not need to be replaced with Postgres for this deployment.
