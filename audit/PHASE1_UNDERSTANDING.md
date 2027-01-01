# WIMS Audit — Phase 1: Understanding
Audit target: working tree at commit `942481f` **plus uncommitted changes** (26 modified frontend files, 2 untracked tests: `test_pr5a_frontend_logic.py`, `test_pr5b_accessibility.py`). Date: 2026-12-27. Audit-only; no app code/config changed.

## 1. What the system is
Self-hosted single-user/household physical-inventory app ("WhereIsMyStuff"): locations tree (sites → rooms → units → drawers/compartments/boxes, 2D grids), items with quantities, dual photos (context/container/item), "last seen" verification + audit log, phone QR handoff, AI-assisted cataloguing (local Ollama by default), document capture/OCR/PDF, backups.

## 2. Architecture map
- Runtime: one Python 3.11.5 process (`run.py` → uvicorn `app.main:app`). Optional second uvicorn server for self-signed HTTPS on 8443 runs in the same event loop with `lifespan="off"`.
- Layers: `app/api` (9 routers, 76 OpenAPI paths) → `app/services` (17 modules ≈11k LOC; largest `label_scan_service.py` 1404, `location_service.py` 1203, `vision_service.py` 1141) → `app/repositories` (2) → `app/models` (SQLAlchemy 2.x) → SQLite WAL file `data/inventory.db`.
- Tables: `locations`, `location_photos`, `items`, `item_attachments`, `audit_logs`, `capture_sessions`, `unit_setup_sessions`, `label_scan_sessions`, `auth_sessions`, `users`, `schema_migrations`. Homegrown migrations v1–v13 run at startup (`app/db/migrations.py`).
- Files: `data/uploads/{originals,thumbnails,attachments}` (UUID names, served by `/uploads` StaticFiles, auth-gated when auth is on), `data/backups`, `data/certs`, `logs/wims.log` (5 MB × 5 rotation).
- Frontend: zero-build ES-module SPA (`index.html` 1,879 lines, 37 JS modules ≈26,130 LOC, `app.css` 12,289 lines), 3 phone handoff pages (`capture.html`/`setup.html`/`label-capture.html`), service worker app-shell cache, PWA manifest.
- In-process state: per-IP rate limiter, session-revocation cache, threading locks (grid slot, reparent, OCR, font, unit create, register, photo cleanup), auto-backup loop (24h).
- Tooling: CI (`.github/workflows/ci.yml`: ruff, pytest, pip-audit on `requirements.txt`), `requirements.lock`, `pyproject.toml` ruff/mypy config.

```mermaid
flowchart LR
    desktop["Desktop browser"] --> tailscale["Tailscale Serve (https *.ts.net)"]
    phone["Phone browser"] --> tailscale
    tailscale --> wims["WIMS (127.0.0.1:8000)"]
    wims --> storage["SQLite WAL + uploads / backups / logs"]
    wims --> ollama["Ollama (localhost:11434)"]
    wims --> webapi["Wikimedia / Wikipedia / Openverse + user URLs"]
    wims -. "optional (no keys in prod)" .-> cloudai["Gemini / OpenAI"]
    wims -. "disabled in prod" .-> scanner["WIA / SANE scanner"]
```

## 3. Key data flows
1. Browse/search: SPA → `/locations/tree`, `/items`, `/items/page`, `/search` → SQLite → JSON; images via `/uploads`.
2. Create/move/verify item → `items` row + `audit_logs` row + `last_seen_at` (UTC).
3. Photo upload (multipart) → bounded streaming → Pillow verify/EXIF/WebP thumbnail → `originals`/`thumbnails` → DB path refs; `after_commit`/`rollback` file cleanup.
4. Phone handoff: desktop creates capture/unit-setup/label-scan session → QR with tokenised URL → phone page uploads to token-scoped, **unauthenticated-by-design** endpoints → desktop polls.
5. AI: photo/PDF → Vision/ItemBundle/LabelScan services → Ollama (or Gemini/OpenAI if keys set) → parsed JSON → crops/suggestions → user review → apply writes items/slots.
6. Server-side fetches: image lookup (Wikimedia Commons, Wikipedia, Openverse) and user-supplied URLs (bundle import) with SSRF guards.
7. Documents: upload/webcam/phone (scanner disabled in prod) → OpenCV enhance/stitch → RapidOCR → reportlab/pypdf → attachments.
8. Backups: `POST /system/backup` or the 24h scheduler → sqlite `.backup()` + `integrity_check` (+ optional uploads zip + SHA-256 manifest) → `data/backups` on the same disk. No restore endpoint/script/doc procedure found.
9. Auth: shared PIN → HMAC cookie (7-day TTL in prod) + revocable `auth_sessions`; optional accounts mode (scrypt, admin RBAC on `/system` only).

## 4. Trust boundaries
| # | Boundary | Controls observed (to be verified in Phase 2) |
|---|---|---|
| TB1 | Network → app (tailnet via Tailscale Serve on loopback; LAN if `HOST` changed) | Host allowlist, `Origin`/`Sec-Fetch-Site` CSRF check, PIN/session, rate limits, CSP/security headers |
| TB2 | QR capability endpoints (capture/unit-setup/label-scan sessions) | URL token only; scoped `unit_setup` cookie |
| TB3 | Proxy headers (`X-Forwarded-*`, `Tailscale-User-*`) | trusted only from loopback peer (`TRUST_LOCAL_PROXY_HEADERS=true` in prod) |
| TB4 | Untrusted file content → Pillow/OpenCV/pypdf/ONNX parsers; re-served same-origin | size/pixel caps, magic bytes, `Content-Disposition` for some types |
| TB5 | App → internet (cloud AI with home photos; Wikimedia/Openverse; arbitrary URLs) | SSRF pinning; cloud AI only if keys set (none in prod `.env`) |
| TB6 | Local Ollama output → DB writes | parsing/validation; user review step |
| TB7 | App → OS subprocess (PowerShell WIA / `scanimage`) | `SCANNER_ENABLED=false` in prod |
| TB8 | Authorization inside app | **No per-user data ownership**: every authenticated user can read/mutate/delete everything except `/system` |

## 5. External services
Ollama (local, `qwen3-vl:8b-instruct`), Gemini API and OpenAI API (optional, not configured), Wikimedia Commons / Wikipedia / Openverse APIs, arbitrary HTTP(S) URLs, Tailscale Serve (host infra), WIA/SANE scanners (disabled), phone browser camera. No email, payments or telemetry.

## 6. Critical user journeys (walked in the browser in Phase 2)
J1 Find an item (desktop + phone search → breadcrumb + photos) · J2 Add items manually / quick-entry bulk · J3 Create space/unit + grid designer (merge/split/undo/save) · J4 Phone QR photo capture · J5 Guided unit setup on phone · J6 AI drawer scan / label auto-scan → review → apply · J7 Move item, convert/group into box, attach/detach containers · J8 Verify + audit history · J9 Documents attach/enhance/OCR/PDF · J10 Delete item/location (destructive) · J11 Backup create/download and restore · J12 PIN login/logout/session revoke, mobile limited view.

## 7. What was run
| Check | Result |
|---|---|
| `pytest -q` (isolated `DATA_DIR`/`DATABASE_URL`, auto-backup off) | 342 passed in 49.17s |
| App start, isolated (`127.0.0.1:8765`, scratch DB, auth off, AI/scanner off) | Started cleanly: `WIMS startup complete (schema_version=13, host=127.0.0.1, port=8765)` |
| Smoke steps 1–10 | All passed (see table below) |
| Production files before/after app run | Unchanged (`wims.log` 4,766,675 B @ `2026-12-27 08:28:40`, `inventory.db` 495,616 B @ `2026-11-28 10:20:13`, `inventory.db-wal` 4,124,152 B @ `2026-11-30 06:12:07`, `backups` count 8, `testclient` lines 1,607 total / 122 on 2026-12-27) |

### Isolated Smoke Test Results (`http://127.0.0.1:8765`)
| Step | Request | Status | Time (ms) | Notes |
|---|---|---|---|---|
| 1 | `GET /api/v1/health` | 200 | 96.7 | `{"status":"healthy","database":"ok","uploads_writable":true,"schema_version":13,"app_version":"1.1.0"}` |
| 2 | `GET /` | 200 | 116.2 | Body 133,732 B. CSP: `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob: mediastream:; frame-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'` |
| 3 | `GET /openapi.json` | 200 | 326.2 | 76 OpenAPI paths |
| 4 | `POST /api/v1/locations` | 201 | 15.2 | Created `AUDIT-SYNTH Room A` (`id=1`) |
| 5 | `POST /api/v1/items` | 201 | 10.3 | Created `AUDIT-SYNTH Widget` (`id=1`, `quantity=3`, `last_seen_at=2026-12-27T16:32:40.525793Z`) |
| 6 | `GET /api/v1/search?q=AUDIT-SYNTH` | 200 | 11.6 | Returned 1 item (`AUDIT-SYNTH Widget`), 0 locations |
| 7 | `POST /api/v1/items/1/verify` | 200 | 10.7 | `last_seen_at` updated to `2026-12-27T16:32:40.676428Z`; 2 audit logs (`verified_present`, `created`) |
| 8 | `GET /api/v1/items/1` | 200 | 10.5 | `location_full_path="AUDIT-SYNTH Room A"`, `location_breadcrumbs` length 1 |
| 9 | `DELETE /api/v1/items/1`, `DELETE /api/v1/locations/1` | 204 / 204 | 9.0 / 11.6 | Deleted synthetic item and room |
| 10 | `GET /api/v1/items/999999` | 404 | 6.8 | `{"detail":"Item not found.","error":{"code":"not_found","message":"Item not found.","request_id":"5a77f04fc7464171"}}` (body verified via `curl.exe`) |

Note: an initial PowerShell `Invoke-WebRequest` wrapper inadvertently passed an empty body on GET requests (client-side exception, no request sent on GET); steps were re-run cleanly above.

Not run in Phase 1: browser walkthrough, `ruff`/`mypy`/`pip-audit`, load tests, restore drill, Ollama calls, auth-enabled runtime checks.

## 8. Early observations (checked by reading or running; formal findings come in Phase 2/3)
- O1 CONFIRMED: the test suite writes security events into the production `logs/wims.log` (1,607 total `"client_ip":"testclient"` lines, 122 appended on 2026-12-27 during this audit's pytest run). Cause: `app/core/logging_config.py:89` calls `configure_logging()` at import time, attaching a `RotatingFileHandler` on the real `logs/` to both `wims` and `wims.security`. `tests/conftest.py` only swaps the handler on `wims`, leaving `wims.security` writing to the real file.
- O2 CONFIRMED: dependency constraints drift. `pyproject.toml` says `sqlalchemy<2.1.0`, `pillow<12`; installed and locked are SQLAlchemy 2.1.8 and Pillow 13.0.0. CI installs unbounded `requirements.txt`, not the lock.
- O3 CONFIRMED: `ARCHITECTURE.md` documents migrations v1–v10; code has v1–v13 (`users`/`auth_sessions`, perf indexes).
- O4 CONFIRMED: no restore tooling or documented restore steps. Backups sit on the same disk as the DB (`data/backups`: 8 files, 623.2 MB).
- O5 CONFIRMED: `clean_and_rebuild_db.py` (repo root, git-ignored) runs `drop_all()` and deletes all original/thumbnail photos against the configured (production) DB, with no confirmation prompt.
- O6 SUSPECTED: production auth is a 4-digit PIN (10⁴ space) with a 10/min per-IP auth limit. Brute-force feasibility depends on tailnet exposure; to be assessed.
- O7 Note: prior `CODE_AUDIT.md`/`TODO.md` "DONE" claims are treated as unverified.

## 9. Assumptions (please confirm or correct)
A1 Purpose: personal/household inventory (electronics parts, tools, household goods).
A2 Users: one owner (maybe family) on desktop and phone. Not public, not multi-tenant. PIN mode only; accounts mode is unused.
A3 Data: item/location records, ~1,180 photos (~126 MB) of home and storage interiors, 11 attachments (~31 MB), audit history; `.env` holds PIN + session secret. Sensitivity: moderate privacy (photos show home layout and valuables). No payment or regulated data intended.
A4 Load: 1–3 concurrent clients. DB ≈0.5 MB + 4 MB WAL, so likely hundreds to low thousands of items. "10x" = ~10–20k items, ~12k photos, 5–10 concurrent clients.
A5 Deployment: one Windows host, `inventory.ps1`/`run.py`, single process, `HOST=127.0.0.1`, HTTPS off, fronted by Tailscale Serve (https `*.ts.net`, Funnel off), PIN on, 7-day sessions, auto-backup every 24h, retention 10, upload cap 20 GB.
A6 AI: local Ollama only (no cloud keys), so photos do not leave the host by default. Image lookup still calls Wikimedia/Openverse with item names.
A7 No Neon/Postgres, so Neon branching does not apply. All DB testing uses synthetic data in scratch SQLite copies; the real DB is never opened.
A8 "/audit" means `d:\inventory\audit\` (left untracked; `.gitignore` not edited).
A9 Production may run on this machine: the audit never connects to `:8000` or the tailnet URL. Runtime tests use an isolated instance on `127.0.0.1:8765`.
A10 Known pain points: not provided.
A11 Accessibility target is WCAG 2.2 AA. Browser testing is Chromium only (desktop + mobile emulation); iOS Safari cannot be tested.
A12 Performance at 1x/10x uses a synthetic data generator in scratch.

## 10. Questions for you
1. Please fill in the "About the app" template (purpose, users, data, load, deployment, pain points) or confirm A1–A6.
2. May Phase 2 call the local Ollama (synthetic images only) to test AI safety and failure handling?
3. Is accounts mode in scope, or PIN mode only?
4. Audit the uncommitted frontend changes as they are?
5. Any limits on CPU-heavy tests (OCR/ONNX, 10x load) on this machine?

## 11. Proposed Phase 2 method (after approval)
Nine area subagents (data integrity, security/privacy, safety, performance, reliability/ops, usability/a11y via browser subagent, tests, docs, modularity). Each works read-only against the code plus isolated scratch instances and synthetic data, and writes `audit/phase2/<area>.md`. Then a fresh reviewer runs the Phase 3 challenge. The final report is `audit/REPORT.md`.
