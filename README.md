# WhereIsMyStuff (WIMS)

WhereIsMyStuff is a self-hosted, LAN-ready physical inventory tracker built on FastAPI, SQLAlchemy 2.0, SQLite (WAL mode), and zero-build native ES modules. It models real storage hierarchies—rooms/spaces, multi-drawer organizers as interactive 2D grids, bins, compartments, and nested boxes—with dual-photo context, QR phone camera handoff, a document capture/OCR studio, and an immutable UTC audit trail.

## Quick Start (Under 2 Minutes)

### 1. Create the virtual environment and install dependencies
Windows (PowerShell):
```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.lock
Copy-Item .env.example .env  # Optional: adjust ports, LAN base URL, PIN lock, or AI models
```

Linux / macOS (Bash):
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock
cp .env.example .env
```

### 2. Start the server

Run with the PowerShell helper (starts Ollama automatically with `OLLAMA_FLASH_ATTENTION=1` and `OLLAMA_KV_CACHE_TYPE=q8_0` if installed unless `-NoOllama` is passed, runs WIMS in the foreground, and exits early if port `8000` is already listening):
```powershell
.\inventory.ps1                # Start server in the foreground
.\inventory.ps1 -Open          # Start server and open http://localhost:8000 once healthy
.\inventory.ps1 -NoOllama      # Skip launching Ollama
```

Or launch directly with Python:
```powershell
.\.venv\Scripts\python.exe run.py
```

By default in `.env.example`, WIMS binds to `0.0.0.0:8000` (HTTP) and `HTTPS_ENABLED` defaults to `true` (starts a local HTTPS listener on `0.0.0.0:8443` using an auto-generated self-signed LAN certificate so phone browsers allow `getUserMedia` camera access over Wi-Fi). When fronted by Tailscale Serve or a reverse proxy, set `HOST=127.0.0.1` and `HTTPS_ENABLED=false` (see [SECURITY_PUBLIC_LAUNCH.md](SECURITY_PUBLIC_LAUNCH.md)):
- Desktop browser: `http://localhost:8000`
- Phone / tablet on the same Wi-Fi: `http://<your-lan-ip>:8000` (or `https://<your-lan-ip>:8443` for live camera flows)
- OpenAPI / Swagger UI: `http://localhost:8000/docs`

## How the App Works

- **Hierarchical Spaces & 2D Container Grids:** Nest spaces, shelves, bins, drawers, compartments, and sub-boxes to arbitrary depth (`Location`). Multi-drawer cabinets render as customizable `rows × columns` 2D grids with multi-span merged cells, section breaks, drag-and-drop slot swaps, inline rename/quick-add, and undo/redo (`Ctrl+Z` / `Ctrl+Y`).
- **Quick Label Lookup & In-Page Locate:** Search items, drawer names, container labels (`M2`), or grid coordinates (`A1`, `D12`) from Home search or directly inside a container page (`/` or `Ctrl+K`) to jump straight to or spotlight a compartment on its organizer photo/grid.
- **Dual-Photo Context & Editor:** Attach context photos (`context_photo` showing where a shelf sits), container photos (`container_photo` + `LocationPhoto` galleries), and item photos. Built-in client/server tools handle EXIF orientation, cropping, fine tilt, 4-corner perspective straightening, and WebP thumbnail generation.
- **Phone QR Camera Handoff & Guided Unit Setup:** Scan temporary QR codes from desktop to capture container photos, batch drawer shots, or label close-ups directly from a phone (`capture.html`, `setup.html`, `label-capture.html`).
- **Document Capture, OCR & PDF Studio:** Acquire manuals/labels from connected scanners, webcam, uploaded files, or phone handoff; run perspective enhancement, grayscale/contrast filters, stitch multi-page scans, extract text via `rapidocr-onnxruntime`, and save dual PDF attachments (`ItemAttachment`).
- **Smart Bundle Import & Optional Vision AI:** Extract item lists, bounding-box crops, or product specs from photos, PDFs, URLs, and pasted text—and run visual "Search by Photo"—using local Ollama (`qwen3-vl:8b-instruct` default, `num_ctx=16384`, `think=false`) or optional Gemini / OpenAI keys. Plain-text multi-line quick entry (`4x M3 Brass Standoffs`) and manual CRUD work completely offline without AI.
- **Presence Auditing & Automated Backups:** Creations, moves, and one-tap "Verified" actions update `item.last_seen_at` and append UTC rows to `audit_logs`. `POST /api/v1/system/backup` (defaults to `include_uploads=true`, plus a 24h background scheduler) writes verified full `.zip` archives with SHA-256 manifests under `data/backups/`.

### Restoring from a Backup
1. Stop WIMS before restoring live data.
2. Verify the archive checksums and SQLite integrity first:
   ```powershell
   .\.venv\Scripts\python.exe restore_backup.py data\backups\inventory_full_backup_<ts>.zip --verify-only
   ```
3. Restore the database and `uploads/` atomically (removes stale `-wal`/`-shm` sidecars and re-checks `PRAGMA integrity_check`):
   ```powershell
   .\.venv\Scripts\python.exe restore_backup.py data\backups\inventory_full_backup_<ts>.zip
   ```
4. Copy `data/backups/` periodically to an external drive, NAS, or encrypted cloud folder for off-disk protection.

## Day-to-Day Operations & Rollback Runbook

- **Auto-start / restart on Windows (optional):** Preview with `.\scripts\install_windows_task.ps1 -DryRun`; run without `-DryRun` to register a logon Scheduled Task with automatic restart on failure (`RestartCount = 5`, interval `1 min`). Use `-Uninstall` to remove it.
- **Upgrading:** Back up first (`POST /api/v1/system/backup`), pull code, update dependencies (`pip install -r requirements.lock`), and restart. Schema migrations (`v1..v14`) are forward-only; WIMS automatically writes `data/backups/pre_migration_vX_to_vY_<ts>.db` before applying pending migrations.
- **Rolling back a bad upgrade:** Stop WIMS, check out the previous commit, and restore the `pre_migration_*.db` snapshot (or latest full `.zip` archive) using `restore_backup.py`.
- **Orphan media cleanup (safe preview first):** `POST /api/v1/system/cleanup-unused-crops` and `POST /api/v1/system/cleanup-orphan-uploads` both default to `dry_run=true`, refuse to run against an empty database, and preserve active session references. Review counts before calling with `?dry_run=false`.
- **Rotating credentials:** Update `WIMS_ACCESS_PIN` (use a 16+ character passphrase) or `WIMS_SESSION_SECRET` in `.env` and restart, or call `POST /api/v1/auth/sessions/revoke-all` to sign out all devices immediately.

## Configuration

See [.env.example](.env.example) for all supported settings, including:
- Server & LAN/proxy binding (`HOST`, `PORT`, `HTTPS_ENABLED`, `HTTPS_PORT`, `PUBLIC_BASE_URL`, `ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, `TRUST_LOCAL_PROXY_HEADERS`)
- Auth & rate limits (`WIMS_AUTH_MODE`, `ALLOW_SELF_REGISTRATION`, `WIMS_ACCESS_PIN`, `WIMS_AUTH_BYPASS_LOCALHOST`, `WIMS_SESSION_SECRET`, `WIMS_SESSION_TTL_SECONDS`, `RATE_LIMIT_*`)
- Image/upload bounds & hardware toggles (`MAX_IMAGE_UPLOAD_SIZE_MB`, `MAX_TOTAL_UPLOADS_MB`, `MAX_IMAGE_DIMENSION`, `MAX_LABEL_SCAN_DIMENSION`, `THUMBNAIL_MAX_DIMENSION`, `MAX_IMAGE_PIXELS`, `SCANNER_ENABLED`, `ALLOW_LOCAL_OLLAMA`)
- Vision providers (`VISION_PROVIDER`, `OLLAMA_BASE_URL`, `OLLAMA_VISION_MODEL`, `OLLAMA_NUM_CTX`, `OLLAMA_THINK`, `OLLAMA_SINGLE_IMAGE_MAX_DIM`, `OLLAMA_MULTI_IMAGE_MAX_DIM`, `GEMINI_API_KEY`, `OPENAI_API_KEY`)
- Logging, paths & hot backups (`DATA_DIR`, `DATABASE_URL`, `LOG_DIR`, `LOG_LEVEL`, `BACKUP_RETENTION_COUNT`, `AUTO_BACKUP_ENABLED`, `AUTO_BACKUP_INTERVAL_HOURS`)

See [ARCHITECTURE.md](ARCHITECTURE.md) for system boundaries, schema migrations, query/performance invariants, and security controls, and [SECURITY_PUBLIC_LAUNCH.md](SECURITY_PUBLIC_LAUNCH.md) for remote/public deployment hardening.

## Testing & Linting

Tests always run against isolated in-memory/temporary SQLite databases and temporary upload directories—never touching `data/inventory.db`:

```powershell
.\.venv\Scripts\pytest.exe -v
ruff check app run.py restore_backup.py
mypy app
```
