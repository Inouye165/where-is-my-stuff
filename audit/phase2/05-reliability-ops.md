# Reliability & Ops — Phase 2

Audit target: WIMS (`d:\inventory`), commit `942481f` + uncommitted frontend/test changes. Date: 2026-12-27. Audit-only; no app code, tests, config, `.env`, or real data were modified. Real `logs/wims.log` was read only (verified unchanged: `4,766,675` B @ `2026-12-27 08:28:40`).

## Scope & method
Evaluated outbound HTTP/frontend timeouts and retries, startup failure modes, crash recovery (`Stop-Process -Force` during concurrent writes), `/api/v1/health` degradation semantics, backup scheduler & restore readiness, log rotation & monitoring/alerting, deployment/auto-restart, version rollback / migrations, graceful shutdown, and Ollama failure handling (connection refused, HTTP 500, hang) using an isolated stub server on port `8785` and isolated app instances on ports `8775–8777` with scratch data directories.

## Checks run (command → result)
| Check | Command / Script (in `SCRATCH\p2\rel\`) | Result |
|---|---|---|
| Startup: port already in use (`8775`) | `.\.venv\Scripts\python.exe ...\test_startup.py` | Exit `3` (`Errno 10048`), but **ran all 13 migrations and logged `WIMS startup complete` + `clean exit` first** |
| Startup: `DATA_DIR` is a regular file | `test_startup.py` + `test_backup_and_logs.py` (`TEST4`) | `settings.init_directories()` raises `FileExistsError: [WinError 183]` |
| Startup: corrupt SQLite DB | `test_startup.py` | Exit `3`, `sqlalchemy.exc.DatabaseError: file is not a database` during `PRAGMA journal_mode=WAL` |
| Startup: invalid env var (`AUTO_BACKUP_ENABLED=maybe`) | `test_startup.py` | Exit `1`, `ValueError` in `app/core/config.py:36` (fail-fast) |
| Migration lock with fresh lock file | `test_backup_and_logs.py` (`TEST5`) | `TimeoutError` in `1.50s` (uses `timeout_seconds` as both wait and stale threshold) |
| Unwritable backup dir | `test_backup_and_logs.py` (`TEST2`) | `FileExistsError: [WinError 183]` (uncaught; logged as warning in lifespan loop) |
| Manual DB-only backup vs auto-backup schedule | `test_backup_and_logs.py` (`TEST3`) | After `.db` backup, `seconds_until_next_scheduled_backup=0.0` (only `.zip` checked) |
| Full backup zip contents & location | `test_backup_and_logs.py` (`TEST6`, `TEST7`) | Zip contains `['inventory.db', 'manifest.json']`; default `BACKUP_DIR` is `DATA_DIR\backups` (same disk) |
| Down-migration / rollback symbols | `test_backup_and_logs.py` (`TEST8`) + repo grep | None present (`False`) |
| `LOG_DIR` swap handler behavior | `test_backup_and_logs.py` (`TEST1`) | `wims` switched to `alt_logs\wims.log`; `wims.security` stayed on old `logs\wims.log` |
| Crash recovery (`Stop-Process -Force` mid-burst) | `.\.venv\Scripts\python.exe ...\test_crash_recovery.py` | PID `71460` killed mid-burst (WAL `1,310,192` B, DB `4,096` B). Restart `healthy=True`, `PRAGMA integrity_check: [('ok',)]`, `PRAGMA foreign_key_check: []`, `13` items / `13` audit logs, `0` lost acked rows, `0` duplicates |
| Health degradation (read-only `uploads/` ACL) | `.\.venv\Scripts\python.exe ...\test_health_degraded.py` | Initial `200`; immediately after `icacls /deny`: `200` (10s cache); after 11s: `503` `uploads_writable:false`; immediately after ACL restore: `200` |
| Ollama stub: connection refused / HTTP 500 / hang | `.\.venv\Scripts\python.exe ...\test_ollama_failure.py` (stdout/stderr `DEVNULL`) | Refused: all 4 endpoints `200` fallback in `2.27–2.36s`. 500: all 4 `200` fallback in `0.23–0.28s`. Hang: `vision-providers` `200` in `2.27s` (2s timeout), `search/photo` `200` in `15.34s` (15s timeout) |
| Real log read-only check | `Get-Item` / `Get-Content` on `d:\inventory\logs\wims.log` | `4,766,675` B (90.9% of 5 MB rollover), oldest `2026-11-11`, contains `"client_ip":"testclient"` lines from pytest; no rotated `.1` files yet |
| Cleanup verification | `Get-NetTCPConnection`, `icacls`, `Get-Item` | No listeners on `8775–8777`/`8785`, scratch ACL restored, real `wims.log` unchanged |

Note on an intermediate test artifact: an earlier run of `test_ollama_failure.py` / `repro_hang.py` used `stdout=subprocess.PIPE` without draining it, which filled Windows' pipe buffer and deadlocked the child process. Re-running with `stdout=subprocess.DEVNULL` confirmed zero hang in WIMS itself; those clean outputs are recorded above.

---

## Findings

### REL-01 No backup restore tooling/runbook; backups live on the same disk as live data
- Severity: High
- Status: CONFIRMED
- Evidence:
  - Repo-wide search (`app/`, `*.md`, `*.ps1`, `*.py`) found zero restore endpoints, scripts, or documented restore procedures (only a unit test `test_pr4_13_full_backup_restore_verify_and_vanished_file_resilience` in `tests/test_pr4_perf_and_backups.py:443`).
  - `app/core/config.py:55` defaults `BACKUP_DIR` to `DATA_DIR_DEFAULT / "backups"` (same disk as `inventory.db` and `uploads/`); confirmed in `TEST7`.
  - `app/db/backup.py:249-251` (`_latest_full_backup_mtime`) only inspects `inventory_full_backup_*.zip`, so manual DB-only backups (`POST /api/v1/system/backup` default `include_uploads=False` in `app/api/system.py:82-89`) do not reset the scheduled backup timer (`TEST3`: `seconds_until_next_scheduled_backup=0.0`).
- Impact: A single disk failure, accidental deletion, or ransomware event destroys both live inventory data and all backups. In a real recovery scenario, operators must manually extract zip entries and remember to delete stale `-wal`/`-shm` files without a tested procedure. Likelihood: moderate over multi-year household operation.
- Confidence: High
- Recommended fix: Add a standalone CLI restore script (`restore_backup.py`) that verifies `manifest.json` SHA-256 checksums, stops/checks server isn't running, removes `-wal`/`-shm`, atomically swaps DB + `uploads/`, and runs `PRAGMA integrity_check`. Document it in `README.md`, and add an optional second/off-disk backup copy path (e.g., NAS/cloud-synced folder).
- Effort: M

### REL-02 Silent scheduled-backup failures and no monitoring/alerting anywhere
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - `app/main.py:76-103` runs `_auto_backup_loop` only inside the HTTP server's `lifespan` (the optional HTTPS companion server runs with `lifespan="off"` in `run.py:109`). On exception it logs `logger.warning("Scheduled automatic backup failed: %s", exc)` and sleeps `300.0`s forever (`app/main.py:92-95`), with no notification and no persisted error state.
  - `app/api/system.py:95-103` (`GET /api/v1/system/backups`) and `health_check` (`app/api/system.py:66-79`) expose no `last_error`, `last_error_at`, backup staleness, or free disk space.
  - `app/static/js/app.js:920-922` (`refreshBackupStatusUi`) silently swallows fetch failures (`catch {}`).
  - `TEST2` confirmed unwritable `BACKUP_DIR` raises `FileExistsError: [WinError 183]`.
  - No metrics, webhook, or alerting hooks exist anywhere in `app/`.
- Impact: If backups start failing (disk full, permissions change, locked file), nothing alerts the household owner and `/health` stays `200 healthy`. Notice occurs only when attempting a restore.
- Confidence: High
- Recommended fix: Record `last_attempt_at`, `last_success_at`, `last_error`, and `consecutive_failures` in `BackupService`, return them from `GET /api/v1/system/backups`, display a visible warning banner in the More/Backup UI when stale or failing, and optionally log at `ERROR` level with backoff.
- Effort: S

### REL-03 Foreground-only deployment (`inventory.ps1`) with no service wrapper or auto-restart
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - `inventory.ps1:78-84` runs `& $VenvPython $RunScript` directly in the foreground shell.
  - Repo-wide search found no `schtasks`, `nssm`, `sc.exe`, or `systemd` definitions.
  - `run.py:121-126` logs and re-raises unhandled exceptions without restarting.
- Impact: Closing the console, a Windows Update reboot, or an unhandled crash leaves WIMS unavailable until the user notices and manually re-runs `inventory.ps1`.
- Confidence: High
- Recommended fix: Add a documented Windows Task Scheduler XML/setup script (run at startup/logon, restart on failure, hidden window) or NSSM service recipe pointing to `run.py` / `inventory.ps1`.
- Effort: S

### REL-04 Raw `fetch()` calls bypass `api.js` timeouts (can hang indefinitely on poor Wi-Fi)
- Severity: Medium
- Status: CONFIRMED
- Evidence: The main SPA uses `apiFetch` (`app/static/js/api.js:5-6,63-67`: `15s` default, `45s` upload, explicit `70s–300s` overrides in `item-bundle.js:25`, `rapid-entry-modal.js:30,1840`, `unit-setup-wizard.js:18`, `label-scan.js:750`, `home-view.js:267`, `app.js:934`, `document-studio.js`). However, these raw `fetch()` calls have no `AbortController` timeout:
  - `app/static/js/capture-page.js:49,85` (QR photo status + upload)
  - `app/static/js/label-capture-page.js:48,131,167` (label capture status + upload)
  - `app/static/js/mobile-unit-setup.js:227,919,1124,1141,1344,1782` (`apiJson` helper and direct `DELETE` calls)
  - `app/static/js/app.js:870` (PIN unlock modal sets `submitBtn.disabled = true` until `fetch` resolves)
  - `app/static/js/document-studio.js:529` (live typeset PDF preview)
  - `app/static/js/home-view.js:234` (fetching phone-captured photo blob)
- Impact: On spotty phone Wi-Fi / Tailscale roaming or a stalled request, mobile handoff uploads and the PIN unlock button can hang forever with no error or retry prompt.
- Confidence: High
- Recommended fix: Route these calls through `apiFetch` (or a shared `fetchWithTimeout` helper using `AbortController` with 15s default / 45s upload timeouts) and ensure button disabled states reset in `finally`.
- Effort: S

### REL-05 Forward-only migrations with no down-migrations or automatic pre-migration snapshot
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - `app/db/migrations.py:210-224` defines forward-only `MIGRATIONS` v1–v13. `TEST8` and repo search confirm zero `down`/`rollback`/`revert` handlers.
  - `app/main.py:67` executes `run_migrations(engine)` automatically on startup without first snapshotting `inventory.db` when pending migrations exist.
- Impact: Rolling back a bad release against a newly migrated schema is manual and risky; combined with REL-01 (no restore tooling), recovery from a bad upgrade depends on an existing scheduled backup.
- Confidence: High
- Recommended fix: Before applying pending migrations in `run_migrations` (when `current_version < len(MIGRATIONS)` and DB already exists), invoke `backup_service.create_hot_backup()` to leave a `pre-migration` snapshot. Document version rollback as restoring that snapshot.
- Effort: M

### REL-06 `wims.security` retains stale `RotatingFileHandler` after `LOG_DIR` changes (pollutes prod `wims.log` & risks Windows rollover lock)
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - `app/core/logging_config.py:89` runs `configure_logging()` at module import time, attaching a `RotatingFileHandler` (`5 MB × 5`) targeting `d:\inventory\logs\wims.log` to both `wims` and `wims.security` (`lines 79-83`).
  - When `LOG_DIR` is changed and `configure_logging()` runs again (`lines 32-48`), only `wims`'s handler is replaced; `wims.security` keeps the original handler. Confirmed in `TEST1`:
    - `wims handlers: [...\backup_logs\alt_logs\wims.log]`
    - `wims.security handlers: [...\backup_logs\logs\wims.log]`
  - `tests/conftest.py:17` imports `app.main` before overriding `settings.LOG_DIR` (`line 64`), and teardown (`lines 84-88`) only detaches handlers from `wims`.
  - Read-only check of `d:\inventory\logs\wims.log` confirms it is `4,766,675` B (90.9% of the 5 MB limit) and contains `"client_ip":"testclient"` entries from pytest runs (last entry on `2026-12-27T08:28:40`).
- Impact: Test traffic pollutes the real security audit log and consumes rotation capacity. On Windows, two processes holding open handles to `wims.log` causes `RotatingFileHandler.doRollover()` to fail with `PermissionError` (`WinError 32`).
- Confidence: High
- Recommended fix: Set `sec_logger.propagate = True` with no separate handlers (so it inherits `wims`'s handler automatically when swapped), and configure `LOG_DIR` in `tests/conftest.py` before importing `app.main`.
- Effort: S

### REL-07 `run.py` omits `timeout_graceful_shutdown`
- Severity: Low
- Status: CONFIRMED
- Evidence: `run.py:96-119` creates `uvicorn.Config` / calls `uvicorn.run` without `timeout_graceful_shutdown` (uvicorn defaults to waiting indefinitely). Outbound AI requests have timeouts up to `120.0s` (`app/services/vision_service.py:527,1115`, `app/services/item_bundle_service.py:309`) and `90.0s` (`app/services/label_scan_service.py:480`); frontend batch image lookup allows `300000ms` (`app/static/js/rapid-entry-modal.js:1840`).
- Impact: Stopping the server during a slow Ollama/lookup call or hung client connection can delay exit for minutes or stall until force-killed.
- Confidence: High
- Recommended fix: Pass `timeout_graceful_shutdown=15` to `uvicorn.Config` / `uvicorn.run` in `run.py`.
- Effort: S

### REL-08 `/api/v1/health` only probes `UPLOAD_DIR` root and accepts `schema_ver >= 1`; 10s positive cache delays failure detection
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - `app/api/system.py:31-36` writes a probe file only to `settings.UPLOAD_DIR` (calls `mkdir(exist_ok=True)` on `ORIGINALS_DIR`/`THUMBNAILS_DIR`, does not test writing in them or `ATTACHMENTS_DIR`).
  - `app/api/system.py:70` checks `uploads_ok and schema_ver >= 1` rather than comparing `schema_ver` against `len(MIGRATIONS)`.
  - `test_health_degraded.py` confirmed: initial `200`; immediately after `icacls /deny` on `uploads/`: still `200` due to `_HEALTH_PROBE_TTL_SECONDS = 10.0` (`app/api/system.py:27`); after 11s: `503` `{"status":"degraded","database":"ok","uploads_writable":false,"schema_version":13,"app_version":"1.1.0"}`; immediately after ACL restore: `200`.
- Impact: Partial subdirectory permission issues are missed, and failure detection lags up to 10s (acceptable for this deployment; DB failures are caught immediately by `SELECT 1` + `OperationalError` → `503` in `app/core/exceptions.py:113-119`).
- Confidence: High
- Recommended fix: Probe subdirectories or remove the cache if hit rate is low (household app). Optionally compare `schema_ver >= latest_version`.
- Effort: S

### REL-09 Startup runs migrations and logs "startup complete / clean exit" before port bind fails
- Severity: Low
- Status: CONFIRMED
- Evidence: `test_startup.py` (`port_in_use_8775`) launched `run_isolated.py` while `8775` was bound. Output showed all 13 migrations applied, `WIMS startup complete (schema_version=13, host=127.0.0.1, port=8775)`, then `ERROR: [Errno 10048]`, exit code `3`, and `WIMS shutdown complete (clean exit)`. `inventory.ps1:44` avoids this for normal launches by checking `Get-NetTCPConnection -LocalPort 8000` first.
- Impact: Confusing logs and unnecessary DB initialization when launching `run.py` directly on a busy port.
- Confidence: High
- Recommended fix: Pre-check socket bindability in `run.py` before calling `uvicorn.run`.
- Effort: S

### REL-10 `_cross_process_migration_lock` conflates wait timeout with stale-lock eviction
- Severity: Low
- Status: CONFIRMED
- Evidence: `app/db/migrations.py:251-271` uses the same `timeout_seconds` (`60.0`s default) both to wait for lock release and to unlink an existing lock file (`(time.time() - lock_path.stat().st_mtime) > timeout_seconds`), without checking if the PID stored in the lock file is still running. `TEST5` confirmed a fresh lock with `timeout_seconds=1.5` timed out after `1.50s`.
- Impact: A crashed startup leaves up to a 60s startup delay; a legitimate migration >60s could have its lock evicted (SQLite `BEGIN IMMEDIATE` at line 284 still serializes the transaction itself).
- Confidence: High
- Recommended fix: Separate stale-age checks or use an OS advisory lock (`msvcrt.locking` on Windows / `fcntl.flock` on POSIX) which releases automatically on process death.
- Effort: S

### REL-11 No HTTP retry/backoff on transient outbound errors; `search/photo` masks Ollama 500/timeout as `has_vision_api: false`
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - `vision_service.py`, `item_bundle_service.py`, `label_scan_service.py`, and `image_lookup_service.py` perform no retry/backoff on transient 502/503/network errors (only Ollama HTTP 400 payload fallback in `item_bundle_service.py:311-336`).
  - Dynamic stub test (`test_ollama_failure.py`) verified graceful HTTP `200` fallback on all 4 tested endpoints: connection refused (`2.27–2.36s`), HTTP 500 (`0.23–0.28s`), and hangs (`vision-providers` `2.27s`, `search/photo` `15.34s`).
  - However, in `app/services/vision_service.py:922-940` and `app/services/search_service.py:160-174`, when Ollama returns HTTP 500 or times out, `search/photo` returns `has_vision_api: false` and silently searches by filename (`"test"` from `"test.jpg"`).
- Impact: When Ollama is down or overloaded during photo search, users see confusing filename-based results instead of a clear message that the local AI timed out or errored.
- Confidence: High
- Recommended fix: Distinguish `vision_unavailable`/`vision_error` from unconfigured AI in `PhotoSearchResult` so the UI can show an accurate banner. Optionally add 1 quick retry with jitter on idempotent GETs in `image_lookup_service.py`.
- Effort: S

### REL-12 Positive reliability behaviors confirmed
- Severity: Info
- Status: CONFIRMED
- Evidence:
  - **Force-kill crash recovery (`test_crash_recovery.py`)**: `Stop-Process -Force` mid-burst (6 writers; WAL `1,310,192` B, DB `4,096` B) recovered cleanly on restart (`PRAGMA integrity_check: [('ok',)]`, `PRAGMA foreign_key_check: []`, `0` lost client-acked `201` rows, `0` duplicates). Note `app/core/database.py:25` sets `PRAGMA synchronous=NORMAL`, which is process-crash-safe in WAL mode, though sudden power loss could roll back the very last un-checkpointed commit(s).
  - **Frontend boot resilience**: `app/static/js/api.js` enforces `AbortController` timeouts; `app/static/js/state.js:622-623,741-751` retries initial load up to 20× at 1.5s intervals (30s) while server starts.
  - **Single-request AI circuit breaker**: `app/services/label_scan_service.py:1332` stops calling unreachable Ollama for remaining batches in a scan after `connection_failed`/`unavailable`.
  - **Companion HTTPS isolation**: `run.py:30-37` keeps HTTP serving if the optional HTTPS server fails.
  - **Bounded rate-limiter memory**: `app/core/rate_limit.py:33,55-56,95-105` caps `_hits` at `10,000` keys with stale pruning and oldest-entry eviction.

---

## Could not check
- **Sudden power-loss durability** (tested OS process kill via `Stop-Process -Force` only; `PRAGMA synchronous=NORMAL` power-loss trade-off noted from SQLite semantics).
- **True disk-full (`ENOSPC`) condition** (substituted regular-file path collision and `icacls /deny` ACL instead of filling a volume).
- **Live 90s–120s hangs** on `analyze-photo`, `analyze-bundle`, and `label-scan` (verified timeout values in source; ran live hangs only on 2s `vision-providers` and 15s `search/photo` within audit time limits).
- **Live `RotatingFileHandler` rollover at 5 MB on Windows** under concurrent prod + pytest handles (would require writing to real `d:\inventory\logs\wims.log`, which is forbidden).
- **Dual HTTP+HTTPS `run.py` shutdown** with real TLS certificates (isolated runner disables HTTPS; verified from code).
- **Cloud AI providers (Gemini/OpenAI) and external image lookup hosts** (prohibited by audit rules; no network/cloud AI calls made).
- **End-to-end `inventory.ps1` launch** (would touch port `8000` / real Ollama).

## Redesign signal
**No redesign needed.** WIMS's core reliability primitives (SQLite WAL crash recovery, graceful Ollama degradation, bounded rate-limiter memory, `api.js` AbortController client, structured error handling) are sound for a single-household Tailscale app. Every finding above is addressed cleanly by targeted, incremental fixes (`S`/`M` effort): a standalone restore CLI + off-disk backup copy, persisted backup failure status in the UI, a Windows Task Scheduler/service wrapper, wiring the remaining raw `fetch()` calls through `apiFetch`, fixing `wims.security` logger propagation, and adding a pre-migration snapshot + `timeout_graceful_shutdown`.
