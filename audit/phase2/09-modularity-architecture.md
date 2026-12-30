# Modularity & Architecture — Phase 2

## Scope & method
- Target: `d:\inventory` working tree (`app/`, `run.py`, `app/static/`), audit-only (no app/test/config edits, no access to `data/**` or live ports).
- Python analysis: AST-based layer import graph (top-level vs lazy/function-local, excluding `TYPE_CHECKING`), Tarjan SCC cycle detection, module/function LOC counts, repository-bypass regex counts, module-level side effects/singletons/locks, `sys.modules` and cross-module private (`_*`) imports, and manual verification of AI-provider duplication (`vision_service.py`, `item_bundle_service.py`, `label_scan_service.py`).
- Dead code: `vulture` (`--min-confidence 80` and `--min-confidence 60` for leads verified with repo-wide search) and `ruff check --select F401,F841` from `SCRATCH\tools\pylib`.
- Frontend analysis: ES module import/export graph resolved through `views.js` and `modals.js` `export *` barrels, Tarjan SCC cycle detection, `window.*` assignments (including `Object.assign`), inline `on*` handler scan, 3-line normalized duplication checks across mobile vs desktop modules, raw `fetch()`/utility duplication, and CSS class/ID selector usage sampling against all HTML/JS files.

Scratch scripts/outputs: `C:\Users\Ron\.gemini\antigravity\brain\e6e2de88-b1ee-4127-995d-4c15717fe4d1\scratch\p2\arch\` (`analyze_arch.py`, `analysis_out.txt`, `check_dups.py`, `resolve_barrels.py`, `verify_js_imports.py`, `vulture.txt`, `vulture60.txt`, `ruff_dead.txt`).

## Checks run
| Command | Result |
|---|---|
| `python -m vulture app run.py --min-confidence 80` (with `PYTHONPATH=SCRATCH\tools\pylib`) | Exit 3 — 2 unused variables (`app\core\database.py:20` `connection_record`, `app\main.py:48` `app_instance`). |
| `python -m vulture app run.py --min-confidence 60` | Exit 3 — 220 lines (mostly FastAPI route handlers, Pydantic fields/validators, and schema attributes); manually checked genuine non-framework candidates across `app/`, `tests/`, `run.py`. |
| `ruff.exe check --select F401,F841 app run.py` | Exit 0 — `All checks passed!` (0 unused imports, 0 unused local variables). |
| `python scratch/p2/arch/analyze_arch.py` | Exit 0 — Layer totals (17,647 Python LOC across 69 files; 28,423 JS LOC across 37 files; 15,753 CSS LOC across 2 files; 2,578 HTML LOC across 4 files), import graph, 0 Python SCCs, repository bypass totals, module-level singletons/locks, CSS selector scan. |
| `python scratch/p2/arch/check_dups.py` | Exit 0 — `sys.modules` lookup (`auth_session_service.py:25`), cross-module `vision_service._*` usage, JS 3-line duplicate blocks, duplicated JS utilities & raw `fetch()`, CSS `@media`/`!important` counts. |
| `python scratch/p2/arch/resolve_barrels.py` | Exit 0 — 516 total JS named exports; 51 never imported even through `views.js`/`modals.js` barrels (2 dead anywhere, 18 tests-only, 27 same-file-only, 4 `app.js` `data-action` strings). |
| `python scratch/p2/arch/verify_js_imports.py` | Exit 0 — 16-file JS circular import SCC; `Object.assign(window, { state }, APP_ACTIONS)` at `app.js:1323`; 0 inline `on*` handlers in HTML or JS templates. |
| Repo-wide grep for `_as_utc`/`_db_ts`, `db.commit()`, `APP_ACTIONS`, and vulture candidates | Exit 0 — Exact line-level verification cited in findings below. |

### Architecture metrics snapshot

**Python layer sizes** (`run.py` + `app/**/*.py`, 17,647 total LOC):
| Layer | Files | Total LOC | Code LOC |
|---|---:|---:|---:|
| `services` | 18 | 11,378 | 10,178 |
| `core` | 9 | 1,719 | 1,473 |
| `api` | 9 | 1,492 | 1,304 |
| `schemas` | 10 | 1,319 | 1,057 |
| `db` | 3 | 651 | 565 |
| `repositories` | 3 | 411 | 360 |
| `models` | 5 | 291 | 242 |
| `main` | 1 | 194 | 167 |
| `run` | 1 | 127 | 117 |

**Layer-to-layer imports (top-level / lazy)** — notable clean edges: `api -> models = 0`, Python cycles = `0` (even including lazy imports). Inversions/hidden edges are documented in `ARCH-01` and `ARCH-07`.

---

## Findings

### ARCH-01 Layer inversion `core` → `services` → `app.main` (including hidden `sys.modules` lookup)
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - [security.py](file:///d:/inventory/app/core/security.py#L13): top-level `from app.services.auth_session_service import get_active_user_role, is_token_revoked`.
  - [security.py](file:///d:/inventory/app/core/security.py#L325): lazy function-local `from app.services.unit_setup_service import unit_setup_service`.
  - [auth_session_service.py](file:///d:/inventory/app/services/auth_session_service.py#L12-L14): imports `app.core.config`, `app.core.exceptions`, and `app.models.session`, making `core` transitively depend on `services` and `models`.
  - [auth_session_service.py](file:///d:/inventory/app/services/auth_session_service.py#L24-L28): `get_auth_engine()` reaches into `sys.modules.get("app.main")` to read `main_mod.engine` — a hidden reverse dependency from `services` → `main` invisible to static import analysis.
  - All other layers follow expected direction (`api` never imports `models`; `models` only imports `core`; `schemas` only imports nothing/internal).
- Impact: Couples foundational auth/security helpers directly to persistence-backed services and the ASGI entrypoint module. Any isolated import or refactor of `core.security` pulls in ORM models, `auth_session_service`, and global revocation state; changing `app.main`'s `engine` attribute name or loading via a different module path silently breaks `get_auth_engine()` fallback.
- Confidence: High
- Recommended fix: Move token-revocation / active-role lookup interfaces to a small dependency/protocol or callback registered during `create_app()` lifespan (or put the thin DB-backed session lookup in a dedicated repository passed into `security.py` / middleware), and inject the SQLAlchemy `Engine` explicitly into `auth_session_service` at startup instead of querying `sys.modules.get("app.main")`.
- Effort: M (≤2 days)

### ARCH-02 Import-time side effects, frozen derived config paths, and global singletons (including O1 root cause)
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - [logging_config.py](file:///d:/inventory/app/core/logging_config.py#L28-L48) and [logging_config.py](file:///d:/inventory/app/core/logging_config.py#L89-L90): `logger = configure_logging()` executes at import time, creating `settings.LOG_DIR` on disk and attaching a `RotatingFileHandler` pointing to `logs/wims.log` to **both** `wims` and `wims.security`. When `configure_logging()` is called again after `LOG_DIR` changes (lines 30–48), it swaps the handler only on `logger` (`wims`) and returns early without updating `wims.security`, which continues writing to the original production `logs/wims.log` (root cause of Phase 1 O1).
  - [photo_service.py](file:///d:/inventory/app/services/photo_service.py#L44-L45) and [photo_service.py](file:///d:/inventory/app/services/photo_service.py#L849): `photo_service = PhotoService()` runs at import time, mutating process-global `Image.MAX_IMAGE_PIXELS = settings.MAX_IMAGE_PIXELS` and creating upload directories via `settings.init_directories()`.
  - [config.py](file:///d:/inventory/app/core/config.py#L8), [config.py](file:///d:/inventory/app/core/config.py#L52-L60), [config.py](file:///d:/inventory/app/core/config.py#L161): `load_dotenv()` executes on import; `UPLOAD_DIR`, `ORIGINALS_DIR`, `THUMBNAILS_DIR`, `ATTACHMENTS_DIR`, `BACKUP_DIR`, and `CERTS_DIR` are computed once from `DATA_DIR_DEFAULT` at class definition time rather than derived from `DATA_DIR`, so overriding `settings.DATA_DIR` post-import leaves those derived paths pointing at the original directory.
  - [database.py](file:///d:/inventory/app/core/database.py#L19-L36): attaches a global SQLAlchemy `Engine` connect listener and instantiates `engine` and `SessionLocal` at import time.
  - Additional module-level mutable state/singletons across `app/`: 16 service singletons instantiated at module bottom (`auth_session_service`, `capture_session_service`, `document_enhance_service`, `document_ocr_service`, `document_pdf_service`, `document_stitch_service`, `document_workflow_service`, `inventory_service`, `item_bundle_service`, `label_scan_service`, `location_service`, `photo_service`, `scanner_service`, `search_service`, `unit_setup_service`, `vision_service`) plus `backup_service` and `rate_limiter`, and module-level caches/locks (`_HEALTH_PROBE_CACHE` in [system.py](file:///d:/inventory/app/api/system.py#L26-L28), `_REVOKED_TOKEN_EXPIRIES` in [auth_session_service.py](file:///d:/inventory/app/services/auth_session_service.py#L16-L18), `_SHARED_OCR_ENGINE` in [document_ocr_service.py](file:///d:/inventory/app/services/document_ocr_service.py#L56-L58), `_GRID_SLOT_LOCK`/`_REPARENT_LOCK` in `location_service.py:32-33`, `_UNIT_CREATE_LOCK` in `unit_setup_service.py:44`, `_MIGRATION_LOCK` in `migrations.py:251`, `_LAN_IP_LOCK` in `network.py:19`, `_FONT_LOCK` in `document_pdf_service.py:58`).
- Impact: Already causes real test pollution of production `logs/wims.log` (Phase 1 O1: 1,607 `testclient` lines). Makes isolated CLI scripts, tests, and multi-config runs fragile because importing a module creates directories, opens log files, mutates Pillow globals, and binds the production DB path before caller overrides apply.
- Confidence: High
- Recommended fix: (1) Immediate S fix: update `configure_logging()` to also swap handlers on `wims.security` (or let `wims.security` propagate to `wims` instead of duplicating handlers), and stop calling `configure_logging()`/`init_directories()` at module import time (run them in `create_app()` lifespan and CLI entrypoint). (2) Make derived paths on `Settings` properties (or recompute in a validator on `DATA_DIR` assignment). (3) Keep service singletons lazy or attached to `app.state` incrementally; avoid mutating `Image.MAX_IMAGE_PIXELS` inside constructors.
- Effort: S (≤½ day) for O1 logging fix; M (≤2 days) to defer remaining import-time side effects.

### ARCH-03 4× duplicated Gemini/OpenAI/Ollama request and response-parsing logic with behavioral drift
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - [vision_service.py](file:///d:/inventory/app/services/vision_service.py#L500-L668) and [vision_service.py](file:///d:/inventory/app/services/vision_service.py#L686-L780): `analyze_images()`, `_analyze_with_ollama()`, `_analyze_with_gemini()`, `_analyze_with_openai()` (timeouts: 45s Gemini/OpenAI, 120s Ollama; uses `_post_vision_json()`, `_extract_provider_text()`, `_extract_error_detail()`).
  - [vision_service.py](file:///d:/inventory/app/services/vision_service.py#L1011-L1120): `_analyze_pdf_text()` duplicates provider selection, Gemini/OpenAI/Ollama payload construction, endpoint URLs, headers, status checks, and response parsing inside the same file (timeouts: 60s Gemini/OpenAI, 120s Ollama).
  - [item_bundle_service.py](file:///d:/inventory/app/services/item_bundle_service.py#L212-L347): `_invoke_bundle_ai()` duplicates provider selection (also reading `os.environ.get("VISION_PROVIDER")`), inline PIL resizing + `Image.MAX_IMAGE_PIXELS = settings.MAX_IMAGE_PIXELS` mutation (line 230), Gemini/OpenAI payload building (ignoring `vision_service._build_gemini_payload`/`_build_openai_payload`), HTTP requests (60s/120s), 400 retry logic (single image, then text-only), and raw `resp.json()["candidates"][0]...` / `["choices"][0]...` indexing.
  - [label_scan_service.py](file:///d:/inventory/app/services/label_scan_service.py#L421-L506): `_call_vision_label_batch()` duplicates provider selection (does *not* check `os.environ.get("VISION_PROVIDER")`), HTTP requests (45s/90s), and raw JSON response indexing while calling private `vision_service._build_*` and `_effective_*` methods.
- Impact: Any provider API update (model endpoint, auth header, error format, JSON extraction, SSRF/timeout rule, or Ollama compatibility workaround) must be applied in four places. Divergent behavior already exists (different timeouts, `os.environ` override check present in 3 of 4 places, `KeyError`/`IndexError`-prone direct indexing in bundle/label scan vs `_extract_provider_text()`, Ollama HTTP 400 retry only in bundle AI).
- Confidence: High
- Recommended fix: Extract a small shared `app/services/llm_client.py` (or public method on `VisionService`, e.g., `call_json_prompt(prompt, images=..., provider=..., model=..., timeout=...)`) encapsulating provider resolution, API-key/Ollama guards, payload construction, image encoding, HTTP execution, error detail extraction, and JSON parsing. Replace all 4 call sites with this single interface.
- Effort: M (≤2 days)

### ARCH-04 16-module circular import cluster (SCC) in the frontend ES modules
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - Output of `verify_js_imports.py` (Tarjan SCC over `import`/`export *` edges across all 37 files in `app/static/js/`):
    `['box-actions.js', 'catalog-view.js', 'compartment-actions.js', 'drawer-view.js', 'grid-designer.js', 'home-view.js', 'item-bundle.js', 'item-detail-view.js', 'item-storage-modals.js', 'mobile-views.js', 'rapid-entry-modal.js', 'router.js', 'unit-setup-wizard.js', 'unit-view.js', 'utility-modals.js', 'views-shared.js']`
  - Every primary desktop view, mobile view, modal, and `router.js` mutually import each other.
  - Note: Python has **0** circular import SCCs (even including lazy local imports).
- Impact: Works at runtime today only because ES live bindings and function hoisting defer access until call time, but makes reasoning about module boundaries, standalone unit testing in Node, and refactoring brittle (adding a top-level call or constant initialization can trigger TDZ `ReferenceError`s).
- Confidence: High
- Recommended fix: Break the cycle incrementally without a framework: (1) make `router.js` depend on a lightweight navigation/view registry injected by `app.js` instead of importing view modules directly; (2) expose cross-modal openers (`openMoveBoxModal`, `openAddItemModal`, etc.) through `events.js` action dispatch or a tiny `modal-registry.js` module so views do not import modals and modals do not import views; (3) keep `views-shared.js` pure (no imports from views/modals).
- Effort: M (≤2 days)

### ARCH-05 Oversized, multi-responsibility backend services, frontend JS modules, and stylesheet
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - Backend top files & longest functions (`analyze_arch.py`):
    - [label_scan_service.py](file:///d:/inventory/app/services/label_scan_service.py): 1,567 LOC (40 fn, 2 cls); `analyze_session_photo()` is 241L (L1205–1445), `_resolve_cell_outcome()` 159L (L509–667), `_apply_labels_locked()` 106L (L1459–1564).
    - [location_service.py](file:///d:/inventory/app/services/location_service.py): 1,333 LOC (46 fn, 2 cls); `_save_grid_layout_locked()` is 175L (L737–911), `_update_unlocked()` 105L (L385–489).
    - [vision_service.py](file:///d:/inventory/app/services/vision_service.py): 1,224 LOC (37 fn, 1 cls); `analyze_images()` is 160L (L686–845), `_analyze_pdf_text()` 151L (L1011–1161).
    - [inventory_service.py](file:///d:/inventory/app/services/inventory_service.py): 970 LOC (24 fn); `bulk_create()` is 173L (L290–462).
    - [photo_service.py](file:///d:/inventory/app/services/photo_service.py): 888 LOC (29 fn); `process_and_save()` is 99L (L144–242).
    - [item_bundle_service.py](file:///d:/inventory/app/services/item_bundle_service.py): 674 LOC (10 fn); `analyze_bundle()` is 251L (L349–599), `_invoke_bundle_ai()` 136L (L212–347).
    - Also [document_workflow_service.py](file:///d:/inventory/app/services/document_workflow_service.py) has 3 functions >120L (`create_typeset_from_attachment` 147L, `rotate_attachment` 146L, `save_document_to_item` 124L); [main.py](file:///d:/inventory/app/main.py#L41-L186) `create_app()` is 146L; [middleware.py](file:///d:/inventory/app/core/middleware.py#L37-L171) `__call__()` is 135L.
  - Frontend top files (`analyze_arch.py`): 13 of 37 JS files are ≥1,000 LOC:
    - `drawer-view.js` (2,321 LOC), `mobile-views.js` (2,037), `mobile-unit-setup.js` (2,033), `item-detail-view.js` (1,917), `grid-designer.js` (1,898), `rapid-entry-modal.js` (1,888), `document-studio.js` (1,862), `unit-setup-wizard.js` (1,417), `app.js` (1,332), `label-scan.js` (1,236), `unit-view.js` (1,174), `item-bundle.js` (1,125), `home-view.js` (1,002).
  - Single monolithic stylesheet & HTML shell: `app/static/css/app.css` is **14,115 LOC (275,775 B)** with **45 `@media` blocks** and **42 `!important`** declarations; `app/static/index.html` is **2,026 LOC (133,701 B)**.
- Impact: Slows comprehension, increases merge/regression risk, and concentrates unrelated concerns in single files (e.g., `mobile-unit-setup.js` mixes grid math/GCD-LCM layout, live WebRTC camera HUD, upload queue, API client, and 4-step DOM rendering; `label_scan_service.py` mixes session DB persistence, OCR/PIL image processing, vision HTTP calls, matching heuristics, and location/audit mutations).
- Confidence: High
- Recommended fix: Split incrementally along natural seams:
  - `label_scan_service.py` → session repo/lifecycle, image grid/contact-sheet helpers, label matching/scoring, apply mutation.
  - `location_service.py` → tree/path/reparenting, grid layout designer/persistence, CRUD.
  - `vision_service.py` → shared LLM client (see `ARCH-03`), prompt builders, response parsing/recovery, PDF text extraction.
  - `mobile-unit-setup.js` → extract diagram math (`diagram-layout.js`), upload queue/camera helper, and step renderers.
  - `app.css` → split by layer (`base.css`, `components.css`, `views.css`, `mobile.css`, or loaded via CSS `@import` / `<link>` — still zero-build).
- Effort: L (≤1 week) done incrementally per module.

### ARCH-06 Widespread repository bypass and inconsistent `db.commit()` ownership in `app/services/`
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - Only 2 repositories exist: `item_repository.py` (299 LOC) and `location_repository.py` (112 LOC) — 411 LOC total (2.3% of Python LOC).
  - Raw SQLAlchemy query/mutation calls inside `app/services/` and `app/api/` (`analyze_arch.py`):
    - Totals: `select(` = **50**, `db.get(` = **11**, `update(` = **7**, `delete(` = **6**, `db.execute(` = **63**, `db.add(` = **43**, `db.delete(` = **6**, `db.commit(` = **11**, `db.flush(` = **64**.
    - Top bypassers: `location_service.py` (13 `select(`, 5 `update(`, 19 `db.execute(`, 8 `db.commit(`), `inventory_service.py` (9 `select(`, 11 `db.execute(`, 17 `db.add(`, 20 `db.flush(`), `auth_session_service.py` (10 `select(`, 2 `db.get(`, 10 `db.execute(`, 1 `db.commit(`), `unit_setup_service.py` (5 `select(`, 5 `db.get(`, 7 `db.execute(`, 1 `db.commit(`), `capture_session_service.py` (3 `select(`, 2 `db.get(`, 4 `db.execute(`), `label_scan_service.py` (3 `select(`, 1 `db.get(`, 4 `db.execute(`, 1 `db.commit(`), `document_workflow_service.py` (3 `select(`, 6 `db.add(`), `photo_service.py` (4 `select(`).
    - Direct query in API layer: [system.py](file:///d:/inventory/app/api/system.py#L67) runs `db.execute(text("SELECT 1"))` (minor health ping).
  - Transaction ownership conflict: `get_db()` ([database.py](file:///d:/inventory/app/core/database.py#L39-L48)) and `session_scope()` ([database.py](file:///d:/inventory/app/core/database.py#L51-L60)) already own `commit()`/`rollback()`, yet 4 services call `db.commit()` directly (11 call sites total, 8 in `location_service.py`: lines 282, 374, 380, 496, 640, 733, 946, 1221; plus `auth_session_service.py:232`, `label_scan_service.py:1456`, `unit_setup_service.py:456`).
- Impact: Having a thin repository layer that covers only a fraction of queries creates dual conventions; more importantly, services that call `db.commit()` internally cannot be composed inside a single atomic caller transaction (e.g., if a multi-step operation fails after calling `location_service`, earlier commits cannot roll back).
- Confidence: High
- Recommended fix: Decide explicitly on pragmatic layering for a solo-dev app: either adopt repositories consistently for session tables (`session_repository.py`) or drop the pretense for trivial `db.get`/`select` inside domain services while reserving repositories for complex queries. Regardless, standardize transaction ownership: services should `flush()` and let `get_db()` / `session_scope()` commit (with narrow documented exceptions only where a lock-release requires immediate durability before returning).
- Effort: M (≤2 days)

### ARCH-07 Cross-module private (`_*`) imports and duplicated small Python helpers
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - Cross-module `from ... import _*` (`check_dups.py`):
    - [label_scan_service.py](file:///d:/inventory/app/services/label_scan_service.py#L42-L45): imports `_OCR_LOCK`, `_GRID_SLOT_LOCK`, `_extract_json_object`, `_validate_model_name`, and accesses 7 private attrs on `vision_service` (`_build_gemini_payload`, `_build_ollama_chat_payload`, `_build_openai_payload`, `_effective_gemini_key`, `_effective_ollama_model`, `_effective_ollama_url`, `_effective_openai_key`).
    - [item_bundle_service.py](file:///d:/inventory/app/services/item_bundle_service.py#L28-L31): imports `_is_global_ip`, `_extract_json_object`, `_validate_model_name`, and accesses 7 private attrs on `vision_service` (`_build_ollama_chat_payload`, `_effective_gemini_key`, `_effective_ollama_image_max_dim`, `_effective_ollama_model`, `_effective_ollama_url`, `_effective_openai_key`, `_extract_pdf_text_and_images`).
    - [middleware.py](file:///d:/inventory/app/core/middleware.py#L10): imports `_error_payload` from `app.core.exceptions`.
    - [security.py](file:///d:/inventory/app/core/security.py#L12): imports `_parse_host_header` from `app.core.network`.
  - Duplicated UTC/SQLite timestamp helpers (`_as_utc` / `_db_ts`): defined identically in 4 services (`auth_session_service.py:31-39`, `capture_session_service.py:17-25`, `label_scan_service.py:52-60`, `unit_setup_service.py:33-41`) plus `_as_utc` in `app/schemas/common.py:10`.
  - Function-local lazy imports in [image_lookup_service.py](file:///d:/inventory/app/services/image_lookup_service.py#L499) and [image_lookup_service.py](file:///d:/inventory/app/services/image_lookup_service.py#L532-L533) (`inventory_service`, `location_service`) — not currently cyclic, just deferred coupling.
- Impact: Private names (`_*`) communicate internal implementation details, yet refactoring them breaks sibling services. Duplicated `_as_utc`/`_db_ts` helpers clutter 4 files and risk subtle drift.
- Confidence: High
- Recommended fix: Move `as_utc` and `db_timestamp` into `app/core/database.py` (alongside `utc_now`); promote cross-module functions/locks to public names (without leading `_`) or public context managers (e.g., `grid_slot_lock()`, `ocr_lock()`).
- Effort: S (≤½ day)

### ARCH-08 Duplicated companion JS utilities, raw `fetch()` calls, and parallel mobile/desktop view code
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - [mobile-unit-setup.js](file:///d:/inventory/app/static/js/mobile-unit-setup.js) (2,033 LOC) defines its own `showToast` (duplicating `dom.js`), `apiJson` (duplicating `api.js`), and `isSafeHttpUrl` (also in [label-capture-page.js](file:///d:/inventory/app/static/js/label-capture-page.js#L42-L44)), and uses 6 raw `fetch()` calls directly.
  - Raw `fetch()` appears in 7 JS modules (`api.js`, `app.js`, `capture-page.js`, `document-studio.js`, `home-view.js`, `label-capture-page.js`, `mobile-unit-setup.js`).
  - `mobile-views.js` (2,037 LOC) duplicates readonly item-parts markup/rendering with `item-detail-view.js` (8 shared 3-line normalized blocks, e.g. `item-part-readonly-row` / `item-part-name`) and maintains a parallel render tree for phone viewports (`<768px`).
  - Minor helper duplication: `formatBytes`/`fmtBytes` (`views-shared.js`, `item-bundle.js`); `normalize*` helpers across 4 files (`grid-designer.js`, `mobile-views.js`, `rapid-entry-modal.js`, `unit-setup-wizard.js`).
- Impact: Fixes to toast behavior, error parsing, safe-URL validation, or item-parts display have to be remembered in multiple places (e.g., standalone phone handoff pages drift from main SPA behavior).
- Confidence: High
- Recommended fix: Reuse `dom.js` (`showToast`) and a shared `isSafeHttpUrl` helper across `mobile-unit-setup.js` and `label-capture-page.js`; share item-parts rendering HTML in `views-shared.js`; consolidate `fmtBytes`/`formatBytes`. (Keep `mobile-unit-setup.js` free of `state.js`/auth-cookie assumptions since `setup.html` is token-scoped.)
- Effort: S (≤½ day)

### ARCH-09 `window` namespace pollution (350 globals exposed by `app.js`)
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - [app.js](file:///d:/inventory/app/static/js/app.js#L1321-L1324):
    ```js
    window.syncThemeButtons = initTheme;
    Object.assign(window, { state }, APP_ACTIONS);
    ```
  - `APP_ACTIONS` ([app.js](file:///d:/inventory/app/static/js/app.js#L969)) has **348 keys**, so 350 properties (`state`, `syncThemeButtons`, + 348 handlers) are copied onto `window`.
  - Meanwhile, `verify_js_imports.py` found **0** inline `on*` event handlers in HTML files or JS template strings (the app already uses delegated `data-action` handlers via `events.js`).
  - `utility-modals.js` references `window.syncThemeButtons` instead of importing or calling a registered action.
- Impact: Unnecessarily widens global attack/collision surface in the browser (e.g., any future browser API or extension colliding with generic names like `state`, `closeModal`, `setTheme`) and obscures true module dependencies (`utility-modals.js` calling a global rather than an explicit import/action).
- Confidence: High
- Recommended fix: Replace `window.syncThemeButtons` with an explicit import/callback or `events.js` action, and drop `Object.assign(window, { state }, APP_ACTIONS)` (or gate it behind a debug flag if desired for console inspection).
- Effort: S (≤½ day)

### ARCH-10 Minor dead code across Python, JS, and CSS
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - Python (`vulture --min-confidence 80`): 2 unused variables — `connection_record` ([database.py](file:///d:/inventory/app/core/database.py#L20), standard SQLAlchemy listener signature, can prefix `_`), `app_instance` ([main.py](file:///d:/inventory/app/main.py#L48), FastAPI lifespan signature, can prefix `_`).
  - Python (`ruff check --select F401,F841`): 0 unused imports or local variables.
  - Python (from `vulture --min-confidence 60`, confirmed with repo-wide search):
    - [photo_service.py](file:///d:/inventory/app/services/photo_service.py#L837): `delete_attachment_files` — 0 callers in `app/` or `tests/`.
    - [search_service.py](file:///d:/inventory/app/services/search_service.py#L58): `_extract_meaningful_tokens` — 0 callers in `app/` or `tests/`.
    - [security.py](file:///d:/inventory/app/core/security.py#L177): `verify_session_token` — 0 callers in `app/` or `tests/`.
    - [photo_service.py](file:///d:/inventory/app/services/photo_service.py#L458): `crop_and_save` — 0 callers in `app/`, 6 references in `tests/test_drawer_photos_and_vision.py` (superseded by `crop_many_and_save`).
    - [document_ocr_service.py](file:///d:/inventory/app/services/document_ocr_service.py#L42): `OcrLineGroup.x_right` — assigned at lines 306 & 341, never read.
  - JS (`resolve_barrels.py`, 516 named exports total, resolving through `views.js`/`modals.js`):
    - 2 exports with 0 refs anywhere (including `tests/`): `a11y.js: _resetDialogStackForTests`, `events.js: unregisterAction`.
    - 27 exports referenced only inside their own file (over-exported internals, e.g. `state.js: loadJsonStorage`, `getLocationAncestors`, `extractCategories`, `ROOM_EMOJI_KEYWORDS`; `router.js: saveLastRoute`; `rapid-entry-modal.js: renderRapidPhotoPreviews`, `revokeRapidBlobUrls`).
    - 18 exports referenced only by `tests/` (intentional test seams).
  - CSS (`analyze_arch.py` token scan):
    - `app.css`: 15 of 1,291 class selectors absent from all HTML/JS even excluding possible dynamic prefixes (`amber-spotlight`, `assign-flow-card`, `assign-flow-container`, `assign-flow-count`, `assign-flow-footer`, `assign-flow-meta`, `assign-flow-name`, `assign-flow-question`, `assign-flow-thumb`, `assign-room-btn`, `assign-room-btn-new`, `assign-room-buttons`, `subtle-photo-pill`, `yellow-group-box`, `yellow-group-label`); 0 absent IDs.
    - `unit-setup.css`: 0 absent classes (ignoring dynamic prefixes) and 0 absent IDs.
- Impact: Very low runtime impact; mild maintenance noise and misleading API surface (e.g., dead `delete_attachment_files` and `verify_session_token` look active until inspected).
- Confidence: High (Python/JS), Medium (CSS — regex sampling could miss runtime-assembled class names, though the `assign-flow-*` / `yellow-group-*` families look genuinely retired).
- Recommended fix: Delete confirmed unused functions/helpers and stale CSS rules after verifying git history or visual smoke test; drop unnecessary `export` keywords from the 27 internal JS functions (keep test-only exports documented or leave as-is); prefix unused listener args with `_`.
- Effort: S (≤½ day)

### ARCH-11 Compatibility barrel modules (`views.js`, `modals.js`) used only by `app.js`
- Severity: Info
- Status: CONFIRMED
- Evidence:
  - [views.js](file:///d:/inventory/app/static/js/views.js#L1-L10) (6 `export *` lines) and [modals.js](file:///d:/inventory/app/static/js/modals.js#L1-L7) (3 `export *` lines) are only imported by `app.js`.
- Impact: Negligible runtime cost in HTTP/2 or local loopback; slight indirection when tracing where a symbol is defined or checking unused exports.
- Confidence: High
- Recommended fix: Optionally import directly from the focused view/modal modules in `app.js` and remove the barrels when convenient.
- Effort: S (≤½ day)

---

## Could not check
- Runtime circular-import / TDZ ordering risks across all ES module load sequences (only static import graph SCC analysis was run; no browser or Node load-order fuzzing).
- Semantic/behavioral equivalence between `mobile-unit-setup.js` and `unit-setup-wizard.js` beyond textual block overlap, API paths, and helper names (would require manual walkthrough of every state transition in both flows).
- Full CSS dead-selector verification for the 117 `app.css` and 7 `unit-setup.css` selectors whose hyphenated prefixes appear dynamically in template literals (would require runtime DOM coverage in a browser).
- `mypy` type checking and broader `ruff` rules (outside this brief; dead-code scope ran `vulture` and `ruff --select F401,F841`).
- Unreferenced Python methods/functions in `app/db/migrations.py` or `tests/` helper modules outside `app/` and `run.py`.
- `app/static/sw.js` cache-list drift relative to JS/CSS splitting (verified all 37 JS files are currently listed in `sw.js`, no runtime SW test performed).

## Redesign signal
**No redesign required.** All 11 findings are amenable to targeted fixes (≤½ day) or incremental refactors (≤2 days per seam, up to ~1 week total if splitting every large service/view):
- The backend has **zero circular imports** (even including lazy imports), clean FastAPI router separation (`api` never imports `models`), zero unused imports/locals (`ruff F401,F841` passes), and a compact 17.6k-LOC footprint.
- The frontend uses zero-build ES modules with clean `data-action` event delegation (**zero** inline `on*` handlers in HTML/JS) and a working service worker shell.
- The highest-value structural fixes are all small, surgical, and independent: (1) stop `logging_config.py` from leaving `wims.security` pointed at production `logs/wims.log` (eliminating O1), (2) extract a single shared LLM client helper for the 4 duplicated provider blocks, (3) break the `core -> services -> main` inversion, and (4) break the JS 16-file SCC via a lightweight router/modal action registry before incrementally splitting the oversized view and service files.
