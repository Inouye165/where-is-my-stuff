# Public Internet Launch & Incident Response Runbook

WIMS includes built-in single-node hardening (rate limits, host/CSRF checks, SSRF IP pinning, revocable sessions, optional `accounts` mode with `scrypt` passwords and admin RBAC, and JSON security audit logs). Before exposing any deployment to the public internet, complete the external-infrastructure steps below.

## 1. Pre-Public Infrastructure Checklist
- **Multi-Tenant Data Isolation:** Current `locations`, `items`, `audit_logs`, `item_attachments`, and QR sessions are shared within one workspace. `/uploads/` is already gated behind authentication whenever auth is enabled; before hosting unrelated public users on one instance, add `owner_id`/`tenant_id` foreign keys, repository-level ownership filters, and per-tenant signed/authorized object-storage URLs.
- **Database & Shared State:** Migrate from SQLite to managed PostgreSQL (`DATABASE_URL=postgresql+psycopg://...`) and replace process-local `SlidingWindowRateLimiter` with Redis for multi-worker/container deployments.
- **Public Edge & Auth Settings:**
  - Set `WIMS_AUTH_MODE="accounts"`, `ALLOW_SELF_REGISTRATION="false"` (or front with OIDC/passkey SSO + MFA), `WIMS_AUTH_BYPASS_LOCALHOST="false"`, `SCANNER_ENABLED="false"`, `ALLOW_LOCAL_OLLAMA="false"`, `MAX_TOTAL_UPLOADS_MB` to an explicit cap, and `ALLOWED_HOSTS` / `PUBLIC_BASE_URL` to your exact public domain.
  - Terminate TLS at a reverse proxy/CDN (Caddy, Nginx, Cloudflare) with WAF and strict request body caps, and move media/attachments to private object storage (S3/R2) with virus scanning.
- **Background Jobs:** Offload OCR, PDF generation, and batch image imports to a dedicated worker queue (`arq`/`celery`) with per-user concurrency/cost limits.

## 2. Monitoring & Dependency Patching
- Ingest `logs/wims.log` (especially `wims.security` JSON events: `auth_login_failed`, `auth_session_revoked`, `csrf_rejected`, `invalid_host`, `rbac_forbidden`, `backup_downloaded`) into your log collector and alert on brute-force or 403/500 spikes.
- Keep `.github/workflows/ci.yml` (`ruff`, `mypy`, Node 22 checks, `pytest`, `pip-audit`) green on every change and refresh `requirements.lock` promptly when security advisories land.

## 3. Backup Drill & Incident Response
1. **Verify & Restore Backups Regularly:** Run `POST /api/v1/system/backup?include_uploads=true` (now the API default), validate checksums and integrity via `python restore_backup.py <archive.zip> --verify-only`, and test-restore into an isolated `--data-dir` quarterly. Copy backups off-disk for disaster recovery.
2. **Contain Suspected Compromise:**
   - Immediately revoke all active sessions via `POST /api/v1/auth/sessions/revoke-all` (or rotate `WIMS_SESSION_SECRET` / `WIMS_ACCESS_PIN` and restart).
   - Rotate any `GEMINI_API_KEY` / `OPENAI_API_KEY` and Tailscale/host keys.
   - Review `wims.security` logs by `request_id` and `client_ip`, and inspect `audit_logs` for unauthorized mutations before restoring from a clean pre-incident backup archive.
