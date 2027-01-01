# Tests — Phase 2

## Scope & method
- Target: WIMS (`d:\inventory`) at commit `942481f` plus uncommitted frontend changes and untracked `tests/test_pr5a_frontend_logic.py`, `tests/test_pr5b_accessibility.py` (48 `test_*.py` files total).
- Isolation: Executed pytest strictly via `pytest_isolated.py` with `AUDIT_TEST_DIR` pointing at scratch folders (`iso1`, `iso2`) and `DATABASE_URL` set to `sentinel.db` in each folder. Never opened `d:\inventory\data\**` or connected to ports `8000`/`443`/`8443` or `*.ts.net`. Read `d:\inventory\logs\wims.log` metadata and `"client_ip":"testclient"` counts read-only.
- Static & dynamic checks:
  - Full suite with coverage (`coverage run --source=app`), JSON/HTML/text reports in scratch (`SCRATCH\p2\tests\coverage_report.txt`, `coverage.json`, `htmlcov/`).
  - Second full suite run (`iso2`) with `-W default` and `--durations=20` to surface suppressed warnings, measure non-instrumented timings, and compare pass/fail stability.
  - AST/regex audit of all 48 test files (frontend mock-DOM Node execution vs source-text greps, sleeps, skips, concurrency primitives, migration tests, `engine`/`SessionLocal` references).
  - Re-verification of O1 (production log leak) and O2 (CI vs `requirements.lock` / `pyproject.toml`).
- Note on timings: 9 parallel audit subagents ran concurrently during `iso1` and `iso2`, so total wall-clock times (`100.39s` / `95.11s`) reflect shared CPU compared to Phase 1's solo `49.17s`.

## Checks run
| Command | Result |
|---|---|
| `PRE_SENTINEL_EXISTS` / `POST_SENTINEL_EXISTS` (`iso1\sentinel.db`) | `False` → `False`; only `backups/`, `certs/`, `logs/`, `uploads/` created. No `-wal`/`-shm`. |
| `d:\inventory\logs\wims.log` metadata before/after `iso1` | Unchanged: `4,766,675 B`, `2026-12-27T16:28:40.0830932Z` (total `testclient` lines: `1,607`; `2026-12-27`: `122`). |
| `coverage run --source=app pytest_isolated.py -q --durations=25` (`iso1`) | Exit `0`, `342 passed in 100.39s`. `iso1\logs\wims.log` captured `132` lines (`122` with `"client_ip":"testclient"`, all from `wims.security`). |
| `coverage report --show-missing --sort=cover` | **87.4%** total (`8,945 / 10,231` stmts, `1,286` missed, `11` excluded). |
| `pytest_isolated.py -q --durations=20 -W default` (`iso2`) | Exit `0`, `342 passed, 6 warnings in 95.11s`; `iso2\sentinel.db` `False`. No flakiness observed across 2 runs. |
| Lockfile / `pyproject.toml` / installed `.venv` comparison | Confirmed drift (`sqlalchemy>=2.0.30,<2.1.0` vs `2.1.8`; `pillow>=10.4.0,<12.0.0` vs `13.0.0`; `ruff`/`mypy` not in `.venv`). |
| AST/regex scan of `tests/*.py` & `app/static/js/*.js` | 29/37 JS modules directly imported in Node mock-DOM tests; 8/37 not directly imported; 0 real-browser E2E tests. |

### Coverage by package (`iso1`)
| Package | Files | Stmts | Covered | Cover |
|---|---:|---:|---:|---:|
| `app/models` | 5 | 167 | 167 | 100.0% |
| `app/api` | 9 | 566 | 550 | 97.2% |
| `app/schemas` | 10 | 1,044 | 1,009 | 96.6% |
| `app/core` | 9 | 1,078 | 989 | 91.7% |
| `app/repositories` | 3 | 257 | 235 | 91.4% |
| `app/db` | 3 | 384 | 327 | 85.2% |
| `app/services` | 18 | 6,605 | 5,574 | 84.4% |
| `app/main.py` | 1 | 130 | 94 | 72.3% |
| **Total** | **58** | **10,231** | **8,945** | **87.4%** |

### Modules under 85% coverage
| Module | Cover | Miss / Stmts | Notable uncovered areas |
|---|---:|---:|---|
| `app/services/scanner_service.py` | 54.2% | 49 / 107 | SANE discovery/scan, PowerShell JSON errors, timeouts, missing output (`139-235, 260-327`) |
| `app/main.py` | 72.3% | 36 / 130 | `_auto_backup_loop` (`88-108`), loop/shutdown exception handlers (`55-62, 113-125`), CORS (`141`), `/phone` guard (`175-176`) |
| `app/services/item_bundle_service.py` | 73.7% | 106 / 403 | Gemini/OpenAI HTTP paths (`263-296`), URL/parser error branches |
| `app/services/vision_service.py` | 75.0% | 152 / 609 | PDF Ollama HTTP errors (`1099-1132`), provider failure modes (`634-659, 862-901`) |
| `app/services/label_scan_service.py` | 76.2% | 228 / 959 | `_run_rapidocr_on_crop` (`253-288`), `_run_rapidocr_tiled` (`300-363`), vision batch fallbacks (`1309-1336`) |
| `app/core/tls.py` | 80.6% | 12 / 62 | Cert generation/regeneration & SAN mismatch paths (`15-35, 53-54, 71-73`) |
| `app/core/database.py` | 81.0% | 8 / 42 | `get_db()` (`40-48`) is 0% covered because `client` overrides it everywhere |
| `app/services/image_lookup_service.py` | 81.1% | 79 / 419 | Error/fallback branches across Commons/Wikipedia/Openverse |
| `app/services/photo_service.py` | 81.9% | 113 / 623 | Error handling, edge codecs, cleanup fallbacks |
| `app/services/document_workflow_service.py` | 83.2% | 53 / 316 | Scanned-PDF typesetting (`247-285`) |
| `app/db/migrations.py` | 84.1% | 27 / 170 | Legacy `ALTER TABLE` & v4 photo backfill (`25-27, 52, 65, 74, 83-98, 109-119, 170-175`), lock contention (`268-277`), Postgres branch (`291-292`) |

### Critical journey (J1–J12) test mapping
| Journey | Backend tests | Frontend tests | Gaps |
|---|---|---|---|
| J1 Find item | `test_search_api.py`, `test_pagination.py`, `test_box_labels_and_search.py` | Node mock-DOM (`test_regression.py:3357,3696`) | No real-browser desktop/phone search check |
| J2 Add manually / bulk | `test_items_api.py`, `test_regression.py:95,222`, `test_unit_core.py:10`, `test_final_hardening.py:88` | Node mock-DOM (`test_phase7_ux.py:121`) | Well covered |
| J3 Space/unit + grid designer | `test_locations_api.py`, `test_grid_layout.py`, `test_audit_hardening.py:194`, `test_pr1_p0_fixes.py:64` | Node mock-DOM (`test_regression.py:1630,1893,2299`, `test_phase7_ux.py:301`) | Real browser drag/drop/undo/resize untested |
| J4 Phone QR photo capture | `test_photos_api.py`, `test_persistent_sessions.py`, `test_auth_and_rate_limit.py:90` | Syntax/SW checks only | `capture-page.js` not executed in Node or browser |
| J5 Guided unit setup on phone | `test_unit_setup_api.py`, `test_persistent_sessions.py`, `test_regression.py:3116,3126,4488` | Regex checks (`test_pr5a_frontend_logic.py:230`) | `mobile-unit-setup.js`, `unit-setup-wizard.js` not executed |
| J6 AI drawer / label auto-scan | Mocked (`test_drawer_photos_and_vision.py`, `test_label_scan.py`, `test_container_parts_scan.py`, `test_item_bundle_import.py`, `test_photo_group_box_and_list_scan.py`) | Node mock-DOM for `label-scan.js`, `item-bundle.js`, `rapid-entry-modal.js` | Real Ollama, OCR crop/tiled (`label_scan_service.py:253-363`), `label-capture-page.js` untested |
| J7 Move / convert / attach / detach | `test_box_conversion_and_move.py`, `test_loose_containers_attach_detach.py`, `test_nested_subcontainers.py`, `test_room_placement_and_boxes.py`, `test_pr1_p0_fixes.py:32,362` | Node mock-DOM | Well covered |
| J8 Verify + audit history | `test_items_api.py`, `test_models.py`, `test_regression.py:69,3262,3310` | Node mock-DOM (`test_phase7_ux.py:262`) | Well covered |
| J9 Documents attach/enhance/OCR/PDF | `test_document_*.py`, `test_documents_api.py`, `test_phase2_robustness.py`, `test_pr3_orphan_cleanup.py:84` | Regex/ARIA only (`test_pr5b_accessibility.py:140`) | Scanned-PDF typesetting (`247-285`), `document-studio.js` not executed |
| J10 Delete item/location | `test_regression.py:58,328,404,3310`, `test_pr1_p0_fixes.py:32`, `test_pr3_orphan_cleanup.py` | Node confirm guard (`test_pr5a_frontend_logic.py:495`, `test_phase4_accessibility.py:104`) | Well covered |
| J11 Backup & restore | `test_unit_core.py:76`, `test_auto_and_ui_backup.py`, `test_final_hardening.py:51`, `test_pr4_perf_and_backups.py:443,534` | Regex check (`test_auto_and_ui_backup.py:87`) | `_auto_backup_loop` untested; restore test only extracts zip & queries SQLite (never boots app); no restore tooling |
| J12 PIN auth / logout / revoke / mobile | `test_auth_and_rate_limit.py`, `test_tier3_security_foundation.py`, `test_regression.py:4436,4488,4952` | Node mobile view (`test_regression.py:3696`); PIN modal regex (`test_pr5a_frontend_logic.py:484`) | Real browser cookie/`Secure`/SameSite flow untested |

### Isolation check (`sentinel.db`)
- Both `iso1` and `iso2` confirmed `sentinel.db` was **not created** (no `-wal`/`-shm` either). No test in the suite bypassed `conftest.py`'s `test_engine` / `get_db` override to hit the global `engine` or `SessionLocal`. Note: `app/core/database.py:52-54` `session_scope(bind=None)` still defaults to global `SessionLocal()`, so future callers omitting `bind` would silently hit the configured DB.

### Slowest tests (`iso2`, non-instrumented)
Top 5 OCR/PDF tests total **36.7s (~39% of `iso2` runtime)**:
1. `12.00s` `tests/test_document_enhance.py::test_auto_orient_rotates_sideways_and_upside_down_pages_upright`
2. `8.90s` `tests/test_document_pdf.py::test_build_typeset_pdf_layout_matched_and_clean_reflow`
3. `7.37s` `tests/test_documents_api.py::test_detect_corners_enhance_and_save_dual_pdfs`
4. `5.06s` `tests/test_phase2_robustness.py::test_create_typeset_cleans_intermediate_enhanced_files_and_caps_pdf_pages`
5. `4.34s` `tests/test_documents_api.py::test_create_typeset_pdf_from_existing_attachment`

## Findings

### TEST-01 No legacy-schema upgrade tests for migrations v1→v13
- Severity: High
- Status: CONFIRMED
- Evidence: Every migration test (`tests/test_architecture_and_security.py:24`, `tests/test_label_scan.py:53`, `tests/test_phase3_performance.py:36`, `tests/test_room_placement_and_boxes.py:167`, `tests/test_final_hardening.py:37`, `tests/test_pr4_perf_and_backups.py:59`) calls `run_migrations()` on an empty database, where `_migration_001_initial_schema` (`app/db/migrations.py:18`) executes `Base.metadata.create_all(bind=conn)` and creates all v13 tables/columns immediately. In `coverage_report.txt`, `app/db/migrations.py` misses lines `25, 27, 52, 65, 74, 83-98, 109, 112, 119, 170, 175` (all `ALTER TABLE` branches, the entire `_migration_004_location_photos` data backfill, and the duplicate-coordinate guard in v7), plus `268-277` (cross-process `.migrate.lock` contention/stale-lock recovery) and `291-292` (PostgreSQL lock).
- Impact: For the single-household live database (`data/inventory.db` + ~1,180 photos), an upgrade regression in a future or legacy migration could fail startup or drop/unmap photo references without tests catching it.
- Confidence: High
- Recommended fix: Add parameterized upgrade tests that seed synthetic v1, v3, v6, v10, and v11 SQLite schemas with rows (including legacy `container_photo`/`context_photo` values and duplicate grid coordinates), run `run_migrations()`, and assert row preservation, backfilled `location_photos`, and v13 indexes/constraints. Add a stale `.migrate.lock` recovery test.
- Effort: M

### TEST-02 Bare `pytest` pollutes production `logs/wims.log` via unswapped `wims.security` handler (O1 confirmed)
- Severity: Medium
- Status: CONFIRMED
- Evidence: `app/core/logging_config.py:89` executes `logger = configure_logging()` at module import time—before `tests/conftest.py:40` (`setup_test_directories`) sets `settings.LOG_DIR` to a temp dir. `configure_logging()` (`app/core/logging_config.py:66-85`) attaches the production `RotatingFileHandler` (`d:\inventory\logs\wims.log`) to both `wims` and `wims.security`. When `setup_test_directories` re-calls `configure_logging()`, lines `31-48` swap the handler **only on `wims`**, leaving `wims.security` pointing at the real file; teardown (`tests/conftest.py:81-87`) also only removes `RotatingFileHandler` from `wims`. Production `d:\inventory\logs\wims.log` contains `1,607` `"client_ip":"testclient"` lines (`122` on `2026-12-27`). Running via `pytest_isolated.py` (which overrides `settings.LOG_DIR` pre-import) captured **all `132` lines** (`122` `"client_ip":"testclient"` + `10` events such as `backup_created`) in `iso1\logs\wims.log`, all from `wims.security`, while leaving production `wims.log` unchanged.
- Impact: Any contributor running `pytest -v` (per `AGENTS.md` and CI) writes fake `auth_unauthorized`, `backup_created`, and rate-limit events into the live audit log, accelerating log rotation and obscuring real tailnet/household incidents.
- Confidence: High
- Recommended fix: Update `configure_logging()` (`app/core/logging_config.py:31-48`) to swap the `RotatingFileHandler` on `wims.security` (and any external logger sharing the old handler), stop running `configure_logging()` unconditionally at import time (or guard it cleanly), and set `LOG_DIR` in `tests/conftest.py` (or `pytest_env`) before importing `app`. Also clean up `wims.security` handlers in `conftest.py` teardown.
- Effort: S

### TEST-03 No real-browser E2E tests; 8/37 JS modules not directly executed in Node
- Severity: Medium
- Status: CONFIRMED
- Evidence: Zero Playwright/Puppeteer/Selenium tests exist in `tests/`. Frontend behavioral tests run `subprocess.run([node_exe, "--input-type=module", "-e", ...])` against hand-rolled `makeEl` DOM stubs. Of 37 modules under `app/static/js/`, **29** are directly imported in Node test scripts and **8** are not: `capture-page.js`, `document-studio.js`, `icons.js`, `label-capture-page.js`, `mobile-unit-setup.js`, `photo-compress.js` (0 references anywhere in `tests/*.py`), `theme-init.js`, and `unit-setup-wizard.js`. Additionally, several assertions in `test_pr5a_frontend_logic.py` (e.g., lines `230`, `400`, `484`), `test_pr5b_accessibility.py` (lines `73`, `126`, `140`, `155`, `337`), `test_phase4_accessibility.py`, `test_phase7_ux.py`, and `test_regression.py` are regex/string source-greps rather than behavioral checks. `tests/test_regression.py:281-286` contains a vacuously passing check: it asserts all inline `on*=` HTML handlers are on `window`, which always passes because inline handlers were removed (empty set).
- Impact: Regressions in real DOM events, CSS layout/overflow, focus trapping, camera/file-picker handoffs, service-worker behavior, and the standalone mobile/document modules (`photo-compress.js`, `mobile-unit-setup.js`, `document-studio.js`, `capture-page.js`, `label-capture-page.js`) can pass the entire suite undetected.
- Confidence: High
- Recommended fix: Add a focused Playwright smoke suite (desktop + mobile viewport) covering J1, J2, J3, J4/J5 handoff, J9 Document Studio, and J12 PIN unlock against a scratch instance. Add direct Node tests for `photo-compress.js` and the non-imported mobile/document modules; remove/update the vacuous inline-handler check in `test_regression.py:281-286`.
- Effort: L

### TEST-04 CI installs unpinned `requirements.txt`, skips lockfile/`mypy`/Node setup, and drifts from `pyproject.toml` (O2 confirmed)
- Severity: Medium
- Status: CONFIRMED
- Evidence: `.github/workflows/ci.yml:19-27` installs unbounded `requirements.txt` (18 packages), runs `ruff check app run.py`, `pytest -v`, and `pip-audit -r requirements.txt`. It does not install or audit `requirements.lock` (50 pinned packages), does not run `mypy` (configured in `pyproject.toml:44-51`), and has no `actions/setup-node` step (30+ Node-based tests depend implicitly on whatever Node version `ubuntu-latest` ships, silently `pytest.skip`ping if missing). `pyproject.toml` declares `sqlalchemy>=2.0.30,<2.1.0` and `pillow>=10.4.0,<12.0.0`, while `requirements.lock` and `.venv` contain `SQLAlchemy==2.1.8` and `pillow==13.0.0`. `ruff` and `mypy` are not installed in `.venv`.
- Impact: CI can test different major library versions than production (and silently skip all Node behavioral checks if Node disappears or changes major), reducing confidence in CI green builds.
- Confidence: High
- Recommended fix: Install and audit `requirements.lock` in `.github/workflows/ci.yml`, reconcile `pyproject.toml` upper bounds with tested/locked majors, add `actions/setup-node` with a pinned Node LTS, and add a `mypy` job.
- Effort: S

### TEST-05 Operational runtime paths untested (`_auto_backup_loop`, restore-and-boot, `get_db`, `tls.py`, `run.py`)
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - `app/main.py` (72.3%): `_auto_backup_loop` (`88-108`), asyncio/shutdown exception handlers (`55-62, 113-116, 119-121, 125`), CORS setup (`141`), `/phone` redirect guard (`175-176`), and `get_local_ip` (`194`) have 0 coverage.
  - `tests/test_pr4_perf_and_backups.py:443` extracts the backup zip and queries SQLite directly—it never boots `create_app()` against the restored DB + `uploads/` directory.
  - `app/core/database.py:40-48` (`get_db()`) is 0% covered because `tests/conftest.py:118` overrides it in `client`.
  - `app/core/tls.py` (80.6%): cert generation/regeneration and SAN mismatch logic are untested.
  - `run.py` has zero references in `tests/`.
  - `app/db/backup.py` (85.8%): `_sha256_file` (`22-26`) and error/rollback paths (`72, 84, 97-98, 137, 154, 162, 169-170, 194-196`) are untested.
- Impact: Silent failures in the 24h auto-backup loop, TLS cert renewal, or disaster recovery (restoring a backup archive into a running instance) would not be caught before a real failure.
- Confidence: High
- Recommended fix: Add a lifecycle test running `create_app()` with a scratch file-backed SQLite DB to exercise `_auto_backup_loop` once; add a restore smoke test that boots `create_app()` against an extracted backup archive and hits `/api/v1/health`, `/api/v1/items`, and `/uploads/...`; add unit tests for `get_db()` commit/rollback and `ensure_lan_tls_cert()`.
- Effort: M

### TEST-06 Lower coverage in scanner, bundle, vision, label-scan OCR, and scanned-PDF services (54%–83%)
- Severity: Medium
- Status: CONFIRMED
- Evidence: Per `coverage_report.txt`, the largest service modules account for most missed statements: `scanner_service.py` (54.2%, 49 miss), `item_bundle_service.py` (73.7%, 106 miss — Gemini/OpenAI paths `263-296`), `vision_service.py` (75.0%, 152 miss — PDF Ollama error branches `1099-1132`), `label_scan_service.py` (76.2%, 228 miss — `_run_rapidocr_on_crop` `253-288`, `_run_rapidocr_tiled` `300-363`, batch fallbacks `1309-1336`), `image_lookup_service.py` (81.1%, 79 miss), `photo_service.py` (81.9%, 113 miss), and `document_workflow_service.py` (83.2%, 53 miss — scanned-PDF typesetting `247-285`). Note: `scanner_service.py` is low immediate risk in production since `SCANNER_ENABLED=false`.
- Impact: Error handling and fallback branches (provider HTTP errors, malformed OCR outputs, corrupt scanned PDFs) are the least tested parts of the codebase and most likely to fail when external services or edge inputs misbehave.
- Confidence: High
- Recommended fix: Add mocked tests for `_run_rapidocr_on_crop`/`_run_rapidocr_tiled`, `vision_service` PDF Ollama HTTP errors, `item_bundle_service` cloud-provider failures, and `document_workflow_service` scanned-PDF typesetting (`enhance_first=True` and `False`).
- Effort: M

### TEST-07 Blanket `DeprecationWarning` filter masks 4 Starlette `cookies=` warnings; SSRF test leaks a socket
- Severity: Low
- Status: CONFIRMED
- Evidence: `pytest.ini:6-8` sets `ignore::DeprecationWarning`. Running `pytest_isolated.py -W default` revealed 6 warnings:
  - 1× `StarletteDeprecationWarning` (`fastapi/testclient.py:1` — httpx2 notice, separately ignored in `pytest.ini:8`).
  - 4× `DeprecationWarning: Setting per-request cookies=<...> is being deprecated` (`starlette/testclient.py:518`) in `test_regression.py` (`test_regression_revocation_cache_wipe_and_logout_rate_limit`, `test_regression_unit_setup_scope_and_completion_invalidation`, `test_regression_accounts_mode_user_lifecycle_and_non_ascii_cookie`) and `test_tier3_security_foundation.py::test_server_side_revocable_sessions_and_per_device_revocation`.
  - 1× `ResourceWarning: unclosed <socket.socket ... laddr=('127.0.0.1', 31883)>` in `tests/test_tier2_security_hardening.py:118` (`srv.shutdown()` called without `srv.server_close()`).
- Impact: Blanket warning suppression hides upcoming breaking deprecations in Starlette/FastAPI/SQLAlchemy upgrades; leaked sockets trigger warnings under strict runs.
- Confidence: High
- Recommended fix: Remove blanket `ignore::DeprecationWarning` in `pytest.ini` (narrow to specific third-party notices if needed), migrate per-request `cookies=` calls to `client.cookies`, and call `srv.server_close()` in `tests/test_tier2_security_hardening.py:118`.
- Effort: S

### TEST-08 Suite maintainability & speed: 5,115-line `test_regression.py`, duplicated `node --check`, sparse concurrency tests
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - `tests/test_regression.py` is **5,115 lines / 86 tests** (~25% of the suite), mixing API, security, OCR/PDF, and inline Node DOM tests.
  - Top 5 OCR/PDF tests take ~36.7s of `iso2`'s `95.11s` (`test_auto_orient` alone is `12.0s` in both runs).
  - Multiple Node tests rely on wall-clock sleeps (`tests/test_pr5a_frontend_logic.py:363` `380ms`, `tests/test_regression.py:620,630` `250ms`/`120ms`).
  - `node --check` / `sw.js` checks are duplicated across 6 files (`test_frontend_csp_and_modularity.py:35`, `test_unit_core.py:102`, `test_regression.py:128`, `test_documents_api.py:218`, `test_drawer_contents_capture.py:220`, `test_label_scan.py:457`).
  - Concurrency testing covers only 3 `ThreadPoolExecutor` tests (`test_pr2_11_first_admin_bootstrap_race_is_serialized`, `test_pr4_14_wal_race_location_delete_vs_save_grid_layout`, `test_concurrent_health_checks_use_distinct_probe_files`) and 1 `asyncio.gather` test (`test_drawer_photos_and_vision.py:446`).
- Impact: Slower iteration, harder navigation of regression tests, and limited coverage of WAL race conditions (e.g., item move/delete vs photo upload, concurrent session revocation).
- Confidence: High
- Recommended fix: Split `test_regression.py` by domain, mark heavy OCR/PDF tests `@pytest.mark.slow` for optional fast local runs, consolidate `node --check` into one module, and add WAL concurrency tests for item/photo mutations and session revocation.
- Effort: M

### TEST-09 Hardcoded test-file count drift in `AGENTS.md`; untracked PR 5A/5B tests
- Severity: Info
- Status: CONFIRMED
- Evidence: `d:\inventory\tests` has **48** `test_*.py` files (including untracked `test_pr5a_frontend_logic.py` and `test_pr5b_accessibility.py`), while `AGENTS.md` states "39 `test_*.py` files".
- Impact: Documentation drift only.
- Confidence: High
- Recommended fix: Update or drop the hardcoded count in `AGENTS.md`; commit the PR 5A/5B tests with the corresponding frontend changes.
- Effort: S

## Could not check
- Live Ollama integration tests (not permitted/out of scope without user approval; all vision tests are mocked).
- Real-browser rendering, touch camera APIs, iOS Safari, and PWA installability (no Playwright/browser runner in the test suite; Chromium browser testing belongs to the Usability/A11y auditor).
- PostgreSQL compatibility paths (e.g., `pg_advisory_xact_lock` in `app/db/migrations.py:291-292`) — no Postgres instance configured.
- Actual `ruff` / `mypy` / `pip-audit` execution (covered by sibling auditors; `ruff`/`mypy` not in `.venv`).
- Running bare `pytest` without `pytest_isolated.py` (intentionally avoided to prevent writing to production `d:\inventory\logs\wims.log`).

## Redesign signal
No architectural redesign of the test suite is required. Overall backend coverage (**87.4%**, `app/api` **97.2%**, `app/models` **100%**) and test isolation from the database (`sentinel.db` untouched) are solid. The gaps are addressable with targeted, incremental fixes: fix `wims.security` handler swapping (TEST-02), add legacy-schema upgrade tests (TEST-01), tighten CI to `requirements.lock` + pinned Node (TEST-04), add operational/restore/OCR-error tests (TEST-05, TEST-06), introduce a small Playwright smoke suite for the 8 untested JS modules and phone handoffs (TEST-03), and gradually split `test_regression.py` (TEST-08).
