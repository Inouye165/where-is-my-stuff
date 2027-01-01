# WhereIsMyStuff (WIMS) — Deep Audit Report

> [!IMPORTANT]
> **AUDIT ONLY — Nothing was implemented.** No application code, database schemas, tests, dependencies, `.env`, `.gitignore`, or production data were modified. Only files under `d:\inventory\audit\` were created. Final verification confirmed `logs\wims.log`, `data\inventory.db`, `data\inventory.db-wal`, and `data\backups\` match the Phase 2 baseline byte-for-byte, with zero audit servers left running.

**Audit target:** `d:\inventory` at commit `942481f` **plus uncommitted frontend changes** (26 modified files in `app/static/`, 2 untracked tests: `tests/test_pr5a_frontend_logic.py`, `tests/test_pr5b_accessibility.py`).  
**Date:** 2026-12-27  
**Companion files:** [PHASE1_UNDERSTANDING.md](PHASE1_UNDERSTANDING.md) · [FINDINGS.md](FINDINGS.md) · [phase2/INDEX.md](phase2/INDEX.md) · [phase3/challenge-A.md](phase3/challenge-A.md) · [phase3/challenge-B.md](phase3/challenge-B.md) · [phase3/challenge-C.md](phase3/challenge-C.md)

---

## Needs Your Attention

> [!WARNING]
> **Two items warrant immediate manual action by the host owner (we did NOT touch them):**
> 1. **`SEC-01` (Medium, downgraded from High in Phase 3):** `d:\inventory\logs\` and `d:\inventory\logs\wims.log` inherit broad NTFS ACLs (`NT AUTHORITY\Authenticated Users:(I)(M)` and `BUILTIN\Users:(I)(RX)`). Two enabled non-admin sandbox accounts (`CodexSandboxOffline`, `CodexSandboxOnline`) are in `Users` and can read/modify the log. The log contains **11,072 historical unredacted `/sessions/<token>` entries** from 2026-11-21 to 2026-11-28 (redaction has been active since 2026-11-30; zero unredacted on 2026-12-27; zero PINs, API keys, or auth headers found). Phase 3 verified from code and log timestamp gaps that **no Nov 21–28 token can still be valid today**. **Fix:** tighten NTFS ACLs on `d:\inventory\logs` to match `data\` / `.env` (Administrators, SYSTEM, owner only) and archive/delete the pre-Nov-30 log.
> 2. **`SAF-01` (High, downgraded from Critical in Phase 3):** Repo-root script `clean_and_rebuild_db.py` (git-ignored, CLI-only, unreachable over HTTP) unconditionally calls `Base.metadata.drop_all()` and deletes all files in `data/uploads/originals` and `data/uploads/thumbnails` against the configured production DB with **no confirmation prompt or environment guard**. **Fix:** delete it, move it out of the repo root, or add an explicit confirmation + non-production guard.

---

## 1. Executive Summary

WIMS is a well-engineered, self-hosted personal inventory application with strong baseline engineering: **342/342 tests pass** with **87.4% coverage** (`sentinel.db` isolation confirmed), strict `script-src 'self'` CSP, SSRF IP pinning, revocable HMAC sessions, clean `ruff check --select S` results, and reliable WAL-mode SQLite persistence.

Across 9 parallel audit areas, we identified **105 findings** (**0 Critical, 16 High, 43 Medium, 38 Low, 8 Info** after Phase 3 adversarial challenge). Several High findings share root causes (notably missing backup restore tooling/runbook: `DI-03`, `REL-01`, `DOC-01`), leaving **~14 distinct high-priority issues** grouped into four themes:

1. **Silent / irreversible data loss in live workflows:** `PATCH /locations/{id}` with `container_photo: null` (triggered by live UI buttons) wipes every `LocationPhoto` gallery row of that type and deletes files (`DI-01`); `get_db()` commits in post-`yield` teardown after uvicorn sends the HTTP response (`DI-02`); hard deletes hide nested-box/photo removal (`SAF-02`); Grid Designer presets/resize drop drawers, delete photos, and remap IDs (`SAF-03`); Unit Setup Wizard defaults to saving AI scans without review (`SAF-04`) and silently deletes unchecked boxes/items (`SAF-10`); `clean_and_rebuild_db.py` has no safety guard (`SAF-01`).
2. **Recoverability & reproducibility:** No backup restore endpoint, script, or documented runbook (`DI-03` / `REL-01` / `DOC-01`, plus `UX-02` UI side), and backups live on the same disk as live data. The API default for `POST /system/backup` omits uploads; the UI button passes `?include_uploads=true` (`app.js:933`). Note: we proved a manual restore *works* (`44/44` SHA-256 checks passed, restored instance booted cleanly on port `8781`). Also `requirements.txt`, `requirements.lock`, `pyproject.toml`, and CI have drifted (`DOC-02`), and zero tests validate upgrading populated legacy v1–v12 schemas (`TEST-01` → Medium).
3. **Security & operational hygiene:** 4-digit PIN brute-force rate limit is doubled by split `auth` and `auth_header` buckets (`SEC-02`: 10/min/IP in prod = 8.3 h avg / 16.7 h max single-IP exhaustion, 20/min at defaults); `logs/` inherits broad NTFS ACLs (`SEC-01` → Medium); bare `pytest` pollutes the production log (`TEST-02` / `ARCH-02`).
4. **10x scalability & static accessibility:** At 10x synthetic scale (20,000 items / 3,015 locations), SPA boot `loadAllData()` issues 101 sequential requests totaling ~24 MB (~4 s on loopback; `PERF-01`), `/locations/tree` spends ~438–478 ms in Pydantic and hits 3.5–4.5 s p50 under 10 concurrent clients (`PERF-02`), and leading-wildcard `ILIKE` search hits 2.5–4.5 s under 10 concurrent clients (`PERF-03`). Statically, Grid Designer move/swap is drag-only (`UX-01`), there is no UI for Backup Restore or Sign Out / Session Revocation (`UX-02`), and several inputs lack programmatic labels (`UX-03`).

**Recommended path:** **Incremental refactor starting with targeted fixes** (no redesign warranted). Zero findings show the core architecture (FastAPI + SQLAlchemy + SQLite WAL + zero-build ES modules) cannot solve the problem.

---

## 2. Scope, Method & Assumptions Applied

- **Phase 1 (Understanding):** Mapped architecture, 9 routers (76 OpenAPI paths), 11 tables, v1–v13 migrations, trust boundaries, external services, and 12 critical user journeys (`J1–J12`). Ran full pytest suite isolated (`342 passed in 49.17s`) and 10-step smoke test against `127.0.0.1:8765`.
- **Phase 2 (9 parallel subagents):** Data Integrity (`DI`), Security & Privacy (`SEC`), Safety (`SAF`), Performance (`PERF`), Reliability & Ops (`REL`), Usability & Accessibility (`UX`), Test Coverage (`TEST`), Documentation (`DOC`), and Modularity & Architecture (`ARCH`). All runtime tests ran against isolated scratch instances (`127.0.0.1:8771–8786`) with synthetic `SYNTH`-prefixed data and stub Ollama servers.
- **Phase 3 (3 fresh adversarial challengers):** Challenged all **35 serious findings** (Critical, High, plus Medium in `DI`/`SEC`/`SAF`) plus 3 `ARCH` spot-checks (**38 total**): **26 UPHELD, 12 DOWNGRADED, 0 REJECTED, 0 UNVERIFIABLE**.
- **Phase 4 (Report & safety check):** Consolidated master register ([FINDINGS.md](FINDINGS.md)), verified zero running audit tasks/listeners, and confirmed production file metadata unchanged.

### Assumptions Applied (User answered "proceed" without overriding Phase 1 §9)
- **A1–A12** from [PHASE1_UNDERSTANDING.md](PHASE1_UNDERSTANDING.md) stand (single-household inventory, Windows host, Tailscale Serve HTTPS `*.ts.net`, PIN mode primary, local Ollama only, ~2k items baseline / ~20k items 10x, moderate-privacy home photos, no Neon/Postgres).
- Real local Ollama (`localhost:11434`) was **never called**; AI failure/safety tests used scratch HTTP stubs.
- `accounts` mode received **code review only** (dormant in current deployment).
- Uncommitted frontend changes (26 modified files + 2 untracked tests) were audited as-is.
- Load tests stayed bounded (≤10 concurrent clients, ≤2 min per scenario).

### Disclosed Phase 1 Side Effect (Log Pollution)
During the **Phase 1** pytest run (before Phase 2's `pytest_isolated.py` wrapper was built), running pytest appended **122** `"client_ip":"testclient"` security log lines on `2026-12-27` (1,607 total historical `testclient` lines) to `d:\inventory\logs\wims.log`. Root cause (`TEST-02` / `ARCH-02`): `app/core/logging_config.py:89` calls `configure_logging()` at import time, attaching a `RotatingFileHandler` on the real `logs/` dir to both `wims` and `wims.security`; `tests/conftest.py` only swaps the handler on `wims`. All Phase 2 and Phase 3 test runs used `pytest_isolated.py` and wrote **0 bytes** to production logs.

---

## 3. Summary Counts & Duplicate Clusters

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

- **Phase 3 Challenge Verdicts (38 challenged):** 26 `UPHELD`, 12 `DOWNGRADED`, 0 `REJECTED`, 0 `UNVERIFIABLE` (67 non-serious findings were not challenged in Phase 3).
- **Duplicate clusters (count once when planning):**
  - Missing backup restore tooling/runbook (O4): `DI-03`, `REL-01`, `DOC-01` (UI counterpart: `UX-02`)
  - Bare `pytest` pollutes prod `logs/wims.log` (O1): `TEST-02` (root cause: `ARCH-02`)
  - Unbounded `requirements.txt` / drifted `pyproject.toml` & `requirements.lock` (O2): `DOC-02`

### 3.1 Corrections applied in Phase 3 to upheld findings
- **`DI-01`** is worse than first reported: live UI buttons trigger it (`unit-view.js:424`, `drawer-view.js:416-417`).
- **`DI-03` and `REL-01`** are duplicates. The UI's backup button passes `?include_uploads=true` (`app.js:933`), and UI backups do reset the scheduled-backup timer. So the "default omits uploads" claim and the timer claim apply only to direct API calls to `POST /system/backup`.
- **`DI-05`**: `rapid-entry-modal.js:1694` and `unit-setup-wizard.js:499` already guard against double-submit. Only the `compartment-actions.js:244,251` path is unguarded.
- **`SAF-05`**: scrim-click close is blocked during active unit-setup scans (`dom.js:209`). Review edits are still lost when the user closes the dialog while idle, and the X button aborts scans.
- **`UX-03`** precision: in `unit-setup-wizard.js:923` the `title` is on the wrapping `<label>`, not on the `<input>`.
- **`ARCH-03`** nuance: `label_scan_service.py` reuses `vision_service` payload builders, so payload building is duplicated fewer than 4×. Provider selection and response parsing still drift.

---

## 4. Checks Run & Could Not Check

### Checks Run
| Check | Result |
|---|---|
| Full `pytest` suite (isolated wrapper, twice + coverage) | `342 passed` in `49.17s` (P1), `100.39s` w/ coverage, `95.11s` w/ `-W default`; 0 flakiness |
| Test isolation vs `sentinel.db` | **PASSED** (`sentinel.db` never created in `iso1`/`iso2`) |
| Coverage (`coverage.py`) | **87.4%** overall (`8,945/10,231` stmts; `app/api` 97.2%, `app/models` 100%, `app/services` 84.4%) |
| Isolated smoke test (`127.0.0.1:8765`, P1) | 10/10 passed; 76 OpenAPI paths; strict CSP on `/` |
| Clean-checkout clone setup (`942481f`, `127.0.0.1:8778`) | Started healthy (`200 OK`, schema v13) in `3.28s`; 2/324 tests failed when `.env` sets `PORT=8778` (`DOC-03`); pip pulled drifted majors (`DOC-02`) |
| Full backup + manual restore drill (P2 DI, port `8781`) | **PASSED** (44/44 SHA-256 verified, restored instance booted & matched counts/records) |
| Legacy migration upgrade v6→v13 (P2 DI & P3 A) | Reproduced `uq_locations_parent_grid_pos` silent skip with legacy dups (`DI-08`) |
| Concurrent race harnesses (DI, PERF) | Reproduced lost update (`DI-04`), bulk dupes (`DI-05`), 2-process grid overlap (`DI-07`), and 10x concurrency collapse (`PERF-02`/`PERF-03`) |
| Kill-during-write recovery (`Stop-Process -Force`, REL) | Scratch DB passed `PRAGMA integrity_check` |
| Auth/PIN/CSRF/SSRF/rate-limit live checks (`--pin 4821`) | Split `auth`/`auth_header` buckets reproduced (`SEC-02`); non-ASCII PIN 500 reproduced (`SEC-04`); QR sliding TTL reproduced (`SEC-05`) |
| `pip-audit` & `ruff check --select S` & `ruff F401,F841` & `vulture 80` | `ruff S` clean; `ruff F401,F841` clean; `pillow 13.0.0` `CVE-2026-137940` (`ImageMath` unused, `SEC-10`) |
| AI stub tests (port `8783`, `8785`) | Connection refused, timeout/sleep, malformed JSON, huge item lists tested (`SAF-06`, `REL`) |
| 1x & 10x perf benchmarks + `EXPLAIN QUERY PLAN` (P2 PERF & P3 C) | Measured 1x (2k items) & 10x (20k items) single-client + 10-client concurrency |
| End-of-run prod safety snapshot | **UNCHANGED** (all bytes, timestamps, counts match baseline; 0 audit ports open) |

### Could Not Check
- **Live Chrome browser walkthrough (J1–J12, empty/error/loading states, 320px reflow, 200% zoom, WCAG 2.4.11 focus-not-obscured, computed contrast, real Navigation Timing / LCP, console errors):** Blocked **twice** because `mcp_chrome_devtools_list_pages` timed out after 1m0s waiting for user Chrome remote-debugging approval (`chrome://inspect/#remote-debugging`).
- **iOS Safari** (camera/PWA/touch behavior) — not available on this Windows host.
- **Production database contents** (`data/inventory.db*`, `data/uploads/`, `data/backups/`) — forbidden by audit rules; could not verify whether legacy duplicate grid slots or orphan files exist in prod.
- **Live Tailscale Serve proxy headers** (`*.ts.net`, ports `8000`/`443`/`8443`) — forbidden by audit rules.
- **Real local Ollama (`localhost:11434`) & cloud AI providers (Gemini/OpenAI)** — disallowed/no keys; used local HTTP stubs instead.
- **PostgreSQL compatibility at runtime** — no Postgres instance configured.
- **Real OS `ENOSPC` disk-full, power-loss durability, AV file-locking races, live 5 MB Windows log rollover contention, real TLS dual-server shutdown, hardware WIA/SANE scanners** (`SCANNER_ENABLED=false`), and **end-to-end `inventory.ps1` launch**.
- **`accounts` mode runtime E2E** — dormant in prod; code-reviewed only.
- **Real-world `dbstat` SQLite page stats** — not compiled into `.venv` SQLite.
- **Full 120 s wall-clock Ollama timeout wait** — verified `ReadTimeout` via mock + short live sleep.

---

## 5. Options Comparison

| Dimension | Option A: Targeted Fixes | Option B: Incremental Refactor *(Recommended)* | Option C: Full Redesign |
|---|---|---|---|
| **What it covers** | Fix the urgent P0/High bugs in place (`DI-01`, `DI-02`, `DI-03`, `SEC-01`, `SEC-02`, `SAF-01`, `TEST-02`), add restore docs/script, guard destructive UI flows. | Targeted fixes **plus** phased module cleanup: paginate frontend away from `loadAllData()` (`PERF-01`), optimize `/locations/tree` (`PERF-02`), add SQLite FTS5 (`PERF-03`), fix `core`→`services` inversion & import side effects (`ARCH-01`, `ARCH-02`), unify duplicated AI provider clients (`ARCH-03`), split large JS views/add Playwright E2E. | Rewrite backend (e.g., Postgres + async ORM + Celery) and/or frontend (e.g., React/TypeScript + bundler + Vite). |
| **Risk** | **Low** — minimal diffs, backed by existing 342-test suite. | **Low–Medium** — each slice ships behind existing API contracts and tests independently. | **High** — long freeze, feature-parity regressions, introduces new operational complexity (build toolchain, DB server, queue) for a single-household app. |
| **Effort** | **~1–2 weeks** (mostly `S`/`M` items). | **~4–6 weeks** spread over incremental PRs. | **3–6+ months** (`XL`). |
| **Data migration** | **None** (zero schema changes required for most fixes). | **Minor / additive** (optional FTS5 virtual table + `version`/soft-delete column if added, with legacy upgrade tests from `TEST-01`). | **Major** (SQLite → Postgres, media/attachment migration, backup format rewrite). |
| **What we'd lose** | Leaves 10x performance ceilings (`PERF-01..03`), `ARCH-01..03` drift, and accessibility gaps unresolved. | Little — preserves zero-build LAN simplicity, single-file SQLite ops, all 342 tests, and existing UI workflows. | Zero-build single-command local deployment, fast SQLite single-file backups, months of polished hardware/camera/QR/OCR workflows. |

**Recommendation: Option B (Incremental Refactor, starting immediately with Option A's targeted fixes).**  
**Does any finding warrant a redesign?** **No.** Neither Challenger C (`ARCH-01..03`) nor any other area found an architectural dead end. `PERF-01..03` are solved cleanly with existing FastAPI + SQLite FTS5 + incremental SPA pagination (the backend already has `/api/v1/items/page`), `DI-01..09` are localized transaction/validation/UI bugs, `SAF-02..10` are confirmation/review-gate additions, and `SEC-01..06` are small config/ACL/rate-limit fixes. A redesign would only become justified if WIMS transitions to **multi-tenant public SaaS** (`SEC-06` / TB8, explicitly deferred in `SECURITY_PUBLIC_LAUNCH.md`).

---

## 6. Prioritized Roadmap

### Now (This Week — Immediate Safety, Integrity & Hygiene)
1. **`SEC-01`** *(Manual host task, S):* Restrict NTFS ACLs on `d:\inventory\logs\` to match `data\` / `.env` and archive/delete the pre-Nov-30 log.
2. **`SAF-01`** *(Manual/repo task, S):* Remove `clean_and_rebuild_db.py` or add confirmation + non-production guard.
3. **`SEC-02`** *(S):* Unify `auth` and `auth_header` rate-limit buckets (add exponential backoff or lockout) and replace the 4-digit PIN with a passphrase.
4. **`DI-01`** *(S):* Fix `PATCH /locations/{id}` so `container_photo: null` / `context_photo: null` clears only the cover pointer rather than deleting all `LocationPhoto` gallery rows and disk files.
5. **`DI-02`** *(S):* Commit explicitly before returning from endpoints (or wrap response emission) so HTTP `200`/`201`/`204` never precedes SQLite commit failure.
6. **`DI-03` / `REL-01` / `DOC-01`** *(S–M):* Document the verified manual restore procedure and add a restore script, change the **API** default on `POST /system/backup` to `include_uploads=true` (the UI already passes it), and set up an off-disk copy of `data/backups/`.
7. **`TEST-02` / `ARCH-02`** *(S):* Swap `RotatingFileHandler` on **both** `wims` and `wims.security` (and defer import-time handler creation) so `pytest` never writes to production `logs/wims.log`.

### Next (≤1 Month — Data Loss Prevention, Correctness & Core UX)
8. **`SAF-02`, `SAF-03`, `SAF-04`, `SAF-08`, `SAF-10`** *(M–L):* Require explicit review before saving AI scans in Unit Setup Wizard; warn clearly on nested-box/photo deletion and Convert-to-Box item deletion; stop Grid Designer presets from silently dropping drawers/remapping IDs; consider soft-delete/undo.
9. **`DI-04`, `DI-05`, `DI-09`** *(M):* Add optimistic concurrency (`updated_at`/ETag) on `PATCH /items/{id}`, guard the unguarded `compartment-actions.js:244,251` bulk-create path against double-submit (`DI-05`), and preserve audit history / unplaced children.
10. **`UX-01`, `UX-02`, `UX-03`** *(M):* Add keyboard/button alternatives for Grid Designer move/swap (WCAG 2.5.7/2.1.1), add UI for Sign Out / Session Revocation and Backup Restore instructions/action, and add programmatic labels to unlabeled inputs.
11. **`DOC-02`, `DOC-03`, `TEST-01`** *(S–M):* Reconcile `pyproject.toml`, `requirements.lock`, and CI; fix `PORT`-sensitive tests; add populated v1→v13 legacy schema upgrade tests.
12. **`SAF-05`, `REL-02`, `REL-04`** *(S–M):* Extend unsaved-changes guard beyond 5/27 modals; persist/surface scheduled backup failures in `/health` and UI; add `AbortController` timeouts to raw `fetch()` calls.
13. **Follow-up verification:** Re-run the live Chrome browser walkthrough (with remote debugging approved) to verify `UX-*` findings, 320px reflow, 200% zoom, and LCP at runtime.

### Later (1–3 Months — Scale, Modularity & Polish)
14. **`PERF-01`, `PERF-02`, `PERF-03`** *(L):* Replace eager `loadAllData()` (69 callers) with paginated/scoped fetches using `/api/v1/items/page`; cut double Pydantic validation in `_assemble_tree_map`; add SQLite FTS5 for search.
15. **`ARCH-01`, `ARCH-03`, `ARCH-04..09`** *(L):* Break `core`→`services` layer inversion; unify the 4× duplicated AI provider request blocks; untangle the 16-file JS import SCC; reduce `window` globals and split oversized views/`app.css`.
16. **Remaining `SEC-03..09`, `SAF-06/07/09`, `UX-04+`, `TEST-03+`, `DOC-04+`:** Bound AI item lists/crops, tighten proxy-header & non-ASCII PIN handling, fix low-contrast mobile status pills & `<24px` touch targets, update `ARCHITECTURE.md` (v10→v13) & `README.md`, and add Playwright E2E smoke tests.

---

## 7. Findings by Severity (Post-Challenge)

*Every single finding (all 105: 16 High, 43 Medium, 38 Low, and 8 Info) appears below in full with its Phase 2 fields, `Final status` evidence basis (which supersedes the raw Phase 2 `Status:` bullet), and Phase 3 challenge note where applicable.*

### High (16)

#### DI-01 — `PATCH /locations/{id}` with `container_photo: null` wipes all gallery photos of that type
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/01-data-integrity.md](phase2/01-data-integrity.md) · **Challenge:** **UPHELD** ([challenge-A.md](phase3/challenge-A.md))
- **Challenge note:** Confirmed 4→0 gallery wipe + disk deletion; **worse than reported** because `unit-view.js:424` and `drawer-view.js:416-417` send `null` from live UI.
- Severity: High
- Status: CONFIRMED
- Evidence:
  - [location_service.py](file:///d:/inventory/app/services/location_service.py#L433-L448): when `new_val is None` for `container_photo` or `context_photo`, it queries and deletes **all** `LocationPhoto` rows matching `(location_id, photo_type)` and adds every `row.photo_path` to `photo_cleanup_candidates`.
  - Live repro (`di_live_tests.py` §3 on port `8771`): created a location with 3 container gallery photos (`GALLERY_BEFORE_COUNT: 3`), sent `PATCH /api/v1/locations/{id}` with `{"container_photo": null}` → `200`, `GALLERY_AFTER_COUNT: 0`. After post-response commit completed (`di_verify_restored.py`), all 3 files were deleted from disk (`p2_exists_now: False`, `ORPHAN_ORIGINALS_ON_DISK: []`).
- Impact: Any user or client clearing the primary `container_photo` or `context_photo` field via `PATCH`/`PUT` permanently deletes the entire photo gallery of that type for that location, including unrelated photos on disk. High risk in a single-household inventory where photos are primary evidence of bin contents.
- Confidence: High
- Recommended fix: When `container_photo` or `context_photo` is set to `None`, only clear the pointer column (or delete only the single `LocationPhoto` row matching the previous `old_photo` value), and optionally promote the next remaining photo only via explicit `DELETE /locations/{id}/photos/{photo_id}` semantics.
- Effort: S

#### DI-02 — `get_db()` commits after uvicorn sends the HTTP response
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/01-data-integrity.md](phase2/01-data-integrity.md) · **Challenge:** **UPHELD** ([challenge-A.md](phase3/challenge-A.md))
- **Challenge note:** Confirmed `dep_commit_start → client_got_204 → dep_commit_end` and `att_exists_at_0ms=true` → `false` at 150ms on `fastapi 0.162.2` / `starlette 1.10.0`.
- Severity: High
- Status: CONFIRMED
- Evidence:
  - [database.py](file:///d:/inventory/app/core/database.py#L40-L48): `get_db()` calls `db.commit()` in the post-`yield` teardown block.
  - Installed stack: `fastapi 0.162.2`, `starlette 1.10.0`, `sqlalchemy 2.1.8`.
  - Live uvicorn timing probe:
    `EVENTS: ['dep_enter', 'route_return', 'dep_commit_start', 'client_got_204', 'dep_commit_end', 'dep_close']`
  - Live WIMS repro (`di_extra_tests.py` X3 on port `8771`): `DELETE /api/v1/items/{id}` returned `204` while the unreferenced attachment file still existed at `t=0ms` (`EXISTS_AT_0ms=True`, `EXISTS_AT_50ms=False`). Earlier in `di_live_tests.py` §3 and §6, immediate checks saw `p2 disk_exists=True` and `AFTER_ITEM_DELETE: file_exists=True`, both gone seconds later (`ORPHAN_ORIGINALS_ON_DISK: []`).
  - By contrast, in-process `TestClient` waits for teardown before returning (`['dep_enter', 'route_return', 'dep_commit', 'dep_close', 'client_got_response']`), so the entire pytest suite hides this behavior.
- Impact: Every mutating route that relies on `get_db()` to commit (most item, attachment, photo, search/session endpoints) sends `200`/`201`/`204` *before* durability is guaranteed. If `db.commit()` raises `IntegrityError` or `OperationalError` (e.g., busy timeout, disk full), the client already believes the write succeeded. An immediate follow-up `GET` from the SPA can read stale pre-commit data.
- Confidence: High
- Recommended fix: Commit explicitly inside route handlers (or wrap mutations in a helper/context manager that commits before returning the response), keeping `get_db()` teardown strictly for `rollback()` on unhandled error + `close()`. Verify over real `uvicorn`, not only `TestClient`.
- Effort: M

#### DI-03 — No restore tooling or documented restore procedure (O4); backups sit on same disk and default backup omits uploads
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/01-data-integrity.md](phase2/01-data-integrity.md) · **Challenge:** **UPHELD** ([challenge-A.md](phase3/challenge-A.md))
- **Challenge note:** Zero restore tooling/docs and same-disk backups confirmed. Nuance missed: UI button (`app.js:933`) and auto-backup *do* pass/use `include_uploads=true`. Duplicate of `REL-01`.
- Severity: High
- Status: CONFIRMED
- Evidence:
  - Repo search across `README.md`, `ARCHITECTURE.md`, and `app/**/*.py` for `restore` returned 0 matches.
  - [system.py](file:///d:/inventory/app/api/system.py#L76): `POST /api/v1/system/backup` defaults to `include_uploads: bool = Query(default=False)` (DB-only `.db` snapshot, omitting all photos and PDF attachments). Note that the scheduled 24h auto-backup in [main.py](file:///d:/inventory/app/main.py#L84-L99) calls `backup_service.maybe_create_scheduled_backup`, which *does* create full `.zip` archives including uploads.
  - [backup.py](file:///d:/inventory/app/db/backup.py#L140-L202): writes verified snapshots to `settings.BACKUP_DIR` (`data/backups`), on the same disk as `data/inventory.db` and `data/uploads`. `.env` (PIN/session secret) and `data/certs/` are not included (which is safer for secret hygiene, but undocumented).
  - Verified restore drill (using `inventory_full_backup_20261227T181342Z_02c588.zip`, 801,487 B):
    - `manifest.json`: 44/44 SHA-256 digests matched; 0 missing, 0 extra uploads.
    - `PRAGMA integrity_check;` → `[('ok',)]`; `PRAGMA foreign_key_check;` → `[]`.
    - Row counts identical across all 11 tables (`items=2000`, `locations=315`, `location_photos=61`, `item_attachments=1`, `audit_logs=4103`, `schema_migrations=13`, others `0`).
    - Booted cleanly on port `8781`: `/api/v1/health` → `200 healthy`, sample item (`atts=1`), PDF (`200`, 51 B), PNG (`200`, 184 B), WebP thumbnail (`200`, 88 B).
  - **Restore procedure invented for this drill** (none exists in repo):
    1. Stop the running WIMS server process so SQLite WAL files are closed.
    2. Move existing `data\inventory.db`, `inventory.db-wal`, `inventory.db-shm`, and `data\uploads\` aside as a safety rollback copy (do not overwrite in place).
    3. Extract `inventory_full_backup_*.zip` to a temporary directory.
    4. Verify every entry's SHA-256 in `manifest.json` against the extracted files and run `PRAGMA integrity_check;` and `PRAGMA foreign_key_check;` on `inventory.db`.
    5. Copy `inventory.db` → `data\inventory.db` (or `audit.db` for `run_isolated.py`) and copy `uploads\` → `data\uploads\`. Ensure `.env` (PIN/secret) is already in place or restored from separate secure storage.
    6. Start WIMS, verify `/api/v1/health`, counts, and sample uploaded images/attachments.
- Impact: In a DB corruption or hardware failure scenario, the owner has no tested script or instructions to recover safely (and might forget to remove stale `-wal`/`-shm` files, silently corrupting the restored DB). Same-disk backups do not survive disk loss or ransomware.
- Confidence: High
- Recommended fix: Add a documented restore procedure in `README.md` (including removing stale `-wal`/`-shm` files and backing up `.env` separately), add a standalone CLI `restore_backup.py` with manifest/integrity verification and dry-run, and encourage off-host backup sync (e.g., external drive/cloud). Consider clarifying the API/UI default so manual backups clearly state DB-only vs full archive.
- Effort: M

#### DOC-01 — No backup restore procedure, drill guide, or restore tooling (re-verifies O4)
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/08-documentation.md](phase2/08-documentation.md) · **Challenge:** **UPHELD** ([challenge-B.md](phase3/challenge-B.md))
- **Challenge note:** Confirmed zero restore guide, CLI helper, or API endpoint despite `SECURITY_PUBLIC_LAUNCH.md:18,22` telling operators to test-boot and restore from archives. Highest-leverage operational gap for a WAL SQLite + ~1,180-photo DB.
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

#### PERF-01 — SPA eagerly fetches the entire inventory on boot and after every mutation (69 callers)
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/04-performance.md](phase2/04-performance.md) · **Challenge:** **UPHELD** ([challenge-C.md](phase3/challenge-C.md))
- **Challenge note:** No ETag/cache/throttle; `state.js` loads full catalog sequentially on boot, on 68 external callers, and cross-tab sync (`2.38 MB / 278 ms` @1x, `23.88 MB / 3,963 ms` @10x loopback); 40k hard ceiling.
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

#### PERF-02 — `GET /api/v1/locations/tree` spends ~478 ms in Python/Pydantic and collapses under 10x concurrency
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/04-performance.md](phase2/04-performance.md) · **Challenge:** **UPHELD** ([challenge-C.md](phase3/challenge-C.md))
- **Challenge note:** Double Pydantic dump/re-validation in `_assemble_tree_map` confirmed (`437.5 ms` Python @10x); collapses from `345 ms` to `3,500 ms` p50 (`4,212 ms` p95) under 10x concurrency and drags `/items/1` p95 to `452 ms`. (1x single-client is fast: `37 ms`.)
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

#### PERF-03 — Leading-wildcard `ILIKE '%...%'` search causes full table scans and 2.5–4.5s tail latency under concurrency
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/04-performance.md](phase2/04-performance.md) · **Challenge:** **UPHELD** ([challenge-C.md](phase3/challenge-C.md))
- **Challenge note:** `EXPLAIN QUERY PLAN` confirms `SCAN locations` and `SCAN items USING INDEX ix_items_last_seen_at`; no `AbortController` on home search; 10x concurrency collapsed `search_common` to `2,456 ms` p50 / `3,788 ms` p95. (1x single-client is fast: `10–16 ms`.)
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

#### REL-01 — No backup restore tooling/runbook; backups live on the same disk as live data
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/05-reliability-ops.md](phase2/05-reliability-ops.md) · **Challenge:** **UPHELD** ([challenge-A.md](phase3/challenge-A.md))
- **Challenge note:** Zero restore tooling/docs and same-disk `BACKUP_DIR`. Nuance missed: UI button (`app.js:933`) passes `?include_uploads=true`, so UI backups *do* reset `_latest_full_backup_mtime`. Duplicate of `DI-03`.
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

#### SAF-01 — `clean_and_rebuild_db.py` wipes DB and all photos with no confirmation (O5)
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/03-safety.md](phase2/03-safety.md) · **Challenge:** **DOWNGRADED** ([challenge-A.md](phase3/challenge-A.md)) (originally Critical)
- **Challenge note:** Script wipes DB + originals/thumbnails with no prompt, but both `clean_and_rebuild_db.py` and `import_electronics.py` are git-ignored (`.gitignore:10-11`), unreachable via UI/API/network, requiring deliberate CLI invocation.
- Severity: Critical
- Status: CONFIRMED
- Evidence: [clean_and_rebuild_db.py](file:///d:/inventory/clean_and_rebuild_db.py#L16-L26) (read only; never run). Unconditionally unlinks every file in `settings.ORIGINALS_DIR` and `settings.THUMBNAILS_DIR`, calls `Base.metadata.drop_all(bind=engine)`, recreates tables, and imports `RAW_DATA` from `import_electronics.py` (confirmed present at repo root). No confirmation prompt, no `APP_ENV` check, no automatic backup, and does not clear `ATTACHMENTS_DIR`.
- Impact: Anyone running `python clean_and_rebuild_db.py` in `d:\inventory` permanently destroys the live household inventory, audit history, and all original/thumbnail photos (leaving orphaned attachments). Likelihood is low-moderate (developer/owner accidental invocation of a git-ignored root script), impact is total data loss.
- Confidence: High
- Recommended fix: Move out of repo root (or delete after owner confirms), or require an explicit `--i-understand-destroy-all-data` flag + interactive typed confirmation + refuse when `APP_ENV=production` or `data/inventory.db` exists without a fresh backup taken first.
- Effort: S

#### SAF-02 — Hard deletes have no undo/trash, and container delete hides nested-box and photo deletion
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/03-safety.md](phase2/03-safety.md) · **Challenge:** **UPHELD** ([challenge-A.md](phase3/challenge-A.md))
- **Challenge note:** Container delete hard-deleted drawer, nested box, and nested-box photo on disk while `unit-view.js:509` only asks `Delete "${unit.name}" and its drawers?`. No undo/trash.
- Severity: High
- Status: CONFIRMED
- Evidence:
  - [inventory_service.py](file:///d:/inventory/app/services/inventory_service.py#L678-L693) (`delete`), [inventory_service.py](file:///d:/inventory/app/services/inventory_service.py#L863-L880) (`delete_attachment`), [location_service.py](file:///d:/inventory/app/services/location_service.py#L456-L530) (`_delete_unlocked`), [photo_service.py](file:///d:/inventory/app/services/photo_service.py#L851-L875) (immediate unlink on `after_commit`).
  - Live repro `CONTAINER_DELETE`: returned `204`, hard-deleted drawer (`404`), nested box (`404`), and all 3 photos on disk (`false`/`false`/`false`), while setting item `location_id=null`.
  - Live repro `ITEM_DELETE`: returned `204`, hard-deleted item (`404`) and both attachment files on disk (`false`/`false`/`false`).
  - [unit-view.js](file:///d:/inventory/app/static/js/unit-view.js#L509) only asks `Delete "${unit.name}" and its drawers?` — omits nested boxes, photos, and item unassignment. Contrast: [unit-view.js](file:///d:/inventory/app/static/js/unit-view.js#L529) accurately describes room delete behavior.
  - [drawer-view.js](file:///d:/inventory/app/static/js/drawer-view.js#L1125) and [item-detail-view.js](file:///d:/inventory/app/static/js/item-detail-view.js#L1878) give no affected item/photo/attachment counts.
- Impact: Any accidental delete confirmation permanently destroys photos, attachments, drawer structure, and audit history. With no restore endpoint or documented restore flow (O4), recovery from a single mis-click is hard and loses changes since the last 24h backup.
- Confidence: High
- Recommended fix: Update delete confirmations to list exact counts (drawers, nested boxes, photos, attachments, items moved to "Needs a home"). Consider soft-delete / 30-day trash (delaying physical file unlink) for items, locations, and photos.
- Effort: M (rich warnings: S; soft-delete trash: M–L)

#### SAF-03 — Grid Designer silently drops drawers, deletes their photos, and remaps IDs on presets
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/03-safety.md](phase2/03-safety.md) · **Challenge:** **UPHELD** ([challenge-A.md](phase3/challenge-A.md))
- **Challenge note:** `applyGridPreset` remaps DB IDs sequentially, overwrites names on `dresser_3_2`, and drops excess drawers; `saveGridDesigner` saves deletions with no confirmation; `location_service.py:865-912` deletes removed drawers + photos.
- Severity: High
- Status: CONFIRMED
- Evidence:
  - [grid-designer.js](file:///d:/inventory/app/static/js/grid-designer.js#L1054-L1155) (`applyGridPreset`) shifts existing DB IDs sequentially into preset slots, overwrites custom names (e.g., `dresser_3_2` forces `"Top Left"`, `"Top Center"`, etc.), and drops excess existing drawers without warning.
  - [grid-designer.js](file:///d:/inventory/app/static/js/grid-designer.js#L1388-L1395) (`removeSelectedDesignerSlot`) and [grid-designer.js](file:///d:/inventory/app/static/js/grid-designer.js#L1765-L1792) (`saveGridDesigner`) perform no confirmation before committing deletions.
  - [location_service.py](file:///d:/inventory/app/services/location_service.py#L866-L912) deletes unkept drawers and schedules photo cleanup.
  - Live repro `GRID_REMOVE_SLOT`: dropped slot returned `404`, its photo was deleted from disk (`dropped_slot_photo_exists_after: false`), its item moved to the container (`location_id: 4`, audit `"Compartment removed from grid layout"`), and its nested box was reparented (`parent_id: 4`).
- Impact: A user rearranging an organizer or clicking a preset template (e.g., `3×3` on a 16-drawer cabinet) and saving permanently deletes the excess drawers and their photos and scrambles which existing items belong to which named drawer. Pre-save undo does not help after clicking Save.
- Confidence: High
- Recommended fix: Show a pre-save summary confirmation whenever `saveGridDesigner()` removes existing slots, naming affected drawers and reporting item/photo counts that will be relocated or deleted. Warn before `applyGridPreset()` when existing compartments will be renamed or dropped, and preserve existing names where possible.
- Effort: M

#### SAF-04 — Unit Setup Wizard "Scan & Save All" is the primary action and skips user review
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/03-safety.md](phase2/03-safety.md) · **Challenge:** **UPHELD** ([challenge-A.md](phase3/challenge-A.md))
- **Challenge note:** `"Scan & Save All"` is `btn-primary` and calls `scanAllDrawers({ autoSave: true })` (`unit-setup-wizard.js:472-478,1019-1024,1239`), skipping review.
- Severity: High
- Status: CONFIRMED
- Evidence: [unit-setup-wizard.js](file:///d:/inventory/app/static/js/unit-setup-wizard.js#L472-L478), [unit-setup-wizard.js](file:///d:/inventory/app/static/js/unit-setup-wizard.js#L1019-L1024), [unit-setup-wizard.js](file:///d:/inventory/app/static/js/unit-setup-wizard.js#L1239). `"Scan & Save All"` uses `btn-primary` and invokes `scanAllDrawers({ autoSave: true })`, which calls `saveDrawerItems(idx)` immediately after AI returns results, before the user sees them. `"Scan All (Review Only)"` is demoted to `btn-secondary`.
- Impact: One click populates an entire storage unit with unreviewed AI hallucinations, wrong quantities, or injected text from photographed labels/packaging. Directly weakens the human-review guarantee seen in the backend `analyze-photo` endpoint (which did not write to DB in live repro).
- Confidence: High
- Recommended fix: Make `"Scan All (Review Only)"` the primary button and either remove auto-save or demote it behind an explicit secondary action + confirmation explaining AI guesses will be saved unreviewed.
- Effort: S

#### SEC-02 — 4-digit PIN brute-force feasibility doubled by separate `auth` and `auth_header` rate-limit buckets (re-verifies O6)
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/02-security-privacy.md](phase2/02-security-privacy.md) · **Challenge:** **UPHELD** ([challenge-B.md](phase3/challenge-B.md))
- **Challenge note:** Split `auth` + `auth_header` buckets genuinely double PIN guessing throughput (`5+5=10/min/IP` prod, `10+10=20/min/IP` default) with no global lockout/backoff; overnight 4-digit PIN brute-force from one tailnet IP is feasible. Caveat: PIN length comes from `TODO.md:129`/O6 (`.env` not read).
- Severity: High
- Status: CONFIRMED
- Evidence:
  - `app/core/rate_limit.py:129-130` assigns `POST /api/v1/auth/login` to bucket `"auth"`; `app/core/middleware.py:100,117` assigns `Authorization: Bearer` / `X-Wims-Token` validation to a separate bucket `"auth_header"`.
  - Live measurement against `127.0.0.1:8772` (prod `.env` `RATE_LIMIT_AUTH_PER_MIN=5`):
    - 12× `POST /api/v1/auth/login` (wrong PIN) from `100.100.1.1`: `[401, 401, 401, 401, 401, 429, 429, 429, 429, 429, 429, 429]` (5 accepted).
    - Immediately after, 12× `GET /api/v1/items` with `Authorization: Bearer 0000` from `100.100.1.1`: `[401, 401, 401, 401, 401, 429, 429, 429, 429, 429, 429, 429]` (5 additional accepted).
    - Total: **10 PIN guesses/min/IP** in prod config (and **20/min/IP** under the code default `RATE_LIMIT_AUTH_PER_MIN=10` in `app/core/config.py:121`).
  - Keyspace math for a 4-digit PIN (10⁴ = 10,000 candidates; expected average = 5,000 attempts):
    - Single IP, `auth` only (5/min): **16.7 h avg / 33.3 h max**.
    - Single IP, `auth` + `auth_header` split buckets (10/min prod): **8.3 h avg / 16.7 h max**.
    - Single IP, code default `10+10` (20/min): **4.2 h avg / 8.3 h max**.
    - 5 distinct tailnet IPs (10/min each): **1.7 h avg / 3.3 h max**.
  - There is no global failed-attempt lockout or exponential backoff across IPs.
- Impact: An untrusted or compromised tailnet device (or any caller if Funnel/LAN exposure is ever enabled) can recover a 4-digit PIN overnight from a single IP, granting full admin access to all household inventory data, photos, documents, and backups.
- Confidence: High
- Recommended fix: Unify `"auth"` and `"auth_header"` into one shared per-IP bucket; exclude `/api/v1/auth/logout` from the brute-force bucket; add progressive global backoff (e.g., cooldown after N consecutive invalid PINs across all IPs); switch production from a 4-digit PIN to a ≥8-character passphrase (or ≥8-digit PIN) and emit a startup warning when `len(WIMS_ACCESS_PIN) < 6`.
- Effort: S

#### UX-01 — Drag-only move/swap in Grid Designer and live Container Grid (WCAG 2.5.7, 2.1.1)
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/06-usability-a11y.md](phase2/06-usability-a11y.md) · **Challenge:** **UPHELD** ([challenge-C.md](phase3/challenge-C.md))
- **Challenge note:** Zero keyboard/button move or swap controls for Grid Designer or live Container Grid; `/grid/move` only reachable via HTML5 DnD (`draggable="true"`), which also fails on touch. `CONFIRMED` in P2 was static-only, not live-browser verified.
- Severity: High
- Status: CONFIRMED
- Evidence:
  - `d:\inventory\app\static\js\grid-designer.js:1505-1606`: slot inspector provides name, type, Width/Height `−`/`+`, Split, Combine, and Remove — **no Move/Swap button, coordinate selector, or arrow-key handler**.
  - `d:\inventory\app\static\js\grid-designer.js:1675-1755`: `handleDesignerDropOnSlot` and `handleDesignerDropOnEmpty` are only reachable via HTML5 drag-and-drop (`draggable="true"`).
  - `d:\inventory\app\static\js\grid-designer.js:1780-1890`: live Container Grid (`handleGridSlotDropOnSlot`, `handleGridSlotDropOnEmpty`) likewise exposes `draggable="true"` at lines `570-578` with no non-drag alternative.
- Impact: Keyboard-only users, screen-reader users, touch/mobile users where HTML5 drag-and-drop is unreliable or unsupported, and users with motor impairments cannot reorder or move drawers/compartments in J3. High likelihood on mobile/tablet and for assistive-tech users.
- Confidence: High
- Recommended fix: Add accessible single-pointer controls in the Grid Designer inspector (e.g., "Move / Swap" target picker or Up/Down/Left/Right nudges + Row/Col numeric inputs) and an equivalent "Move to slot…" action on the live grid view's compartment menu/actions.
- Effort: M (≤2 days)

#### UX-02 — No UI for Backup Restore (J11) or Sign Out / Session Revocation (J12)
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/06-usability-a11y.md](phase2/06-usability-a11y.md) · **Challenge:** **UPHELD** ([challenge-C.md](phase3/challenge-C.md))
- **Challenge note:** Backend exposes `/auth/logout` and `/auth/sessions*`, yet frontend calls only `/auth/login`. Zero backup restore endpoint, UI, or README/ARCHITECTURE instructions. Serious even in PIN mode with 7-day sessions. `CONFIRMED` in P2 was static-only.
- Severity: High
- Status: CONFIRMED
- Evidence:
  - `d:\inventory\app\static\index.html:925-975` (`#more-modal`): provides "Back Up Inventory Now" and a "Download latest backup →" link, but no restore workflow, instructions, or backup list.
  - `scratch\p2\ux\js_a11y_scan.py` search across all 37 files in `app/static/js/*.js` returned **0 matches** for `/auth/logout`, `/auth/sessions`, `logout`, `Sign out`, `Log out`, or backup restore actions (all `restore` hits were UI/editor/grid state restores).
- Impact: In a PIN-protected household deployment, users cannot sign out on a shared tablet/laptop or revoke a lost device session from the UI, and cannot see or execute recovery steps from the app if data is corrupted or accidentally deleted.
- Confidence: High
- Recommended fix: Add a "Security / Session" section in `#more-modal` (shown when auth is enabled) with "Sign out" and "Sign out other devices" wired to existing auth endpoints, and add a "Backups" restore notice/link (pointing to documented restore steps or a gated restore flow).
- Effort: M (≤2 days)

#### UX-03 — Unlabeled form controls across modals, wizards, and phone setup (WCAG 1.3.1, 4.1.2)
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/06-usability-a11y.md](phase2/06-usability-a11y.md) · **Challenge:** **UPHELD** ([challenge-C.md](phase3/challenge-C.md))
- **Challenge note:** Every cited control lacks `<label for>`, `aria-label`, `aria-labelledby`, and dynamic JS label assignment (minor caveat: `unit-setup-wizard.js:923` puts `title` on wrapping `<label>`, still unreliable). High fits the stated WCAG 2.2 AA target; note sighted users are not blocked. `CONFIRMED` in P2 was static-only.
- Severity: High
- Status: CONFIRMED
- Evidence:
  - `d:\inventory\app\static\index.html:581`: `<textarea id="rapid-llm-prompt-preview" ... readonly>` has no `<label>`, `aria-label`, or `aria-labelledby`.
  - `d:\inventory\app\static\index.html:587`: `<textarea id="rapid-llm-json-input" ...>` has no `<label>`, `aria-label`, or `aria-labelledby`.
  - `d:\inventory\app\static\js\rapid-entry-modal.js:878`: `<input type="checkbox" class="ai-detected-chk" ...>` has no `<label>`, `aria-label`, or `title`.
  - `d:\inventory\app\static\js\label-scan.js:1062` (`.lscan-name-input`) and `:1071` (`.lscan-desc-input`): rely on `placeholder` only.
  - `d:\inventory\app\static\js\mobile-unit-setup.js:516` (`#setup-slot-name-input`), `:572` (`#setup-describe-input`), `:765` (`#setup-rename-input`): no `<label>` or `aria-label`.
  - `d:\inventory\app\static\js\unit-setup-wizard.js:923` (`<label class="usw-item-check" title="Include this entry"><input type="checkbox">`), `:929` (`.usw-field-name`), `:951` (part number), `:959` (category), `:967` (notes), `:1122` (`#usw-quick-add-input`): empty label text or `placeholder` only.
- Impact: Screen-reader and voice-control users encounter unlabeled checkboxes and text inputs ("edit text", "checkbox not checked") when importing AI lists, reviewing scan results, auto-labeling compartments, or setting up a unit on phone/desktop.
- Confidence: High
- Recommended fix: Add explicit `<label for="...">` elements (or descriptive `aria-label` attributes including row/item context, e.g. `aria-label="Include item ${name}"`, `aria-label="Compartment ${coord} label"`) on every listed control.
- Effort: S (≤½ day)

### Medium (43)

#### DI-04 — Concurrent `PATCH /items/{id}` silently loses updates
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/01-data-integrity.md](phase2/01-data-integrity.md) · **Challenge:** **UPHELD** ([challenge-A.md](phase3/challenge-A.md))
- **Challenge note:** 8 concurrent `PATCH /items/{id}` returned `200`, lost 6 of 8 increments (`actual_qty=12` vs `18`). No version/ETag/`If-Match` check.
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - [inventory_service.py](file:///d:/inventory/app/services/inventory_service.py#L617-L684): `update()` performs no row version / `If-Match` / `updated_at` check and uses no lock.
  - Live repro (`di_live_tests.py` §5d): 8 concurrent clients read `GET /api/v1/items/{id}` (starting `quantity=10`) and sent `PATCH` with `quantity + 1` and distinct `status_note`. Result: `EXPECTED_QTY=18 ACTUAL_QTY=15 FINAL_NOTE=writer-7` (3 increments lost; all 8 returned `200`).
- Impact: In a household with desktop and phone tabs open simultaneously, editing the same item silently overwrites the earlier user's changes (especially quantity adjustments or notes).
- Confidence: High
- Recommended fix: Add an integer `version` column (or use `updated_at` / ETag) with optional `If-Match` / `expected_version` returning `409 Conflict` on mismatch, plus an atomic quantity adjustment endpoint (`PATCH /items/{id}/quantity` or delta field) if concurrent quantity edits are expected.
- Effort: M

#### DI-05 — Double-submitted `POST /items/bulk` creates duplicate items
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/01-data-integrity.md](phase2/01-data-integrity.md) · **Challenge:** **UPHELD** ([challenge-A.md](phase3/challenge-A.md))
- **Challenge note:** 2 concurrent `POST /items/bulk` created 4 items. Partial UI mitigation missed (`rapid-entry-modal.js:1694`, `unit-setup-wizard.js:499`), but `compartment-actions.js:244,251` has no lock.
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - [items.py](file:///d:/inventory/app/api/items.py#L39-L42), [inventory_service.py](file:///d:/inventory/app/services/inventory_service.py#L293-L457): no idempotency key or deduplication.
  - Live repro (`di_live_tests.py` §5e): 2 concurrent identical `POST /api/v1/items/bulk` payloads (2 items each) returned `[(201, 2), (201, 2)]` and inserted 4 duplicate items in the drawer.
- Impact: A double-click, browser retry, or flaky mobile Tailscale connection during bulk entry/AI scan save silently duplicates items and audit logs.
- Confidence: High
- Recommended fix: Support an optional `Idempotency-Key` header (persisted briefly in SQLite with a unique index or response cache) for `POST /items/bulk`, `POST /items`, and `POST /items/from-bundle`, and disable submit buttons in-flight in the UI.
- Effort: M

#### DI-09 — Destructive location/item operations silently drop audit history or non-box unplaced children
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/01-data-integrity.md](phase2/01-data-integrity.md) · **Challenge:** **UPHELD** ([challenge-A.md](phase3/challenge-A.md))
- **Challenge note:** Confirmed `save_grid_layout` deletes `UnplacedShelf` (`404`) while preserving `UnplacedBox` (`200`), and `convert-to-box` (`keep_item_inside=false`) wipes audit logs (`0` left).
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - **Location deletion** ([location_service.py:553](file:///d:/inventory/app/services/location_service.py#L553), [audit.py:20](file:///d:/inventory/app/models/audit.py#L20)): deleting a `room`/`site` detaches `container`/`box`/`kit` children (`parent_id=None`) and moves loose items to `location_id=None` ("Needs a home") with an audit row, **but** deleting a non-space (`shelf`) cascades and deletes child `box`es (`NON_SPACE_SHELF_DEL: box2_status=404 item_in_box2_loc=None`), and `audit_logs.location_id` is `ON DELETE SET NULL` so prior audit entries lose which location they occurred in.
  - **`convert-to-box` (`keep_item_inside=false`)** ([inventory_service.py:965](file:///d:/inventory/app/services/inventory_service.py#L965)): deletes the source item and `ON DELETE CASCADE` wipes all of its `audit_logs` (`BEFORE_CONV_AUDITS: 2`, `LEFT_AUDIT_ROWS_FOR_CONVERTED_ITEM: 0`).
  - **`save_grid_layout` with omitted unplaced children** ([location_service.py:865-874](file:///d:/inventory/app/services/location_service.py#L865-L874)): explicitly preserves unplaced `box`/`kit` children, **but** deletes unplaced `shelf` (and `drawer`/`bin`/`compartment`/`cubby`/`other`) children (`unplaced_shelf_status: 404`, `unplaced_box_status: 200`, `item_on_shelf_loc_after: 332`).
- Impact: Users reorganizing a grid or converting an item into a box lose unplaced shelves (their names/descriptions/photos) or item audit history without warning.
- Confidence: High
- Recommended fix: Record the deleted location's `full_path` text in the `"moved"` audit note (e.g., `"Deleted location 'Room > Shelf > Drawer'; moved to Needs a home"`), preserve all originally unplaced children in `save_grid_layout` regardless of `location_type` (or restrict deletion to children that had `grid_row`/`grid_col`), and document/confirm audit-history removal when `keep_item_inside=false` (or preserve a summary note on the new box description).
- Effort: S

#### DOC-02 — Unbounded `requirements.txt` and drifted `pyproject.toml` / `requirements.lock` break reproducible installs (re-verifies O2)
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/08-documentation.md](phase2/08-documentation.md) · **Challenge:** **DOWNGRADED** ([challenge-B.md](phase3/challenge-B.md)) (originally High)
- **Challenge note:** Confirmed `pyproject.toml` bounds violated by `requirements.lock`/`.venv` (`sqlalchemy` 2.1.8 vs `<2.1.0`, `pillow` 13.0.0 vs `<12.0.0`), unused `opencv-python` locked, and CI/README use unbounded `requirements.txt`. Downgraded because clean clone booted cleanly and Pillow CVE is unreachable (`ImageMath` unused).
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

#### DOC-03 — Clean-checkout `pytest` fails on 2 tests when `.env` changes `PORT`; docs overstate test log isolation
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/08-documentation.md](phase2/08-documentation.md) · **Challenge:** Not challenged (non-serious)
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

#### DOC-04 — Missing day-to-day operations runbook and upgrade/rollback procedure
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/08-documentation.md](phase2/08-documentation.md) · **Challenge:** Not challenged (non-serious)
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - No `OPERATIONS.md` / `RUNBOOK.md` exists. Root `*.md` search for `upgrade|rollback|downgrade|runbook|troubleshooting` found only [SECURITY_PUBLIC_LAUNCH.md](file:///d:/inventory/SECURITY_PUBLIC_LAUNCH.md#L1-L22) (public-internet launch + compromise response) and historical audit notes.
  - Missing topics: pre-upgrade backup + `git pull` + dependency update + verifying schema migration; rollback steps (especially that [app/db/migrations.py](file:///d:/inventory/app/db/migrations.py#L166-L314) is forward-only with no downgrade path); Windows startup/restart & Tailscale Serve config; `logs/wims.log` monitoring/rotation; disk space checks; using `/api/v1/system/cleanup-unused-crops` and `/api/v1/system/cleanup-orphan-uploads`; rotating `WIMS_ACCESS_PIN`/`WIMS_SESSION_SECRET`; recovering from port conflicts or Ollama outages.
- Impact: Routine maintenance and upgrades on the single Windows host rely on memory, increasing downtime or irrecoverable-upgrade risk.
- Confidence: High
- Recommended fix: Add a concise `OPERATIONS.md` (1–2 pages) covering Tailscale Serve setup/check, backup/restore, upgrade & rollback (explicitly noting forward-only migrations require restoring a pre-upgrade DB backup), secret/PIN rotation, log inspection, orphan cleanup, and troubleshooting.
- Effort: S

#### DOC-05 — `ARCHITECTURE.md` is stale against live code (migrations v10 vs v13, missing service/models/endpoints) (re-verifies O3)
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/08-documentation.md](phase2/08-documentation.md) · **Challenge:** Not challenged (non-serious)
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

#### DOC-06 — OpenAPI docs (`/openapi.json`) lack descriptions, error schemas, auth schemes, and accurate binary/dict schemas
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/08-documentation.md](phase2/08-documentation.md) · **Challenge:** Not challenged (non-serious)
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

#### ARCH-01 — Layer inversion `core` → `services` → `app.main` (including hidden `sys.modules` lookup)
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/09-modularity-architecture.md](phase2/09-modularity-architecture.md) · **Challenge:** **UPHELD** ([challenge-C.md](phase3/challenge-C.md))
- **Challenge note:** Verified `core.security` → `services.auth_session_service` (top-level), lazy `services.unit_setup_service`, and hidden `sys.modules.get("app.main")` lookup.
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

#### ARCH-02 — Import-time side effects, frozen derived config paths, and global singletons (including O1 root cause)
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/09-modularity-architecture.md](phase2/09-modularity-architecture.md) · **Challenge:** **UPHELD** ([challenge-C.md](phase3/challenge-C.md))
- **Challenge note:** Verified import-time `configure_logging()` leaves `wims.security` pinned to original log file on re-config, `photo_service` mutates `Image.MAX_IMAGE_PIXELS` + creates dirs on import, and `Settings` derived paths freeze at class-definition time.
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

#### ARCH-03 — 4× duplicated Gemini/OpenAI/Ollama request and response-parsing logic with behavioral drift
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/09-modularity-architecture.md](phase2/09-modularity-architecture.md) · **Challenge:** **UPHELD** ([challenge-C.md](phase3/challenge-C.md))
- **Challenge note:** Verified 4 provider call/parse blocks with real drift (`label_scan_service.py` omits `os.environ.get("VISION_PROVIDER")`, uses 90s Ollama timeout, raw JSON indexing). Note: `label_scan_service.py` reuses `vision_service._build_*_payload`.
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

#### ARCH-04 — 16-module circular import cluster (SCC) in the frontend ES modules
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/09-modularity-architecture.md](phase2/09-modularity-architecture.md) · **Challenge:** Not challenged (non-serious)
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

#### ARCH-05 — Oversized, multi-responsibility backend services, frontend JS modules, and stylesheet
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/09-modularity-architecture.md](phase2/09-modularity-architecture.md) · **Challenge:** Not challenged (non-serious)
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

#### ARCH-06 — Widespread repository bypass and inconsistent `db.commit()` ownership in `app/services/`
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/09-modularity-architecture.md](phase2/09-modularity-architecture.md) · **Challenge:** Not challenged (non-serious)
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

#### PERF-04 — No HTTP compression (`GZipMiddleware`) and no static `Cache-Control`; SW uses network-first for all assets
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/04-performance.md](phase2/04-performance.md) · **Challenge:** Not challenged (non-serious)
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

#### PERF-05 — Items catalog view renders all items synchronously into DOM with no pagination or input debounce
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/04-performance.md](phase2/04-performance.md) · **Challenge:** Not challenged (non-serious)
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

#### PERF-06 — Redundant `breadcrumbs` and `full_path` duplicate ~43% of `/locations/tree` and ~40% of `/items/page`
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/04-performance.md](phase2/04-performance.md) · **Challenge:** Not challenged (non-serious)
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

#### PERF-07 — List and search UIs load full-resolution original photos instead of generated WebP thumbnails
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/04-performance.md](phase2/04-performance.md) · **Challenge:** Not challenged (non-serious)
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

#### REL-02 — Silent scheduled-backup failures and no monitoring/alerting anywhere
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/05-reliability-ops.md](phase2/05-reliability-ops.md) · **Challenge:** Not challenged (non-serious)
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

#### REL-03 — Foreground-only deployment (`inventory.ps1`) with no service wrapper or auto-restart
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/05-reliability-ops.md](phase2/05-reliability-ops.md) · **Challenge:** Not challenged (non-serious)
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

#### REL-04 — Raw `fetch()` calls bypass `api.js` timeouts (can hang indefinitely on poor Wi-Fi)
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/05-reliability-ops.md](phase2/05-reliability-ops.md) · **Challenge:** Not challenged (non-serious)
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

#### REL-05 — Forward-only migrations with no down-migrations or automatic pre-migration snapshot
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/05-reliability-ops.md](phase2/05-reliability-ops.md) · **Challenge:** Not challenged (non-serious)
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - `app/db/migrations.py:210-224` defines forward-only `MIGRATIONS` v1–v13. `TEST8` and repo search confirm zero `down`/`rollback`/`revert` handlers.
  - `app/main.py:67` executes `run_migrations(engine)` automatically on startup without first snapshotting `inventory.db` when pending migrations exist.
- Impact: Rolling back a bad release against a newly migrated schema is manual and risky; combined with REL-01 (no restore tooling), recovery from a bad upgrade depends on an existing scheduled backup.
- Confidence: High
- Recommended fix: Before applying pending migrations in `run_migrations` (when `current_version < len(MIGRATIONS)` and DB already exists), invoke `backup_service.create_hot_backup()` to leave a `pre-migration` snapshot. Document version rollback as restoring that snapshot.
- Effort: M

#### REL-06 — `wims.security` retains stale `RotatingFileHandler` after `LOG_DIR` changes (pollutes prod `wims.log` & risks Windows rollover lock)
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/05-reliability-ops.md](phase2/05-reliability-ops.md) · **Challenge:** Not challenged (non-serious)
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

#### SAF-05 — Unsaved-changes guard covers only 5 of 27 modals; major editing modals discard work on scrim click
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/03-safety.md](phase2/03-safety.md) · **Challenge:** **UPHELD** ([challenge-A.md](phase3/challenge-A.md))
- **Challenge note:** Only 5 of 27 `.modal-scrim`s in `index.html` are tracked in `unsaved-guard.js:7`. **Correction:** `unit-setup-modal` *does* block scrim close while scanning (`dataset.scanning='true'`, `dom.js:209`), though review edits are lost on scrim close when idle and the `X` button aborts scans.
- Severity: Medium
- Status: CONFIRMED
- Evidence: [unsaved-guard.js](file:///d:/inventory/app/static/js/unsaved-guard.js#L7) lists only `add-item-modal`, `add-storage-modal`, `drawer-rapid-entry-modal`, `item-bundle-modal`, `attachment-viewer-modal`. Not tracked:
  - `document-studio-modal`: [document-studio.js](file:///d:/inventory/app/static/js/document-studio.js#L1831-L1840) closes and runs `cleanupStudioResources()` immediately on scrim click/close.
  - `photo-editor-modal`: [photo-editor.js](file:///d:/inventory/app/static/js/photo-editor.js#L617-L633) revokes preview URL and closes immediately on scrim click/close.
  - `label-scan-modal`: [index.html](file:///d:/inventory/app/static/index.html#L1379), [label-scan.js](file:///d:/inventory/app/static/js/label-scan.js#L100) discards reviewed/edited label drafts immediately on scrim click.
  - `unit-setup-modal`: [index.html](file:///d:/inventory/app/static/index.html#L1362), [unit-setup-wizard.js](file:///d:/inventory/app/static/js/unit-setup-wizard.js#L79) aborts active scans and closes immediately on scrim click, losing unsaved edits in review drawers.
  - `convert-to-box-modal`, `group-into-box-modal`, `move-container-modal`, `move-box-modal` are also untracked.
- Impact: Accidental click outside a modal (very common on desktop) or tab refresh destroys multi-page document enhancements/stitches, cropped photos, edited drawer labels, or unit-setup review edits.
- Confidence: High
- Recommended fix: Register dirty checks and `guardModalClose` / `beforeunload` hooks for `document-studio-modal`, `photo-editor-modal`, `label-scan-modal`, and `unit-setup-modal` (and disable scrim-click close while dirty or editing).
- Effort: M

#### SAF-06 — Unbounded AI item list writes hundreds of crop files and unvalidated quantities
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/03-safety.md](phase2/03-safety.md) · **Challenge:** **UPHELD** ([challenge-A.md](phase3/challenge-A.md))
- **Challenge note:** `_parse_detected_items` returned 600 items with `estimated_qty=9999999`; `crop_many_and_save` created **600/600** crops (`600` orig + `600` thumb files in 54s). `DetectedItem` has no upper bounds.
- Severity: Medium
- Status: CONFIRMED
- Evidence: [vision_service.py](file:///d:/inventory/app/services/vision_service.py#L216-L254) (`_parse_detected_items`) imposes no cap on list length and clamps `estimated_qty` only at `>= 1` (no upper bound). [vision_service.py](file:///d:/inventory/app/services/vision_service.py#L772-L799) crops every returned bbox to disk. Live repro `AI_HUGE_LIST` (600 items from stub Ollama): returned `item_count: 600`, wrote `600` crop JPEGs + `600` WebP thumbnails (1,200 files) in 3.62s, and returned `first_item_qty: 9999999` (exceeds `ItemBase.quantity` `le=1_000_000` in [item.py](file:///d:/inventory/app/schemas/item.py#L14) and `ItemBulkCreate` max 500 in [item.py](file:///d:/inventory/app/schemas/item.py#L55)).
- Impact: A looping/hallucinating local model or adversarial text on a photographed sheet can spam disk with orphan `ai_crop_*` files and produce a review list that fails to save with HTTP 422.
- Confidence: High
- Recommended fix: Cap `_parse_detected_items` (e.g. 200 items, matching or below `ItemBulkCreate` max), clamp `estimated_qty` to `1..1_000_000`, and surface a warning when items are truncated. Cap crops created per request (e.g. 100).
- Effort: S

#### SAF-08 — Convert-to-Box defaults to deleting the item record without confirmation or metadata-loss warning
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/03-safety.md](phase2/03-safety.md) · **Challenge:** **UPHELD** ([challenge-A.md](phase3/challenge-A.md))
- **Challenge note:** `convert-to-box` with `{}` deleted source item (`404`) and lost category/qty/part number/audits (`description=null`); `box-actions.js:62` initializes `keepEl.checked = false`.
- Severity: Medium
- Status: CONFIRMED
- Evidence: [box-actions.js](file:///d:/inventory/app/static/js/box-actions.js#L62) forces `keepEl.checked = false` whenever the modal opens. [index.html](file:///d:/inventory/app/static/index.html#L1446-L1448) only says `uncheck if this was just the box itself`. [inventory_service.py](file:///d:/inventory/app/services/inventory_service.py#L930-L954) blocks removal if non-image attachments exist (verified: `drop_with_doc_status=400`), migrates image attachments and description, but otherwise permanently deletes the `Item` row — discarding `category`, `tags`, `quantity`, `unit`, `serial_or_part_number`, `status`, `status_note`, and `audit_logs` with no confirmation.
- Impact: A user converting an item with rich metadata/history loses those fields and audit history silently if they leave the checkbox unchecked.
- Confidence: High
- Recommended fix: Default `keep_item_inside` to `true`, or explicitly warn in the modal/confirmation which fields and audit logs will be removed when unchecked.
- Effort: S

#### SAF-10 — Unit Setup Wizard silently deletes previously saved boxes/items when unchecked or blanked
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/03-safety.md](phase2/03-safety.md) · **Challenge:** **UPHELD** ([challenge-A.md](phase3/challenge-A.md))
- **Challenge note:** `saveDrawerItems()` (`unit-setup-wizard.js:512-526`) calls `DELETE /locations/{id}` or `DELETE /items/{id}` with no `confirmAction` when a saved row is unchecked, converted, or blanked.
- Severity: Medium
- Status: CONFIRMED
- Evidence: [unit-setup-wizard.js](file:///d:/inventory/app/static/js/unit-setup-wizard.js#L512-L526). In `saveDrawerItems()`, unchecking a row, switching `saveAsBox`, or clearing its name triggers `apiDelete('/api/v1/locations/' + it.savedBoxId)` or `apiDelete('/api/v1/items/' + it.savedItemId)` without confirmation.
- Impact: Toggling a checkbox or clearing text on an already-saved box row permanently deletes the box and its photos on Save.
- Confidence: High
- Recommended fix: Prompt with `confirmAction` listing items/boxes to be deleted before issuing `DELETE` inside `saveDrawerItems()`.
- Effort: S

#### SEC-01 — Broad NTFS ACL on `logs/wims.log` exposing 11,072 historical unredacted session URL tokens
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/02-security-privacy.md](phase2/02-security-privacy.md) · **Challenge:** **DOWNGRADED** ([challenge-B.md](phase3/challenge-B.md)) (originally High)
- **Challenge note:** ACL flaw is real and 2 enabled non-admin sandbox accounts exist in `Users`, but all 11,072 unredacted entries are 20 dead Nov 21–28 QR tokens (max 30-min idle TTL, 44.4h+ gaps), redaction has been live since Nov 30, and zero PINs/keys are exposed.
- Severity: High
- Status: CONFIRMED
- Evidence:
  - `icacls d:\inventory\logs` and `icacls d:\inventory\logs\wims.log` show inherited `NT AUTHORITY\Authenticated Users:(I)(M)` and `BUILTIN\Users:(I)(RX)`. By contrast, `d:\inventory\.env` and `d:\inventory\data` restrict access to `BUILTIN\Administrators`, `NT AUTHORITY\SYSTEM`, and `DESKTOP-0UN2H9U\Ron`.
  - Count-only scan of `d:\inventory\logs\wims.log` (4,766,675 B, 36,756 lines): **11,072** lines match `/sessions/[A-Za-z0-9_\-]{8,}` (4,843 `/api/v1/unit-setup/sessions/` and 6,229 `/api/v1/label-scan/sessions/`), recorded between `2026-11-21T10:27:00-0800` and `2026-11-28T09:47:39-0800`. Redaction (`app/core/logging_config.py:13-17`, `redact_log_path`) took effect on later entries (74 redacted lines from `2026-11-30T06:09:25-0800` to `2026-12-27T08:28:37-0800`; 0 unredacted on `2026-12-27`).
  - Also contains 1,607 `"client_ip":"testclient"` test-pollution lines, 56 `auth_login_failed` events, and 212 `auth_login_success` events. No PINs, `token=`, `key=`, or auth headers were detected.
- Impact: Any non-admin local user account on the Windows host can read historical session URLs, client IPs, login times, and API paths, and can **modify or delete** the security audit log (`Authenticated Users:(M)`). Historical QR tokens are 30-min TTL and likely expired (unless kept alive via SEC-05), so live hijacking risk from those historical rows is low, but log confidentiality and integrity are broken.
- Confidence: High
- Recommended fix: Disable inheritance on `d:\inventory\logs` and restrict its NTFS ACL to `Administrators`, `SYSTEM`, and the owner (matching `data\` and `.env`). Rotate/purge the pre-2026-11-30 `wims.log` entries containing unredacted tokens. Fix `tests/conftest.py` to redirect `wims.security` away from the production log file.
- Effort: S

#### SEC-05 — QR capability sessions allow indefinite sliding TTL extension and unbounded `capture_sessions` uploads
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/02-security-privacy.md](phase2/02-security-privacy.md) · **Challenge:** **UPHELD** ([challenge-B.md](phase3/challenge-B.md))
- **Challenge note:** Unbounded sliding TTL (`unit-setup`, `label-scan`) and zero per-session photo cap on `capture_sessions` (52/52 PNGs accepted) reproduced. Nuances: prod sets `MAX_TOTAL_UPLOADS_MB` to 20 GB (not `0`), re-encoding shrinks per-photo bytes, and leftover `auth_sessions` row after completion is hygiene-only (server returns `401`).
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - `app/services/unit_setup_service.py:293` (`connect_phone`) and `:478` (`update_progress`), and `app/services/label_scan_service.py:988` (`process_upload`) all reset `rec.expires_at = now + 1800` on each request with no absolute maximum lifetime. Live check: `exp1=1799s`, sleep `2.1s`, `PATCH /progress` → `exp2=1799s`.
  - `app/services/capture_session_service.py:187-215` (`process_upload`) appends photos to `photos_json` with no per-session photo count cap. At `upload` rate limit (180/min) × 15 MB max image size, one leaked token can upload up to ~2.7 GB/min until `MAX_TOTAL_UPLOADS_MB` (default `0` = unlimited in `app/core/config.py:114`).
  - `app/api/unit_setup.py:114-127` (`connect_unit_setup_phone`) inserts a new `auth_sessions` row and issues a new cookie on every `/connect` call; completing the session (`api/unit_setup.py:152-156`) only explicitly revokes the cookie attached to that request (though DB state checks in `unit_setup_service.py:505` do block other cookies for the completed token).
- Impact: A leaked or forgotten QR link can stay valid indefinitely via periodic pings and can fill disk space quickly when `MAX_TOTAL_UPLOADS_MB` is unset/large.
- Confidence: High
- Recommended fix: Add a fixed `max_expires_at` (e.g., 2 hours from creation) that sliding refreshes cannot exceed; cap `capture_sessions` photo count (e.g., 50 photos/session); set a non-zero default `MAX_TOTAL_UPLOADS_MB`; revoke all `unit_setup` `auth_sessions` rows for the token when completed.
- Effort: S

#### TEST-01 — No legacy-schema upgrade tests for migrations v1→v13
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/07-tests.md](phase2/07-tests.md) · **Challenge:** **DOWNGRADED** ([challenge-B.md](phase3/challenge-B.md)) (originally High)
- **Challenge note:** Confirmed zero tests seed a legacy v1–v12 schema with rows (all 6 migration tests run on empty DBs where `create_all()` creates v13). Downgraded because prod is already at v13 and has backups; risk is mainly to future v14+ migrations.
- Severity: High
- Status: CONFIRMED
- Evidence: Every migration test (`tests/test_architecture_and_security.py:24`, `tests/test_label_scan.py:53`, `tests/test_phase3_performance.py:36`, `tests/test_room_placement_and_boxes.py:167`, `tests/test_final_hardening.py:37`, `tests/test_pr4_perf_and_backups.py:59`) calls `run_migrations()` on an empty database, where `_migration_001_initial_schema` (`app/db/migrations.py:18`) executes `Base.metadata.create_all(bind=conn)` and creates all v13 tables/columns immediately. In `coverage_report.txt`, `app/db/migrations.py` misses lines `25, 27, 52, 65, 74, 83-98, 109, 112, 119, 170, 175` (all `ALTER TABLE` branches, the entire `_migration_004_location_photos` data backfill, and the duplicate-coordinate guard in v7), plus `268-277` (cross-process `.migrate.lock` contention/stale-lock recovery) and `291-292` (PostgreSQL lock).
- Impact: For the single-household live database (`data/inventory.db` + ~1,180 photos), an upgrade regression in a future or legacy migration could fail startup or drop/unmap photo references without tests catching it.
- Confidence: High
- Recommended fix: Add parameterized upgrade tests that seed synthetic v1, v3, v6, v10, and v11 SQLite schemas with rows (including legacy `container_photo`/`context_photo` values and duplicate grid coordinates), run `run_migrations()`, and assert row preservation, backfilled `location_photos`, and v13 indexes/constraints. Add a stale `.migrate.lock` recovery test.
- Effort: M

#### TEST-02 — Bare `pytest` pollutes production `logs/wims.log` via unswapped `wims.security` handler (O1 confirmed)
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/07-tests.md](phase2/07-tests.md) · **Challenge:** Not challenged (non-serious)
- Severity: Medium
- Status: CONFIRMED
- Evidence: `app/core/logging_config.py:89` executes `logger = configure_logging()` at module import time—before `tests/conftest.py:40` (`setup_test_directories`) sets `settings.LOG_DIR` to a temp dir. `configure_logging()` (`app/core/logging_config.py:66-85`) attaches the production `RotatingFileHandler` (`d:\inventory\logs\wims.log`) to both `wims` and `wims.security`. When `setup_test_directories` re-calls `configure_logging()`, lines `31-48` swap the handler **only on `wims`**, leaving `wims.security` pointing at the real file; teardown (`tests/conftest.py:81-87`) also only removes `RotatingFileHandler` from `wims`. Production `d:\inventory\logs\wims.log` contains `1,607` `"client_ip":"testclient"` lines (`122` on `2026-12-27`). Running via `pytest_isolated.py` (which overrides `settings.LOG_DIR` pre-import) captured **all `132` lines** (`122` `"client_ip":"testclient"` + `10` events such as `backup_created`) in `iso1\logs\wims.log`, all from `wims.security`, while leaving production `wims.log` unchanged.
- Impact: Any contributor running `pytest -v` (per `AGENTS.md` and CI) writes fake `auth_unauthorized`, `backup_created`, and rate-limit events into the live audit log, accelerating log rotation and obscuring real tailnet/household incidents.
- Confidence: High
- Recommended fix: Update `configure_logging()` (`app/core/logging_config.py:31-48`) to swap the `RotatingFileHandler` on `wims.security` (and any external logger sharing the old handler), stop running `configure_logging()` unconditionally at import time (or guard it cleanly), and set `LOG_DIR` in `tests/conftest.py` (or `pytest_env`) before importing `app`. Also clean up `wims.security` handlers in `conftest.py` teardown.
- Effort: S

#### TEST-03 — No real-browser E2E tests; 8/37 JS modules not directly executed in Node
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/07-tests.md](phase2/07-tests.md) · **Challenge:** Not challenged (non-serious)
- Severity: Medium
- Status: CONFIRMED
- Evidence: Zero Playwright/Puppeteer/Selenium tests exist in `tests/`. Frontend behavioral tests run `subprocess.run([node_exe, "--input-type=module", "-e", ...])` against hand-rolled `makeEl` DOM stubs. Of 37 modules under `app/static/js/`, **29** are directly imported in Node test scripts and **8** are not: `capture-page.js`, `document-studio.js`, `icons.js`, `label-capture-page.js`, `mobile-unit-setup.js`, `photo-compress.js` (0 references anywhere in `tests/*.py`), `theme-init.js`, and `unit-setup-wizard.js`. Additionally, several assertions in `test_pr5a_frontend_logic.py` (e.g., lines `230`, `400`, `484`), `test_pr5b_accessibility.py` (lines `73`, `126`, `140`, `155`, `337`), `test_phase4_accessibility.py`, `test_phase7_ux.py`, and `test_regression.py` are regex/string source-greps rather than behavioral checks. `tests/test_regression.py:281-286` contains a vacuously passing check: it asserts all inline `on*=` HTML handlers are on `window`, which always passes because inline handlers were removed (empty set).
- Impact: Regressions in real DOM events, CSS layout/overflow, focus trapping, camera/file-picker handoffs, service-worker behavior, and the standalone mobile/document modules (`photo-compress.js`, `mobile-unit-setup.js`, `document-studio.js`, `capture-page.js`, `label-capture-page.js`) can pass the entire suite undetected.
- Confidence: High
- Recommended fix: Add a focused Playwright smoke suite (desktop + mobile viewport) covering J1, J2, J3, J4/J5 handoff, J9 Document Studio, and J12 PIN unlock against a scratch instance. Add direct Node tests for `photo-compress.js` and the non-imported mobile/document modules; remove/update the vacuous inline-handler check in `test_regression.py:281-286`.
- Effort: L

#### TEST-04 — CI installs unpinned `requirements.txt`, skips lockfile/`mypy`/Node setup, and drifts from `pyproject.toml` (O2 confirmed)
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/07-tests.md](phase2/07-tests.md) · **Challenge:** Not challenged (non-serious)
- Severity: Medium
- Status: CONFIRMED
- Evidence: `.github/workflows/ci.yml:19-27` installs unbounded `requirements.txt` (18 packages), runs `ruff check app run.py`, `pytest -v`, and `pip-audit -r requirements.txt`. It does not install or audit `requirements.lock` (50 pinned packages), does not run `mypy` (configured in `pyproject.toml:44-51`), and has no `actions/setup-node` step (30+ Node-based tests depend implicitly on whatever Node version `ubuntu-latest` ships, silently `pytest.skip`ping if missing). `pyproject.toml` declares `sqlalchemy>=2.0.30,<2.1.0` and `pillow>=10.4.0,<12.0.0`, while `requirements.lock` and `.venv` contain `SQLAlchemy==2.1.8` and `pillow==13.0.0`. `ruff` and `mypy` are not installed in `.venv`.
- Impact: CI can test different major library versions than production (and silently skip all Node behavioral checks if Node disappears or changes major), reducing confidence in CI green builds.
- Confidence: High
- Recommended fix: Install and audit `requirements.lock` in `.github/workflows/ci.yml`, reconcile `pyproject.toml` upper bounds with tested/locked majors, add `actions/setup-node` with a pinned Node LTS, and add a `mypy` job.
- Effort: S

#### TEST-05 — Operational runtime paths untested (`_auto_backup_loop`, restore-and-boot, `get_db`, `tls.py`, `run.py`)
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/07-tests.md](phase2/07-tests.md) · **Challenge:** Not challenged (non-serious)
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

#### TEST-06 — Lower coverage in scanner, bundle, vision, label-scan OCR, and scanned-PDF services (54%–83%)
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/07-tests.md](phase2/07-tests.md) · **Challenge:** Not challenged (non-serious)
- Severity: Medium
- Status: CONFIRMED
- Evidence: Per `coverage_report.txt`, the largest service modules account for most missed statements: `scanner_service.py` (54.2%, 49 miss), `item_bundle_service.py` (73.7%, 106 miss — Gemini/OpenAI paths `263-296`), `vision_service.py` (75.0%, 152 miss — PDF Ollama error branches `1099-1132`), `label_scan_service.py` (76.2%, 228 miss — `_run_rapidocr_on_crop` `253-288`, `_run_rapidocr_tiled` `300-363`, batch fallbacks `1309-1336`), `image_lookup_service.py` (81.1%, 79 miss), `photo_service.py` (81.9%, 113 miss), and `document_workflow_service.py` (83.2%, 53 miss — scanned-PDF typesetting `247-285`). Note: `scanner_service.py` is low immediate risk in production since `SCANNER_ENABLED=false`.
- Impact: Error handling and fallback branches (provider HTTP errors, malformed OCR outputs, corrupt scanned PDFs) are the least tested parts of the codebase and most likely to fail when external services or edge inputs misbehave.
- Confidence: High
- Recommended fix: Add mocked tests for `_run_rapidocr_on_crop`/`_run_rapidocr_tiled`, `vision_service` PDF Ollama HTTP errors, `item_bundle_service` cloud-provider failures, and `document_workflow_service` scanned-PDF typesetting (`enhance_first=True` and `False`).
- Effort: M

#### UX-04 — Status pills in `capture.html` and `label-capture.html` fail WCAG AA contrast (WCAG 1.4.3)
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/06-usability-a11y.md](phase2/06-usability-a11y.md) · **Challenge:** Not challenged (non-serious)
- Severity: Medium
- Status: CONFIRMED
- Evidence: Computed contrast ratios against the card background blended with pill `rgba()` fill:
  - `d:\inventory\app\static\capture.html:122-130`:
    - Light success pill (`#22c55e` on `#e0f7e8`): **2.02:1** (FAIL < 4.5:1)
    - Light danger pill (`#ef4444` on `#fde5e5`): **3.14:1** (FAIL < 4.5:1)
    - Dark danger pill (`#ef4444` on `#362228`): **3.94:1** (FAIL < 4.5:1)
  - `d:\inventory\app\static\label-capture.html:178-190`:
    - Light success pill (`#10b981` on `#d9f4eb`): **2.19:1** (FAIL < 4.5:1)
    - Light accent pill (`#0ea5e9` on `#d8f1fb`): **2.36:1** (FAIL < 4.5:1)
    - Light danger pill (`#ef4444` on `#fce1e1`): **3.05:1** (FAIL < 4.5:1)
    - Dark danger pill (`#ef4444` on `#3a2228`): **3.88:1** (FAIL < 4.5:1)
  - Note: `tests/test_pr5b_accessibility.py` checks `app.css` and `unit-setup.css` tokens only (all verified ≥4.84:1), missing both phone capture pages.
- Impact: Upload confirmation, info, and error messages on phone handoff pages (J4/J6) are difficult to read, especially outdoors or in bright light mode.
- Confidence: High
- Recommended fix: Reuse the accessible semantic token palette already passing in `app.css`/`unit-setup.css` (e.g., light: `#047857` success, `#0369a1` accent, `#b91c1c` danger; dark: `#f87171` danger), and extend `test_pr5b_accessibility.py` to cover `capture.html` and `label-capture.html`.
- Effort: S (≤½ day)

#### UX-05 — Interactive controls smaller than 24×24 CSS px (WCAG 2.5.8)
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/06-usability-a11y.md](phase2/06-usability-a11y.md) · **Challenge:** Not challenged (non-serious)
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - `d:\inventory\app\static\css\app.css:4961`: `.gd-break-btn` (Grid Designer row divider toggle) is `width: 16px; height: 16px;`.
  - `d:\inventory\app\static\css\app.css:5187`: `.cgrid-quick-btn` (grid slot rename / quick-add buttons, exposed on touch via `@media (hover: none)`) is `width: 20px; height: 20px;`.
  - `d:\inventory\app\static\css\app.css:7998`: `.drawer-compact-slide-del` (delete slide button) is `width: 18px; height: 18px;`.
  - `d:\inventory\app\static\css\app.css:12442`: `.doc-crop-handle` is `width: 14px; height: 14px;`; `.doc-crop-edge.n/.s` is `28px × 10px` and `.w/.e` is `10px × 28px`.
- Impact: Users with tremors, limited dexterity, or using touch screens on phones/tablets frequently miss or mis-tap these targets (especially destructive delete on compact drawer slides).
- Confidence: High (exact CSS rules; runtime spacing offset for 2.5.8 exception could not be measured without browser)
- Recommended fix: Enlarge visual boxes or add transparent `::before` hit-area expansion so every control meets ≥24×24 CSS px (≥32–44px on touch viewports).
- Effort: S (≤½ day)

#### UX-06 — `label-capture.html` lacks `prefers-reduced-motion` and `:focus-visible` rules (WCAG 2.3.3, 2.4.7)
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/06-usability-a11y.md](phase2/06-usability-a11y.md) · **Challenge:** Not challenged (non-serious)
- Severity: Medium
- Status: CONFIRMED
- Evidence: CSS scan of `d:\inventory\app\static\label-capture.html` returned `prefers-reduced-motion=0` and `:focus-visible=0` (only `label:focus-within` exists at lines 203-206). By contrast, `capture.html` includes both `:focus-visible` and `@media (prefers-reduced-motion: reduce)`.
- Impact: Standalone auto-label phone capture page lacks consistent focus ring styling and reduced-motion safeguards.
- Confidence: High
- Recommended fix: Copy the `:focus-visible` and `@media (prefers-reduced-motion: reduce)` blocks from `capture.html:188-200` into `label-capture.html` (and add `:focus-visible` to `setup.html` inline defaults if any element isn't covered by `unit-setup.css`).
- Effort: S (≤½ day)

#### UX-07 — Pointer-drag-only crop, split compare, pan, and quad handles in Document Studio (WCAG 2.5.7, 2.1.1)
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/06-usability-a11y.md](phase2/06-usability-a11y.md) · **Challenge:** Not challenged (non-serious)
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - `d:\inventory\app\static\js\document-studio.js:875-929`: `#doc-camera-crop-box` move/resize uses `pointerdown`/`pointermove`/`pointerup` only, with no keyboard handlers or button/numeric inputs.
  - `d:\inventory\app\static\js\document-studio.js:1345-1407`: canvas `split` compare divider, `pan`, and `quad-0`..`quad-3` corner drags use pointer drag only. (Compare with `photo-editor.js:97`, which offers a "Click 4 Corners" non-drag option for quad mode.)
- Impact: Keyboard-only and switch/pointer-challenged users cannot adjust Document Studio crop areas, compare slider, pan, or perspective corners in J9.
- Confidence: High
- Recommended fix: Add a "Click 4 Corners" mode matching `photo-editor.js`, arrow-key/Shift+arrow movement on focusable crop handles, and range/number controls for split compare ratio.
- Effort: M (≤2 days)

#### UX-08 — Invalid `role="tablist"` pagination in Home view and incomplete arrow-key nav on menus/tabs (WCAG 4.1.2, 2.1.1)
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/06-usability-a11y.md](phase2/06-usability-a11y.md) · **Challenge:** Not challenged (non-serious)
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - `d:\inventory\app\static\js\home-view.js:420-430`: `<div class="home-page-dots" role="tablist" aria-label="More rooms">` wraps plain `<button class="page-dot-btn">` buttons with no `role="tab"`, no `aria-selected`, no `aria-controls`, no `tabpanel`, and no `aria-current="page"`.
  - `d:\inventory\app\static\js\document-studio.js:1176-1212`: `role="tablist"` tabs update `aria-selected` correctly, but `Select-String` found no `ArrowLeft`/`ArrowRight` keyboard handler.
  - `d:\inventory\app\static\js\unit-view.js:353-376`: `handleUnitMoreKeydown` handles `ArrowDown`/`ArrowUp`/`Home`/`End`/`Tab` for `#unit-more-menu`, whereas the other `role="menu"` popups (`drawer-view.js:1347, 1513, 1686, 1900` and `item-detail-view.js:958`) do not share that keyboard handler.
- Impact: Screen readers announce misleading tab semantics on room pagination and inconsistent keyboard behavior across menus and Document Studio tabs.
- Confidence: High
- Recommended fix: Change `.home-page-dots` to `<nav aria-label="Spaces pages">` with `aria-current="page"` on the active button; extract `handleUnitMoreKeydown` into `a11y.js` / `views-shared.js` for all `role="menu"` dropdowns; add Left/Right arrow navigation to Document Studio tablists.
- Effort: S (≤½ day)

#### UX-09 — Missing `<h1>` / skipped heading levels on desktop Home and Catalog views (WCAG 1.3.1)
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/06-usability-a11y.md](phase2/06-usability-a11y.md) · **Challenge:** Not challenged (non-serious)
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - `Select-String "<h1\b"` across all JS views found `<h1>` in `drawer-view.js:1822`, `item-detail-view.js:1153`, `unit-view.js:116, 650`, `mobile-views.js` (6 views), and `mobile-unit-setup.js` (5 views) — **none in `home-view.js` or `catalog-view.js`**.
  - `home-view.js:390-580` starts at `<h2>` ("Needs a home", "Your spaces", room tile names).
  - `catalog-view.js:139-213` starts at `<h3>` ("No items added yet") / `<h4>` (item card names), skipping both `<h1>` and `<h2>`.
- Impact: Screen-reader users navigating by heading level lose the primary page landmark title on the two most frequently visited desktop views (J1).
- Confidence: High
- Recommended fix: Render a visible (or clean `.sr-only` on Home if layout forbids a visible heading) `<h1>` in both `home-view.js` and `catalog-view.js`, and keep card titles one level below their section heading.
- Effort: S (≤½ day)

#### UX-10 — Modals lack `autofocus` (focus lands on `×` close) and nested modal close jumps to `focusables[0]` (WCAG 2.4.3)
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/06-usability-a11y.md](phase2/06-usability-a11y.md) · **Challenge:** Not challenged (non-serious)
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - `Select-String "autofocus" d:\inventory\app\static\index.html` returned **0 matches**.
  - `d:\inventory\app\static\js\a11y.js:80-90`: without `[autofocus]`, `activateDialogFocus()` focuses `focusables[0]`, which in every modal card is the top-right `.modal-close-btn` (`×`) rather than the first input (e.g., `#item-name`) or the safe `Cancel` button on destructive confirmations (`#app-confirm-cancel-btn`, `index.html:1498`).
  - `d:\inventory\app\static\js\a11y.js:105-115`: when closing a nested modal (e.g., `#app-confirm-modal` or `#unsaved-confirm-modal` opened from inside another modal), `deactivateDialogFocus()` focuses `focusables[0]` of the underlying dialog instead of restoring focus to `removed.opener`.
- Impact: Slows keyboard workflows on add/edit forms, places initial focus on an icon close button instead of Cancel on destructive confirms (J10), and drops keyboard users back to the top of parent modals after dismissing a child prompt.
- Confidence: High
- Recommended fix: Add `autofocus` to the primary safe focus target on each modal (first input in form modals, `Cancel` in `#app-confirm-modal`, `Keep editing` in `#unsaved-confirm-modal`), and in `a11y.js:105-115` restore focus to `removed.opener` whenever it is still connected inside `topDialog`.
- Effort: S (≤½ day)

#### UX-11 — Error toasts auto-dismiss after 7s with no pause on hover or focus (WCAG 2.2.1)
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/06-usability-a11y.md](phase2/06-usability-a11y.md) · **Challenge:** Not challenged (non-serious)
- Severity: Medium
- Status: CONFIRMED
- Evidence: `d:\inventory\app\static\js\dom.js:101-106`: `const durationMs = type === 'error' ? 7000 : 3000; timerId = setTimeout(dismiss, durationMs);`. Although PR 5B added a dismiss button (`×`) on error toasts, there is no `mouseenter`/`focusin` timer pause and no option to keep critical errors visible until dismissed.
- Impact: Users reading longer API/validation/AI-disabled error messages (or tabbing to the dismiss button with a keyboard/screen reader) can have the alert disappear before they finish reading or interacting with it.
- Confidence: High
- Recommended fix: Pause the dismissal timer on `pointerenter`/`focusin` (and resume on leave), or omit auto-dismiss entirely for `type === 'error'` toasts now that a close button exists.
- Effort: S (≤½ day)

### Low (38)

#### DI-06 — Service-layer `db.commit()` calls break transaction boundaries and cause partial commits
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/01-data-integrity.md](phase2/01-data-integrity.md) · **Challenge:** **DOWNGRADED** ([challenge-A.md](phase3/challenge-A.md)) (originally Medium)
- **Challenge note:** Reproduced caller-session commit leak (`CHAL-Uncommitted` persisted after rollback). Downgraded: no current route composes two committing services, and `analyze-photo` keeping photos on AI failure is arguably desirable UX.
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - All 11 `db.commit()` calls in `app/services/*.py`:
    1. [auth_session_service.py:232](file:///d:/inventory/app/services/auth_session_service.py#L232) (`register_user_locked`)
    2. [label_scan_service.py:1456](file:///d:/inventory/app/services/label_scan_service.py#L1456) (`apply_labels`)
    3. [location_service.py:282](file:///d:/inventory/app/services/location_service.py#L282) (`create` with `parent_id` + grid coords)
    4. [location_service.py:374](file:///d:/inventory/app/services/location_service.py#L374) (`update` when reparenting)
    5. [location_service.py:380](file:///d:/inventory/app/services/location_service.py#L380) (`update` when modifying grid)
    6. [location_service.py:496](file:///d:/inventory/app/services/location_service.py#L496) (`delete`)
    7. [location_service.py:640](file:///d:/inventory/app/services/location_service.py#L640) (`ensure_grid_slot` when created)
    8. [location_service.py:733](file:///d:/inventory/app/services/location_service.py#L733) (`save_grid_layout`)
    9. [location_service.py:946](file:///d:/inventory/app/services/location_service.py#L946) (`move_grid_slot`)
    10. [location_service.py:1221](file:///d:/inventory/app/services/location_service.py#L1221) (`_prepare_drawer_photos_for_analysis` when `file` uploaded)
    11. [unit_setup_service.py:456](file:///d:/inventory/app/services/unit_setup_service.py#L456) (`_create_unit_reserved`; also calls `db.rollback()` at lines 340, 345)
  - Repro 1 (`di_migrations_and_tx_tests.py` M5): calling `location_service.create()` with grid coords inside a caller's uncommitted session committed an unrelated pending `Item` so the caller's subsequent `db.rollback()` could not undo it (`UNCOMMITTED_CALLER_ITEM_PERSISTED_AFTER_ROLLBACK: [('SYNTH UncommittedCallerItem',)]`).
  - Repro 2 (`di_live_tests.py` §4): `POST /api/v1/locations/{id}/analyze-photo` with a file upload committed the `LocationPhoto` before calling vision AI; when AI fell back (`status="fallback"`, Ollama disabled), `PHOTOS_BEFORE: 0 PHOTOS_AFTER: 1` (photo persisted permanently despite analysis failing). Note: this may be intentional UX to preserve the snapped photo, but is undocumented as a partial commit if an HTTP error occurs mid-analysis.
  - Note: currently only `app/api/locations.py` invokes the committing `location_service.*` methods directly, limiting immediate cross-service leakage.
- Impact: Any future composite service/endpoint calling these methods cannot compose them atomically; `db.expire_all()` + `db.commit()` inside locks silently commits unrelated pending writes.
- Confidence: High
- Recommended fix: Move lock acquisition + transaction ownership (`session_scope` / explicit commit) to the API/unit-of-work boundary, or pass an explicit `commit: bool = False` / separate `_locked` methods using `db.flush()` only. Document whether `analyze-photo` intentionally retains uploaded photos on AI failure.
- Effort: M

#### DI-07 — Process-local locks and anchor-only unique index allow overlapping grid slots across processes
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/01-data-integrity.md](phase2/01-data-integrity.md) · **Challenge:** **DOWNGRADED** ([challenge-A.md](phase3/challenge-A.md)) (originally Medium)
- **Challenge note:** Reproduced overlapping slots across 2 processes (`(1,1,2x2)` + `(2,2,1x1)`). Downgraded: current deployment is single-process on Windows (Phase 1 A5); single-process locks serialize properly.
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - [location_service.py](file:///d:/inventory/app/services/location_service.py#L32-L33) (`_GRID_SLOT_LOCK`, `_REPARENT_LOCK`), [unit_setup_service.py](file:///d:/inventory/app/services/unit_setup_service.py#L44) (`_UNIT_CREATE_LOCK`), and [auth_session_service.py](file:///d:/inventory/app/services/auth_session_service.py#L16-L17) (`_REGISTER_LOCK`, `_REVOCATION_LOCK`) are process-local `threading.Lock`/`RLock` instances.
  - [migrations.py](file:///d:/inventory/app/db/migrations.py#L130-L137): `uq_locations_parent_grid_pos` only enforces uniqueness on `(parent_id, grid_row, grid_col)` (top-left anchor cell), not spanned occupancy.
  - Two-process repro (`di_extra_tests.py` X1): two subprocesses simultaneously calling `location_service.ensure_grid_slot` for `(1,1) span 2x2` and `(2,2) span 1x1` on the same container both succeeded (`CREATED=True`) and persisted overlapping slots:
    `DB_SLOTS_AFTER_XPROC: [(2, 'SYNTH ProcA', 1, 1, 2, 2), (3, 'SYNTH ProcB', 2, 2, 1, 1)]`.
  - Positive contrast: inside a **single** process on port `8771`, 8 concurrent `ensure_grid_slot` calls on the same cell produced 1× `201`, 7× `200`, 1 unique slot ID; 8 overlapping-span calls returned 1× `201`, 7× `200`, 1 slot ID; 8 interleaved `move`/`save` calls all returned `200`.
- Impact: Low in the current single-process deployment, **high** if WIMS is ever run with multiple workers, behind gunicorn, or alongside a concurrent CLI/script mutating the same SQLite DB.
- Confidence: High
- Recommended fix: On SQLite, issue `BEGIN IMMEDIATE` inside grid/reparent write transactions (so `busy_timeout=5000` serializes writers across processes); on PostgreSQL, use `pg_advisory_xact_lock` or `SELECT ... FOR UPDATE` on the parent container row. Document single-process requirement until fixed.
- Effort: M

#### DI-08 — Migration v7 silently skips creating `uq_locations_parent_grid_pos` if legacy duplicates exist
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/01-data-integrity.md](phase2/01-data-integrity.md) · **Challenge:** **DOWNGRADED** ([challenge-A.md](phase3/challenge-A.md)) (originally Medium)
- **Challenge note:** Reproduced silent skip (`uq_locations_parent_grid_pos` absent at v13, no warning). Downgraded: requires pre-v7 duplicate coords and single-process lock prevents new runtime dupes.
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - [migrations.py](file:///d:/inventory/app/db/migrations.py#L119-L137): if duplicate `(parent_id, grid_row, grid_col)` rows exist when v7 runs, it skips `CREATE UNIQUE INDEX` with no log warning and still records version `7` in `schema_migrations`.
  - Repro (`di_migrations_and_tx_tests.py` M2): created a v6 DB with two drawers at `(1, 1)`, ran `run_migrations` → `VER=13 UQ_WITH_DUPS=None`. Deleted the duplicate and re-ran `run_migrations` → `VER_RERUN=13 UQ_AFTER_CLEANUP_AND_RERUN=None`.
- Impact: Any upgraded legacy DB with even one duplicate slot permanently loses the DB-level uniqueness safeguard with no operator visibility.
- Confidence: High
- Recommended fix: Log a `WARNING` (listing conflicting `parent_id, grid_row, grid_col` tuples) when skipped, and expose index presence in `/api/v1/health` or a startup self-check so the index can be created once duplicates are resolved.
- Effort: S

#### DI-10 — Session tables lack foreign keys to `locations`, leaving dangling IDs after deletion
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/01-data-integrity.md](phase2/01-data-integrity.md) · **Challenge:** Not challenged (non-serious)
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - [session.py](file:///d:/inventory/app/models/session.py#L41) (`capture_sessions.location_id`), [session.py:52,55](file:///d:/inventory/app/models/session.py#L52-L55) (`unit_setup_sessions.room_id`, `unit_id`), [session.py:65](file:///d:/inventory/app/models/session.py#L65) (`label_scan_sessions.container_id`) declare no `ForeignKey` (`PRAGMA foreign_key_list` confirmed `fks=0` on all three tables).
  - Live repro (`di_live_tests.py` §2): after deleting the target locations, `capture_sessions` retained `location_id=317` and `label_scan_sessions` retained `container_id=322`.
- Impact: Short-lived (TTL-pruned) handoff sessions remain referencing deleted location IDs; endpoints handle missing locations gracefully on read/upload, so impact is minor cleanup/integrity drift.
- Confidence: High
- Recommended fix: Add nullable `ForeignKey("locations.id", ondelete="SET NULL")` on `capture_sessions.location_id` and `unit_setup_sessions.{room_id,unit_id}`, and `ondelete="CASCADE"` on `label_scan_sessions.container_id` (plus migration).
- Effort: S

#### DI-11 — SQLite drops non-UTC timezone offsets on write and mixes ISO `+00:00` with space-separated naive timestamps
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/01-data-integrity.md](phase2/01-data-integrity.md) · **Challenge:** Not challenged (non-serious)
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - [migrations.py:83](file:///d:/inventory/app/db/migrations.py#L83): `_migration_004_location_photos` inserts `datetime.now(timezone.utc).isoformat()` (uses `T` and `+00:00`), and leaves `thumbnail_path=None` even if a matching `_thumb.webp` exists. Meanwhile SQLAlchemy writes space-separated naive UTC (`'2026-12-27 18:13:53.596472'`).
  - Repro (`di_migrations_and_tx_tests.py` M6):
    - In SQLite string comparison, `'T'` (ASCII 84) > `' '` (ASCII 32), so `'2026-12-27T10:00:00+00:00'` sorted **before** `'2026-12-27 12:00:00.000000'` in `list_page(last_seen_desc)`.
    - Storing an aware `+05:30` datetime (`15:30+05:30` = `10:00Z`) via SQLAlchemy on SQLite wrote raw `'2026-12-27 15:30:00.000000'` (silently dropping the offset without converting to UTC), which [common.py:10-14](file:///d:/inventory/app/schemas/common.py#L10-L14) (`_as_utc`) then labels as UTC.
  - Note: live API writes currently pass `datetime.now(timezone.utc)` (`API_RETURNED_TZ: 2026-12-27T18:13:53.596472Z`, raw `'2026-12-27 18:13:53.596472'`), so this is not actively triggered via current JSON endpoints.
- Impact: Latent ordering/timezone bug if any future import, migration, or script inserts offset-aware datetimes or ISO `T` strings into timestamp columns used by cursor pagination.
- Confidence: High
- Recommended fix: Add a SQLAlchemy `TypeDecorator` (`UTCDateTimeType`) that normalizes any aware datetime to UTC and stores a single canonical format on SQLite (matching SQLAlchemy's space-separated naive UTC format), and normalize `_migration_004_location_photos`'s timestamp format.
- Effort: S

#### DI-12 — No DB-level `CHECK` constraints, plus minor API validation gaps
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/01-data-integrity.md](phase2/01-data-integrity.md) · **Challenge:** Not challenged (non-serious)
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - Live `sqlite_master` check (`di_live_tests.py` §1): `has_CHECK=False` across all 11 tables.
  - Repro (`di_migrations_and_tx_tests.py` M4): direct SQL accepted `items.quantity=-999`, `items.status='totally_invalid_status'`, `locations.grid_rows=-5`, and overlapping spans.
  - Live API checks:
    - `POST /api/v1/locations` with `parent_id=null, grid_row=1` (missing `grid_col`) returned `201` because [location_service.py:241-244](file:///d:/inventory/app/services/location_service.py#L241-L244) only validates paired coords when `parent is not None`.
    - `PUT /api/v1/locations/{id}/grid` with a `slot.id` belonging to a *different* container ([location_service.py:792](file:///d:/inventory/app/services/location_service.py#L792)) silently ignored the foreign ID and created a brand-new slot (`FOREIGN_SLOT_ID_SENT: 337` → created `338`).
  - Positive API validation checks: `label` len 41 → `422`, bad `location_type` → `422`, `quantity=-1` → `422`, bad `status` → `422`, whitespace `name` → `422`, `parent_id=self` → `400`, child `grid_row` without `grid_col` → `400`.
- Impact: Any manual SQL repair or future internal writer bypassing Pydantic can persist invalid enum/negative values; API callers passing a wrong-container `slot.id` silently duplicate slots instead of getting `400`/`404`.
- Confidence: High
- Recommended fix: Add `CheckConstraint`s for `quantity >= 0`, `status`, `location_type`, `grid_rows`/`grid_cols`/`grid_row`/`grid_col`/`grid_row_span`/`grid_col_span >= 1` (via SQLite batch table migration); validate paired `grid_row`/`grid_col` in `LocationBase` schema regardless of `parent_id`; reject foreign `slot.id` in `save_grid_layout` with `400`/`404`.
- Effort: S–M

#### DOC-07 — `AGENTS.md` has stale counts, missing files, and binding rules contradicting Tailscale hardening
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/08-documentation.md](phase2/08-documentation.md) · **Challenge:** Not challenged (non-serious)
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

#### DOC-08 — `CODE_AUDIT.md`, `SECURITY_PUBLIC_LAUNCH.md`, and `TODO.md` contain inaccurate or drifted claims
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/08-documentation.md](phase2/08-documentation.md) · **Challenge:** Not challenged (non-serious)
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

#### DOC-09 — `README.md` omits newer config options, Linux/macOS commands, and default `HTTPS_ENABLED=true`; `inventory.ps1` hardcodes port `8000`
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/08-documentation.md](phase2/08-documentation.md) · **Challenge:** Not challenged (non-serious)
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

#### DOC-10 — `run.py` startup banner prints LAN IP URLs even when bound strictly to `127.0.0.1`
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/08-documentation.md](phase2/08-documentation.md) · **Challenge:** Not challenged (non-serious)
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

#### ARCH-07 — Cross-module private (`_*`) imports and duplicated small Python helpers
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/09-modularity-architecture.md](phase2/09-modularity-architecture.md) · **Challenge:** Not challenged (non-serious)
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

#### ARCH-08 — Duplicated companion JS utilities, raw `fetch()` calls, and parallel mobile/desktop view code
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/09-modularity-architecture.md](phase2/09-modularity-architecture.md) · **Challenge:** Not challenged (non-serious)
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

#### ARCH-09 — `window` namespace pollution (350 globals exposed by `app.js`)
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/09-modularity-architecture.md](phase2/09-modularity-architecture.md) · **Challenge:** Not challenged (non-serious)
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

#### ARCH-10 — Minor dead code across Python, JS, and CSS
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/09-modularity-architecture.md](phase2/09-modularity-architecture.md) · **Challenge:** Not challenged (non-serious)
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

#### PERF-08 — Query/index hygiene: redundant and unused indexes, per-page `COUNT(*)`, missing sort composite indexes
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/04-performance.md](phase2/04-performance.md) · **Challenge:** Not challenged (non-serious)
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

#### PERF-09 — Unnecessary threadpool hops on auth middleware and aggressive polling intervals
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/04-performance.md](phase2/04-performance.md) · **Challenge:** Not challenged (non-serious)
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - [middleware.py](file:///d:/inventory/app/core/middleware.py#L139-L143): calls `await anyio.to_thread.run_sync(resolve_request_identity, ...)` and then a second `await anyio.to_thread.run_sync(lambda: is_request_authorized(...))` on every authenticated request, even though PIN-mode token verification in [security.py](file:///d:/inventory/app/core/security.py#L148-L163) is pure in-memory HMAC (no DB hit unless `_REVOCATION_CACHE_OVERFLOW` is set).
  - Polling intervals observed: `unit-setup-wizard.js:19` (`850ms`), `phone-capture.js:82` (`800ms`), `document-studio.js:1158` (`900ms`), `label-capture-page.js:217` (`1500ms`). `GET /api/v1/unit-setup/sessions/{token}` executes 6 SQL queries every 850ms while the wizard is open.
- Impact: Minor overhead in PIN mode today (~few extra thread-hop microseconds per request and ~1.2 req/s per open QR wizard), noticeable only under concurrency or on low-power hosts. Note: polling stayed fast when idle (`5.94ms` p50) but spiked to `353ms` p95 / `1,681ms` max under 10x concurrent load.
- Confidence: Medium
- Recommended fix: Only dispatch to `to_thread` when accounts mode or `_REVOCATION_CACHE_OVERFLOW` or `unit_setup` scoped DB checks are required; combine the two checks into one helper. Consider backing off QR polling to `1500–2000ms` (or returning `304`/ETag or using SSE later if desired).
- Effort: S

#### REL-07 — `run.py` omits `timeout_graceful_shutdown`
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/05-reliability-ops.md](phase2/05-reliability-ops.md) · **Challenge:** Not challenged (non-serious)
- Severity: Low
- Status: CONFIRMED
- Evidence: `run.py:96-119` creates `uvicorn.Config` / calls `uvicorn.run` without `timeout_graceful_shutdown` (uvicorn defaults to waiting indefinitely). Outbound AI requests have timeouts up to `120.0s` (`app/services/vision_service.py:527,1115`, `app/services/item_bundle_service.py:309`) and `90.0s` (`app/services/label_scan_service.py:480`); frontend batch image lookup allows `300000ms` (`app/static/js/rapid-entry-modal.js:1840`).
- Impact: Stopping the server during a slow Ollama/lookup call or hung client connection can delay exit for minutes or stall until force-killed.
- Confidence: High
- Recommended fix: Pass `timeout_graceful_shutdown=15` to `uvicorn.Config` / `uvicorn.run` in `run.py`.
- Effort: S

#### REL-08 — `/api/v1/health` only probes `UPLOAD_DIR` root and accepts `schema_ver >= 1`; 10s positive cache delays failure detection
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/05-reliability-ops.md](phase2/05-reliability-ops.md) · **Challenge:** Not challenged (non-serious)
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

#### REL-09 — Startup runs migrations and logs "startup complete / clean exit" before port bind fails
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/05-reliability-ops.md](phase2/05-reliability-ops.md) · **Challenge:** Not challenged (non-serious)
- Severity: Low
- Status: CONFIRMED
- Evidence: `test_startup.py` (`port_in_use_8775`) launched `run_isolated.py` while `8775` was bound. Output showed all 13 migrations applied, `WIMS startup complete (schema_version=13, host=127.0.0.1, port=8775)`, then `ERROR: [Errno 10048]`, exit code `3`, and `WIMS shutdown complete (clean exit)`. `inventory.ps1:44` avoids this for normal launches by checking `Get-NetTCPConnection -LocalPort 8000` first.
- Impact: Confusing logs and unnecessary DB initialization when launching `run.py` directly on a busy port.
- Confidence: High
- Recommended fix: Pre-check socket bindability in `run.py` before calling `uvicorn.run`.
- Effort: S

#### REL-10 — `_cross_process_migration_lock` conflates wait timeout with stale-lock eviction
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/05-reliability-ops.md](phase2/05-reliability-ops.md) · **Challenge:** Not challenged (non-serious)
- Severity: Low
- Status: CONFIRMED
- Evidence: `app/db/migrations.py:251-271` uses the same `timeout_seconds` (`60.0`s default) both to wait for lock release and to unlink an existing lock file (`(time.time() - lock_path.stat().st_mtime) > timeout_seconds`), without checking if the PID stored in the lock file is still running. `TEST5` confirmed a fresh lock with `timeout_seconds=1.5` timed out after `1.50s`.
- Impact: A crashed startup leaves up to a 60s startup delay; a legitimate migration >60s could have its lock evicted (SQLite `BEGIN IMMEDIATE` at line 284 still serializes the transaction itself).
- Confidence: High
- Recommended fix: Separate stale-age checks or use an OS advisory lock (`msvcrt.locking` on Windows / `fcntl.flock` on POSIX) which releases automatically on process death.
- Effort: S

#### REL-11 — No HTTP retry/backoff on transient outbound errors; `search/photo` masks Ollama 500/timeout as `has_vision_api: false`
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/05-reliability-ops.md](phase2/05-reliability-ops.md) · **Challenge:** Not challenged (non-serious)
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

#### SAF-07 — Hot backup leaks `.tmp` file on `ENOSPC`; photo upload reports disk-full as HTTP 400
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/03-safety.md](phase2/03-safety.md) · **Challenge:** **DOWNGRADED** ([challenge-A.md](phase3/challenge-A.md)) (originally Medium)
- **Challenge note:** Reproduced `create_hot_backup` leaking `.tmp` and `process_and_save` returning HTTP `400`. Downgraded: UI button and auto-backup use `create_full_backup_archive`, which *does* clean up `zip_tmp_path` (`backup.py:177-182`).
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - [backup.py](file:///d:/inventory/app/db/backup.py#L92-L102): `os.replace(temp_path, final_path)` in `create_hot_backup` is not wrapped in cleanup-on-error. In-process repro mocking `os.replace` to raise `OSError(ENOSPC)` raised `OSError` and left `.inventory_backup_20261227T181454Z_732246.db.tmp` in `backups/`. (By contrast, `create_full_backup_archive` at lines 177-182 properly unlinks `zip_tmp_path`.)
  - [photo_service.py](file:///d:/inventory/app/services/photo_service.py#L216-L223): catches `OSError(ENOSPC)`, cleans up temp files (`leftover_tmps: 0`), but raises `BadRequestError("Failed to process image file.")` (HTTP 400), blaming the user's image instead of server storage.
- Impact: When disk runs low, failed hot backups worsen disk exhaustion by leaving full-sized temp DBs behind, and failed photo uploads mislead the user into retrying or blaming a valid photo.
- Confidence: High
- Recommended fix: Wrap `os.replace` in `create_hot_backup` with `try/except: temp_path.unlink(missing_ok=True); raise`. In `photo_service.py`, handle `OSError` with `errno == errno.ENOSPC` separately and return HTTP 507 (`Insufficient Storage`) with a clear disk-full message.
- Effort: S

#### SAF-09 — No privacy disclosure that photos/PDFs leave the host when cloud AI is used
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/03-safety.md](phase2/03-safety.md) · **Challenge:** **DOWNGRADED** ([challenge-A.md](phase3/challenge-A.md)) (originally Medium)
- **Challenge note:** All 3 UI selectors lack off-host upload disclosure. Downgraded: production has **no cloud API keys configured** (Phase 1 A6; local Ollama only), so risk is latent until keys are added.
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - [index.html](file:///d:/inventory/app/static/index.html#L732-L733) (Rapid Entry): `Paid: Google Gemini` / `Paid: OpenAI Vision` (mentions cost only, not off-host upload).
  - [unit-setup-wizard.js](file:///d:/inventory/app/static/js/unit-setup-wizard.js#L1030-L1034): `AI: Google Gemini ✓` / `AI: OpenAI ✓` (no cost or cloud disclosure).
  - [index.html](file:///d:/inventory/app/static/index.html#L1912-L1913) (Smart Import bundle modal): `Google Gemini` / `OpenAI` (no cost or cloud disclosure).
  - Production currently has no cloud keys (Phase 1 A6), so photos stay local today; the risk occurs as soon as a user configures a key or selects a cloud provider.
- Impact: Household photos showing interiors, layouts, or valuables could be uploaded to third-party servers without explicit informed notice in the UI.
- Confidence: High
- Recommended fix: Label cloud options consistently across all 3 modals (e.g., `Cloud (Paid): Google Gemini — uploads photo`) and display a one-line privacy notice when a non-local provider is selected.
- Effort: S

#### SAF-11 — Malformed/wrong-schema and truncated Ollama responses reported as `status="success"`
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/03-safety.md](phase2/03-safety.md) · **Challenge:** Not challenged (non-serious)
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - [vision_service.py](file:///d:/inventory/app/services/vision_service.py#L217): `raw_items = parsed.get("items") or []` does not check `isinstance(raw_items, list)`. Live repro `AI_WRONG_SCHEMA` (`{"items": "not-a-list"}`) returned HTTP 200, `status="success"`, `item_count=0`, `"detected 0 item(s)."`.
  - [vision_service.py](file:///d:/inventory/app/services/vision_service.py#L204-L206): Live repro `AI_TRUNCATED_JSON` recovered 1 partial item and returned `status="success"` with no warning that remaining items may be missing.
  - [vision_service.py](file:///d:/inventory/app/services/vision_service.py#L521): `_analyze_with_ollama` accesses `(resp_data.get("message") or {}).get("content")` instead of `_extract_provider_text`, causing `AI_NON_DICT_MESSAGE` to raise `AttributeError` (caught as generic `fallback`).
- Impact: Users may believe a drawer had 0 items or all items were captured when the model actually produced invalid or cut-off output.
- Confidence: High
- Recommended fix: Validate `isinstance(raw_items, list)` (raise `ValueError` otherwise), reuse `_extract_provider_text(resp_data, "local")`, and add a `truncated`/warning note when `_recover_items_from_partial_json` is used.
- Effort: S

#### SAF-12 — Backup pruning applies `max_keep` separately to `.db` and `.zip`; full zip not re-verified
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/03-safety.md](phase2/03-safety.md) · **Challenge:** Not challenged (non-serious)
- Severity: Low
- Status: CONFIRMED
- Evidence: [backup.py](file:///d:/inventory/app/db/backup.py#L100) and [backup.py](file:///d:/inventory/app/db/backup.py#L187). In-process repro with `max_keep=2` after 4 hot + 4 full backups kept `total_files: 4` (`db_files: 2`, `zip_files: 2`). With prod `BACKUP_RETENTION_COUNT=10`, up to 20 archives accumulate on the same disk as `data/inventory.db` (see O4). `create_full_backup_archive` checks SQLite integrity before zipping, but never re-reads the written zip to confirm readability/CRCs.
- Impact: Higher disk consumption than expected from `BACKUP_RETENTION_COUNT` (amplified by same-disk storage).
- Confidence: High
- Recommended fix: Document per-type retention (or prune jointly if intended), verify written zip with `zipfile.ZipFile.testzip()` before `os.replace`, and surface a backup-age/same-disk hint.
- Effort: S

#### SAF-13 — Phone handoff expiry & error-recovery edge cases
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/03-safety.md](phase2/03-safety.md) · **Challenge:** Not challenged (non-serious)
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - [mobile-unit-setup.js](file:///d:/inventory/app/static/js/mobile-unit-setup.js#L1353-L1363): `enqueueDrawerUpload` catch sets `entry.status = 'error'` and toasts, without handling `410`/`404` expired sessions cleanly.
  - [label-capture-page.js](file:///d:/inventory/app/static/js/label-capture-page.js#L46-L66): when a label-scan token expires, `tryAutoJoinActiveSetupSession()` fetches `/api/v1/unit-setup/active` and redirects the phone into an unrelated **unit-setup** session.
  - [capture-page.js](file:///d:/inventory/app/static/js/capture-page.js#L114-L119): after an upload failure (e.g., transient Wi-Fi loss), no in-page Retry button retains the failed photo blob.
- Impact: Confusing recovery on phone mid-capture; users may be redirected to the wrong workflow or forced to re-shoot failed photos.
- Confidence: High
- Recommended fix: Check `404`/`410` in `enqueueDrawerUpload`, remove the cross-workflow redirect from `label-capture-page.js`, and retain failed blobs with a Retry button on `capture-page.js`.
- Effort: S

#### SAF-14 — Service worker offline shell has no stale/offline indicator and activates immediately
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/03-safety.md](phase2/03-safety.md) · **Challenge:** Not challenged (non-serious)
- Severity: Low
- Status: CONFIRMED
- Evidence: [sw.js](file:///d:/inventory/app/static/sw.js#L50-L98). Uses network-first (good when online), falls back to cached shell on fetch error with no offline banner; uses `self.skipWaiting()` + `clients.claim()`, which can swap caches under open tabs running older JS modules. `APP_SHELL_URLS` matches all 37 JS files on disk (no drift).
- Impact: Offline phones opening handoff pages see stale cached shells and fail API calls confusingly; app upgrades may cause transient module mismatch in open tabs.
- Confidence: High
- Recommended fix: Add a lightweight offline status banner in the SPA and phone pages; consider prompting to reload on SW update rather than unconditional `skipWaiting()` + `clients.claim()`.
- Effort: S

#### SEC-03 — Loopback proxy header trust allows rate-limit spoofing from loopback and mixes XFP/XFF hop semantics
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/02-security-privacy.md](phase2/02-security-privacy.md) · **Challenge:** **DOWNGRADED** ([challenge-B.md](phase3/challenge-B.md)) (originally Medium)
- **Challenge note:** `X-Real-Ip` trust, unvalidated `XFF` strings, and first-hop `X-Forwarded-Proto` (`security.py:200`) are real—**and** uvicorn's default `ProxyHeadersMiddleware` rewrites `scope["client"]` before WIMS runs—but behind Tailscale Serve remote spoofing of `XFF[-1]`/`XFP` is blocked; Phase 2 also did not demonstrate the `XFP` mismatch at runtime.
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - `app/core/security.py:210-222` (`resolve_client_ip`) returns `parts[-1]` of `X-Forwarded-For`, falling back to `X-Real-Ip` when `client_host` is loopback and `TRUST_LOCAL_PROXY_HEADERS=true`.
  - Live test on `127.0.0.1:8772`:
    - Rotating single `X-Forwarded-For: 100.64.99.{0..4}`: `[401, 401, 401, 401, 401]` (no limit hit).
    - `X-Forwarded-For: 1.2.3.4, 100.100.1.1` (rate-limited tail IP): `429` (last element defeats client-prepended spoofing *when* Tailscale Serve appends the real client IP).
    - `X-Forwarded-For: 100.100.1.1, 9.9.9.9` (spoofed tail IP from loopback): `401` (bypasses limit on `100.100.1.1`).
    - `X-Real-Ip: 100.100.1.1` (without XFF): `429` (header trusted verbatim).
  - `app/core/security.py:200` (`is_effective_https`) parses the **first** element of `X-Forwarded-Proto` (`split(",", 1)[0]`), inconsistent with `resolve_client_ip` taking the **last** element of `X-Forwarded-For`.
- Impact: Tailscale Serve normally appends the real peer IP to `X-Forwarded-For`, preventing remote tailnet spoofing of `parts[-1]`. However, any local host process, or any proxy that forwards client `X-Real-Ip` / fails to append `X-Forwarded-For`, can completely bypass per-IP rate limits. In multi-proxy setups, reading the first `X-Forwarded-Proto` hop lets a client spoof scheme detection.
- Confidence: High
- Recommended fix: Validate extracted IP strings with `ipaddress.ip_address`; avoid trusting `X-Real-Ip` unless explicitly opted in; read the last hop of `X-Forwarded-Proto` in `is_effective_https` to match `resolve_client_ip`.
- Effort: S

#### SEC-04 — Non-ASCII PIN triggers unhandled HTTP 500 in `verify_pin`
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/02-security-privacy.md](phase2/02-security-privacy.md) · **Challenge:** **DOWNGRADED** ([challenge-B.md](phase3/challenge-B.md)) (originally Medium)
- **Challenge note:** Non-ASCII PIN (`{"pin":"é123"}`) genuinely triggers HTTP `500` (`request_id:"-"`) via `secrets.compare_digest` on `str`. Real bug and log noise, but rate-limited (`5/min/IP` prod), zero auth bypass or secret leak.
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - `app/core/security.py:72`: `return secrets.compare_digest(candidate.strip(), pin)` passes `str` values directly to `secrets.compare_digest`, which raises `TypeError` on non-ASCII characters.
  - Live repro: `POST /api/v1/auth/login` with JSON `{"pin": "é123"}` returned HTTP `500` with `{"detail":"An unexpected internal error occurred.","error":{"code":"internal_error","message":"An unexpected internal error occurred.","request_id":"-"}}`.
- Impact: Unauthenticated clients can trigger HTTP 500 responses and error stack traces in `wims.log` (with missing `request_id`). Low severity in isolation, medium because it occurs on the unauthenticated login path.
- Confidence: High
- Recommended fix: Compare UTF-8 encoded bytes: `secrets.compare_digest(candidate.strip().encode("utf-8"), pin.encode("utf-8"))`.
- Effort: S

#### SEC-06 — Accounts mode has no per-user ownership or write RBAC (TB8)
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/02-security-privacy.md](phase2/02-security-privacy.md) · **Challenge:** **DOWNGRADED** ([challenge-B.md](phase3/challenge-B.md)) (originally Medium)
- **Challenge note:** Source accurately shows RBAC only on `/api/v1/system/*` and first-user TOFU bootstrap in `accounts` mode. However, Phase 2 marked it `CONFIRMED` without running `accounts` mode, it is **dormant** in PIN mode (A2), and single-workspace sharing is already documented as deferred (`SECURITY_PUBLIC_LAUNCH.md:6`, `TODO.md:143`).
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - `app/core/middleware.py:153-167` only enforces `ident.role == "admin"` on `/api/v1/system/*` (plus session-list/revoke ownership in `app/api/auth.py:210,230,252`).
  - No ownership or role checks exist in `items.py`, `locations.py`, `photos.py`, `documents.py`, `label_scan.py`, `unit_setup.py`, or `search.py`. Every authenticated `member` can read, modify, and delete all items, locations, photos, and attachments.
  - First-user TOFU bootstrap: in `accounts` mode when `total_users == 0`, `app/services/auth_session_service.py:185` assigns `role="admin"` to the first unauthenticated caller of `POST /api/v1/auth/register`.
- Impact: Dormant while running in PIN-only household mode (A2). If switched to `WIMS_AUTH_MODE=accounts`, any member account has destructive access to the entire inventory, and unauthenticated race-to-register exists during initial empty-DB setup.
- Confidence: High
- Recommended fix: Explicitly document that `accounts` mode provides shared household access (admin-only `/system/*`), or introduce `viewer`/`editor`/`admin` permissions on mutating/destructive routes. Gate first-user admin registration behind a bootstrap env secret or localhost-only check.
- Effort: M (role-based read/write) / L (per-user ownership)

#### SEC-07 — CSRF guard allows missing `Origin`+`Sec-Fetch-Site` and `Sec-Fetch-Site: same-site` without `Origin`
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/02-security-privacy.md](phase2/02-security-privacy.md) · **Challenge:** Not challenged (non-serious)
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - `app/core/security.py:349-388` (`is_same_origin_mutation`) returns `True` when both `Origin` and `Sec-Fetch-Site` are absent, and only rejects `Sec-Fetch-Site == "cross-site"`.
  - Live test on `POST /api/v1/locations`: `Sec-Fetch-Site: same-site` (no Origin) → `422` (passed CSRF); missing both headers → `422` (passed CSRF). All explicit cross-origin / `null` / scheme-mismatch / port-mismatch / `cross-site` tests were rejected with `403`.
- Impact: Modern browsers send `Origin`/`Sec-Fetch-Site` and honor `SameSite=lax`, blocking classic third-party CSRF. Residual risk is limited to sibling subdomains on a shared parent domain (`same-site`) or header-stripping proxies.
- Confidence: High
- Recommended fix: For cookie-authenticated mutations, reject `Sec-Fetch-Site: same-site` without an exact-matching `Origin`, and consider requiring `Origin` or `Sec-Fetch-Site` when authenticating via cookie (leaving non-cookie `Authorization: Bearer`/`X-Wims-Token` API clients exempt).
- Effort: S

#### SEC-08 — Rate-limit gaps (44/86 ops uncovered) and `logout` shares the `auth` brute-force bucket
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/02-security-privacy.md](phase2/02-security-privacy.md) · **Challenge:** Not challenged (non-serious)
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - `app/core/rate_limit.py:129-130` puts `POST /api/v1/auth/logout` into `"auth"` (5/min in prod `.env`), so failed login attempts block legitimate logout (and repeated logouts block login).
  - Enumerating all 76 OpenAPI paths (86 HTTP ops) shows 42 covered / 44 uncovered, including `GET /api/v1/system/backups/{filename}` (large `.zip` download), `GET /api/v1/search`, `POST /api/v1/items`, `DELETE /api/v1/items/{id}`, `DELETE /api/v1/locations/{id}`, `POST /api/v1/auth/sessions/revoke-all`, `DELETE /api/v1/auth/sessions/{id}`, and unauthenticated `GET` session status routes.
- Impact: Low in a single-household deployment (most uncovered endpoints require full authentication), but backup downloads and unauthenticated session polls can consume disk/CPU bandwidth unthrottled, and auth brute-force bursts interfere with logout.
- Confidence: High
- Recommended fix: Move `POST /api/v1/auth/logout` to its own generous bucket; add a `backup_download` bucket (e.g., 10/min) and a broad fallback bucket (e.g., 300/min) for authenticated reads/writes and unauthenticated session status GETs.
- Effort: S

#### SEC-09 — Missing CSP on `/docs`/`/redoc`, no HSTS, `Host` exemption on `network-info`, broad `*.ts.net` trust
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/02-security-privacy.md](phase2/02-security-privacy.md) · **Challenge:** Not challenged (non-serious)
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - Live header probe: `/`, `/index.html`, `/capture.html`, `/setup.html`, `/label-capture.html` all emit strict CSP (`script-src 'self'`, `frame-ancestors 'none'`). `/docs` and `/redoc` (auth-gated) emit **no `Content-Security-Policy`**. No route emits `Strict-Transport-Security` even with `X-Forwarded-Proto: https`.
  - `app/core/middleware.py:50` exempts `GET /api/v1/locations/network-info` from the `Host` allowlist check (confirmed live: `Host: evil.example` returned `400` on `/health`, `200` on authenticated `/locations/network-info`).
  - `app/core/network.py:16` allows any `*.ts.net` hostname in `is_allowed_local_host` rather than pinning only the configured `PUBLIC_BASE_URL` / `ALLOWED_HOSTS`.
- Impact: Minor defense-in-depth gaps; `/docs`, `/redoc`, and `/network-info` are auth-gated, and Tailscale Serve handles TLS.
- Confidence: High
- Recommended fix: Emit a CSP header on `/docs` and `/redoc` (or disable them when `APP_ENV=production` if undesired); optionally emit `Strict-Transport-Security` when `is_effective_https` is true; remove the `Host` exemption on `network-info` (or validate via `ALLOWED_HOSTS`); tighten `*.ts.net` matching when `PUBLIC_BASE_URL` is explicitly configured.
- Effort: S

#### TEST-07 — Blanket `DeprecationWarning` filter masks 4 Starlette `cookies=` warnings; SSRF test leaks a socket
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/07-tests.md](phase2/07-tests.md) · **Challenge:** Not challenged (non-serious)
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

#### TEST-08 — Suite maintainability & speed: 5,115-line `test_regression.py`, duplicated `node --check`, sparse concurrency tests
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/07-tests.md](phase2/07-tests.md) · **Challenge:** Not challenged (non-serious)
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

#### UX-12 — Undo stack polluted when Grid Designer combine/swap fails validation
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/06-usability-a11y.md](phase2/06-usability-a11y.md) · **Challenge:** Not challenged (non-serious)
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - `d:\inventory\app\static\js\grid-designer.js:1240`: `combineSelectedDesignerCells()` calls `pushDesignerHistory()` **before** validating overlap at lines `1267-1278` (returns early after showing error toast, leaving a no-op duplicate snapshot on `undoStack`).
  - `d:\inventory\app\static\js\grid-designer.js:1694`: `handleDesignerDropOnSlot()` calls `pushDesignerHistory()` **before** the neighbor overlap check, causing the same duplicate undo entry on rejected swaps.
- Impact: Users clicking Undo after a rejected merge or swap see nothing happen on the first press, making Undo appear broken.
- Confidence: High
- Recommended fix: Move `pushDesignerHistory()` below all validation checks right before mutating `designer.slots` in both functions.
- Effort: S (≤½ day)

#### UX-13 — Icon-only Grid Designer scan button uses `title` only, no `aria-label` (WCAG 4.1.2)
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/06-usability-a11y.md](phase2/06-usability-a11y.md) · **Challenge:** Not challenged (non-serious)
- Severity: Low
- Status: CONFIRMED
- Evidence: `d:\inventory\app\static\js\grid-designer.js:561` renders an icon-only `<button type="button" class="btn btn-secondary btn-xs" title="Scan photo with AI" data-action="cancelGridCellInlineEditAndScan">` with no `aria-label`.
- Impact: Inconsistent accessible naming across assistive technologies and voice-control tools.
- Confidence: High
- Recommended fix: Add `aria-label="Scan photo with AI"` on the button.
- Effort: S (≤½ day)

#### UX-14 — Clipboard copy fallback uses native `window.prompt()`
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/06-usability-a11y.md](phase2/06-usability-a11y.md) · **Challenge:** Not challenged (non-serious)
- Severity: Low
- Status: CONFIRMED
- Evidence: `d:\inventory\app\static\js\rapid-entry-modal.js:549`: `window.prompt('Copy this prompt:', promptText);` when `navigator.clipboard.writeText()` rejects (common on plain HTTP LAN origins).
- Impact: On LAN HTTP sessions, users get a cramped single-line browser prompt dialog that truncates the multi-line AI prompt visually and breaks app modal styling/a11y.
- Confidence: High
- Recommended fix: Select the existing `#rapid-llm-prompt-preview` `<textarea>` and show an inline toast (`Press Ctrl+C to copy the selected prompt`) instead of `window.prompt()`.
- Effort: S (≤½ day)
---

### Info (8)

#### DI-13 — `_migration_001_initial_schema` uses live ORM metadata instead of frozen DDL
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/01-data-integrity.md](phase2/01-data-integrity.md) · **Challenge:** Not challenged (non-serious)
- Severity: Info
- Status: CONFIRMED
- Evidence: [migrations.py](file:///d:/inventory/app/db/migrations.py#L18-L19) calls `Base.metadata.create_all(bind=conn)`.
- Impact: Fresh installs get all current columns at v1 (harmless because later migrations check column existence), and running `MIGRATIONS[:k]` does not simulate historical schemas; future schema changes that remove/rename columns must be carefully tested against authentic pre-migration snapshots.
- Confidence: High
- Recommended fix: Keep an explicit historical fixture DB in `tests/` (pre-v3/v6/v11) for upgrade regression testing; no immediate rewrite required.
- Effort: S

#### DOC-11 — Sparse docstrings in large backend/frontend modules despite good inline comment signal
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/08-documentation.md](phase2/08-documentation.md) · **Challenge:** Not challenged (non-serious)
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

#### ARCH-11 — Compatibility barrel modules (`views.js`, `modals.js`) used only by `app.js`
- **Final status:** CONFIRMED (static, source-verified, not executed)
- **Source:** [phase2/09-modularity-architecture.md](phase2/09-modularity-architecture.md) · **Challenge:** Not challenged (non-serious)
- Severity: Info
- Status: CONFIRMED
- Evidence:
  - [views.js](file:///d:/inventory/app/static/js/views.js#L1-L10) (6 `export *` lines) and [modals.js](file:///d:/inventory/app/static/js/modals.js#L1-L7) (3 `export *` lines) are only imported by `app.js`.
- Impact: Negligible runtime cost in HTTP/2 or local loopback; slight indirection when tracing where a symbol is defined or checking unused exports.
- Confidence: High
- Recommended fix: Optionally import directly from the focused view/modal modules in `app.js` and remove the barrels when convenient.
- Effort: S (≤½ day)
---

#### PERF-10 — Memory footprint (RSS) and SQLite WAL lock behavior under 10x load
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/04-performance.md](phase2/04-performance.md) · **Challenge:** Not challenged (non-serious)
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

#### REL-12 — Positive reliability behaviors confirmed
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/05-reliability-ops.md](phase2/05-reliability-ops.md) · **Challenge:** Not challenged (non-serious)
- Severity: Info
- Status: CONFIRMED
- Evidence:
  - **Force-kill crash recovery (`test_crash_recovery.py`)**: `Stop-Process -Force` mid-burst (6 writers; WAL `1,310,192` B, DB `4,096` B) recovered cleanly on restart (`PRAGMA integrity_check: [('ok',)]`, `PRAGMA foreign_key_check: []`, `0` lost client-acked `201` rows, `0` duplicates). Note `app/core/database.py:25` sets `PRAGMA synchronous=NORMAL`, which is process-crash-safe in WAL mode, though sudden power loss could roll back the very last un-checkpointed commit(s).
  - **Frontend boot resilience**: `app/static/js/api.js` enforces `AbortController` timeouts; `app/static/js/state.js:622-623,741-751` retries initial load up to 20× at 1.5s intervals (30s) while server starts.
  - **Single-request AI circuit breaker**: `app/services/label_scan_service.py:1332` stops calling unreachable Ollama for remaining batches in a scan after `connection_failed`/`unavailable`.
  - **Companion HTTPS isolation**: `run.py:30-37` keeps HTTP serving if the optional HTTPS server fails.
  - **Bounded rate-limiter memory**: `app/core/rate_limit.py:33,55-56,95-105` caps `_hits` at `10,000` keys with stale pruning and oldest-entry eviction.
---

#### SAF-15 — Orphan cleanup endpoints have safe defaults but no UI surface
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/03-safety.md](phase2/03-safety.md) · **Challenge:** Not challenged (non-serious)
- Severity: Info
- Status: CONFIRMED
- Evidence: [system.py](file:///d:/inventory/app/api/system.py#L121-L151), [photo_service.py](file:///d:/inventory/app/services/photo_service.py#L725-L840), [item_repository.py](file:///d:/inventory/app/repositories/item_repository.py#L210-L275). Both default to `dry_run=true`, refuse to run against an empty DB (verified: `old_crop_survived_empty_db: true`), and preserve active `capture_sessions` and `label_scan_sessions` references. No UI button exists to run them, so orphan `ai_crop_*` files (e.g., 601 from `AI_HUGE_LIST`) remain on disk until called via API.
- Impact: Gradual disk growth from abandoned AI scans without manual API cleanup.
- Confidence: High
- Recommended fix: Expose dry-run preview + cleanup trigger in the System/More UI if desired.
- Effort: S

#### SEC-10 — `pillow 13.0.0` flagged for `CVE-2026-137940` (no fix version yet; `ImageMath` unused)
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/02-security-privacy.md](phase2/02-security-privacy.md) · **Challenge:** Not challenged (non-serious)
- Severity: Info
- Status: CONFIRMED
- Evidence:
  - `pip_audit -r requirements.lock` and `pip_audit` both exited 1: `pillow 13.0.0` / `CVE-2026-137940` (no fix version published yet). Vulnerability is an integer overflow (`INT32_MIN / -1` or `% -1`) in `ImageMath` (`DIV_I`/`MOD_I`) on mode-`I` TIFFs causing SIGFPE.
  - Grep of `app/**/*.py` for `ImageMath` returned **0 matches**.
- Impact: Not reachable in the current codebase.
- Confidence: High
- Recommended fix: Monitor Pillow releases and upgrade once a patched version ships; update CI to run `pip-audit -r requirements.lock` rather than unbounded `requirements.txt`.
- Effort: S
### Rate-limit coverage summary
| Bucket | Limit (prod `.env` / code default) | Covered operations |
|---|---|---|
| `auth` | 5/min / 10/min | `POST /auth/login`, `POST /auth/logout`, `POST /auth/register` |
| `auth_header` | 5/min / 10/min | Middleware check on invalid `Authorization: Bearer` / `X-Wims-Token` (separate from `auth`) |
| `unit_setup_connect` | 5/min / 10/min | `POST /unit-setup/sessions/{token}/connect` |
| `vision` | 60/min / 60/min | `POST /search/photo`, `POST /items/analyze-bundle`, `POST /locations/{id}/analyze-{photo,pdf}`, `POST /label-scan/sessions/{token}/analyze` |
| `system` | 10/min / 10/min | `GET /documents/scanners`, `POST /system/{backup,cleanup-orphan-uploads,cleanup-unused-crops}`, `POST /items/{id}/find-image`, `POST /locations/{id}/find-item-images` |
| `qr` | 60/min / 60/min | `GET /locations/{id}/qr`, `GET /{photos/capture-sessions,unit-setup/sessions,label-scan/sessions}/{token}/qr` |
| `preview` | 60/min / 60/min | `GET /items/{item_id}/attachments/{attachment_id}/preview` |
| `upload` | 180/min / 180/min | 23 upload/document/session/bulk/progress endpoints |
| **Uncovered** | None | **44 ops** (all remaining CRUD, search, list, delete, `GET /system/backups/{filename}`, `POST /auth/sessions/revoke-all`, `DELETE /auth/sessions/{id}`, `GET /auth/me`, `GET /auth/sessions`, `GET /auth/status`, `GET /health`, session status GETs) |

#### TEST-09 — Hardcoded test-file count drift in `AGENTS.md`; untracked PR 5A/5B tests
- **Final status:** CONFIRMED (runtime)
- **Source:** [phase2/07-tests.md](phase2/07-tests.md) · **Challenge:** Not challenged (non-serious)
- Severity: Info
- Status: CONFIRMED
- Evidence: `d:\inventory\tests` has **48** `test_*.py` files (including untracked `test_pr5a_frontend_logic.py` and `test_pr5b_accessibility.py`), while `AGENTS.md` states "39 `test_*.py` files".
- Impact: Documentation drift only.
- Confidence: High
- Recommended fix: Update or drop the hardcoded count in `AGENTS.md`; commit the PR 5A/5B tests with the corresponding frontend changes.
- Effort: S

---

*Audit completed read-only on 2026-12-27. Zero application, schema, dependency, configuration, or production data changes were made. Nothing has been implemented; awaiting user approval before any remediation work.*
