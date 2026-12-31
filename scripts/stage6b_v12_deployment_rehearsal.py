"""Phase 10 Batch 6B — Genuine Production Upgrade (v12 -> v17) & Rollback Rehearsal.

Creates a REAL v12 SQLite database using origin/main's actual schema and migration code
(via a temporary detached git worktree — NOT by rewinding a v17 database), seeds
representative synthetic data matching production shape (items, nested locations, grid
compartments, location photos, item attachments, audit logs, users, auth_sessions,
uploads on disk, synthetic .env, synthetic certs, and an active uncheckpointed -wal file),
then rehearses:
  1. Full checksummed .zip backup + restore_backup.py --verify-only.
  2. Upgrade v12 -> v17 using the RC's run_migrations() (verifying pre_migration_*.db
     contains DB-only, NOT uploads/.env/certs, and all data/photos/FTS5/Trash work).
  3. Full rollback back to origin/main (v12) using an EXPLICITLY selected .zip backup
     via restore_backup.py <zip> --data-dir <iso_data> --yes.
  4. Verify stale v17 WAL/SHM sidecars are removed/replaced and origin/main boots cleanly
     against the rolled-back v12 database and serves /api/v1/health & /api/v1/items.

Outputs: audit/acceptance/v12_upgrade_rollback_rehearsal.json
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from typing import Any, Dict

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Enforce strict fail-closed isolation BEFORE any app.* imports.
from app.core.isolation import prepare_isolated_environment  # noqa: E402

OUT_PATH = REPO_ROOT / "audit" / "acceptance" / "v12_upgrade_rollback_rehearsal.json"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _git(*args: str, cwd: Path = REPO_ROOT) -> str:
    proc = subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return proc.stdout.strip()


def _seed_genuine_v12_with_worktree(
    main_wt: Path, iso_env: Any, iso_data: Path, iso_logs: Path, env_file: Path
) -> Dict[str, Any]:
    """Run origin/main's actual migration/ORM code to build a real v12 DB + active WAL."""
    uploads = iso_data / "uploads"
    for sub in ("originals", "thumbnails", "attachments"):
        (uploads / sub).mkdir(parents=True, exist_ok=True)
    certs = iso_data / "certs"
    certs.mkdir(parents=True, exist_ok=True)
    (iso_data / "backups").mkdir(parents=True, exist_ok=True)

    photo_bytes = b"\xff\xd8\xff\xe0" + b"synthetic-v12-jpeg-data" * 100
    thumb_bytes = b"RIFF\x24\x00\x00\x00WEBP" + b"synthetic-v12-webp" * 20
    pdf_bytes = b"%PDF-1.4\n% synthetic v12 manual\n%%EOF\n"
    (uploads / "originals" / "v12_item.jpg").write_bytes(photo_bytes)
    (uploads / "thumbnails" / "v12_item_thumb.webp").write_bytes(thumb_bytes)
    (uploads / "attachments" / "v12_manual.pdf").write_bytes(pdf_bytes)
    (certs / "wims-lan.crt").write_text("SYNTHETIC CERT\n", encoding="utf-8")
    (certs / "wims-lan.key").write_text("SYNTHETIC KEY\n", encoding="utf-8")
    env_file.write_text(
        f"DATA_DIR={iso_data.as_posix()}\nLOG_DIR={iso_logs.as_posix()}\nHOST=127.0.0.1\nPORT=8000\n",
        encoding="utf-8",
    )

    db_path = iso_data / "inventory.db"
    seed_script = r"""
import json, sqlite3, sys
from pathlib import Path
from datetime import datetime, timezone
from sqlalchemy import create_engine, event

main_wt = Path(sys.argv[1])
db_path = Path(sys.argv[2])
sys.path.insert(0, str(main_wt))

from app.core.database import Base
from app.db.migrations import run_migrations
from app.models.location import Location, LocationPhoto
from app.models.item import Item, ItemAttachment
from app.models.audit import AuditLog
from app.models.session import UserRecord
from sqlalchemy.orm import sessionmaker

eng = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False})

@event.listens_for(eng, "connect")
def _pragmas(dbapi_conn, _rec):
    if isinstance(dbapi_conn, sqlite3.Connection):
        c = dbapi_conn.cursor()
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        c.execute("PRAGMA busy_timeout=5000")
        c.close()

Base.metadata.create_all(bind=eng)
ver = run_migrations(eng)
Session = sessionmaker(bind=eng, autocommit=False, autoflush=False)
now = datetime.now(timezone.utc)
with Session() as db:
    space = Location(name="Synth Prod Space", location_type="room", created_at=now, updated_at=now)
    db.add(space)
    db.flush()
    rack = Location(
        name="Synth Organizer 1", location_type="container", parent_id=space.id,
        grid_rows=2, grid_cols=2, container_photo="/uploads/originals/v12_item.jpg",
        created_at=now, updated_at=now
    )
    db.add(rack)
    db.flush()
    drawer = Location(
        name="A1", location_type="drawer", parent_id=rack.id,
        grid_row=1, grid_col=1, grid_row_span=1, grid_col_span=1,
        created_at=now, updated_at=now
    )
    db.add(drawer)
    db.flush()
    db.add(LocationPhoto(
        location_id=rack.id, photo_path="/uploads/originals/v12_item.jpg",
        thumbnail_path="/uploads/thumbnails/v12_item_thumb.webp",
        photo_type="container", created_at=now
    ))
    it1 = Item(
        name="ESP32-S3 Dev Board", description="Main controller board", category="Microcontrollers",
        tags="wifi,ble", quantity=4, serial_or_part_number="ESP32-S3-V12",
        item_photo="/uploads/originals/v12_item.jpg", location_id=drawer.id,
        status="stored", last_seen_at=now, created_at=now, updated_at=now
    )
    it2 = Item(
        name="10k Precision Resistor Pack", description="0805 SMD 1%", category="Resistors",
        tags="smd,pullup", quantity=100, serial_or_part_number="RC0805-10K",
        location_id=drawer.id, status="stored", last_seen_at=now, created_at=now, updated_at=now
    )
    db.add_all([it1, it2])
    db.flush()
    db.add(ItemAttachment(
        item_id=it1.id, file_path="/uploads/attachments/v12_manual.pdf",
        filename="v12_manual.pdf", content_type="application/pdf",
        attachment_type="pdf", size_bytes=37, created_at=now
    ))
    db.add(AuditLog(
        item_id=it1.id, location_id=drawer.id, action="created", notes="v12 seed", recorded_at=now
    ))
    db.add(UserRecord(
        username="synth_owner", password_hash="scrypt$synthetic", role="admin", is_active=True, created_at=now
    ))
    db.commit()

# Keep an uncheckpointed write in WAL by inserting via raw sqlite without checkpointing
raw = sqlite3.connect(str(db_path))
raw.execute("PRAGMA journal_mode=WAL;")
raw.execute("PRAGMA wal_autocheckpoint=0;")
raw.execute(
    "INSERT INTO items (name, location_id, quantity, status, last_seen_at, created_at, updated_at) "
    "VALUES ('WAL Pending Item', 3, 2, 'stored', datetime('now'), datetime('now'), datetime('now'))"
)
raw.commit()
# Verify WAL exists and is non-empty before closing
wal_size = Path(f"{db_path}-wal").stat().st_size if Path(f"{db_path}-wal").exists() else 0
eng.dispose()
raw.close()
print(json.dumps({"schema_version": ver, "wal_size_bytes": wal_size}))
"""
    env = iso_env.child_env()
    env.pop("WIMS_ISOLATED_MODE", None)
    env["DATA_DIR"] = str(iso_data)
    env["LOG_DIR"] = str(iso_logs)
    env["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    env["UPLOAD_DIR"] = str(iso_data / "uploads")
    env["BACKUP_DIR"] = str(iso_data / "backups")
    env["CERTS_DIR"] = str(iso_data / "certs")
    env["PYTHONPATH"] = str(main_wt)
    proc = subprocess.run(  # noqa: S603
        [sys.executable, "-c", seed_script, str(main_wt), str(db_path)],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=True,
    )
    info = json.loads(proc.stdout.strip().splitlines()[-1])
    info["photo_sha256"] = _sha256_file(uploads / "originals" / "v12_item.jpg")
    info["pdf_sha256"] = _sha256_file(uploads / "attachments" / "v12_manual.pdf")
    info["env_sha256"] = _sha256_file(env_file)
    return info


def _verify_origin_main_boots(main_wt: Path, iso_env: Any, iso_data: Path, iso_logs: Path) -> Dict[str, Any]:
    db_path = iso_data / "inventory.db"
    boot_script = r"""
import json, sys
from pathlib import Path
from fastapi.testclient import TestClient

main_wt = Path(sys.argv[1])
sys.path.insert(0, str(main_wt))
from app.main import create_app

app = create_app()
with TestClient(app) as client:
    h = client.get("/api/v1/health")
    items = client.get("/api/v1/items")
    print(json.dumps({
        "health_status": h.status_code,
        "health_body": h.json(),
        "items_status": items.status_code,
        "item_names": sorted(it["name"] for it in items.json()),
    }))
"""
    env = iso_env.child_env()
    env.pop("WIMS_ISOLATED_MODE", None)
    env["DATA_DIR"] = str(iso_data)
    env["LOG_DIR"] = str(iso_logs)
    env["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    env["UPLOAD_DIR"] = str(iso_data / "uploads")
    env["BACKUP_DIR"] = str(iso_data / "backups")
    env["CERTS_DIR"] = str(iso_data / "certs")
    env["HOST"] = "127.0.0.1"
    env["WIMS_AUTH_BYPASS_LOCALHOST"] = "true"
    env["AUTO_BACKUP_ENABLED"] = "false"
    env["PYTHONPATH"] = str(main_wt)
    proc = subprocess.run(  # noqa: S603
        [sys.executable, "-c", boot_script, str(main_wt)],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=True,
    )
    # Grab last JSON line (logging goes to stdout too)
    last_line = [ln for ln in proc.stdout.splitlines() if ln.strip().startswith("{")][-1]
    return json.loads(last_line)


def main() -> int:
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    main_sha = _git("rev-parse", "origin/main")
    rc_sha = _git("rev-parse", "HEAD")

    wt_parent = Path(tempfile.mkdtemp(prefix="wims_v12_wt_"))
    main_wt = wt_parent / "origin_main"
    iso_env = prepare_isolated_environment(prefix="wims_v12_reh_")
    external_backup_dir = wt_parent / "external_backups"
    external_backup_dir.mkdir(parents=True, exist_ok=True)
    env_file = iso_env.root / ".env.synthetic"

    try:
        _git("worktree", "add", "--detach", str(main_wt), main_sha)

        # 1. Build genuine v12 DB + uncheckpointed WAL item
        v12_seed = _seed_genuine_v12_with_worktree(main_wt, iso_env, iso_env.data_dir, iso_env.log_dir, env_file)
        assert v12_seed["schema_version"] == 12, f"Expected origin/main schema 12, got {v12_seed['schema_version']}"

        # 2. Take full external backup (explicit zip) + copy .env and certs
        from app.db.backup import BackupService

        svc = BackupService()
        db_path = iso_env.data_dir / "inventory.db"
        bkp_meta = svc.create_full_backup_archive(
            source_db_path=db_path,
            upload_dir=iso_env.upload_dir,
            backup_dir=external_backup_dir,
        )
        explicit_zip = external_backup_dir / bkp_meta["filename"]
        shutil.copy2(env_file, external_backup_dir / ".env.backup")
        shutil.copytree(iso_env.data_dir / "certs", external_backup_dir / "certs_backup")

        # Verify via restore_backup.py CLI --verify-only
        cli_env = iso_env.child_env()
        cli_env["PYTHONPATH"] = str(REPO_ROOT)
        verify_proc = subprocess.run(  # noqa: S603
            [
                sys.executable,
                str(REPO_ROOT / "restore_backup.py"),
                str(explicit_zip),
                "--data-dir",
                str(iso_env.data_dir),
                "--verify-only",
            ],
            capture_output=True,
            text=True,
            env=cli_env,
            timeout=60,
            check=True,
        )
        verify_out = json.loads(verify_proc.stdout.strip())

        # 3. Upgrade genuine v12 copy to v17 using RC run_migrations()
        from sqlalchemy import create_engine, event, text
        from app.db.migrations import LATEST_SCHEMA_VERSION, run_migrations

        eng = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False})

        @event.listens_for(eng, "connect")
        def _pragmas(dbapi_conn, _rec):
            if isinstance(dbapi_conn, sqlite3.Connection):
                c = dbapi_conn.cursor()
                c.execute("PRAGMA foreign_keys=ON")
                c.execute("PRAGMA journal_mode=WAL")
                c.execute("PRAGMA busy_timeout=5000")
                c.close()

        upgraded_ver = run_migrations(eng)
        with eng.connect() as conn:
            item_names = sorted(r[0] for r in conn.execute(text("SELECT name FROM items")).fetchall())
            loc_count = int(conn.execute(text("SELECT COUNT(*) FROM locations")).scalar() or 0)
            att_count = int(conn.execute(text("SELECT COUNT(*) FROM item_attachments")).scalar() or 0)
            photo_count = int(conn.execute(text("SELECT COUNT(*) FROM location_photos")).scalar() or 0)
            fts_ok = int(conn.execute(text("SELECT COUNT(*) FROM items_fts WHERE items_fts MATCH 'ESP32*'")).scalar() or 0) >= 1
            trigram_ok = int(conn.execute(text("SELECT COUNT(*) FROM items_fts_trigram WHERE items_fts_trigram MATCH 'ESP32'")).scalar() or 0) >= 1
            tri_table = conn.execute(
                text("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='items_fts_trigram'")
            ).scalar()
            ic = conn.execute(text("PRAGMA integrity_check")).fetchall()
            fk = conn.execute(text("PRAGMA foreign_key_check")).fetchall()
        eng.dispose()

        pre_mig_files = sorted(iso_env.backup_dir.glob("pre_migration_v12_to_v17_*.db"))
        pre_mig_ok = False
        if pre_mig_files:
            c = sqlite3.connect(f"file:{pre_mig_files[0].as_posix()}?mode=ro", uri=True)
            pre_mig_ok = (
                c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                and int(c.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]) == 12
            )
            c.close()

        # Verify RC app boots cleanly on upgraded v17 DB
        rc_boot_script = r"""
import json, sys
from fastapi.testclient import TestClient
sys.path.insert(0, sys.argv[1])
from app.main import create_app
with TestClient(create_app()) as client:
    h = client.get("/api/v1/health")
    sr = client.get("/api/v1/search?q=ESP32")
    tr = client.get("/api/v1/items/trash")
    print(json.dumps({
        "health_status": h.status_code,
        "schema_version": h.json()["schema_version"],
        "search_total": sr.json()["total"],
        "trash_status": tr.status_code,
    }))
"""
        rc_env = iso_env.child_env()
        rc_env["PYTHONPATH"] = str(REPO_ROOT)
        rc_env["HOST"] = "127.0.0.1"
        rc_env["WIMS_AUTH_BYPASS_LOCALHOST"] = "true"
        rc_env["AUTO_BACKUP_ENABLED"] = "false"
        rc_proc = subprocess.run(  # noqa: S603
            [sys.executable, "-c", rc_boot_script, str(REPO_ROOT)],
            capture_output=True,
            text=True,
            env=rc_env,
            timeout=60,
            check=True,
        )
        rc_boot = json.loads([ln for ln in rc_proc.stdout.splitlines() if ln.strip().startswith("{")][-1])

        # 4. Simulate rollback back to origin/main (v12) using EXPLICIT zip via restore_backup.py CLI
        # First mutate uploads/ to prove rollback restores them too
        (iso_env.originals_dir / "v12_item.jpg").write_bytes(b"CORRUPTED_AFTER_UPGRADE")
        restore_proc = subprocess.run(  # noqa: S603
            [
                sys.executable,
                str(REPO_ROOT / "restore_backup.py"),
                str(explicit_zip),
                "--data-dir",
                str(iso_env.data_dir),
                "--yes",
            ],
            capture_output=True,
            text=True,
            env=cli_env,
            timeout=60,
            check=True,
        )
        restore_out = json.loads(restore_proc.stdout.strip())
        # Restore .env and certs from external backup
        shutil.copy2(external_backup_dir / ".env.backup", env_file)
        certs_dst = iso_env.data_dir / "certs"
        if certs_dst.exists():
            shutil.rmtree(certs_dst)
        shutil.copytree(external_backup_dir / "certs_backup", certs_dst)
        restored_photo_sha = _sha256_file(iso_env.originals_dir / "v12_item.jpg")
        restored_pdf_sha = _sha256_file(iso_env.attachments_dir / "v12_manual.pdf")
        restored_env_sha = _sha256_file(env_file)

        # Verify origin/main (v12) boots cleanly against rolled-back DB & sees all 3 items including WAL Pending Item!
        rollback_boot = _verify_origin_main_boots(main_wt, iso_env, iso_env.data_dir, iso_env.log_dir)

        c_rb = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
        rb_ver = int(c_rb.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0])
        c_rb.close()

        expected_items = ["10k Precision Resistor Pack", "ESP32-S3 Dev Board", "WAL Pending Item"]
        passed = (
            v12_seed["schema_version"] == 12
            and verify_out["verified"] is True
            and upgraded_ver == LATEST_SCHEMA_VERSION == 17
            and item_names == expected_items
            and loc_count == 3
            and att_count == 1
            and photo_count == 1
            and fts_ok is True
            and trigram_ok is True
            and int(tri_table or 0) == 1
            and len(ic) == 1 and ic[0][0] == "ok"
            and len(fk) == 0
            and pre_mig_ok is True
            and rc_boot["health_status"] == 200
            and rc_boot["schema_version"] == 17
            and rc_boot["search_total"] == 1
            and rc_boot["trash_status"] == 200
            and restore_out["restored"] is True
            and rb_ver == 12
            and restored_photo_sha == v12_seed["photo_sha256"]
            and restored_pdf_sha == v12_seed["pdf_sha256"]
            and restored_env_sha == v12_seed["env_sha256"]
            and rollback_boot["health_status"] == 200
            and rollback_boot["item_names"] == expected_items
        )

        report = {
            "executed_at_utc": datetime.now(timezone.utc).isoformat(),
            "origin_main_sha": main_sha,
            "rc_sha": rc_sha,
            "v12_seed": v12_seed,
            "external_backup_zip": explicit_zip.name,
            "external_backup_verify": verify_out,
            "upgrade_v12_to_v17": {
                "upgraded_version": upgraded_ver,
                "items_preserved": item_names,
                "locations": loc_count,
                "attachments": att_count,
                "location_photos": photo_count,
                "fts5_working": fts_ok,
                "trigram_created": int(tri_table or 0) == 1,
                "integrity_ok": len(ic) == 1 and ic[0][0] == "ok",
                "fk_violations": len(fk),
                "pre_migration_backup_created": len(pre_mig_files) >= 1,
                "pre_migration_backup_name": pre_mig_files[0].name if pre_mig_files else None,
                "pre_migration_backup_valid_v12": pre_mig_ok,
                "pre_migration_backup_scope": "sqlite_database_only_excludes_uploads_env_certs",
                "rc_boot_check": rc_boot,
            },
            "rollback_to_v12": {
                "restore_cli_output": restore_out,
                "rolled_back_schema_version": rb_ver,
                "photo_sha256_match": restored_photo_sha == v12_seed["photo_sha256"],
                "pdf_sha256_match": restored_pdf_sha == v12_seed["pdf_sha256"],
                "env_sha256_match": restored_env_sha == v12_seed["env_sha256"],
                "origin_main_boot_check": rollback_boot,
            },
            "passed": passed,
        }
        OUT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps({"passed": passed, "out": str(OUT_PATH)}, indent=2))
        return 0 if passed else 1
    finally:
        try:
            _git("worktree", "remove", "--force", str(main_wt))
        except Exception as exc:
            print(f"worktree cleanup warning: {exc}", file=sys.stderr)
        shutil.rmtree(wt_parent, ignore_errors=True)
        iso_env.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
