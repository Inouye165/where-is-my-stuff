# WhereIsMyStuff (WIMS) — Phase 10 Deployment & Rollback Runbook (Windows PowerShell)

> **DO NOT EXECUTE** these steps automatically during verification. These commands are for the host owner during a planned household upgrade window on `D:\inventory`.

## Key Verified Facts

- **Installed production schema (verified read-only via temp copy on 2026-12-31):** **v12** (`012_auth_sessions_and_users`, matching `origin/main` commit `ada16e1ade60efc5ef55a9d6800aaf0dfe878cfe` / service worker `wims-shell-v71`).
- **Release candidate schema:** **v17** (`017_batch6_trash_search_integrity`, service worker `wims-shell-v81`).
- **Actual upgrade path:** **v12 → v13 → v14 → v15 → v16 → v17** (NOT v16 → v17).
- **Important WAL note:** Production `D:\inventory\data\inventory.db-wal` was **4.12 MB** (uncheckpointed). Always stop WIMS cleanly and take a **full SQLite online backup `.zip`** (which checkpoints/includes committed WAL transactions via SQLite's backup API) before changing code.
- **Important pre-migration backup scope:** When WIMS upgrades from v12 → v17 on startup, `run_migrations()` automatically creates `data\backups\pre_migration_v12_to_v17_<timestamp>.db`. That file contains the **SQLite database ONLY** — it does **NOT** include `data\uploads\`, `.env`, or `data\certs\`. You **MUST** create a full `.zip` backup + separate copies of `.env` and `data\certs\` before upgrading.
- **Automatic Trash permanent deletion:** Remains **DISABLED** by default (`TRASH_AUTO_PURGE_ENABLED="false"`).
- **Legacy script notice:** `clean_and_rebuild_db.py` is preserved untouched. Do not run it against production.

---

## Host-Specific Notes (Verified Read-Only 2026-12-31)

- **Available local volumes:**
  - `D:\` (NTFS Fixed, 156.0 GB free) — hosts `D:\inventory` (do **not** rely on this as your only backup destination).
  - `C:\` (NTFS Fixed, 253.9 GB free) — separate physical/logical volume; suitable for a fast local staging backup, though still inside the same PC chassis.
  - `E:\` (FAT32 Removable, 28.7 GB total / 23.4 GB free) — suitable for an immediate **off-disk** copy of WIMS (~180 MB per full backup archive, well under FAT32's 4 GB single-file limit). For true off-device disaster recovery, also store an encrypted copy on a separate NAS, external USB SSD (NTFS/exFAT), or encrypted cloud vault.
- **Credential strengthening (`SEC-02`):** Replace the 4-digit `WIMS_ACCESS_PIN` in `D:\inventory\.env` with a strong 16+ character passphrase (e.g., generated via password manager) immediately before restarting on v17.
- **Windows log permissions (`SEC-01`):** `D:\inventory\logs` currently inherits `Authenticated Users:(I)(M)` and `BUILTIN\Users:(I)(RX)`. To restrict access to Administrators, SYSTEM, and the current owner:
  ```powershell
  icacls D:\inventory\logs /inheritance:r /grant:r "Administrators:(OI)(CI)F" "SYSTEM:(OI)(CI)F" "${env:USERNAME}:(OI)(CI)F"
  ```
- **Legacy maintenance script (`SAF-01`):** Archive or delete `D:\inventory\clean_and_rebuild_db.py` once you confirm it is no longer needed.

---

## 1. Pre-Deployment Verification (Read-Only)

```powershell
Set-Location D:\inventory
git status --short
git rev-parse HEAD
git branch --show-current
Get-ChildItem D:\inventory\data\inventory.db* | Select-Object Name, Length, LastWriteTimeUtc
Get-Process python* -ErrorAction SilentlyContinue | Select-Object Id, ProcessName, StartTime, Path
# Check if anything is listening on WIMS HTTP (8000) or HTTPS (8443)
Get-NetTCPConnection -LocalPort 8000,8443 -State Listen -ErrorAction SilentlyContinue | Select-Object LocalAddress, LocalPort, OwningProcess
```

Record the current commit SHA so you have an exact rollback target:

```powershell
$RollbackSha = git rev-parse HEAD
Write-Host "Recorded rollback commit: $RollbackSha"
```

---

## 2. Create a Complete External Backup

Pick an explicit off-device or secondary-drive backup folder (example: `E:\WIMS_Backups\pre_phase10_20261231`). Create it first:

```powershell
$BackupRoot = "E:\WIMS_Backups\pre_phase10_$(Get-Date -Format 'yyyyMMdd_HHmmss')"
New-Item -ItemType Directory -Path $BackupRoot -Force | Out-Null

# 1. Create a verified full SQLite + uploads/ .zip archive using Python's online backup API
#    and write metadata directly to backup_meta.json (avoids stdout logging breaking ConvertFrom-Json)
$MetaPath = Join-Path $BackupRoot "backup_meta.json"
D:\inventory\.venv\Scripts\python.exe -c @"
import json
from pathlib import Path
from app.db.backup import BackupService
meta = BackupService().create_full_backup_archive(
    source_db_path=Path(r'D:\inventory\data\inventory.db'),
    upload_dir=Path(r'D:\inventory\data\uploads'),
    backup_dir=Path(r'$BackupRoot'),
)
Path(r'$MetaPath').write_text(json.dumps(meta, indent=2), encoding='utf-8')
"@
$BackupResult = Get-Content $MetaPath -Raw | ConvertFrom-Json

$ExplicitZip = Join-Path $BackupRoot $BackupResult.filename
Write-Host "Created explicit backup archive: $ExplicitZip"

# 2. Back up configuration and local TLS certificates separately (NOT inside the .zip)
Copy-Item D:\inventory\.env -Destination (Join-Path $BackupRoot ".env.backup") -Force
Copy-Item D:\inventory\data\certs -Destination (Join-Path $BackupRoot "certs_backup") -Recurse -Force
```

> **Security:** Treat `.env.backup` and `certs_backup\` as sensitive secrets. Do not copy them to public cloud shares unencrypted.

---

## 3. Verify the Explicit Backup Archive

Always verify the **exact** backup path (never use wildcards). Note that `restore_backup.py` is introduced in Phase 10 (not present on `origin/main` v12), so pre-upgrade verification uses Python's stdlib `zipfile` + `sqlite3` check:

```powershell
D:\inventory\.venv\Scripts\python.exe -c @"
import hashlib, json, sqlite3, tempfile, zipfile
from pathlib import Path
zp = Path(r'$ExplicitZip')
with zipfile.ZipFile(zp, 'r') as zf:
    assert zf.testzip() is None, 'CRC failure'
    manifest = json.loads(zf.read('manifest.json').decode('utf-8'))
    for name, expected in manifest['files'].items():
        actual = hashlib.sha256(zf.read(name)).hexdigest()
        assert actual.lower() == expected.lower(), f'SHA mismatch: {name}'
    with tempfile.TemporaryDirectory() as td:
        dbp = Path(td) / 'inventory.db'
        dbp.write_bytes(zf.read('inventory.db'))
        c = sqlite3.connect(str(dbp))
        assert c.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert len(c.execute('PRAGMA foreign_key_check').fetchall()) == 0
        c.close()
print(json.dumps({'verified': True, 'files': len(manifest['files']), 'archive': zp.name}))
"@
Get-FileHash "$ExplicitZip" -Algorithm SHA256 | Tee-Object -FilePath (Join-Path $BackupRoot "archive.sha256.txt")
```

Confirm the JSON output reports `"verified": true` before proceeding. After Step 5 pulls the release, `restore_backup.py` is available for `--verify-only` or full rollback.

---

## 4. Stop WIMS Cleanly

Stop any running WIMS foreground window (`Ctrl+C`), scheduled task, or server process listening on ports 8000 / 8443:

```powershell
# If started via Windows Task Scheduler (check task name if installed)
# Stop-ScheduledTask -TaskName "WIMS Inventory" -ErrorAction SilentlyContinue

# Confirm nothing is still listening on 8000 or 8443
Get-NetTCPConnection -LocalPort 8000,8443 -State Listen -ErrorAction SilentlyContinue
```

Do **not** proceed while a WIMS process is still running.

---

## 5. Install the Verified Release

```powershell
Set-Location D:\inventory
git fetch origin
git checkout main
git pull --ff-only origin main
git rev-parse HEAD  # Confirm this matches the verified merged commit SHA

# Install pinned runtime dependencies from requirements.lock
D:\inventory\.venv\Scripts\python.exe -m pip install -r D:\inventory\requirements.lock
```

Verify `.env` is still intact (and optionally strengthen `WIMS_ACCESS_PIN` to a 16+ character passphrase per `SEC-02`, and keep `TRASH_AUTO_PURGE_ENABLED="false"`).

---

## 6. Apply Supported Migrations (v12 → v17)

When WIMS starts, `run_migrations()` automatically:
1. Acquires a cross-process migration lock.
2. Creates a DB-only snapshot `data\backups\pre_migration_v12_to_v17_<UTC>.db` and verifies its integrity.
3. Applies migrations `v13`, `v14`, `v15`, `v16`, and `v17` (including FTS5 + trigram search indexes, soft-delete Trash columns, and integrity triggers/constraints).

Start WIMS in the foreground first to watch migration logs cleanly:

```powershell
Set-Location D:\inventory
.\inventory.ps1
```

Watch the console for:
- `Created pre-migration backup pre_migration_v12_to_v17_...db`
- `Applying database migration v13` through `v17`
- `WIMS startup complete (schema_version=17, ...)`

---

## 7. Post-Upgrade Verification Checks

In a second PowerShell window:

```powershell
$Health = Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/v1/health"
$Health | Format-List
```

Confirm:
- `status` = `healthy`
- `database` = `ok`
- `uploads_writable` = `True`
- `schema_version` = `17`
- `expected_schema_version` = `17`
- `grid_unique_index_present` = `True`

Then verify in the browser (desktop + physical iPhone Safari):
1. Sign in with your passphrase/PIN.
2. Verify item count matches pre-upgrade count (**201** or your current count before upgrade) and photos load cleanly.
3. Search for a known part (e.g., an existing item name) and a partial/mid-token substring.
4. Open a container grid view, a drawer photo strip, and an item detail page.
5. Open **Trash** (confirm accessible and empty unless you deleted an item).
6. Run one manual full backup check (or wait for auto-backup) and confirm it completes cleanly.
7. Run the physical iPhone Safari acceptance checklist (below) before considering household deployment complete.

---

## 8. Safe Rollback Procedure (Back to v12)

If any problem occurs after upgrading:

1. **Stop WIMS** cleanly and confirm ports 8000 / 8443 are free.
2. **Restore the explicitly selected full `.zip` backup FIRST** while the Phase 10 `restore_backup.py` CLI is still checked out (never use wildcards; `restore_backup.py` is not on `origin/main` v12, and it handles WAL/SHM/journal sidecar replacement and SHA-256 verification automatically):

   ```powershell
   Set-Location D:\inventory
   D:\inventory\.venv\Scripts\python.exe D:\inventory\restore_backup.py "$ExplicitZip" --data-dir D:\inventory\data --yes
   ```

3. **Checkout the recorded pre-upgrade commit** (`$RollbackSha`, e.g., `ada16e1ade60efc5ef55a9d6800aaf0dfe878cfe`) and reinstall its pinned dependencies:

   ```powershell
   Set-Location D:\inventory
   git checkout "$RollbackSha"
   D:\inventory\.venv\Scripts\python.exe -m pip install -r D:\inventory\requirements.lock
   ```

4. **Restore `.env` and `certs\` if modified:**

   ```powershell
   Copy-Item (Join-Path $BackupRoot ".env.backup") -Destination D:\inventory\.env -Force
   if (Test-Path (Join-Path $BackupRoot "certs_backup")) {
       if (Test-Path D:\inventory\data\certs) { Remove-Item D:\inventory\data\certs -Recurse -Force }
       Copy-Item (Join-Path $BackupRoot "certs_backup") -Destination D:\inventory\data\certs -Recurse -Force
   }
   ```

5. **Restart WIMS** and confirm health reports `"schema_version": 12` and `"status": "healthy"`:

   ```powershell
   .\inventory.ps1
   # In a second window:
   Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/v1/health" | Format-List
   ```

---

## Physical iPhone Safari Acceptance Checklist (Owner Action)

Automated WebKit emulation on Windows does **not** replace physical iPhone Safari verification. On a real iPhone over your trusted LAN/Tailscale URL:

- [ ] Load WIMS in Safari and sign in (check keyboard handling & autofill).
- [ ] Add to Home Screen / PWA launch renders correctly with safe-area notch padding.
- [ ] Search, Catalog pagination, and Item Detail views scroll smoothly without horizontal clipping.
- [ ] Take/upload a real photo (HEIC/JPEG), confirm EXIF orientation & thumbnail rendering.
- [ ] Open a container grid & drawer photo strip; verify touch targets are comfortable to tap.
- [ ] Open Trash, verify readability, restore a test item, confirm it returns to search.
- [ ] Toggle VoiceOver briefly on Home, Search, and Trash to verify announced labels.
- [ ] Confirm dark & light modes are legible outdoors/indoors.
- [ ] Test brief Wi-Fi disconnect/reconnect; confirm offline banner appears and clears cleanly.
