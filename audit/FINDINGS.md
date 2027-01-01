# WIMS Audit — Master Findings Register (Post-Challenge)

Audit target: `d:\inventory` at commit `942481f` + uncommitted frontend changes (26 modified files, 2 untracked tests). Date: 2026-12-27.

## Summary Counts (Before vs After Phase 3 Challenge)

| Severity | Pre-Challenge | Post-Challenge | Delta |
|---|---:|---:|---:|
| **Critical** | 1 | 0 | -1 |
| **High** | 18 | 16 | -2 |
| **Medium** | 48 | 43 | -5 |
| **Low** | 30 | 38 | +8 |
| **Info** | 8 | 8 | 0 |
| **Total** | **105** | **105** | **0** |

### Final Status Breakdown

| Final Status | Count |
|---|---:|
| `CONFIRMED (runtime)` | 69 |
| `CONFIRMED (static, source-verified, not executed)` | 36 |
| `SUSPECTED` | 0 |
| **Total** | **105** |

Static-confirmed findings are facts about the source code, but their runtime/user-facing behavior was not observed.

Cross-area duplicate clusters (keep all IDs for traceability; count once when prioritizing):
- **Missing backup restore procedure/tooling (O4):** `DI-03`, `REL-01`, `DOC-01` (also `UX-02` UI side)
- **Production log pollution by bare `pytest` (O1):** `TEST-02` (root cause in `ARCH-02`)
- **Unbounded `requirements.txt` / drifted `pyproject.toml` & `requirements.lock` (O2):** `DOC-02`
- **Layer inversion & import-time side effects:** `ARCH-01`, `ARCH-02`
- **No per-user data ownership / RBAC (TB8):** `SEC-06`

## Active Findings (Sorted by Post-Challenge Severity, Then Area)

| ID | Final Sev | Orig Sev | Final status | Area | Effort | Challenge Verdict | Title |
|---|---|---|---|---|---|---|---|
| [DI-01](phase2/01-data-integrity.md) | **High** | High | CONFIRMED (runtime) | data-integrity | S | [UPHELD](phase3/challenge-A.md) | `PATCH /locations/{id}` with `container_photo: null` wipes all gallery photos of that type |
| [DI-02](phase2/01-data-integrity.md) | **High** | High | CONFIRMED (runtime) | data-integrity | M | [UPHELD](phase3/challenge-A.md) | `get_db()` commits after uvicorn sends the HTTP response |
| [DI-03](phase2/01-data-integrity.md) | **High** | High | CONFIRMED (runtime) | data-integrity | M | [UPHELD](phase3/challenge-A.md) | No restore tooling or documented restore procedure (O4); backups sit on same disk and default backup omits uploads |
| [DOC-01](phase2/08-documentation.md) | **High** | High | CONFIRMED (static, source-verified, not executed) | documentation | S | [UPHELD](phase3/challenge-B.md) | No backup restore procedure, drill guide, or restore tooling (re-verifies O4) |
| [PERF-01](phase2/04-performance.md) | **High** | High | CONFIRMED (runtime) | performance | L | [UPHELD](phase3/challenge-C.md) | SPA eagerly fetches the entire inventory on boot and after every mutation (69 callers) |
| [PERF-02](phase2/04-performance.md) | **High** | High | CONFIRMED (runtime) | performance | S | [UPHELD](phase3/challenge-C.md) | `GET /api/v1/locations/tree` spends ~478 ms in Python/Pydantic and collapses under 10x concurrency |
| [PERF-03](phase2/04-performance.md) | **High** | High | CONFIRMED (runtime) | performance | M | [UPHELD](phase3/challenge-C.md) | Leading-wildcard `ILIKE '%...%'` search causes full table scans and 2.5–4.5s tail latency under concurrency |
| [REL-01](phase2/05-reliability-ops.md) | **High** | High | CONFIRMED (runtime) | reliability-ops | M | [UPHELD](phase3/challenge-A.md) | No backup restore tooling/runbook; backups live on the same disk as live data |
| [SAF-01](phase2/03-safety.md) | **High** | Critical | CONFIRMED (static, source-verified, not executed) | safety | S | [DOWNGRADED](phase3/challenge-A.md) | `clean_and_rebuild_db.py` wipes DB and all photos with no confirmation (O5) |
| [SAF-02](phase2/03-safety.md) | **High** | High | CONFIRMED (runtime) | safety | M | [UPHELD](phase3/challenge-A.md) | Hard deletes have no undo/trash, and container delete hides nested-box and photo deletion |
| [SAF-03](phase2/03-safety.md) | **High** | High | CONFIRMED (runtime) | safety | M | [UPHELD](phase3/challenge-A.md) | Grid Designer silently drops drawers, deletes their photos, and remaps IDs on presets |
| [SAF-04](phase2/03-safety.md) | **High** | High | CONFIRMED (runtime) | safety | S | [UPHELD](phase3/challenge-A.md) | Unit Setup Wizard "Scan & Save All" is the primary action and skips user review |
| [SEC-02](phase2/02-security-privacy.md) | **High** | High | CONFIRMED (runtime) | security-privacy | S | [UPHELD](phase3/challenge-B.md) | 4-digit PIN brute-force feasibility doubled by separate `auth` and `auth_header` rate-limit buckets (re-verifies O6) |
| [UX-01](phase2/06-usability-a11y.md) | **High** | High | CONFIRMED (static, source-verified, not executed) | usability-a11y | M | [UPHELD](phase3/challenge-C.md) | Drag-only move/swap in Grid Designer and live Container Grid (WCAG 2.5.7, 2.1.1) |
| [UX-02](phase2/06-usability-a11y.md) | **High** | High | CONFIRMED (static, source-verified, not executed) | usability-a11y | M | [UPHELD](phase3/challenge-C.md) | No UI for Backup Restore (J11) or Sign Out / Session Revocation (J12) |
| [UX-03](phase2/06-usability-a11y.md) | **High** | High | CONFIRMED (static, source-verified, not executed) | usability-a11y | S | [UPHELD](phase3/challenge-C.md) | Unlabeled form controls across modals, wizards, and phone setup (WCAG 1.3.1, 4.1.2) |
| [DI-04](phase2/01-data-integrity.md) | **Medium** | Medium | CONFIRMED (runtime) | data-integrity | M | [UPHELD](phase3/challenge-A.md) | Concurrent `PATCH /items/{id}` silently loses updates |
| [DI-05](phase2/01-data-integrity.md) | **Medium** | Medium | CONFIRMED (runtime) | data-integrity | M | [UPHELD](phase3/challenge-A.md) | Double-submitted `POST /items/bulk` creates duplicate items |
| [DI-09](phase2/01-data-integrity.md) | **Medium** | Medium | CONFIRMED (runtime) | data-integrity | S | [UPHELD](phase3/challenge-A.md) | Destructive location/item operations silently drop audit history or non-box unplaced children |
| [DOC-02](phase2/08-documentation.md) | **Medium** | High | CONFIRMED (runtime) | documentation | S | [DOWNGRADED](phase3/challenge-B.md) | Unbounded `requirements.txt` and drifted `pyproject.toml` / `requirements.lock` break reproducible installs (re-verifies O2) |
| [DOC-03](phase2/08-documentation.md) | **Medium** | Medium | CONFIRMED (runtime) | documentation | S | Not challenged (non-serious) | Clean-checkout `pytest` fails on 2 tests when `.env` changes `PORT`; docs overstate test log isolation |
| [DOC-04](phase2/08-documentation.md) | **Medium** | Medium | CONFIRMED (static, source-verified, not executed) | documentation | S | Not challenged (non-serious) | Missing day-to-day operations runbook and upgrade/rollback procedure |
| [DOC-05](phase2/08-documentation.md) | **Medium** | Medium | CONFIRMED (static, source-verified, not executed) | documentation | S | Not challenged (non-serious) | `ARCHITECTURE.md` is stale against live code (migrations v10 vs v13, missing service/models/endpoints) (re-verifies O3) |
| [DOC-06](phase2/08-documentation.md) | **Medium** | Medium | CONFIRMED (static, source-verified, not executed) | documentation | M | Not challenged (non-serious) | OpenAPI docs (`/openapi.json`) lack descriptions, error schemas, auth schemes, and accurate binary/dict schemas |
| [ARCH-01](phase2/09-modularity-architecture.md) | **Medium** | Medium | CONFIRMED (static, source-verified, not executed) | modularity-architecture | M | [UPHELD](phase3/challenge-C.md) | Layer inversion `core` → `services` → `app.main` (including hidden `sys.modules` lookup) |
| [ARCH-02](phase2/09-modularity-architecture.md) | **Medium** | Medium | CONFIRMED (static, source-verified, not executed) | modularity-architecture | S | [UPHELD](phase3/challenge-C.md) | Import-time side effects, frozen derived config paths, and global singletons (including O1 root cause) |
| [ARCH-03](phase2/09-modularity-architecture.md) | **Medium** | Medium | CONFIRMED (static, source-verified, not executed) | modularity-architecture | M | [UPHELD](phase3/challenge-C.md) | 4× duplicated Gemini/OpenAI/Ollama request and response-parsing logic with behavioral drift |
| [ARCH-04](phase2/09-modularity-architecture.md) | **Medium** | Medium | CONFIRMED (static, source-verified, not executed) | modularity-architecture | M | Not challenged (non-serious) | 16-module circular import cluster (SCC) in the frontend ES modules |
| [ARCH-05](phase2/09-modularity-architecture.md) | **Medium** | Medium | CONFIRMED (static, source-verified, not executed) | modularity-architecture | L | Not challenged (non-serious) | Oversized, multi-responsibility backend services, frontend JS modules, and stylesheet |
| [ARCH-06](phase2/09-modularity-architecture.md) | **Medium** | Medium | CONFIRMED (static, source-verified, not executed) | modularity-architecture | M | Not challenged (non-serious) | Widespread repository bypass and inconsistent `db.commit()` ownership in `app/services/` |
| [PERF-04](phase2/04-performance.md) | **Medium** | Medium | CONFIRMED (runtime) | performance | S | Not challenged (non-serious) | No HTTP compression (`GZipMiddleware`) and no static `Cache-Control`; SW uses network-first for all assets |
| [PERF-05](phase2/04-performance.md) | **Medium** | Medium | CONFIRMED (runtime) | performance | S–M | Not challenged (non-serious) | Items catalog view renders all items synchronously into DOM with no pagination or input debounce |
| [PERF-06](phase2/04-performance.md) | **Medium** | Medium | CONFIRMED (runtime) | performance | S | Not challenged (non-serious) | Redundant `breadcrumbs` and `full_path` duplicate ~43% of `/locations/tree` and ~40% of `/items/page` |
| [PERF-07](phase2/04-performance.md) | **Medium** | Medium | CONFIRMED (runtime) | performance | S–M | Not challenged (non-serious) | List and search UIs load full-resolution original photos instead of generated WebP thumbnails |
| [REL-02](phase2/05-reliability-ops.md) | **Medium** | Medium | CONFIRMED (runtime) | reliability-ops | S | Not challenged (non-serious) | Silent scheduled-backup failures and no monitoring/alerting anywhere |
| [REL-03](phase2/05-reliability-ops.md) | **Medium** | Medium | CONFIRMED (runtime) | reliability-ops | S | Not challenged (non-serious) | Foreground-only deployment (`inventory.ps1`) with no service wrapper or auto-restart |
| [REL-04](phase2/05-reliability-ops.md) | **Medium** | Medium | CONFIRMED (runtime) | reliability-ops | S | Not challenged (non-serious) | Raw `fetch()` calls bypass `api.js` timeouts (can hang indefinitely on poor Wi-Fi) |
| [REL-05](phase2/05-reliability-ops.md) | **Medium** | Medium | CONFIRMED (runtime) | reliability-ops | M | Not challenged (non-serious) | Forward-only migrations with no down-migrations or automatic pre-migration snapshot |
| [REL-06](phase2/05-reliability-ops.md) | **Medium** | Medium | CONFIRMED (runtime) | reliability-ops | S | Not challenged (non-serious) | `wims.security` retains stale `RotatingFileHandler` after `LOG_DIR` changes (pollutes prod `wims.log` & risks Windows rollover lock) |
| [SAF-05](phase2/03-safety.md) | **Medium** | Medium | CONFIRMED (runtime) | safety | M | [UPHELD](phase3/challenge-A.md) | Unsaved-changes guard covers only 5 of 27 modals; major editing modals discard work on scrim click |
| [SAF-06](phase2/03-safety.md) | **Medium** | Medium | CONFIRMED (runtime) | safety | S | [UPHELD](phase3/challenge-A.md) | Unbounded AI item list writes hundreds of crop files and unvalidated quantities |
| [SAF-08](phase2/03-safety.md) | **Medium** | Medium | CONFIRMED (runtime) | safety | S | [UPHELD](phase3/challenge-A.md) | Convert-to-Box defaults to deleting the item record without confirmation or metadata-loss warning |
| [SAF-10](phase2/03-safety.md) | **Medium** | Medium | CONFIRMED (runtime) | safety | S | [UPHELD](phase3/challenge-A.md) | Unit Setup Wizard silently deletes previously saved boxes/items when unchecked or blanked |
| [SEC-01](phase2/02-security-privacy.md) | **Medium** | High | CONFIRMED (runtime) | security-privacy | S | [DOWNGRADED](phase3/challenge-B.md) | Broad NTFS ACL on `logs/wims.log` exposing 11,072 historical unredacted session URL tokens |
| [SEC-05](phase2/02-security-privacy.md) | **Medium** | Medium | CONFIRMED (runtime) | security-privacy | S | [UPHELD](phase3/challenge-B.md) | QR capability sessions allow indefinite sliding TTL extension and unbounded `capture_sessions` uploads |
| [TEST-01](phase2/07-tests.md) | **Medium** | High | CONFIRMED (runtime) | tests | M | [DOWNGRADED](phase3/challenge-B.md) | No legacy-schema upgrade tests for migrations v1→v13 |
| [TEST-02](phase2/07-tests.md) | **Medium** | Medium | CONFIRMED (runtime) | tests | S | Not challenged (non-serious) | Bare `pytest` pollutes production `logs/wims.log` via unswapped `wims.security` handler (O1 confirmed) |
| [TEST-03](phase2/07-tests.md) | **Medium** | Medium | CONFIRMED (runtime) | tests | L | Not challenged (non-serious) | No real-browser E2E tests; 8/37 JS modules not directly executed in Node |
| [TEST-04](phase2/07-tests.md) | **Medium** | Medium | CONFIRMED (runtime) | tests | S | Not challenged (non-serious) | CI installs unpinned `requirements.txt`, skips lockfile/`mypy`/Node setup, and drifts from `pyproject.toml` (O2 confirmed) |
| [TEST-05](phase2/07-tests.md) | **Medium** | Medium | CONFIRMED (runtime) | tests | M | Not challenged (non-serious) | Operational runtime paths untested (`_auto_backup_loop`, restore-and-boot, `get_db`, `tls.py`, `run.py`) |
| [TEST-06](phase2/07-tests.md) | **Medium** | Medium | CONFIRMED (runtime) | tests | M | Not challenged (non-serious) | Lower coverage in scanner, bundle, vision, label-scan OCR, and scanned-PDF services (54%–83%) |
| [UX-04](phase2/06-usability-a11y.md) | **Medium** | Medium | CONFIRMED (static, source-verified, not executed) | usability-a11y | S | Not challenged (non-serious) | Status pills in `capture.html` and `label-capture.html` fail WCAG AA contrast (WCAG 1.4.3) |
| [UX-05](phase2/06-usability-a11y.md) | **Medium** | Medium | CONFIRMED (static, source-verified, not executed) | usability-a11y | S | Not challenged (non-serious) | Interactive controls smaller than 24×24 CSS px (WCAG 2.5.8) |
| [UX-06](phase2/06-usability-a11y.md) | **Medium** | Medium | CONFIRMED (static, source-verified, not executed) | usability-a11y | S | Not challenged (non-serious) | `label-capture.html` lacks `prefers-reduced-motion` and `:focus-visible` rules (WCAG 2.3.3, 2.4.7) |
| [UX-07](phase2/06-usability-a11y.md) | **Medium** | Medium | CONFIRMED (static, source-verified, not executed) | usability-a11y | M | Not challenged (non-serious) | Pointer-drag-only crop, split compare, pan, and quad handles in Document Studio (WCAG 2.5.7, 2.1.1) |
| [UX-08](phase2/06-usability-a11y.md) | **Medium** | Medium | CONFIRMED (static, source-verified, not executed) | usability-a11y | S | Not challenged (non-serious) | Invalid `role="tablist"` pagination in Home view and incomplete arrow-key nav on menus/tabs (WCAG 4.1.2, 2.1.1) |
| [UX-09](phase2/06-usability-a11y.md) | **Medium** | Medium | CONFIRMED (static, source-verified, not executed) | usability-a11y | S | Not challenged (non-serious) | Missing `<h1>` / skipped heading levels on desktop Home and Catalog views (WCAG 1.3.1) |
| [UX-10](phase2/06-usability-a11y.md) | **Medium** | Medium | CONFIRMED (static, source-verified, not executed) | usability-a11y | S | Not challenged (non-serious) | Modals lack `autofocus` (focus lands on `×` close) and nested modal close jumps to `focusables[0]` (WCAG 2.4.3) |
| [UX-11](phase2/06-usability-a11y.md) | **Medium** | Medium | CONFIRMED (static, source-verified, not executed) | usability-a11y | S | Not challenged (non-serious) | Error toasts auto-dismiss after 7s with no pause on hover or focus (WCAG 2.2.1) |
| [DI-06](phase2/01-data-integrity.md) | **Low** | Medium | CONFIRMED (runtime) | data-integrity | M | [DOWNGRADED](phase3/challenge-A.md) | Service-layer `db.commit()` calls break transaction boundaries and cause partial commits |
| [DI-07](phase2/01-data-integrity.md) | **Low** | Medium | CONFIRMED (runtime) | data-integrity | M | [DOWNGRADED](phase3/challenge-A.md) | Process-local locks and anchor-only unique index allow overlapping grid slots across processes |
| [DI-08](phase2/01-data-integrity.md) | **Low** | Medium | CONFIRMED (runtime) | data-integrity | S | [DOWNGRADED](phase3/challenge-A.md) | Migration v7 silently skips creating `uq_locations_parent_grid_pos` if legacy duplicates exist |
| [DI-10](phase2/01-data-integrity.md) | **Low** | Low | CONFIRMED (runtime) | data-integrity | S | Not challenged (non-serious) | Session tables lack foreign keys to `locations`, leaving dangling IDs after deletion |
| [DI-11](phase2/01-data-integrity.md) | **Low** | Low | CONFIRMED (runtime) | data-integrity | S | Not challenged (non-serious) | SQLite drops non-UTC timezone offsets on write and mixes ISO `+00:00` with space-separated naive timestamps |
| [DI-12](phase2/01-data-integrity.md) | **Low** | Low | CONFIRMED (runtime) | data-integrity | S–M | Not challenged (non-serious) | No DB-level `CHECK` constraints, plus minor API validation gaps |
| [DOC-07](phase2/08-documentation.md) | **Low** | Low | CONFIRMED (static, source-verified, not executed) | documentation | S | Not challenged (non-serious) | `AGENTS.md` has stale counts, missing files, and binding rules contradicting Tailscale hardening |
| [DOC-08](phase2/08-documentation.md) | **Low** | Low | CONFIRMED (static, source-verified, not executed) | documentation | S | Not challenged (non-serious) | `CODE_AUDIT.md`, `SECURITY_PUBLIC_LAUNCH.md`, and `TODO.md` contain inaccurate or drifted claims |
| [DOC-09](phase2/08-documentation.md) | **Low** | Low | CONFIRMED (static, source-verified, not executed) | documentation | S | Not challenged (non-serious) | `README.md` omits newer config options, Linux/macOS commands, and default `HTTPS_ENABLED=true`; `inventory.ps1` hardcodes port `8000` |
| [DOC-10](phase2/08-documentation.md) | **Low** | Low | CONFIRMED (static, source-verified, not executed) | documentation | S | Not challenged (non-serious) | `run.py` startup banner prints LAN IP URLs even when bound strictly to `127.0.0.1` |
| [ARCH-07](phase2/09-modularity-architecture.md) | **Low** | Low | CONFIRMED (static, source-verified, not executed) | modularity-architecture | S | Not challenged (non-serious) | Cross-module private (`_*`) imports and duplicated small Python helpers |
| [ARCH-08](phase2/09-modularity-architecture.md) | **Low** | Low | CONFIRMED (static, source-verified, not executed) | modularity-architecture | S | Not challenged (non-serious) | Duplicated companion JS utilities, raw `fetch()` calls, and parallel mobile/desktop view code |
| [ARCH-09](phase2/09-modularity-architecture.md) | **Low** | Low | CONFIRMED (static, source-verified, not executed) | modularity-architecture | S | Not challenged (non-serious) | `window` namespace pollution (350 globals exposed by `app.js`) |
| [ARCH-10](phase2/09-modularity-architecture.md) | **Low** | Low | CONFIRMED (static, source-verified, not executed) | modularity-architecture | S | Not challenged (non-serious) | Minor dead code across Python, JS, and CSS |
| [PERF-08](phase2/04-performance.md) | **Low** | Low | CONFIRMED (runtime) | performance | S–M | Not challenged (non-serious) | Query/index hygiene: redundant and unused indexes, per-page `COUNT(*)`, missing sort composite indexes |
| [PERF-09](phase2/04-performance.md) | **Low** | Low | CONFIRMED (runtime) | performance | S | Not challenged (non-serious) | Unnecessary threadpool hops on auth middleware and aggressive polling intervals |
| [REL-07](phase2/05-reliability-ops.md) | **Low** | Low | CONFIRMED (runtime) | reliability-ops | S | Not challenged (non-serious) | `run.py` omits `timeout_graceful_shutdown` |
| [REL-08](phase2/05-reliability-ops.md) | **Low** | Low | CONFIRMED (runtime) | reliability-ops | S | Not challenged (non-serious) | `/api/v1/health` only probes `UPLOAD_DIR` root and accepts `schema_ver >= 1`; 10s positive cache delays failure detection |
| [REL-09](phase2/05-reliability-ops.md) | **Low** | Low | CONFIRMED (runtime) | reliability-ops | S | Not challenged (non-serious) | Startup runs migrations and logs "startup complete / clean exit" before port bind fails |
| [REL-10](phase2/05-reliability-ops.md) | **Low** | Low | CONFIRMED (runtime) | reliability-ops | S | Not challenged (non-serious) | `_cross_process_migration_lock` conflates wait timeout with stale-lock eviction |
| [REL-11](phase2/05-reliability-ops.md) | **Low** | Low | CONFIRMED (runtime) | reliability-ops | S | Not challenged (non-serious) | No HTTP retry/backoff on transient outbound errors; `search/photo` masks Ollama 500/timeout as `has_vision_api: false` |
| [SAF-07](phase2/03-safety.md) | **Low** | Medium | CONFIRMED (runtime) | safety | S | [DOWNGRADED](phase3/challenge-A.md) | Hot backup leaks `.tmp` file on `ENOSPC`; photo upload reports disk-full as HTTP 400 |
| [SAF-09](phase2/03-safety.md) | **Low** | Medium | CONFIRMED (runtime) | safety | S | [DOWNGRADED](phase3/challenge-A.md) | No privacy disclosure that photos/PDFs leave the host when cloud AI is used |
| [SAF-11](phase2/03-safety.md) | **Low** | Low | CONFIRMED (runtime) | safety | S | Not challenged (non-serious) | Malformed/wrong-schema and truncated Ollama responses reported as `status="success"` |
| [SAF-12](phase2/03-safety.md) | **Low** | Low | CONFIRMED (runtime) | safety | S | Not challenged (non-serious) | Backup pruning applies `max_keep` separately to `.db` and `.zip`; full zip not re-verified |
| [SAF-13](phase2/03-safety.md) | **Low** | Low | CONFIRMED (runtime) | safety | S | Not challenged (non-serious) | Phone handoff expiry & error-recovery edge cases |
| [SAF-14](phase2/03-safety.md) | **Low** | Low | CONFIRMED (runtime) | safety | S | Not challenged (non-serious) | Service worker offline shell has no stale/offline indicator and activates immediately |
| [SEC-03](phase2/02-security-privacy.md) | **Low** | Medium | CONFIRMED (runtime) | security-privacy | S | [DOWNGRADED](phase3/challenge-B.md) | Loopback proxy header trust allows rate-limit spoofing from loopback and mixes XFP/XFF hop semantics |
| [SEC-04](phase2/02-security-privacy.md) | **Low** | Medium | CONFIRMED (runtime) | security-privacy | S | [DOWNGRADED](phase3/challenge-B.md) | Non-ASCII PIN triggers unhandled HTTP 500 in `verify_pin` |
| [SEC-06](phase2/02-security-privacy.md) | **Low** | Medium | CONFIRMED (static, source-verified, not executed) | security-privacy | M | [DOWNGRADED](phase3/challenge-B.md) | Accounts mode has no per-user ownership or write RBAC (TB8) |
| [SEC-07](phase2/02-security-privacy.md) | **Low** | Low | CONFIRMED (runtime) | security-privacy | S | Not challenged (non-serious) | CSRF guard allows missing `Origin`+`Sec-Fetch-Site` and `Sec-Fetch-Site: same-site` without `Origin` |
| [SEC-08](phase2/02-security-privacy.md) | **Low** | Low | CONFIRMED (runtime) | security-privacy | S | Not challenged (non-serious) | Rate-limit gaps (44/86 ops uncovered) and `logout` shares the `auth` brute-force bucket |
| [SEC-09](phase2/02-security-privacy.md) | **Low** | Low | CONFIRMED (runtime) | security-privacy | S | Not challenged (non-serious) | Missing CSP on `/docs`/`/redoc`, no HSTS, `Host` exemption on `network-info`, broad `*.ts.net` trust |
| [TEST-07](phase2/07-tests.md) | **Low** | Low | CONFIRMED (runtime) | tests | S | Not challenged (non-serious) | Blanket `DeprecationWarning` filter masks 4 Starlette `cookies=` warnings; SSRF test leaks a socket |
| [TEST-08](phase2/07-tests.md) | **Low** | Low | CONFIRMED (runtime) | tests | M | Not challenged (non-serious) | Suite maintainability & speed: 5,115-line `test_regression.py`, duplicated `node --check`, sparse concurrency tests |
| [UX-12](phase2/06-usability-a11y.md) | **Low** | Low | CONFIRMED (static, source-verified, not executed) | usability-a11y | S | Not challenged (non-serious) | Undo stack polluted when Grid Designer combine/swap fails validation |
| [UX-13](phase2/06-usability-a11y.md) | **Low** | Low | CONFIRMED (static, source-verified, not executed) | usability-a11y | S | Not challenged (non-serious) | Icon-only Grid Designer scan button uses `title` only, no `aria-label` (WCAG 4.1.2) |
| [UX-14](phase2/06-usability-a11y.md) | **Low** | Low | CONFIRMED (static, source-verified, not executed) | usability-a11y | S | Not challenged (non-serious) | Clipboard copy fallback uses native `window.prompt()` |
| [DI-13](phase2/01-data-integrity.md) | **Info** | Info | CONFIRMED (runtime) | data-integrity | S | Not challenged (non-serious) | `_migration_001_initial_schema` uses live ORM metadata instead of frozen DDL |
| [DOC-11](phase2/08-documentation.md) | **Info** | Info | CONFIRMED (static, source-verified, not executed) | documentation | M | Not challenged (non-serious) | Sparse docstrings in large backend/frontend modules despite good inline comment signal |
| [ARCH-11](phase2/09-modularity-architecture.md) | **Info** | Info | CONFIRMED (static, source-verified, not executed) | modularity-architecture | S | Not challenged (non-serious) | Compatibility barrel modules (`views.js`, `modals.js`) used only by `app.js` |
| [PERF-10](phase2/04-performance.md) | **Info** | Info | CONFIRMED (runtime) | performance | S | Not challenged (non-serious) | Memory footprint (RSS) and SQLite WAL lock behavior under 10x load |
| [REL-12](phase2/05-reliability-ops.md) | **Info** | Info | CONFIRMED (runtime) | reliability-ops | ? | Not challenged (non-serious) | Positive reliability behaviors confirmed |
| [SAF-15](phase2/03-safety.md) | **Info** | Info | CONFIRMED (runtime) | safety | S | Not challenged (non-serious) | Orphan cleanup endpoints have safe defaults but no UI surface |
| [SEC-10](phase2/02-security-privacy.md) | **Info** | Info | CONFIRMED (runtime) | security-privacy | S | Not challenged (non-serious) | `pillow 13.0.0` flagged for `CVE-2026-137940` (no fix version yet; `ImageMath` unused) |
| [TEST-09](phase2/07-tests.md) | **Info** | Info | CONFIRMED (runtime) | tests | S | Not challenged (non-serious) | Hardcoded test-file count drift in `AGENTS.md`; untracked PR 5A/5B tests |

## Appendix: Removed as False Positives in Phase 3

None. All 35 serious findings (plus 3 ARCH spot-checks) were either **UPHELD** (26) or **DOWNGRADED** (12); **0** were rejected as false positives and **0** were unverifiable.
