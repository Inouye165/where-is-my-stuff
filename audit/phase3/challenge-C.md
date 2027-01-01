# Phase 3 Challenge — Challenger C (PERF + UX + ARCH)

Target: WIMS (`d:\inventory`), read-only audit against commit `942481f` + uncommitted frontend changes. Isolated scratch runtime only (`127.0.0.1:8793`, synthetic 1x/10x DBs with `--photos 0` under `SCRATCH\p3\C`). Real `d:\inventory\data\**` and ports `8000`/`443`/`8443` were never touched; `PORT_8793_CLEAN` verified after runs.

## Summary Table
| ID | Original Sev | Original Status | Verdict | Final Sev | Reproduced? | Summary Reason |
|---|---|---|---|---|---|---|
| PERF-01 | High | CONFIRMED | UPHELD | High | Yes (8793 + code) | No ETag/cache/throttle; `state.js` loads full catalog sequentially on boot, on 68 external callers, and cross-tab sync (`2.38 MB / 278 ms` @1x, `23.88 MB / 3,963 ms` @10x loopback); 40k hard ceiling. |
| PERF-02 | High | CONFIRMED | UPHELD | High | Yes (8793 + code) | Double Pydantic dump/re-validation in `_assemble_tree_map` confirmed (`437.5 ms` Python @10x); collapses from `345 ms` to `3,500 ms` p50 (`4,212 ms` p95) under 10x concurrency and drags `/items/1` p95 to `452 ms`. (1x single-client is fast: `37 ms`.) |
| PERF-03 | High | CONFIRMED | UPHELD | High | Yes (8793 + code) | `EXPLAIN QUERY PLAN` confirms `SCAN locations` and `SCAN items USING INDEX ix_items_last_seen_at`; no `AbortController` on home search; 10x concurrency collapsed `search_common` to `2,456 ms` p50 / `3,788 ms` p95. (1x single-client is fast: `10–16 ms`.) |
| UX-01 | High | CONFIRMED | UPHELD | High | Code-only (browser blocked in P2) | Zero keyboard/button move or swap controls for Grid Designer or live Container Grid; `/grid/move` only reachable via HTML5 DnD (`draggable="true"`), which also fails on touch. `CONFIRMED` in P2 was static-only, not live-browser verified. |
| UX-02 | High | CONFIRMED | UPHELD | High | Code-only (browser blocked in P2) | Backend exposes `/auth/logout` and `/auth/sessions*`, yet frontend calls only `/auth/login`. Zero backup restore endpoint, UI, or README/ARCHITECTURE instructions. Serious even in PIN mode with 7-day sessions. `CONFIRMED` in P2 was static-only. |
| UX-03 | High | CONFIRMED | UPHELD | High | Code-only (browser blocked in P2) | Every cited control lacks `<label for>`, `aria-label`, `aria-labelledby`, and dynamic JS label assignment (minor caveat: `unit-setup-wizard.js:923` puts `title` on wrapping `<label>`, still unreliable). High fits the stated WCAG 2.2 AA target; note sighted users are not blocked. `CONFIRMED` in P2 was static-only. |
| ARCH-01 | Medium | CONFIRMED | UPHELD | Medium | Yes (code) | Verified `core.security` → `services.auth_session_service` (top-level), lazy `services.unit_setup_service`, and hidden `sys.modules.get("app.main")` lookup. |
| ARCH-02 | Medium | CONFIRMED | UPHELD | Medium | Yes (code) | Verified import-time `configure_logging()` leaves `wims.security` pinned to original log file on re-config, `photo_service` mutates `Image.MAX_IMAGE_PIXELS` + creates dirs on import, and `Settings` derived paths freeze at class-definition time. |
| ARCH-03 | Medium | CONFIRMED | UPHELD | Medium | Yes (code) | Verified 4 provider call/parse blocks with real drift (`label_scan_service.py` omits `os.environ.get("VISION_PROVIDER")`, uses 90s Ollama timeout, raw JSON indexing). Note: `label_scan_service.py` reuses `vision_service._build_*_payload`. |

Verdict counts (9 reviewed): **9 UPHELD · 0 DOWNGRADED · 0 REJECTED · 0 UNVERIFIABLE**.

---

## Detailed Challenges

### PERF-01 — UPHELD (High)
- **Code & mitigation check**:
  - [state.js](file:///d:/inventory/app/static/js/state.js#L680-L717): `loadAllItemsPaginated()` loops `pageIdx < 200` sequentially calling `/api/v1/items/page?limit=200&cursor=...` (silent hard ceiling: 40,000 items), in parallel only with `GET /api/v1/locations/tree`.
  - No throttling, debounce, or caching exists in `loadAllData()`; only `loadAllDataSeq` discards stale client responses.
  - Repo-wide `Select-String` across `app/**/*.py` for `ETag|If-None-Match|Cache-Control|304` found only `Cache-Control: no-store` (`app/api/documents.py:178`) and `Cache-Control: no-cache` on `/sw.js` (`app/core/middleware.py:232`).
  - `Select-String "loadAllData\("` across `app/static/js/*.js` found **71 occurrences** across 18 files (3 in `state.js` itself — definition + 2 internal calls — leaving **68 external callers** across 17 modules, ±1 from Phase 2's "69 callers").
  - Worse than stated: [api.js](file:///d:/inventory/app/static/js/api.js#L103-L109) calls `notifyCrossTabSync()` on every mutation, and [app.js](file:///d:/inventory/app/static/js/app.js#L962-L964) invokes `loadAllData()` in every other open tab too.
- **Repro output (port 8793, `--photos 0`)**:
  - 1x (2,000 items): `reqs=11`, `items_fetched=2000`, `bytes=2,382,405`, `elapsed_ms=278.45` (loopback, `content_encoding=null`).
  - 10x (20,000 items): `reqs=101`, `items_fetched=20000`, `bytes=23,877,784`, `elapsed_ms=3,962.86` (loopback, `content_encoding=null`).
  - (Phase 2 used `--photos 500`/`2000`, accounting for the small byte difference vs `2.58 MB` / `25.81 MB`.)
- **Severity check**: Even at current 1x household scale (~2k items), re-downloading 2.3–2.6 MB uncompressed after nearly every mutation (and across tabs) hurts phone/Tailscale usage; at 10x it is 23–26 MB and ~4 s on loopback. **High** is justified.

### PERF-02 — UPHELD (High)
- **Code & mitigation check**:
  - [location_service.py](file:///d:/inventory/app/services/location_service.py#L586-L599): `_assemble_tree_map()` builds `read_model = snapshot.to_read(loc)` (Pydantic validation) and then `LocationTree(**read_model.model_dump(), children=[])` (full dict dump + second Pydantic validation) for every node.
  - [locations.py](file:///d:/inventory/app/api/locations.py#L46-L48): `/api/v1/locations/tree` has no cache, ETag, or pagination.
- **Repro output (port 8793, `--photos 0`)**:
  - In-process breakdown at 1x (315 nodes): `build_snapshot_ms=4.8`, `assemble_tree_map_ms=16.29`, `model_dump_json_ms=4.41`, `total_ms=25.55`, `json_bytes=312,621`.
  - In-process breakdown at 10x (3,015 nodes): `build_snapshot_ms=125.59`, `assemble_tree_map_ms=172.39`, `model_dump_json_ms=139.51`, `total_ms=437.53`, `json_bytes=3,040,898` (closely matches Phase 2's ~478 ms total; minor split shift between `_assemble_tree_map` and `model_dump_json` reflects `--photos 0` and timing variance).
  - Single-client HTTP: 1x `p50=37.05ms / p95=91.10ms` (`285,592 B`); 10x `p50=344.91ms / p95=438.27ms` (`2,779,509 B`), `content_encoding=null`, `cache_control=null`.
  - 10x concurrency (10 async clients, 15 s, `errors=0`): `locations_tree` (n=22) degraded **10.1×** to `p50=3,500.12ms / p95=4,212.03ms / max=4,515.27ms`. Trivial `GET /api/v1/items/1` (n=19) degraded from `7.78ms` single-client to `p50=17.05ms / p95=451.83ms / max=1,259.61ms` (54× p95 jump from GIL/CPU contention).
- **Severity check**: At *current* 1x household scale (315 locations, 1–3 clients), latency is only ~37 ms p50. However, within the audit's declared 10x envelope (Phase 1 A4: ~3k locations, 5–10 concurrent clients), it collapses to 3.5–4.5 s and stalls unrelated endpoints. **High** holds (with the 1x vs 10x nuance noted).

### PERF-03 — UPHELD (High)
- **Code & mitigation check**:
  - [item_repository.py](file:///d:/inventory/app/repositories/item_repository.py#L170-L195): leading-wildcard `ilike(f"%{escape_like(tok)}%", escape="\\")` across 6 columns (`name`, `description`, `category`, `tags`, `serial_or_part_number`, `placement`).
  - [location_repository.py](file:///d:/inventory/app/repositories/location_repository.py#L85-L97): leading-wildcard `ilike` across 3 columns (`name`, `label`, `placement`).
  - [home-view.js](file:///d:/inventory/app/static/js/home-view.js#L136-L185): 100 ms debounce with `homeTextSearchSeq` client-side discard only; no `AbortController`, so superseded searches keep running on the server.
- **Repro output (port 8793, `--photos 0`)**:
  - `EXPLAIN QUERY PLAN` (1x and 10x): `SCAN locations` and `SCAN items USING INDEX ix_items_last_seen_at`.
  - Single-client HTTP:
    - 1x: `search_common` `p50=15.76ms`, `search_rare` `p50=11.81ms`, `search_miss` `p50=9.86ms`.
    - 10x: `search_common` `p50=150.28ms / p95=157.51ms`, `search_rare` `p50=135.39ms / p95=141.37ms`, `search_miss` `p50=133.92ms / p95=137.51ms`.
  - 10x concurrency (10 async clients, 15 s): `search_common` (n=25) `p50=2,456.18ms / p95=3,788.35ms / max=4,031.25ms`; `search_rare` (n=17) `p50=429.90ms / p95=1,120.81ms / max=1,685.48ms`.
- **Severity check**: Like PERF-02, 1x single-client search is fast (`10–16 ms`), but at 10x scale search is already `134–150 ms` single-client and collapses to `2.5–3.8 s` under concurrent load (compounded by PERF-02 GIL contention and missing `AbortController`). **High** holds within the 10x envelope.

### UX-01 — UPHELD (High)
- **Label caveat**: Phase 2 marked `CONFIRMED` even though its live browser subagent was blocked (`chrome_devtools` timed out). Treat as **static-confirmed, live browser not executed**.
- **Code & mitigation check**:
  - [grid-designer.js](file:///d:/inventory/app/static/js/grid-designer.js#L1505-L1606): slot inspector provides only name input, type select, Width `−`/`+`, Height `−`/`+`, Split, Combine with others…, and Remove. No Move/Swap button or Row/Col inputs exist.
  - [grid-designer.js](file:///d:/inventory/app/static/js/grid-designer.js#L1675-L1755) (`handleDesignerDropOnSlot`, `handleDesignerDropOnEmpty`) and [grid-designer.js](file:///d:/inventory/app/static/js/grid-designer.js#L569-L578), [grid-designer.js](file:///d:/inventory/app/static/js/grid-designer.js#L1789-L1891) (`handleGridSlotDropOnSlot`, `handleGridSlotDropOnEmpty`) are bound exclusively to HTML5 drag-and-drop (`draggable="true"`, `data-drop-action`).
  - `Select-String` across `app/static/js/*.js` for `grid/move|handleDesignerDrop|handleGridSlotDrop|ArrowUp|ArrowDown|ArrowLeft|ArrowRight` confirmed **zero** non-drag callers of `POST /api/v1/locations/{unitId}/grid/move` and no grid arrow-key handlers (the only arrow-key handlers are menu/photo nav in `drawer-view.js:833-840` and `unit-view.js:360-363`).
  - Delete + re-add in Grid Designer does not preserve items, photos, IDs, or audit logs, and is unavailable on the live Container Grid.
- **Severity check**: Fails WCAG 2.5.7 / 2.1.1 and prevents move/swap on touch phones/tablets where native HTML5 drag-and-drop does not fire. **High** is appropriate.

### UX-02 — UPHELD (High)
- **Label caveat**: Static-confirmed across Python/HTML/JS; live auth-enabled browser flow was not executed in Phase 2.
- **Code & mitigation check**:
  - Backend **already implements** `GET /api/v1/auth/sessions`, `DELETE /api/v1/auth/sessions/{session_id}`, `POST /api/v1/auth/sessions/revoke-all`, and `POST /api/v1/auth/logout` ([auth.py](file:///d:/inventory/app/api/auth.py#L202-L292)).
  - Frontend search across all `app/static/js/*.js` and `app/static/*.html` shows **only** `POST /api/v1/auth/login` ([app.js](file:///d:/inventory/app/static/js/app.js#L870)) is wired; zero matches for logout, sign out, log out, revoke, or `/auth/sessions`.
  - `#more-modal` ([index.html](file:///d:/inventory/app/static/index.html#L915-L960)) offers only backup creation and download. [system.py](file:///d:/inventory/app/api/system.py#L1-L151) has no restore endpoint. `Select-String` across `README.md` and `ARCHITECTURE.md` returned **0 matches** for `restore`.
- **Severity check**: Even in a single-household PIN-mode deployment, 7-day sessions (Phase 1 A5) on a shared tablet or lost phone cannot be signed out or revoked from the UI without manual cookie deletion or `curl`, and there is no restore path or procedure for backups. **High** is appropriate.

### UX-03 — UPHELD (High)
- **Label caveat**: Static-confirmed via HTML/JS inspection; screen-reader/voice-control runtime behavior was not executed in Phase 2.
- **Code & mitigation check** (all cited elements re-read verbatim):
  - [index.html](file:///d:/inventory/app/static/index.html#L581) (`#rapid-llm-prompt-preview`) and [index.html](file:///d:/inventory/app/static/index.html#L587) (`#rapid-llm-json-input`): no `<label for>`, `aria-label`, `aria-labelledby`, or `title` (preceding `<span>` elements are unassociated).
  - [rapid-entry-modal.js](file:///d:/inventory/app/static/js/rapid-entry-modal.js#L878) (`.ai-detected-chk`): bare `<input type="checkbox">` with no label/aria/title.
  - [label-scan.js](file:///d:/inventory/app/static/js/label-scan.js#L1062) (`.lscan-name-input`) and `:1071` (`.lscan-desc-input`): placeholder only.
  - [mobile-unit-setup.js](file:///d:/inventory/app/static/js/mobile-unit-setup.js#L516) (`#setup-slot-name-input`), `:572` (`#setup-describe-input`), `:765` (`#setup-rename-input`): placeholder/value only.
  - [unit-setup-wizard.js](file:///d:/inventory/app/static/js/unit-setup-wizard.js#L923): `<label class="usw-item-check" title="Include this entry"><input type="checkbox">` — minor precision note: `title` is on the wrapping `<label>`, not the `<input>`, and label text is empty, so accessible naming is still unreliable. Lines `:929`, `:951`, `:959`, `:967`, and `:1122` (`#usw-quick-add-input`) use placeholder only.
  - Dynamic JS check (`Select-String` across `app/static/js/*.js`) found **zero** dynamic `ariaLabel` / `setAttribute('aria-label', ...)` assignments targeting any of these IDs or classes.
- **Severity check**: Against the audit's explicit WCAG 2.2 AA target (Phase 1 A11), missing accessible names across 4 core modals/wizards violate Level A SC 1.3.1 / 4.1.2 and block screen-reader/voice-control users in those flows. (Note: sighted household users without assistive tech are not blocked.) **High** upheld.

### ARCH-01 — UPHELD (Medium)
- Verified [security.py](file:///d:/inventory/app/core/security.py#L13) (top-level `from app.services.auth_session_service import get_active_user_role, is_token_revoked`), [security.py](file:///d:/inventory/app/core/security.py#L325) (lazy `from app.services.unit_setup_service import unit_setup_service`), and [auth_session_service.py](file:///d:/inventory/app/services/auth_session_service.py#L24-L28) (`sys.modules.get("app.main")`).

### ARCH-02 — UPHELD (Medium)
- Verified [logging_config.py](file:///d:/inventory/app/core/logging_config.py#L30-L48) and `:89-90` (import-time `configure_logging()`; subsequent calls swap `RotatingFileHandler` on `wims` only, leaving `wims.security` on the original file).
- Verified [photo_service.py](file:///d:/inventory/app/services/photo_service.py#L44-L45) and `:849` (import-time `PhotoService()` sets `Image.MAX_IMAGE_PIXELS` and calls `settings.init_directories()`).
- Verified [config.py](file:///d:/inventory/app/core/config.py#L52-L60) (derived paths evaluated once at class definition time from `DATA_DIR_DEFAULT`).
- Real log file `d:\inventory\logs\wims.log` was not opened or modified during this challenge; the root-cause defect is proven directly by reading `logging_config.py`.

### ARCH-03 — UPHELD (Medium)
- Verified all 4 provider call/parse blocks: `vision_service.py` image vision + `_analyze_pdf_text` ([vision_service.py](file:///d:/inventory/app/services/vision_service.py#L1011-L1060)), `_invoke_bundle_ai` ([item_bundle_service.py](file:///d:/inventory/app/services/item_bundle_service.py#L212-L265)), and `_call_vision_label_batch` ([label_scan_service.py](file:///d:/inventory/app/services/label_scan_service.py#L421-L506)).
- Confirmed behavioral drift: `label_scan_service.py:433` omits `os.environ.get("VISION_PROVIDER")` (present in `vision_service.py:1021` and `item_bundle_service.py:220`), uses raw `resp.json()["candidates"][0]...` / `["choices"][0]...` indexing, and uses `timeout=90.0` for Ollama (vs `120.0`).
- Minor nuance: `label_scan_service.py` reuses `vision_service._build_gemini_payload` / `_build_openai_payload` / `_build_ollama_chat_payload`, so payload building is duplicated fewer than 4× even though provider selection, HTTP calls, timeouts, and response parsing are duplicated 4×. **Medium** stands.

---

## Redesign-Signal Check (ARCH-01..03)
**No full rewrite or architectural redesign is warranted.**
- **ARCH-01** (Medium, M effort): Targeted startup injection (pass a revocation/role lookup callback and bind `Engine` explicitly instead of `sys.modules.get("app.main")`).
- **ARCH-02** (Medium, S effort for `wims.security` fix / M effort for deferring import-time side effects): Update `configure_logging()` to handle `wims.security` (or let it propagate), move init calls into lifespan/CLI, and make `Settings` derived paths properties.
- **ARCH-03** (Medium, M effort): Extract one small `llm_client.py` helper encapsulating provider resolution, HTTP execution, timeouts, error details, and JSON extraction, then switch all 4 call sites over.
- Even on the performance side (`PERF-01`), the needed change is one **incremental frontend data-layer refactor** (server-side pagination/search + updating `state.items` from mutation responses) rather than a rewrite. SQLite WAL handled 10 concurrent clients with `0` errors in both Phase 2 and our port-8793 run.
