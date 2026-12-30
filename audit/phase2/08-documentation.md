# Documentation — Phase 2

## Scope & method
- **Target:** `d:\inventory` working tree at commit `942481f` (plus uncommitted frontend edits noted in Phase 1). Clean-checkout test used `git clone d:\inventory <SCRATCH>\p2\docs\clean` (**committed state `942481f` only**; 46 `test_*.py` files vs 48 in working tree because `tests/test_pr5a_frontend_logic.py` and `tests/test_pr5b_accessibility.py` are untracked).
- **Documents reviewed:** `README.md`, `ARCHITECTURE.md`, `AGENTS.md`, `.env.example`, `SECURITY_PUBLIC_LAUNCH.md`, `TODO.md`, `CODE_AUDIT.md`, `VISION.md`, `pyproject.toml`, `requirements.txt`, `requirements.lock`, `pytest.ini`, `.github/workflows/ci.yml`, `inventory.ps1`, `run.py`, `.gitignore`.
- **Code/runtime verification:** Static comparison against `app/core/config.py`, `app/core/middleware.py`, `app/core/security.py`, `app/core/logging_config.py`, `app/db/migrations.py`, `app/db/backup.py`, `app/main.py`, `app/models/session.py`, `app/api/*.py`, `app/services/*.py`, `app/static/sw.js`, `app/static/js/*.js`, and `tests/conftest.py`; generated OpenAPI schema via `app.openapi()` in an isolated temp dir; full clean-checkout venv creation, `pip install -r requirements.txt`, isolated `pytest`, and live `run.py` startup on `127.0.0.1:8778`.
- **Prior-observation re-verification:** **O2** (dependency drift), **O3** (`ARCHITECTURE.md` v10 vs v13), **O4** (missing restore procedure/tooling) — all **CONFIRMED**.
- **Safety:** Never accessed `d:\inventory\data\**` or `.env`, never connected to ports `8000`/`443`/`8443` or `*.ts.net`. Production `d:\inventory\logs\wims.log` checked unchanged afterward (`4,766,675` B, `12/27/2026 8:28:40 AM`). Child server process on port `8778` confirmed exited.

## Checks run (command → result)
| Check | Command / Action | Result |
|---|---|---|
| Clean clone | `git clone d:\inventory SCRATCH\p2\docs\clean` | OK in `1.98s`; HEAD `942481f` (committed state only, 46 `test_*.py`) |
| Clean venv | `python -m venv clean\.venv` (Python `3.11.5`) | Exit `0` in `13.56s` |
| Clean install | `clean\.venv\Scripts\pip.exe install -r clean\requirements.txt` | Exit `0` in `63.18s`; installed 12+ newer versions than `requirements.lock` (see `DOC-02`) |
| Clean clone `.env` + pytest | Adapted `pytest_clean.py` isolating `DATA_DIR`, `DATABASE_URL`, `LOG_DIR` with `PORT=8778`, `HOST=127.0.0.1`, `HTTPS_ENABLED=false`, `AUTO_BACKUP_ENABLED=false`, `SCANNER_ENABLED=false`, `ALLOW_LOCAL_OLLAMA=false` | Exit `1` in `106.82s` (`pytest`: `100.78s`): **2 failed, 322 passed** (both in `tests/test_drawer_contents_capture.py` due to `PORT=8778`; see `DOC-03`) |
| Clean clone `run.py` smoke | Started `clean\.venv\Scripts\python.exe run.py`, polled `GET http://127.0.0.1:8778/api/v1/health`, stopped process | `200 OK` in `3.28s`: `{"status":"healthy","database":"ok","uploads_writable":true,"schema_version":13,"app_version":"1.1.0"}`; migrations v1–v13 ran cleanly; port `8778` and child PID `81852` exited; banner erroneously printed LAN IP (see `DOC-10`) |
| `.env.example` vs `config.py` | `SCRATCH\p2\docs\analyze_docs.py` | `46/46` `Settings` keys present in `.env.example` (`0` missing); 1 commented example (`PUBLIC_BASE_URL`) and 1 comment-only var (`OLLAMA_FLASH_ATTENTION`) |
| Dependency drift check | Python comparison of `pyproject.toml`, `requirements.txt`, `requirements.lock` | `sqlalchemy` and `pillow` violate `pyproject.toml` upper bounds in both `requirements.lock` and fresh pip install |
| OpenAPI audit | `app.openapi()` saved to `SCRATCH\p2\docs\openapi.json` + AST scan of `app/api/*.py` | `76` paths, `86` operations, `0` explicit `summary`/`description`/docstrings, `0` non-422 error docs, `73` undescribed params, `13` routes without `response_model`, `securitySchemes: None` |
| Markdown link check | Python scan of all 7 root `*.md` files | `0` broken local file links |
| `sw.js` precache check | Compared `app/static/js/*.js` (37 files) vs `APP_SHELL_URLS` | `0` missing JS files; `CACHE_NAME = 'wims-shell-v72'` |
| Version consistency check | `pyproject.toml`, `app/main.py`, `app/schemas/system.py` | All `1.1.0` |
| `TODO`/`FIXME`/`HACK`/`XXX` | Scan across `app/**/*.{py,js,css,html}` | `0` hits |
| Comment/docstring sampling | AST + line scan of 12 backend and 10 frontend files | High-signal inline comments, very sparse docstrings (see `DOC-11`) |
| Restore / upgrade / runbook search | `Select-String` across root `*.md` | No restore procedure, upgrade/rollback guide, or day-to-day ops runbook found |

### Clean-checkout friction log (total ≈3m 06s excluding manual edits)
1. **No lockfile guidance (`README.md:10`):** `pip install -r requirements.txt` pulled newer, unpinned versions including major/minor drift vs `pyproject.toml` (`63.18s`).
2. **Non-default `PORT` breaks tests:** Copying `.env.example` → `.env` and changing `PORT=8778` caused 2 test failures in `tests/test_drawer_contents_capture.py` (`100.78s`).
3. **`LOG_DIR` not configurable via `.env`:** `app/core/config.py:61` hardcodes `BASE_DIR_DEFAULT / "logs"`, so isolating logs requires a Python wrapper (`settings.LOG_DIR = ...`) before importing `app.core.logging_config`.
4. **Misleading startup banner (`run.py:84-88`):** Printed `http://10.0.0.126:8778` despite binding strictly to `127.0.0.1`.
5. **Windows venv shim spawns child PID:** `Start-Process clean\.venv\Scripts\python.exe` returned PID `2768`, while uvicorn logged child PID `81852` (both exited cleanly on `Stop-Process`, verified).
6. **`inventory.ps1` hardcodes port `8000`:** Cannot be used with a custom `PORT` in `.env` without editing the script.
7. **`.env.example` vs `README.md`:** Setup worked cleanly with `run.py` (`3.28s` to healthy), with no missing env vars or schema errors.

## Findings

### DOC-01 No backup restore procedure, drill guide, or restore tooling (re-verifies O4)
- Severity: High
- Status: CONFIRMED
- Evidence:
  - Searching all root `*.md` files for `restore` returns only [TODO.md](file:///d:/inventory/TODO.md#L143) (deferred future SaaS item).
  - [SECURITY_PUBLIC_LAUNCH.md](file:///d:/inventory/SECURITY_PUBLIC_LAUNCH.md#L18) says *"test-boot an isolated instance from the archive quarterly"* and line 22 says *"before restoring from a clean pre-incident backup archive"*, with zero concrete steps.
  - [app/api/system.py](file:///d:/inventory/app/api/system.py#L83-L118) only exposes create/list/download; [app/db/backup.py](file:///d:/inventory/app/db/backup.py#L1-L120) has no restore method.
  - [README.md](file:///d:/inventory/README.md#L40) mentions backup creation only.
- Impact: In database corruption, accidental deletion, or disk failure, the single-household operator must improvise stopping WIMS, clearing stale `-wal`/`-shm` files, verifying `manifest.json` SHA-256 hashes, extracting `uploads/`, and validating recovery — risking broken photo links or a corrupted DB during an outage. High likelihood of needing this eventually.
- Confidence: High
- Recommended fix: Add a concise Restore & Disaster Recovery guide covering both `.db` and full `.zip` archives (stop server → move old `inventory.db*` aside → verify SHA-256 manifest → restore DB + `uploads/` → boot & verify `/api/v1/health` + spot-check photos), plus off-disk backup instructions and optionally a tested `scripts/restore_backup.py` CLI helper.
- Effort: S

### DOC-02 Unbounded `requirements.txt` and drifted `pyproject.toml` / `requirements.lock` break reproducible installs (re-verifies O2)
- Severity: High
- Status: CONFIRMED
- Evidence:
  - [README.md](file:///d:/inventory/README.md#L10) runs `pip install -r requirements.txt`; [.github/workflows/ci.yml](file:///d:/inventory/.github/workflows/ci.yml#L20-L27) installs and runs `pip-audit` against unbounded `requirements.txt`, not `requirements.lock`.
  - [pyproject.toml](file:///d:/inventory/pyproject.toml#L10) specifies `sqlalchemy>=2.0.30,<2.1.0` and line 13 specifies `pillow>=10.4.0,<12.0.0`, yet [requirements.lock](file:///d:/inventory/requirements.lock#L24-L43) pins `pillow==13.0.0` and `SQLAlchemy==2.1.8`.
  - Clean-clone `pip install -r requirements.txt` (`task-43`, `63.18s`) installed newer versions than `requirements.lock` across 12+ packages, including `sqlalchemy-2.1.10`, `pillow-13.0.0`, `fastapi-0.169.0` (lock `0.162.2`), `cryptography-51.0.1` (`50.0.2`), `starlette-1.11.2` (`1.10.0`), `pypdf-7.4.2` (`7.2.0`), `reportlab-5.2.0` (`5.1.2`), `uvicorn-0.58.0` (`0.54.0`), `httpx-0.29.0` (`0.28.1`), `pydantic-2.14.4` (`2.14.3`), `qrcode-8.3.1` (`8.2`), and `pytest-asyncio-1.5.0` (`1.4.1.post1`).
  - [requirements.txt](file:///d:/inventory/requirements.txt#L9-L10) still bundles `pytest`/`pytest-asyncio` with runtime deps. `ruff` and `mypy` are missing from `requirements.lock`, and CI never runs `mypy`. Both `opencv-python==5.1.0.95` (48 MB wheel) and `opencv-python-headless==5.1.0.95` were installed and locked even though neither `pyproject.toml` nor `requirements.txt` asks for `opencv-python`.
- Impact: Fresh installs, CI, and the host run different library versions; upstream breaking releases (e.g., SQLAlchemy 2.1, Pillow 13) land silently, and `pip-audit -r requirements.txt` does not accurately audit the deployed lockfile.
- Confidence: High
- Recommended fix: Reconcile `pyproject.toml` version bounds with tested versions, regenerate `requirements.lock` from `pyproject.toml` (with runtime vs dev separated), update `README.md` Quick Start and `.github/workflows/ci.yml` to install and run `pip-audit` against `requirements.lock`.
- Effort: S

### DOC-03 Clean-checkout `pytest` fails on 2 tests when `.env` changes `PORT`; docs overstate test log isolation
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - In the clean clone with `PORT=8778` in `.env`, `pytest_clean.py` returned `2 failed, 322 passed in 100.78s`:
    - `tests/test_drawer_contents_capture.py:249` (`test_active_session_discovery_and_phone_shortcut`): `AssertionError: assert 'http://192.168.1.42:8000/...' == 'http://192.168.1.42:8778/...'`
    - `tests/test_drawer_contents_capture.py:300` (`test_mobile_camera_url_uses_https_when_active_and_setup_csp_allows_camera_stream`): `AssertionError: assert 'http://192.168.1.42:8000' == 'http://192.168.1.42:8778'`
  - [tests/conftest.py](file:///d:/inventory/tests/conftest.py#L42-L56) pops 14 env vars but does not reset `settings.PORT`.
  - [app/core/config.py](file:///d:/inventory/app/core/config.py#L61) hardcodes `LOG_DIR: Path = BASE_DIR_DEFAULT / "logs"` with no env override. [README.md](file:///d:/inventory/README.md#L56) and [AGENTS.md](file:///d:/inventory/AGENTS.md#L109) tell contributors to run `pytest -v` as fully isolated, though `wims.security` still writes to the real `logs/wims.log` (Phase 1 O1).
- Impact: Anyone configuring a non-8000 port in `.env` sees spurious test failures, and running `pytest -v` in the main checkout pollutes production security logs (`1,607` `"testclient"` lines observed in Phase 1).
- Confidence: High
- Recommended fix: Reset `settings.PORT = 8000` in `tests/conftest.py` (or use `settings.PORT` in those tests' `Host` headers), make `LOG_DIR` env-configurable in `app/core/config.py`, and swap/close `wims.security` handlers in `conftest.py`.
- Effort: S

### DOC-04 Missing day-to-day operations runbook and upgrade/rollback procedure
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - No `OPERATIONS.md` / `RUNBOOK.md` exists. Root `*.md` search for `upgrade|rollback|downgrade|runbook|troubleshooting` found only [SECURITY_PUBLIC_LAUNCH.md](file:///d:/inventory/SECURITY_PUBLIC_LAUNCH.md#L1-L22) (public-internet launch + compromise response) and historical audit notes.
  - Missing topics: pre-upgrade backup + `git pull` + dependency update + verifying schema migration; rollback steps (especially that [app/db/migrations.py](file:///d:/inventory/app/db/migrations.py#L166-L314) is forward-only with no downgrade path); Windows startup/restart & Tailscale Serve config; `logs/wims.log` monitoring/rotation; disk space checks; using `/api/v1/system/cleanup-unused-crops` and `/api/v1/system/cleanup-orphan-uploads`; rotating `WIMS_ACCESS_PIN`/`WIMS_SESSION_SECRET`; recovering from port conflicts or Ollama outages.
- Impact: Routine maintenance and upgrades on the single Windows host rely on memory, increasing downtime or irrecoverable-upgrade risk.
- Confidence: High
- Recommended fix: Add a concise `OPERATIONS.md` (1–2 pages) covering Tailscale Serve setup/check, backup/restore, upgrade & rollback (explicitly noting forward-only migrations require restoring a pre-upgrade DB backup), secret/PIN rotation, log inspection, orphan cleanup, and troubleshooting.
- Effort: S

### DOC-05 `ARCHITECTURE.md` is stale against live code (migrations v10 vs v13, missing service/models/endpoints) (re-verifies O3)
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - [ARCHITECTURE.md](file:///d:/inventory/ARCHITECTURE.md#L38) and lines [86–95](file:///d:/inventory/ARCHITECTURE.md#L86-L95) list migrations **v1–v10**; [app/db/migrations.py](file:///d:/inventory/app/db/migrations.py#L166-L226) runs **v1–v13** (missing `011_placement_spot`, `012_auth_sessions_and_users`, `013_query_perf_indexes`).
  - [ARCHITECTURE.md](file:///d:/inventory/ARCHITECTURE.md#L49) lists **17** modules in `app/services/`, omitting `auth_session_service.py` (actual: **18**).
  - [ARCHITECTURE.md](file:///d:/inventory/ARCHITECTURE.md#L43) omits `UserRecord` and `AuthSessionRecord` from `app/models/session.py` ([session.py](file:///d:/inventory/app/models/session.py#L8-L32)).
  - [ARCHITECTURE.md](file:///d:/inventory/ARCHITECTURE.md#L18) describes `app/api/auth.py` only as *"PIN login/logout/status"*, omitting `accounts` mode, `/register`, `/me`, `/sessions`, `/sessions/{id}`, `/sessions/revoke-all`, and admin RBAC on `/api/v1/system/*`.
  - [ARCHITECTURE.md](file:///d:/inventory/ARCHITECTURE.md#L24) omits `POST /api/v1/system/cleanup-orphan-uploads` ([system.py](file:///d:/inventory/app/api/system.py#L131)).
  - [ARCHITECTURE.md](file:///d:/inventory/ARCHITECTURE.md#L122) omits revocable `auth_sessions`, `accounts` mode, and `wims.security` JSON audit logging.
- Impact: Contributors and reviewers relying on `ARCHITECTURE.md` miss the current auth/RBAC model, schema version, and maintenance endpoints.
- Confidence: High
- Recommended fix: Update `ARCHITECTURE.md` Sections 2, 3, and 6 to match migrations v1–v13, all 18 services, `UserRecord`/`AuthSessionRecord`, all auth/system routes, and `wims.security` audit logging.
- Effort: S

### DOC-06 OpenAPI docs (`/openapi.json`) lack descriptions, error schemas, auth schemes, and accurate binary/dict schemas
- Severity: Medium
- Status: CONFIRMED
- Evidence: Measured directly from `app.openapi()` (`76` paths, `86` operations) and AST scan of `app/api/*.py`:
  - `0 / 86` operations have explicit `summary=`, `description=`, or Python route docstrings (`86 / 86` missing `description` in OpenAPI; summaries are auto-generated from function names).
  - `0 / 86` operations document non-422 error responses (`86 / 86` missing `400`/`401`/`403`/`404`/`409`/`429`/`503`).
  - `73` parameters lack descriptions.
  - `components.securitySchemes` is `None` and top-level `security` is `None` — `/docs` does not describe `wims_session` cookie, `Authorization: Bearer`, or `X-WIMS-Token`.
  - `13` routes omit `response_model=`:
    - `2` return raw `dict`: `DELETE /api/v1/auth/sessions/{session_id}` (`dict[str, str]`, [auth.py](file:///d:/inventory/app/api/auth.py#L216)) and `POST /api/v1/auth/sessions/revoke-all` (`dict[str, int]`, [auth.py](file:///d:/inventory/app/api/auth.py#L242)), emitting generic `additionalProperties` object schemas.
    - `7` binary/file routes advertise empty `application/json: {}` schemas instead of their actual media types (`documents.py:93,160`, `label_scan.py:50`, `locations.py:64`, `photos.py:73`, `system.py:109`, `unit_setup.py:81`).
    - `4` `DELETE` routes return `None` (`204 No Content`).
  - [auth.py](file:///d:/inventory/app/api/auth.py#L52) is named `login_with_pin`, so `/docs` titles `POST /api/v1/auth/login` **"Login With Pin"** even though it handles `accounts` mode username/password login too.
- Impact: Low for daily browser use; moderate for scripts, API clients, or mobile integrations relying on `/docs` as promised in [README.md](file:///d:/inventory/README.md#L31) and [VISION.md](file:///d:/inventory/VISION.md#L57).
- Confidence: High
- Recommended fix: Add Pydantic schemas for the 2 raw-`dict` auth routes, add `responses=` media types for the 7 binary/file routes, register OpenAPI `securitySchemes`, add concise route docstrings + standard error responses (`401`/`403`/`404`/`429`), and set explicit `summary="Log in"` on `/auth/login` (or rename `login_with_pin`).
- Effort: M

### DOC-07 `AGENTS.md` has stale counts, missing files, and binding rules contradicting Tailscale hardening
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - [AGENTS.md](file:///d:/inventory/AGENTS.md#L58) says `app/services/` has **17** modules (actual: **18**, missing `auth_session_service.py`).
  - [AGENTS.md](file:///d:/inventory/AGENTS.md#L77) says `tests/` has **39** `test_*.py` files (actual: **46** committed, **48** in working tree).
  - Directory tree ([AGENTS.md](file:///d:/inventory/AGENTS.md#L27-L93)) omits tracked files `.github/`, `SECURITY_PUBLIC_LAUNCH.md`, and `requirements.lock`.
  - [AGENTS.md](file:///d:/inventory/AGENTS.md#L155) states *"The development and production runners must bind to `0.0.0.0`"*, contradicting Tier 1 hardening in [TODO.md](file:///d:/inventory/TODO.md#L122) (`HOST="127.0.0.1"` behind Tailscale Serve).
  - [AGENTS.md](file:///d:/inventory/AGENTS.md#L133) mentions *"async sessions"*, whereas the app uses synchronous SQLAlchemy `Session`; line 20 mentions *"Declarative Dataclass"*, whereas models use standard `Mapped[]`/`mapped_column()`; line 148 mentions *"content-addressed or UUID filenames"*, whereas uploads use UUID filenames only.
- Impact: Contributors or autonomous agents reading `AGENTS.md` could revert production binding from `127.0.0.1` to `0.0.0.0` or make wrong assumptions about DB sessions and test layout.
- Confidence: High
- Recommended fix: Update `AGENTS.md` tree/counts, clarify `HOST=127.0.0.1` when fronted by Tailscale Serve/reverse proxy (with `0.0.0.0` only for direct LAN use), and fix session/ORM/filename wording.
- Effort: S

### DOC-08 `CODE_AUDIT.md`, `SECURITY_PUBLIC_LAUNCH.md`, and `TODO.md` contain inaccurate or drifted claims
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - [CODE_AUDIT.md](file:///d:/inventory/CODE_AUDIT.md#L5) cites `269 passed` (now `324` committed / `342` working tree).
  - [CODE_AUDIT.md](file:///d:/inventory/CODE_AUDIT.md#L185-L186) (`#23`) says *"still no ... `.github/workflows/`"*, though [.github/workflows/ci.yml](file:///d:/inventory/.github/workflows/ci.yml) exists.
  - [CODE_AUDIT.md](file:///d:/inventory/CODE_AUDIT.md#L196) (`#25`) marks *"Untyped `dict` Return Contracts"* `[DONE]`, though `auth.py:216,242` return raw `dict`s and 7 binary endpoints emit empty `{}` schemas.
  - [CODE_AUDIT.md](file:///d:/inventory/CODE_AUDIT.md#L169) (`#22`) implies runtime/dev split in `pyproject.toml`, while `requirements.txt:9-10` still includes `pytest`/`pytest-asyncio`.
  - [CODE_AUDIT.md](file:///d:/inventory/CODE_AUDIT.md#L192) (`#24`) claims `DATA_DIR` cannot be overridden by env (now supported in [app/core/config.py](file:///d:/inventory/app/core/config.py#L39-L41); `UPLOAD_DIR` and `LOG_DIR` still cannot); line 207 cites `wims-shell-v71` (now `wims-shell-v72` in [sw.js](file:///d:/inventory/app/static/sw.js#L1)).
  - Multiple `CODE_AUDIT.md` LOC/line refs drifted (e.g., `location_service.py` claimed `1,038` vs `1,333`; `inventory_service.py` `777` vs `970`; `vision_service.py` `579` vs `1,224`; `photo_service.py` `501` vs `888`; `app.css` `11,893` vs `14,115`; `index.html` `1,766` vs `2,026`; `migrations.py` `L1-L172` vs `314`).
  - [SECURITY_PUBLIC_LAUNCH.md](file:///d:/inventory/SECURITY_PUBLIC_LAUNCH.md#L6) says *"replace unauthenticated `/uploads/` `StaticFiles` with signed/authorized downloads"*, though [app/core/middleware.py](file:///d:/inventory/app/core/middleware.py#L96-L148) and [app/core/security.py](file:///d:/inventory/app/core/security.py#L390-L405) **already** gate `/uploads/` whenever `is_auth_enabled()` is True (only unauthenticated when auth is off; `unit_setup` cookie grants broad GET on `/uploads/originals/` and `/uploads/thumbnails/`).
  - [TODO.md](file:///d:/inventory/TODO.md#L63) marks *"Seed script with realistic examples..."* complete, though no seed script is tracked in git (local `clean_and_rebuild_db.py` and `import_electronics.py` are in `.gitignore`); `TODO.md` also uses shorthand non-exact paths `/api/v1/photos` and `/api/v1/system/`.
- Impact: Readers can misjudge what is already mitigated vs still open.
- Confidence: High
- Recommended fix: Label `CODE_AUDIT.md` as a dated point-in-time snapshot (commit + date), update `SECURITY_PUBLIC_LAUNCH.md:6` to distinguish auth gating (done) from per-tenant authorization / signed URLs (needed for multi-tenant SaaS), and note the `.gitignore`d status of seed scripts in `TODO.md`.
- Effort: S

### DOC-09 `README.md` omits newer config options, Linux/macOS commands, and default `HTTPS_ENABLED=true`; `inventory.ps1` hardcodes port `8000`
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - [README.md](file:///d:/inventory/README.md#L28) says *"and—when `HTTPS_ENABLED=true`—starts a local HTTPS listener on `0.0.0.0:8443`"* without noting `HTTPS_ENABLED` defaults to `true` ([.env.example](file:///d:/inventory/.env.example#L9), [app/core/config.py](file:///d:/inventory/app/core/config.py#L69)).
  - [README.md](file:///d:/inventory/README.md#L42-L49) omits `DATA_DIR`, `DATABASE_URL`, `ALLOWED_HOSTS`, `WIMS_AUTH_MODE`, `ALLOW_SELF_REGISTRATION`, `TRUST_LOCAL_PROXY_HEADERS`, `SCANNER_ENABLED`, `ALLOW_LOCAL_OLLAMA`, `MAX_TOTAL_UPLOADS_MB`, `requirements.lock`, and links to `SECURITY_PUBLIC_LAUNCH.md` and `VISION.md`.
  - [README.md](file:///d:/inventory/README.md#L8-L25) shows Windows PowerShell commands only (no Linux/macOS equivalent despite Ubuntu CI).
  - [inventory.ps1](file:///d:/inventory/inventory.ps1#L34-L67) hardcodes port `8000` and `http://localhost:8000` for port listening, health polling, and `-Open`.
- Impact: Minor onboarding friction on custom ports, non-Windows hosts, or when reviewing security toggles.
- Confidence: High
- Recommended fix: Update `README.md` to clarify `HTTPS_ENABLED=true` default, reference remaining `.env.example` settings and docs, add brief bash Quick Start commands, and read `PORT` from `.env` (or add `-Port`) in `inventory.ps1`.
- Effort: S

### DOC-10 `run.py` startup banner prints LAN IP URLs even when bound strictly to `127.0.0.1`
- Severity: Low
- Status: CONFIRMED
- Evidence: Starting the clean clone with `HOST="127.0.0.1"` and `PORT=8778` produced:
  ```text
   * Localhost access:        http://localhost:8778
   * Local Network (HTTP):    http://10.0.0.126:8778
   * Interactive API Docs:    http://10.0.0.126:8778/docs
  ```
  ([run.py](file:///d:/inventory/run.py#L84-L88)), while uvicorn stderr logged `Uvicorn running on http://127.0.0.1:8778`.
- Impact: Confuses operators verifying loopback-only binding behind Tailscale Serve.
- Confidence: High
- Recommended fix: Suppress LAN IP lines when `settings.HOST` is loopback (`127.0.0.1`, `::1`, `localhost`) and print `Loopback only (not directly LAN-reachable)` instead.
- Effort: S

### DOC-11 Sparse docstrings in large backend/frontend modules despite good inline comment signal
- Severity: Info
- Status: CONFIRMED
- Evidence:
  - Positive: `0` `TODO`/`FIXME`/`HACK`/`XXX` markers across `app/`. Existing inline comments are pragmatic and explain *why* rather than filler (e.g., [location_service.py](file:///d:/inventory/app/services/location_service.py#L370), `:635`, `:777`; [label_scan_service.py](file:///d:/inventory/app/services/label_scan_service.py#L182), `:257`; [search_service.py](file:///d:/inventory/app/services/search_service.py#L86-L87), `:129`; [dom.js](file:///d:/inventory/app/static/js/dom.js#L17); [state.js](file:///d:/inventory/app/static/js/state.js#L568-L569)).
  - Gaps: Docstring counts in sampled modules: `app/main.py` (`0/8` fns, `0/2` classes), `app/core/security.py` (`0/27` fns), `app/services/location_service.py` (`0/46` fns, `1,333` LOC), `app/services/inventory_service.py` (`0/24` fns, `970` LOC), `app/repositories/item_repository.py` (`0/15` fns), `app/repositories/location_repository.py` (`0/8` fns), `app/core/config.py` (`0` comment lines in `161` LOC), `app/static/js/item-detail-view.js` (`0` comment lines in `1,917` LOC), `app/static/js/api.js` (`0` `//` lines in `180` LOC), `app/static/js/app.js` (`2` `//` lines in `1,332` LOC).
  - Direct `os.environ.get` calls in `vision_service.py` (10) and `item_bundle_service.py` (1) bypass `settings` (`app/core/config.py`).
  - Minor naming mismatch: `app/api/auth.py:52` `login_with_pin` handles both PIN and `accounts` modes.
- Impact: Increases reading effort when modifying large service/frontend files (1,200–2,000 LOC) or security-sensitive config invariants.
- Confidence: High
- Recommended fix: Add brief docstrings on public routes, service/repository classes & methods, and subtle config/security invariants (`WIMS_AUTH_BYPASS_LOCALHOST` proxy interaction, PIN-mixed HMAC key); rename `login_with_pin` → `login`.
- Effort: M

## Could not check
- **Uncommitted working-tree state in the clean clone:** `git clone` checked out committed HEAD `942481f` only, excluding the 26 uncommitted frontend edits and 2 untracked tests (`test_pr5a_frontend_logic.py`, `test_pr5b_accessibility.py`).
- **Linux/macOS runtime setup:** Audited on Windows PowerShell only; POSIX shell commands and `scanimage`/SANE docs were not executed.
- **Live Tailscale Serve / `HTTPS_ENABLED=true` setup flow:** Per audit rules, ports `8000`/`443`/`8443` and `*.ts.net` were not contacted, and self-signed cert generation (`run.py` on `8443`) was not exercised.
- **Actual backup archive restore drill:** Per audit rules, `d:\inventory\data\backups` was never opened; only documentation and code (`app/db/backup.py`, `app/api/system.py`) were inspected.
- **`pip-audit` vulnerability results:** Network/tool run not required for DOC scope (CI workflow and dependency drift were inspected directly).
- **Ollama / Gemini / OpenAI setup instructions:** Not invoked during the clean-checkout test (`ALLOW_LOCAL_OLLAMA=false`, no cloud keys).

## Redesign signal
No architectural redesign is needed for documentation. Every finding is addressable with targeted, low-effort doc updates and small hygiene fixes (restore/ops runbooks, lockfile alignment in CI/README, OpenAPI metadata, `tests/conftest.py` `PORT`/`LOG_DIR` isolation, and a 3-line `run.py` banner guard). The one adjacent structural improvement worth noting is migrating `pyproject.toml` + `requirements.lock` into a single source of truth (e.g., `pip-compile` / `uv`) so dependency docs and CI cannot silently drift again.
