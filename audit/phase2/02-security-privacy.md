# Security & Privacy — Phase 2

## Scope & method
- Target: WIMS (`d:\inventory`), commit `942481f` plus uncommitted frontend changes (audit-only; zero edits to app code, tests, config, `.env`, or `.venv`).
- Runtime target: isolated instance launched via `run_isolated.py --port 8772 --data-dir ...\p2\sec\app --pin 4821` seeded with synthetic 1x data (`seed_synthetic.py`, 315 locations, 2,000 items, 60 location photos, 5 image files). Note: `app/core/config.py:8` loads non-overridden variables from `.env`, so `RATE_LIMIT_AUTH_PER_MIN` evaluated to `5` and `WIMS_SESSION_TTL_SECONDS` evaluated to `604800` (7 days) during runtime tests; no `.env` contents were read or logged.
- Static & environment checks: `icacls` (read-only) on `.env`, `data`, `logs`, `logs\wims.log`; count-only pattern scan of `logs\wims.log` (never printing secret values or raw lines); `ruff check --select S app run.py`; `pip_audit` on `requirements.lock` and installed env; grep audits for SQL injection, subprocess args, API keys in URLs, `ImageMath`, and frontend XSS sinks (`innerHTML`, `insertAdjacentHTML`, `outerHTML`, `document.write`, URL/style attribute interpolations).
- Never touched `d:\inventory\data\**`, ports `8000`/`443`/`8443`, `*.ts.net`, cloud AI, or Ollama.

## Checks run
| Check / Command | Result |
|---|---|
| `icacls d:\inventory\.env`, `data`, `logs`, `logs\wims.log` | `.env` and `data` locked to `Administrators`, `SYSTEM`, `DESKTOP-0UN2H9U\Ron`. **`logs` and `logs\wims.log` inherit `Authenticated Users:(I)(M)` and `Users:(I)(RX)`.** |
| Count-only regex scan of `logs\wims.log` (4,766,675 B, 36,756 lines) | `token=0`, `pin_json=0`, `pin_eq=0`, `key_url=0`, `auth_hdr=0`, `testclient=1607`, `sessions_redacted=74` (2026-11-30 to 2026-12-27), **`sessions_unredacted_8plus=11072`** (2026-11-21 to 2026-11-28: `unit-setup=4843`, `label-scan=6229`, `today_2026_12_27=0`). |
| `ruff check --select S app run.py` | `All checks passed!` (exit 0). |
| `pip_audit -r requirements.lock` & `pip_audit` | Exit 1: 1 finding — `pillow 13.0.0` `CVE-2026-137940` (no fix version listed; `ImageMath` not used in `app/`). |
| Live auth brute-force rate limit (`100.100.1.1`) | 12× `POST /api/v1/auth/login` → 5×`401` + 7×`429`. Immediately after, 12× `GET /api/v1/items` (`Authorization: Bearer 0000`) → 5×`401` + 7×`429`. **Total: 10 PIN guesses/min per IP** (prod `.env` `5+5`; code default `10+10` = 20/min). |
| Live `X-Forwarded-For` / `X-Real-Ip` spoof test (loopback peer) | Rotating single XFF `100.64.99.{0..4}` → `[401×5]`; `XFF: 1.2.3.4, <limited>` → `429`; `XFF: <limited>, 9.9.9.9` → `401`; `X-Real-Ip: <limited>` → `429`. |
| Live cookie flags (`POST /api/v1/auth/login`) | With `X-Forwarded-Proto: https`: `HttpOnly; Max-Age=604800; Path=/; SameSite=lax; Secure`. Without XFP (plain HTTP): same minus `Secure`. Logout replay → `401`. |
| PIN rotation test (in-process unit check) | `verify_session_token` returned `True` before changing `WIMS_ACCESS_PIN`, `False` after. |
| Non-ASCII PIN test (`POST /api/v1/auth/login` `{"pin":"é123"}`) | **HTTP 500** (`internal_error`, `request_id="-"`). |
| Live QR / `unit_setup` scope isolation | Token length 32 (192-bit entropy). In-scope photo upload `201`, name PATCH `200`. Out-of-scope `/items`, `/system/backups`, other-location photo GET/PATCH/DELETE, unit DELETE/GET, `/photos/attach`, `/docs` → `401`; disallowed `parent_id` PATCH → `403`. `label-scan` `/analyze`, `/apply`, `/request-closeup` → `401`. `unit_setup/sessions/active` & `unit_setup/active` → `401`. Sliding TTL reset `exp1=1799s` → (sleep 2.1s) → `exp2=1799s`. Completed session → `401`. |
| Live CSRF matrix (`POST /api/v1/locations`) | `Origin: https://evil.example` → `403`; `Origin: null` → `403`; scheme mismatch → `403`; port mismatch → `403`; `Sec-Fetch-Site: cross-site` → `403`; `Sec-Fetch-Site: same-site` only → `422` (allowed); missing both → `422` (allowed). |
| Live SSRF tests (`POST /api/v1/items/analyze-bundle`) | Blocked `127.0.0.1:8772`, `localhost:8772`, `[::1]:8772`, `0.0.0.0:8772`, `169.254.169.254`, `100.64.0.1`, `192.168.1.1`, `10.0.0.1`, `203.0.113.1:8080`. `file:///d:/inventory/.env` filtered out by `^https?://` check. |
| Live path traversal tests | `/uploads/../audit.db`, `/uploads/%2e%2e/audit.db`, `/uploads/.hidden`, `/api/v1/system/backups/..%2f..%2f.env` → `404`; `/documents/detect-corners` with `..` or `\` → `422`. |
| Live attachment header check | SVG → `201`, GET → `CT=image/svg+xml`, `CD=attachment`, `CSP=default-src 'none'; style-src 'unsafe-inline'; sandbox`, `XCTO=nosniff`; unauth → `401`. TXT → `CT=text/plain; charset=utf-8`, `CSP=frame-ancestors 'self'`, `XFO=SAMEORIGIN`. |
| Security header sweep (13 routes) | HTML app pages have strict CSP (`script-src 'self'`, `frame-ancestors 'none'`). `/docs`, `/redoc` return `401` unauth / `200` auth with **no CSP**. No route emits `Strict-Transport-Security`. |
| Rate-limit coverage vs OpenAPI (76 paths, 86 ops) | **42 covered / 44 uncovered** (see table below). |
| Static greps (SQL, subprocess, URL keys, `ImageMath`, JS XSS) | 0 f-string/user SQL, 0 `shell=True`, 0 API keys in URLs, 0 `ImageMath` uses, 126 DOM HTML sinks across 21 JS files audited (consistent `escapeHtml`/`sanitizePhotoUrl`/`dataArgsAttr` usage). |

## Findings

### SEC-01 Broad NTFS ACL on `logs/wims.log` exposing 11,072 historical unredacted session URL tokens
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

### SEC-02 4-digit PIN brute-force feasibility doubled by separate `auth` and `auth_header` rate-limit buckets (re-verifies O6)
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

### SEC-03 Loopback proxy header trust allows rate-limit spoofing from loopback and mixes XFP/XFF hop semantics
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

### SEC-04 Non-ASCII PIN triggers unhandled HTTP 500 in `verify_pin`
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - `app/core/security.py:72`: `return secrets.compare_digest(candidate.strip(), pin)` passes `str` values directly to `secrets.compare_digest`, which raises `TypeError` on non-ASCII characters.
  - Live repro: `POST /api/v1/auth/login` with JSON `{"pin": "é123"}` returned HTTP `500` with `{"detail":"An unexpected internal error occurred.","error":{"code":"internal_error","message":"An unexpected internal error occurred.","request_id":"-"}}`.
- Impact: Unauthenticated clients can trigger HTTP 500 responses and error stack traces in `wims.log` (with missing `request_id`). Low severity in isolation, medium because it occurs on the unauthenticated login path.
- Confidence: High
- Recommended fix: Compare UTF-8 encoded bytes: `secrets.compare_digest(candidate.strip().encode("utf-8"), pin.encode("utf-8"))`.
- Effort: S

### SEC-05 QR capability sessions allow indefinite sliding TTL extension and unbounded `capture_sessions` uploads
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

### SEC-06 Accounts mode has no per-user ownership or write RBAC (TB8)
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

### SEC-07 CSRF guard allows missing `Origin`+`Sec-Fetch-Site` and `Sec-Fetch-Site: same-site` without `Origin`
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - `app/core/security.py:349-388` (`is_same_origin_mutation`) returns `True` when both `Origin` and `Sec-Fetch-Site` are absent, and only rejects `Sec-Fetch-Site == "cross-site"`.
  - Live test on `POST /api/v1/locations`: `Sec-Fetch-Site: same-site` (no Origin) → `422` (passed CSRF); missing both headers → `422` (passed CSRF). All explicit cross-origin / `null` / scheme-mismatch / port-mismatch / `cross-site` tests were rejected with `403`.
- Impact: Modern browsers send `Origin`/`Sec-Fetch-Site` and honor `SameSite=lax`, blocking classic third-party CSRF. Residual risk is limited to sibling subdomains on a shared parent domain (`same-site`) or header-stripping proxies.
- Confidence: High
- Recommended fix: For cookie-authenticated mutations, reject `Sec-Fetch-Site: same-site` without an exact-matching `Origin`, and consider requiring `Origin` or `Sec-Fetch-Site` when authenticating via cookie (leaving non-cookie `Authorization: Bearer`/`X-Wims-Token` API clients exempt).
- Effort: S

### SEC-08 Rate-limit gaps (44/86 ops uncovered) and `logout` shares the `auth` brute-force bucket
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - `app/core/rate_limit.py:129-130` puts `POST /api/v1/auth/logout` into `"auth"` (5/min in prod `.env`), so failed login attempts block legitimate logout (and repeated logouts block login).
  - Enumerating all 76 OpenAPI paths (86 HTTP ops) shows 42 covered / 44 uncovered, including `GET /api/v1/system/backups/{filename}` (large `.zip` download), `GET /api/v1/search`, `POST /api/v1/items`, `DELETE /api/v1/items/{id}`, `DELETE /api/v1/locations/{id}`, `POST /api/v1/auth/sessions/revoke-all`, `DELETE /api/v1/auth/sessions/{id}`, and unauthenticated `GET` session status routes.
- Impact: Low in a single-household deployment (most uncovered endpoints require full authentication), but backup downloads and unauthenticated session polls can consume disk/CPU bandwidth unthrottled, and auth brute-force bursts interfere with logout.
- Confidence: High
- Recommended fix: Move `POST /api/v1/auth/logout` to its own generous bucket; add a `backup_download` bucket (e.g., 10/min) and a broad fallback bucket (e.g., 300/min) for authenticated reads/writes and unauthenticated session status GETs.
- Effort: S

### SEC-09 Missing CSP on `/docs`/`/redoc`, no HSTS, `Host` exemption on `network-info`, broad `*.ts.net` trust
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

### SEC-10 `pillow 13.0.0` flagged for `CVE-2026-137940` (no fix version yet; `ImageMath` unused)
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

## Verified clean controls (highlights)
- **SQL injection**: All `text()` calls are static constants or hardcoded migration tuples (`app/db/migrations.py:65`); LIKE wildcards escaped via `escape_like(..., escape="\\")`.
- **Command injection**: `scanner_service.py` passes parameters via env vars (Windows WIA) or argv list (SANE), no `shell=True`, disabled in prod (`SCANNER_ENABLED=false`).
- **Path traversal**: `/uploads/../audit.db`, `/uploads/%2e%2e/audit.db`, `/uploads/.hidden`, `/api/v1/system/backups/..%2f..%2f.env` → `404`; `/documents/detect-corners` traversal payloads → `422`.
- **SSRF**: All 9 tested local/private/CGNAT/link-local/metadata/non-80/443 URLs blocked; `file:///` filtered out. `PinnedPublicNetworkBackend` pins resolved public IPs.
- **XSS**: 126 DOM HTML sinks across 21 JS modules reviewed; consistent `escapeHtml`, `sanitizePhotoUrl`, `dataArgsAttr`; zero inline scripts; strict CSP on all app HTML pages; SVG rendered in `<img>` and served as `attachment` with sandbox CSP.
- **Secrets in code/URLs**: Zero API keys in URLs (`x-goog-api-key` and `Authorization: Bearer` headers used). `.env` and `data\` ACLs locked to owner/SYSTEM/Administrators.
- **Auth gating**: `/docs`, `/redoc`, `/openapi.json`, `/uploads/**`, `/api/v1/items`, `/api/v1/system/backups`, `/unit-setup/sessions/active`, `/unit-setup/active`, and `label-scan` `/analyze`/`/apply`/`/request-closeup` all return `401` unauthenticated.

## Could not check
- **Tailscale Serve live header behavior**: Cannot connect to `*.ts.net` or port `8000`/`443`, so Tailscale Serve's exact `X-Forwarded-For` / `X-Forwarded-Proto` / HSTS headers in production were not observed directly.
- **Live `.env` values / PIN length**: Did not read `.env` contents per audit rules (only verified ACL and observed inherited numeric `RATE_LIMIT_AUTH_PER_MIN=5` and `Max-Age=604800`).
- **Browser-executed stored XSS**: Did not drive a live browser in this agent (covered by Usability/A11y browser walkthrough); tested static escaping, CSP, and attachment serving headers instead.
- **Hardware scanner execution (`WIA`/`SANE`)**: Disabled in prod and isolated instance (`SCANNER_ENABLED=false`).
- **Live DNS rebinding against `PinnedPublicNetworkBackend`**: No external network calls performed; verified by code review and local-URL tests.
- **Accounts mode runtime E2E**: Reviewed in source only (isolated server ran in `pin` mode).
- **Non-ASCII `X-Wims-Token` raw-socket test**: `httpx` rejects non-ASCII request header values client-side before sending.

## Redesign signal
**No architectural redesign needed.** WIMS already has strong foundational security controls (pure ASGI middleware, HMAC+DB-revocable cookies, scoped `unit_setup` tokens, pinned public-IP SSRF transport, safe upload validation, zero-inline-script CSP, and consistent DOM escaping). Every finding above is a targeted fix or small hardening change (effort `S` for 9 of 10 findings; `M`/`L` only if multi-user `accounts` mode ever needs per-user ownership or write RBAC).
