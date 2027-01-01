# Phase 2 Findings Index (Pre-Challenge)

Total findings: **105** — Critical: 1 | High: 18 | Medium: 48 | Low: 30 | Info: 8

| ID | Title | Severity | Status | Area |
|---|---|---|---|---|
| [DI-01](01-data-integrity.md) | `PATCH /locations/{id}` with `container_photo: null` wipes all gallery photos of that type | High | CONFIRMED | data-integrity |
| [DI-02](01-data-integrity.md) | `get_db()` commits after uvicorn sends the HTTP response | High | CONFIRMED | data-integrity |
| [DI-03](01-data-integrity.md) | No restore tooling or documented restore procedure (O4); backups sit on same disk and default backup omits uploads | High | CONFIRMED | data-integrity |
| [DI-04](01-data-integrity.md) | Concurrent `PATCH /items/{id}` silently loses updates | Medium | CONFIRMED | data-integrity |
| [DI-05](01-data-integrity.md) | Double-submitted `POST /items/bulk` creates duplicate items | Medium | CONFIRMED | data-integrity |
| [DI-06](01-data-integrity.md) | Service-layer `db.commit()` calls break transaction boundaries and cause partial commits | Medium | CONFIRMED | data-integrity |
| [DI-07](01-data-integrity.md) | Process-local locks and anchor-only unique index allow overlapping grid slots across processes | Medium | CONFIRMED | data-integrity |
| [DI-08](01-data-integrity.md) | Migration v7 silently skips creating `uq_locations_parent_grid_pos` if legacy duplicates exist | Medium | CONFIRMED | data-integrity |
| [DI-09](01-data-integrity.md) | Destructive location/item operations silently drop audit history or non-box unplaced children | Medium | CONFIRMED | data-integrity |
| [DI-10](01-data-integrity.md) | Session tables lack foreign keys to `locations`, leaving dangling IDs after deletion | Low | CONFIRMED | data-integrity |
| [DI-11](01-data-integrity.md) | SQLite drops non-UTC timezone offsets on write and mixes ISO `+00:00` with space-separated naive timestamps | Low | CONFIRMED | data-integrity |
| [DI-12](01-data-integrity.md) | No DB-level `CHECK` constraints, plus minor API validation gaps | Low | CONFIRMED | data-integrity |
| [DI-13](01-data-integrity.md) | `_migration_001_initial_schema` uses live ORM metadata instead of frozen DDL | Info | CONFIRMED | data-integrity |
| [SEC-01](02-security-privacy.md) | Broad NTFS ACL on `logs/wims.log` exposing 11,072 historical unredacted session URL tokens | High | CONFIRMED | security-privacy |
| [SEC-02](02-security-privacy.md) | 4-digit PIN brute-force feasibility doubled by separate `auth` and `auth_header` rate-limit buckets (re-verifies O6) | High | CONFIRMED | security-privacy |
| [SEC-03](02-security-privacy.md) | Loopback proxy header trust allows rate-limit spoofing from loopback and mixes XFP/XFF hop semantics | Medium | CONFIRMED | security-privacy |
| [SEC-04](02-security-privacy.md) | Non-ASCII PIN triggers unhandled HTTP 500 in `verify_pin` | Medium | CONFIRMED | security-privacy |
| [SEC-05](02-security-privacy.md) | QR capability sessions allow indefinite sliding TTL extension and unbounded `capture_sessions` uploads | Medium | CONFIRMED | security-privacy |
| [SEC-06](02-security-privacy.md) | Accounts mode has no per-user ownership or write RBAC (TB8) | Medium | CONFIRMED | security-privacy |
| [SEC-07](02-security-privacy.md) | CSRF guard allows missing `Origin`+`Sec-Fetch-Site` and `Sec-Fetch-Site: same-site` without `Origin` | Low | CONFIRMED | security-privacy |
| [SEC-08](02-security-privacy.md) | Rate-limit gaps (44/86 ops uncovered) and `logout` shares the `auth` brute-force bucket | Low | CONFIRMED | security-privacy |
| [SEC-09](02-security-privacy.md) | Missing CSP on `/docs`/`/redoc`, no HSTS, `Host` exemption on `network-info`, broad `*.ts.net` trust | Low | CONFIRMED | security-privacy |
| [SEC-10](02-security-privacy.md) | `pillow 13.0.0` flagged for `CVE-2026-137940` (no fix version yet; `ImageMath` unused) | Info | CONFIRMED | security-privacy |
| [SAF-01](03-safety.md) | `clean_and_rebuild_db.py` wipes DB and all photos with no confirmation (O5) | Critical | CONFIRMED | safety |
| [SAF-02](03-safety.md) | Hard deletes have no undo/trash, and container delete hides nested-box and photo deletion | High | CONFIRMED | safety |
| [SAF-03](03-safety.md) | Grid Designer silently drops drawers, deletes their photos, and remaps IDs on presets | High | CONFIRMED | safety |
| [SAF-04](03-safety.md) | Unit Setup Wizard "Scan & Save All" is the primary action and skips user review | High | CONFIRMED | safety |
| [SAF-05](03-safety.md) | Unsaved-changes guard covers only 5 of 27 modals; major editing modals discard work on scrim click | Medium | CONFIRMED | safety |
| [SAF-06](03-safety.md) | Unbounded AI item list writes hundreds of crop files and unvalidated quantities | Medium | CONFIRMED | safety |
| [SAF-07](03-safety.md) | Hot backup leaks `.tmp` file on `ENOSPC`; photo upload reports disk-full as HTTP 400 | Medium | CONFIRMED | safety |
| [SAF-08](03-safety.md) | Convert-to-Box defaults to deleting the item record without confirmation or metadata-loss warning | Medium | CONFIRMED | safety |
| [SAF-09](03-safety.md) | No privacy disclosure that photos/PDFs leave the host when cloud AI is used | Medium | CONFIRMED | safety |
| [SAF-10](03-safety.md) | Unit Setup Wizard silently deletes previously saved boxes/items when unchecked or blanked | Medium | CONFIRMED | safety |
| [SAF-11](03-safety.md) | Malformed/wrong-schema and truncated Ollama responses reported as `status="success"` | Low | CONFIRMED | safety |
| [SAF-12](03-safety.md) | Backup pruning applies `max_keep` separately to `.db` and `.zip`; full zip not re-verified | Low | CONFIRMED | safety |
| [SAF-13](03-safety.md) | Phone handoff expiry & error-recovery edge cases | Low | CONFIRMED | safety |
| [SAF-14](03-safety.md) | Service worker offline shell has no stale/offline indicator and activates immediately | Low | CONFIRMED | safety |
| [SAF-15](03-safety.md) | Orphan cleanup endpoints have safe defaults but no UI surface | Info | CONFIRMED | safety |
| [PERF-01](04-performance.md) | SPA eagerly fetches the entire inventory on boot and after every mutation (69 callers) | High | CONFIRMED | performance |
| [PERF-02](04-performance.md) | `GET /api/v1/locations/tree` spends ~478 ms in Python/Pydantic and collapses under 10x concurrency | High | CONFIRMED | performance |
| [PERF-03](04-performance.md) | Leading-wildcard `ILIKE '%...%'` search causes full table scans and 2.5–4.5s tail latency under concurrency | High | CONFIRMED | performance |
| [PERF-04](04-performance.md) | No HTTP compression (`GZipMiddleware`) and no static `Cache-Control`; SW uses network-first for all assets | Medium | CONFIRMED | performance |
| [PERF-05](04-performance.md) | Items catalog view renders all items synchronously into DOM with no pagination or input debounce | Medium | CONFIRMED | performance |
| [PERF-06](04-performance.md) | Redundant `breadcrumbs` and `full_path` duplicate ~43% of `/locations/tree` and ~40% of `/items/page` | Medium | CONFIRMED | performance |
| [PERF-07](04-performance.md) | List and search UIs load full-resolution original photos instead of generated WebP thumbnails | Medium | CONFIRMED | performance |
| [PERF-08](04-performance.md) | Query/index hygiene: redundant and unused indexes, per-page `COUNT(*)`, missing sort composite indexes | Low | CONFIRMED | performance |
| [PERF-09](04-performance.md) | Unnecessary threadpool hops on auth middleware and aggressive polling intervals | Low | CONFIRMED | performance |
| [PERF-10](04-performance.md) | Memory footprint (RSS) and SQLite WAL lock behavior under 10x load | Info | CONFIRMED | performance |
| [REL-01](05-reliability-ops.md) | No backup restore tooling/runbook; backups live on the same disk as live data | High | CONFIRMED | reliability-ops |
| [REL-02](05-reliability-ops.md) | Silent scheduled-backup failures and no monitoring/alerting anywhere | Medium | CONFIRMED | reliability-ops |
| [REL-03](05-reliability-ops.md) | Foreground-only deployment (`inventory.ps1`) with no service wrapper or auto-restart | Medium | CONFIRMED | reliability-ops |
| [REL-04](05-reliability-ops.md) | Raw `fetch()` calls bypass `api.js` timeouts (can hang indefinitely on poor Wi-Fi) | Medium | CONFIRMED | reliability-ops |
| [REL-05](05-reliability-ops.md) | Forward-only migrations with no down-migrations or automatic pre-migration snapshot | Medium | CONFIRMED | reliability-ops |
| [REL-06](05-reliability-ops.md) | `wims.security` retains stale `RotatingFileHandler` after `LOG_DIR` changes (pollutes prod `wims.log` & risks Windows rollover lock) | Medium | CONFIRMED | reliability-ops |
| [REL-07](05-reliability-ops.md) | `run.py` omits `timeout_graceful_shutdown` | Low | CONFIRMED | reliability-ops |
| [REL-08](05-reliability-ops.md) | `/api/v1/health` only probes `UPLOAD_DIR` root and accepts `schema_ver >= 1`; 10s positive cache delays failure detection | Low | CONFIRMED | reliability-ops |
| [REL-09](05-reliability-ops.md) | Startup runs migrations and logs "startup complete / clean exit" before port bind fails | Low | CONFIRMED | reliability-ops |
| [REL-10](05-reliability-ops.md) | `_cross_process_migration_lock` conflates wait timeout with stale-lock eviction | Low | CONFIRMED | reliability-ops |
| [REL-11](05-reliability-ops.md) | No HTTP retry/backoff on transient outbound errors; `search/photo` masks Ollama 500/timeout as `has_vision_api: false` | Low | CONFIRMED | reliability-ops |
| [REL-12](05-reliability-ops.md) | Positive reliability behaviors confirmed | Info | CONFIRMED | reliability-ops |
| [UX-01](06-usability-a11y.md) | Drag-only move/swap in Grid Designer and live Container Grid (WCAG 2.5.7, 2.1.1) | High | CONFIRMED | usability-a11y |
| [UX-02](06-usability-a11y.md) | No UI for Backup Restore (J11) or Sign Out / Session Revocation (J12) | High | CONFIRMED | usability-a11y |
| [UX-03](06-usability-a11y.md) | Unlabeled form controls across modals, wizards, and phone setup (WCAG 1.3.1, 4.1.2) | High | CONFIRMED | usability-a11y |
| [UX-04](06-usability-a11y.md) | Status pills in `capture.html` and `label-capture.html` fail WCAG AA contrast (WCAG 1.4.3) | Medium | CONFIRMED | usability-a11y |
| [UX-05](06-usability-a11y.md) | Interactive controls smaller than 24×24 CSS px (WCAG 2.5.8) | Medium | CONFIRMED | usability-a11y |
| [UX-06](06-usability-a11y.md) | `label-capture.html` lacks `prefers-reduced-motion` and `:focus-visible` rules (WCAG 2.3.3, 2.4.7) | Medium | CONFIRMED | usability-a11y |
| [UX-07](06-usability-a11y.md) | Pointer-drag-only crop, split compare, pan, and quad handles in Document Studio (WCAG 2.5.7, 2.1.1) | Medium | CONFIRMED | usability-a11y |
| [UX-08](06-usability-a11y.md) | Invalid `role="tablist"` pagination in Home view and incomplete arrow-key nav on menus/tabs (WCAG 4.1.2, 2.1.1) | Medium | CONFIRMED | usability-a11y |
| [UX-09](06-usability-a11y.md) | Missing `<h1>` / skipped heading levels on desktop Home and Catalog views (WCAG 1.3.1) | Medium | CONFIRMED | usability-a11y |
| [UX-10](06-usability-a11y.md) | Modals lack `autofocus` (focus lands on `×` close) and nested modal close jumps to `focusables[0]` (WCAG 2.4.3) | Medium | CONFIRMED | usability-a11y |
| [UX-11](06-usability-a11y.md) | Error toasts auto-dismiss after 7s with no pause on hover or focus (WCAG 2.2.1) | Medium | CONFIRMED | usability-a11y |
| [UX-12](06-usability-a11y.md) | Undo stack polluted when Grid Designer combine/swap fails validation | Low | CONFIRMED | usability-a11y |
| [UX-13](06-usability-a11y.md) | Icon-only Grid Designer scan button uses `title` only, no `aria-label` (WCAG 4.1.2) | Low | CONFIRMED | usability-a11y |
| [UX-14](06-usability-a11y.md) | Clipboard copy fallback uses native `window.prompt()` | Low | CONFIRMED | usability-a11y |
| [TEST-01](07-tests.md) | No legacy-schema upgrade tests for migrations v1→v13 | High | CONFIRMED | tests |
| [TEST-02](07-tests.md) | Bare `pytest` pollutes production `logs/wims.log` via unswapped `wims.security` handler (O1 confirmed) | Medium | CONFIRMED | tests |
| [TEST-03](07-tests.md) | No real-browser E2E tests; 8/37 JS modules not directly executed in Node | Medium | CONFIRMED | tests |
| [TEST-04](07-tests.md) | CI installs unpinned `requirements.txt`, skips lockfile/`mypy`/Node setup, and drifts from `pyproject.toml` (O2 confirmed) | Medium | CONFIRMED | tests |
| [TEST-05](07-tests.md) | Operational runtime paths untested (`_auto_backup_loop`, restore-and-boot, `get_db`, `tls.py`, `run.py`) | Medium | CONFIRMED | tests |
| [TEST-06](07-tests.md) | Lower coverage in scanner, bundle, vision, label-scan OCR, and scanned-PDF services (54%–83%) | Medium | CONFIRMED | tests |
| [TEST-07](07-tests.md) | Blanket `DeprecationWarning` filter masks 4 Starlette `cookies=` warnings; SSRF test leaks a socket | Low | CONFIRMED | tests |
| [TEST-08](07-tests.md) | Suite maintainability & speed: 5,115-line `test_regression.py`, duplicated `node --check`, sparse concurrency tests | Low | CONFIRMED | tests |
| [TEST-09](07-tests.md) | Hardcoded test-file count drift in `AGENTS.md`; untracked PR 5A/5B tests | Info | CONFIRMED | tests |
| [DOC-01](08-documentation.md) | No backup restore procedure, drill guide, or restore tooling (re-verifies O4) | High | CONFIRMED | documentation |
| [DOC-02](08-documentation.md) | Unbounded `requirements.txt` and drifted `pyproject.toml` / `requirements.lock` break reproducible installs (re-verifies O2) | High | CONFIRMED | documentation |
| [DOC-03](08-documentation.md) | Clean-checkout `pytest` fails on 2 tests when `.env` changes `PORT`; docs overstate test log isolation | Medium | CONFIRMED | documentation |
| [DOC-04](08-documentation.md) | Missing day-to-day operations runbook and upgrade/rollback procedure | Medium | CONFIRMED | documentation |
| [DOC-05](08-documentation.md) | `ARCHITECTURE.md` is stale against live code (migrations v10 vs v13, missing service/models/endpoints) (re-verifies O3) | Medium | CONFIRMED | documentation |
| [DOC-06](08-documentation.md) | OpenAPI docs (`/openapi.json`) lack descriptions, error schemas, auth schemes, and accurate binary/dict schemas | Medium | CONFIRMED | documentation |
| [DOC-07](08-documentation.md) | `AGENTS.md` has stale counts, missing files, and binding rules contradicting Tailscale hardening | Low | CONFIRMED | documentation |
| [DOC-08](08-documentation.md) | `CODE_AUDIT.md`, `SECURITY_PUBLIC_LAUNCH.md`, and `TODO.md` contain inaccurate or drifted claims | Low | CONFIRMED | documentation |
| [DOC-09](08-documentation.md) | `README.md` omits newer config options, Linux/macOS commands, and default `HTTPS_ENABLED=true`; `inventory.ps1` hardcodes port `8000` | Low | CONFIRMED | documentation |
| [DOC-10](08-documentation.md) | `run.py` startup banner prints LAN IP URLs even when bound strictly to `127.0.0.1` | Low | CONFIRMED | documentation |
| [DOC-11](08-documentation.md) | Sparse docstrings in large backend/frontend modules despite good inline comment signal | Info | CONFIRMED | documentation |
| [ARCH-01](09-modularity-architecture.md) | Layer inversion `core` → `services` → `app.main` (including hidden `sys.modules` lookup) | Medium | CONFIRMED | modularity-architecture |
| [ARCH-02](09-modularity-architecture.md) | Import-time side effects, frozen derived config paths, and global singletons (including O1 root cause) | Medium | CONFIRMED | modularity-architecture |
| [ARCH-03](09-modularity-architecture.md) | 4× duplicated Gemini/OpenAI/Ollama request and response-parsing logic with behavioral drift | Medium | CONFIRMED | modularity-architecture |
| [ARCH-04](09-modularity-architecture.md) | 16-module circular import cluster (SCC) in the frontend ES modules | Medium | CONFIRMED | modularity-architecture |
| [ARCH-05](09-modularity-architecture.md) | Oversized, multi-responsibility backend services, frontend JS modules, and stylesheet | Medium | CONFIRMED | modularity-architecture |
| [ARCH-06](09-modularity-architecture.md) | Widespread repository bypass and inconsistent `db.commit()` ownership in `app/services/` | Medium | CONFIRMED | modularity-architecture |
| [ARCH-07](09-modularity-architecture.md) | Cross-module private (`_*`) imports and duplicated small Python helpers | Low | CONFIRMED | modularity-architecture |
| [ARCH-08](09-modularity-architecture.md) | Duplicated companion JS utilities, raw `fetch()` calls, and parallel mobile/desktop view code | Low | CONFIRMED | modularity-architecture |
| [ARCH-09](09-modularity-architecture.md) | `window` namespace pollution (350 globals exposed by `app.js`) | Low | CONFIRMED | modularity-architecture |
| [ARCH-10](09-modularity-architecture.md) | Minor dead code across Python, JS, and CSS | Low | CONFIRMED | modularity-architecture |
| [ARCH-11](09-modularity-architecture.md) | Compatibility barrel modules (`views.js`, `modals.js`) used only by `app.js` | Info | CONFIRMED | modularity-architecture |
