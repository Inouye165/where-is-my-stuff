# Phase 3 Challenge — Challenger B (SEC + TEST + DOC)

Target: `d:\inventory` (read-only audit against commit `942481f` + uncommitted frontend changes; isolated runtime on `127.0.0.1:8792`, synthetic data only, `d:\inventory\data\**` never opened, `logs\wims.log` read-only count/timestamp scan only).

## Summary Table
| ID | Original Sev | Original Status | Verdict | Final Sev | Reproduced? | Summary Reason |
|---|---|---|---|---|---|---|
| SEC-01 | High | CONFIRMED | DOWNGRADED | Medium | Yes (ACL + count-only log scan) | ACL flaw is real and 2 enabled non-admin sandbox accounts exist in `Users`, but all 11,072 unredacted entries are 20 dead Nov 21–28 QR tokens (max 30-min idle TTL, 44.4h+ gaps), redaction has been live since Nov 30, and zero PINs/keys are exposed. |
| SEC-02 | High | CONFIRMED | UPHELD | High | Yes (live `8792`) | Split `auth` + `auth_header` buckets genuinely double PIN guessing throughput (`5+5=10/min/IP` prod, `10+10=20/min/IP` default) with no global lockout/backoff; overnight 4-digit PIN brute-force from one tailnet IP is feasible. Caveat: PIN length comes from `TODO.md:129`/O6 (`.env` not read). |
| SEC-03 | Medium | CONFIRMED | DOWNGRADED | Low | Yes (live `8792`) | `X-Real-Ip` trust, unvalidated `XFF` strings, and first-hop `X-Forwarded-Proto` (`security.py:200`) are real—**and** uvicorn's default `ProxyHeadersMiddleware` rewrites `scope["client"]` before WIMS runs—but behind Tailscale Serve remote spoofing of `XFF[-1]`/`XFP` is blocked; Phase 2 also did not demonstrate the `XFP` mismatch at runtime. |
| SEC-04 | Medium | CONFIRMED | DOWNGRADED | Low | Yes (live `8792`) | Non-ASCII PIN (`{"pin":"é123"}`) genuinely triggers HTTP `500` (`request_id:"-"`) via `secrets.compare_digest` on `str`. Real bug and log noise, but rate-limited (`5/min/IP` prod), zero auth bypass or secret leak. |
| SEC-05 | Medium | CONFIRMED | UPHELD | Medium | Yes (live `8792`) | Unbounded sliding TTL (`unit-setup`, `label-scan`) and zero per-session photo cap on `capture_sessions` (52/52 PNGs accepted) reproduced. Nuances: prod sets `MAX_TOTAL_UPLOADS_MB` to 20 GB (not `0`), re-encoding shrinks per-photo bytes, and leftover `auth_sessions` row after completion is hygiene-only (server returns `401`). |
| SEC-06 | Medium | CONFIRMED | DOWNGRADED | Low | Static only (not runtime-repro'd by Phase 2) | Source accurately shows RBAC only on `/api/v1/system/*` and first-user TOFU bootstrap in `accounts` mode. However, Phase 2 marked it `CONFIRMED` without running `accounts` mode, it is **dormant** in PIN mode (A2), and single-workspace sharing is already documented as deferred (`SECURITY_PUBLIC_LAUNCH.md:6`, `TODO.md:143`). |
| TEST-01 | High | CONFIRMED | DOWNGRADED | Medium | Yes (code + test scan) | Confirmed zero tests seed a legacy v1–v12 schema with rows (all 6 migration tests run on empty DBs where `create_all()` creates v13). Downgraded because prod is already at v13 and has backups; risk is mainly to future v14+ migrations. |
| DOC-01 | High | CONFIRMED | UPHELD | High | Yes (code + doc scan) | Confirmed zero restore guide, CLI helper, or API endpoint despite `SECURITY_PUBLIC_LAUNCH.md:18,22` telling operators to test-boot and restore from archives. Highest-leverage operational gap for a WAL SQLite + ~1,180-photo DB. |
| DOC-02 | High | CONFIRMED | DOWNGRADED | Medium | Yes (file + venv scan) | Confirmed `pyproject.toml` bounds violated by `requirements.lock`/`.venv` (`sqlalchemy` 2.1.8 vs `<2.1.0`, `pillow` 13.0.0 vs `<12.0.0`), unused `opencv-python` locked, and CI/README use unbounded `requirements.txt`. Downgraded because clean clone booted cleanly and Pillow CVE is unreachable (`ImageMath` unused). |

**Verdict counts:** `UPHELD`: 3 · `DOWNGRADED`: 6 · `REJECTED`: 0 · `UNVERIFIABLE`: 0

---

## Detailed Challenges

### SEC-01 — DOWNGRADED (Medium)
- **Original:** High / CONFIRMED (`02-security-privacy.md`)
- **ACL verification (`icacls`, read-only):**
  - `d:\inventory\logs`: inherited `BUILTIN\Administrators:(I)(F)`, `NT AUTHORITY\SYSTEM:(I)(F)`, `NT AUTHORITY\Authenticated Users:(I)(M)`, `BUILTIN\Users:(I)(RX)`.
  - `d:\inventory\logs\wims.log`: inherited `BUILTIN\Administrators:(I)(F)`, `NT AUTHORITY\SYSTEM:(I)(F)`, `NT AUTHORITY\Authenticated Users:(I)(M)`, `BUILTIN\Users:(I)(RX)`.
  - `Get-LocalUser` / `Get-LocalGroupMember`: besides `Ron` (Admin), two **enabled non-admin** local accounts exist in `BUILTIN\Users` (`CodexSandboxOffline`, `CodexSandboxOnline`). Thus local log read + modify/delete (`Authenticated Users:(I)(M)`) is a real local exposure even on this single-owner Windows host.
- **Count-only scan of `d:\inventory\logs\wims.log` (4,766,675 B, 36,756 lines; no secrets/tokens printed):**
  - Unredacted `/sessions/[A-Za-z0-9_\-]{8,}`: `11,072` (`4,843` unit-setup, `6,229` label-scan, `0` capture) from `2026-11-21T10:27:00-0800` to `2026-11-28T09:47:39-0800`.
  - Distinct tokens: only **20** (`12` unit-setup + `8` label-scan, all length 32; `32` unit-setup POST/PATCH + `15` label-scan POST; remaining `11,025` lines are GET polls).
  - Redacted `/sessions/<redacted>`: `74` lines from `2026-11-30T06:09:25-0800` to `2026-12-27T08:28:37-0800` (`6` on `2026-12-27`, `0` unredacted on `2026-12-27`).
  - `testclient`: `1,607`; `auth_login_failed`: `56`; `auth_login_success`: `212`; `pin_json`: `0`; `auth_hdr`: `0`.
- **Could a Nov 21–28 `/sessions/<token>` still be valid on 2026-12-27? (Code-only analysis, `data/**` never opened):**
  1. `capture_sessions` (`app/services/capture_session_service.py:42,62-64`): `TTL_SECONDS = 600` (10 min), **no sliding extension**; `_prune_expired` deletes rows where `expires_at < now - 30 min`.
  2. `unit_setup_sessions` (`app/services/unit_setup_service.py:66,85-87,163-171,293,458,478`): `TTL_SECONDS = 1800` (30 min). Sliding reset runs only on `connect_phone` (`:293`), `_create_unit_reserved` (`:458`), and `update_progress` (`:478`); GET polling does **not** extend TTL. All mutating methods call `require_active_session` → `get_session` (`:163`), which marks `status = "expired"` and raises `410 Gone` once `now > expires_at` — so a session strictly dies after **30 idle minutes** and cannot be revived. Its scoped `auth_sessions` cookie (`app/api/unit_setup.py:111`) has max 30 min TTL and re-checks `rec.status in ("completed", "expired")` and `now > expires_at` on every request (`unit_setup_service.py:505-507`). `_prune_expired` deletes rows where `expires_at < now - 30 min`.
  3. `label_scan_sessions` (`app/services/label_scan_service.py:791,825-827,900,988,1053,1100,1417`): `TTL_SECONDS = 1800` (30 min). Sliding reset runs only on `process_upload` (`:988`), `request_closeup` (`:1053`, `:1100`), and `_persist_scan_results` (`:1417`), all behind `_require_active_record` → `_get_record_or_404` (`:900`), which marks `status = "expired"` and raises `410 Gone` after **30 idle minutes**. `_prune_expired` deletes rows where `expires_at < now - 30 min`.
  4. **Verdict on validity:** From code alone, a Nov 21–28 token could remain valid on Dec 27 **only if** kept alive by an unbroken chain of mutating `POST`/`PATCH` calls every ≤30 minutes for 29–36 days straight (≥1,392–1,728 consecutive pings without ever completing). Corroborating timestamps from `wims.log` alone show a **44.4-hour gap** immediately after `2026-11-28T09:47:39-0800` and **7 gaps >30 min** (max **314.6 hours**) across redacted entries, proving **no** Nov 21–28 token could still be valid today.
- **Why DOWNGRADED to Medium:** All logged tokens are expired historical values (29–36 days old), log redaction has been live since Nov 30, zero PINs/cookies/API keys exist in `wims.log`, and the issue is local-only. `Medium` accurately fits local log-integrity tampering + metadata exposure to non-admin local accounts (`CodexSandboxOffline`/`CodexSandboxOnline`).

### SEC-02 — UPHELD (High)
- **Original:** High / CONFIRMED (`02-security-privacy.md`)
- **Code verified:**
  - `app/core/rate_limit.py:129-130` assigns `POST /api/v1/auth/login` (and `/logout`, `/register`) to bucket `"auth"`.
  - `app/core/middleware.py:99-117` checks `has_pin_header_credentials(headers)` against a separate bucket `"auth_header"`.
  - Code default `RATE_LIMIT_AUTH_PER_MIN=10` (`app/core/config.py:121`); `.env` (loaded via `config.py:8`) sets `5`. No global failed-attempt lockout or backoff across IPs exists.
- **Live repro (`127.0.0.1:8792`, `--pin 4821`):**
  ```text
  login_codes: [401, 401, 401, 401, 401, 429, 429, 429, 429, 429, 429, 429] accepted_401: 5
  hdr_codes:   [401, 401, 401, 401, 401, 429, 429, 429, 429, 429, 429, 429] accepted_401: 5
  total_guesses_per_min: 10
  x_wims_token_after_exhaust: [429, 429, 429]
  ```
  `X-Wims-Token` properly shares `"auth_header"` (no 3rd bucket).
- **Caveat & mitigations checked:** Phase 2 did not inspect `.env` contents (per audit rules), so the "4-digit PIN" premise rests on `TODO.md:129` and Phase 1 `O6`. Tailscale Serve restricts access to tailnet devices (not the public internet), which reduces exposure compared to a public endpoint. Still, `10/min/IP` (or `20/min/IP` under code defaults) lets any single compromised/untrusted tailnet device recover a 4-digit PIN overnight (~8.3 h avg / 16.7 h max). `High` is warranted.

### SEC-03 — DOWNGRADED (Low)
- **Original:** Medium / CONFIRMED (`02-security-privacy.md`)
- **Code & extra finding Phase 2 missed:**
  - `run.py` does not pass `proxy_headers=False` to uvicorn, so uvicorn's built-in `ProxyHeadersMiddleware` (default `trusted_hosts="127.0.0.1"`) runs **before** `SecurityAndRateLimitMiddleware`, rewrites `scope["client"]` to the last untrusted `X-Forwarded-For` IP, and ignores multi-value `X-Forwarded-Proto` (only accepts exact `{"http", "https", "ws", "wss"}`).
  - Therefore, whenever `X-Forwarded-For` contains a non-loopback IP, `is_localhost_client(client_host)` is `False`, so `app/core/security.py:200` (`X-Forwarded-Proto.split(",", 1)[0]`) and `resolve_client_ip` (`:210-222`) are bypassed!
  - Phase 2's report claimed `is_effective_https` first-hop semantics as `CONFIRMED`, though Phase 2 did not show a live multi-hop `X-Forwarded-Proto` repro.
- **Live repro (`127.0.0.1:8792`):**
  ```text
  rotating_single_xff_6: [401, 401, 401, 401, 401, 401]
  xff_prepend_spoof (1.2.3.4, limited): 429
  xff_append_spoof (limited, 9.9.9.9): 401
  x_real_ip_limited: 429
  xfp 'https, http' (with non-loopback XFF): secure=False
  xfp 'http, https' (with non-loopback XFF): secure=False
  xfp='https, http' (no XFF):                    status=200 secure=True
  xfp='http, https' (no XFF):                    status=200 secure=False
  xfp='https' (no XFF):                          status=200 secure=True
  xfp='https, http' + XFF=1.2.3.4, 127.0.0.1:    status=200 secure=False
  X-Real-Ip=100.64.55.1 (no XFF):                status=429 secure=False
  X-Real-Ip=100.64.55.1 + XFF=100.64.88.99:      status=200 secure=False
  XFF='not-an-ip': 401
  ```
- **Why DOWNGRADED to Low:** On this single-proxy Windows host behind Tailscale Serve (which appends/sets `X-Forwarded-For` and single-hop `X-Forwarded-Proto: https`), remote tailnet clients cannot spoof loopback headers. The bug is real (inconsistent hop semantics + double-parsing with uvicorn's `ProxyHeadersMiddleware` + verbatim `X-Real-Ip` trust + unvalidated IP strings), making it a `Low` defense-in-depth / local-process issue here.

### SEC-04 — DOWNGRADED (Low)
- **Original:** Medium / CONFIRMED (`02-security-privacy.md`)
- **Code verified:** `app/core/security.py:72`: `return secrets.compare_digest(candidate.strip(), pin)` passes `str` directly, raising `TypeError` on non-ASCII characters.
- **Live repro (`127.0.0.1:8792`):**
  ```text
  non_ascii_pin status: 500 body: {"detail":"An unexpected internal error occurred.","error":{"code":"internal_error","message":"An unexpected internal error occurred.","request_id":"-"}}
  ```
- **Why DOWNGRADED to Low:** Cleanly reproduced, trivial 1-line fix (UTF-8 encode both arguments), and `request_id` is indeed `"-"`. However, it is rate-limited by the `"auth"` bucket (`5/min/IP` prod), leaks no secrets or stack traces to the client, does not crash the worker, and does not bypass auth. Its impact is minor log noise (`500` traceback in `wims.log`).

### SEC-05 — UPHELD (Medium)
- **Original:** Medium / CONFIRMED (`02-security-privacy.md`)
- **Code verified:**
  - Sliding TTL with no absolute max: `unit_setup_service.py:293,458,478` and `label_scan_service.py:988,1053,1100,1417`.
  - No per-session upload count cap in `capture_session_service.py:187-215` (note `capture_sessions` itself uses a fixed 600s TTL and does **not** slide).
  - `api/unit_setup.py:152-156` only explicitly revokes the caller's cookie on `status="completed"`, while `unit_setup_service.py:505` blocks other cookies via DB status check.
- **Live repro (`127.0.0.1:8792`):**
  ```text
  unit_setup exp before: 1799 after sleep 2.2s + PATCH /progress: 1799
  unit_setup exp after sleep 2.2s + GET only: 1797
  capture_session 52 uploads codes set: {200} stored_photo_count: 52
  capture_session initial TTL: 600
  before complete, c_b PATCH unit: 200
  after complete, c_b PATCH unit: 401
  active unit_setup auth_sessions rows after completion: 1
  after complete, c_b POST photo: 401
  ```
- **Nuances correcting Phase 2 wording:**
  1. Prod configures `MAX_TOTAL_UPLOADS_MB` to **20 GB** (Phase 1 A5), not `0`/unlimited (only the code default in `config.py:114` and `run_isolated.py` are `0`).
  2. `photo_service.process_and_save` re-encodes uploaded images (`MAX_IMAGE_DIMENSION=1600`, `jpeg_quality=82`), so real disk growth rate is substantially below the raw `180/min × 15 MB = 2.7 GB/min` worst case.
  3. The stale `auth_sessions` row remaining after `unit_setup` completion is hygiene-only — `c_b` immediately got `401` on both `PATCH` and `POST /photos`.
- **Why UPHELD (Medium):** Unbounded sliding TTL on active QR sessions and zero per-session photo cap (52/52 accepted) are both reproduced and meaningful disk/capability-lifetime gaps.

### SEC-06 — DOWNGRADED (Low)
- **Original:** Medium / CONFIRMED (`02-security-privacy.md`)
- **Code verified:**
  - `app/core/middleware.py:153-167` enforces `ident.role == "admin"` only on `/api/v1/system/*`.
  - Grepping `items.py`, `locations.py`, `photos.py`, `documents.py`, `label_scan.py`, `unit_setup.py`, and `search.py` for `role|user_id|is_admin|owner|admin` returned `[]` for all 7 routers.
  - `app/services/auth_session_service.py:185` assigns `role="admin"` when `total_users == 0`.
- **Evidence-label flag:** Phase 2 labeled SEC-06 `CONFIRMED` even though its own `Could not check` section says *"Accounts mode runtime E2E: Reviewed in source only (isolated server ran in `pin` mode)."* (Existing pytest coverage does exercise `accounts` mode in `test_tier3_security_foundation.py` and `test_pr2_11_first_admin_bootstrap_race_is_serialized`, so the behavior is real—just not runtime-reproduced by Phase 2.)
- **Why DOWNGRADED to Low:** `accounts` mode is **dormant** in this deployment (PIN mode only, Phase 1 A2), and shared-workspace access without per-user ownership is already explicitly documented as deferred until multi-tenant SaaS (`SECURITY_PUBLIC_LAUNCH.md:6`, `TODO.md:143`).

### TEST-01 — DOWNGRADED (Medium)
- **Original:** High / CONFIRMED (`07-tests.md`)
- **Code & test verification:**
  - All 6 migration tests (`test_architecture_and_security.py:24`, `test_label_scan.py:52`, `test_phase3_performance.py:36`, `test_room_placement_and_boxes.py:167`, `test_final_hardening.py:37`, `test_pr4_perf_and_backups.py:59`) invoke `run_migrations()` on empty DBs, where `_migration_001_initial_schema` calls `Base.metadata.create_all()` and creates v13 directly.
  - `test_final_hardening.py:37` covers the `.migrate.lock` happy path (creation + cleanup), not the `FileExistsError` contention/stale-lock recovery branch (`migrations.py:268-277`).
  - Zero tests seed legacy v1–v12 tables with rows to exercise `ALTER TABLE`, `_migration_004_location_photos` backfill, or the v7 duplicate-coordinate guard.
- **Why DOWNGRADED to Medium:** Accurate gap, and worth fixing before v14+. However, the live DB is already at `schema_version=13` (Phase 1) and runs 24h backups (8 archives exist). Legacy v1–v12 `ALTER TABLE`/backfill branches will not re-run on the live DB during normal upgrades; the real risk is failing to catch regressions in *future* migrations.

### DOC-01 — UPHELD (High)
- **Original:** High / CONFIRMED (`08-documentation.md`)
- **Verification:**
  - Root markdown search for `restore|restoring|recovery|disaster` found only `CODE_AUDIT.md:202`, `SECURITY_PUBLIC_LAUNCH.md:22`, and `TODO.md:143` — zero concrete restore steps anywhere.
  - `SECURITY_PUBLIC_LAUNCH.md:18,22` instructs operators to *"test-boot an isolated instance from the archive quarterly"* and *"before restoring from a clean pre-incident backup archive"* without procedures.
  - `app/api/system.py` exposes only `backup` / `backups` / `backups/{filename}`; `app/db/backup.py` has no restore helper.
- **Why UPHELD (High):** For a single-household live database with WAL files (`-wal`/`-shm` hazard on naive copy), ~1,180 photos, 11 attachments, and forward-only migrations (`migrations.py` has no downgrade), lacking a documented/tested restore procedure turns any corruption or bad upgrade into an improvised outage with real risk of data loss.

### DOC-02 — DOWNGRADED (Medium)
- **Original:** High / CONFIRMED (`08-documentation.md`)
- **Verification:**
  - `pyproject.toml:10` specifies `sqlalchemy>=2.0.30,<2.1.0` and `:13` specifies `pillow>=10.4.0,<12.0.0`.
  - Both `requirements.lock` and `.venv` contain `SQLAlchemy==2.1.8` and `pillow==13.0.0` (violating both upper bounds), plus `opencv-python==5.1.0.95` alongside `opencv-python-headless==5.1.0.95` (not requested in `pyproject.toml` or `requirements.txt`).
  - `ruff` and `mypy` are absent from `requirements.lock` and `.venv`.
  - `README.md:10` and `.github/workflows/ci.yml:20,27` install and run `pip-audit` against unbounded `requirements.txt`, not `requirements.lock`.
- **Why DOWNGRADED to Medium:** Drift and CI misalignment are real and cheap to fix (effort `S`). However, Phase 2's clean clone booted cleanly in `3.28s` and passed `322/324` tests (the 2 failures were `PORT=8778`, not dependencies), and the only flagged CVE (`pillow 13.0.0` `CVE-2026-137940`) is unreachable (`ImageMath` unused) and identical in lockfile and installed env. `Medium` better matches reproducibility/supply-chain hygiene on a single-household app.
