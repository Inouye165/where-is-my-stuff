"""CI-runnable regression test for v12 -> v17 upgrade, pre-migration backup scope, and rollback."""
from __future__ import annotations

import hashlib
from pathlib import Path
import sqlite3

from sqlalchemy import create_engine, event, text

from app.core.config import settings
from app.core.database import Base
from app.db.backup import BackupService
from app.db.migrations import LATEST_SCHEMA_VERSION, run_migrations


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_v12_upgrade_to_v17_and_full_zip_rollback_with_wal_replacement(tmp_path: Path, monkeypatch):
    data_dir = tmp_path / "data"
    uploads = data_dir / "uploads"
    for sub in ("originals", "thumbnails", "attachments"):
        (uploads / sub).mkdir(parents=True)
    backup_dir = data_dir / "backups"
    backup_dir.mkdir(parents=True)
    ext_backup_dir = tmp_path / "external_backups"
    ext_backup_dir.mkdir(parents=True)

    photo = uploads / "originals" / "v12_photo.jpg"
    photo.write_bytes(b"v12-photo-bytes")
    pdf = uploads / "attachments" / "v12_manual.pdf"
    pdf.write_bytes(b"%PDF-1.4 v12")
    photo_sha = _sha256(photo)
    pdf_sha = _sha256(pdf)

    db_path = data_dir / "inventory.db"
    monkeypatch.setattr(settings, "DATA_DIR", data_dir)
    monkeypatch.setattr(settings, "UPLOAD_DIR", uploads)
    monkeypatch.setattr(settings, "BACKUP_DIR", backup_dir)

    eng = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _pragmas(dbapi_conn, _rec):
        if isinstance(dbapi_conn, sqlite3.Connection):
            c = dbapi_conn.cursor()
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA busy_timeout=5000")
            c.close()

    try:
        Base.metadata.create_all(bind=eng)
        run_migrations(eng)
        with eng.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO locations (name, location_type, created_at, updated_at) "
                    "VALUES ('Synth Space', 'room', datetime('now'), datetime('now'))"
                )
            )
            loc_id = conn.execute(text("SELECT id FROM locations WHERE name='Synth Space'")).scalar()
            conn.execute(
                text(
                    "INSERT INTO items (name, location_id, quantity, status, item_photo, last_seen_at, created_at, updated_at) "
                    "VALUES ('V12 Legacy Unit', :lid, 3, 'stored', '/uploads/originals/v12_photo.jpg', "
                    "datetime('now'), datetime('now'), datetime('now'))"
                ),
                {"lid": loc_id},
            )
            # Rewind migrations to simulate v12 before upgrade.
            conn.execute(text("DELETE FROM schema_migrations WHERE version > 12"))
            conn.execute(text("DROP TABLE IF EXISTS items_fts_trigram"))
            conn.execute(text("DROP TABLE IF EXISTS items_fts"))
        eng.dispose()

        # 1. Take external full zip backup BEFORE upgrade
        svc = BackupService()
        meta = svc.create_full_backup_archive(
            source_db_path=db_path, upload_dir=uploads, backup_dir=ext_backup_dir
        )
        explicit_zip = ext_backup_dir / meta["filename"]
        ver = svc.restore_backup(archive_path=explicit_zip, target_data_dir=data_dir, verify_only=True)
        assert ver["verified"] is True and ver["has_uploads"] is True

        # 2. Upgrade v12 -> v17 and confirm pre-migration DB-only backup created
        eng2 = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False})
        try:
            upgraded = run_migrations(eng2)
            assert upgraded == LATEST_SCHEMA_VERSION == 17
            with eng2.connect() as conn:
                ic = conn.execute(text("PRAGMA integrity_check")).fetchall()
                assert len(ic) == 1 and ic[0][0] == "ok"
                assert len(conn.execute(text("PRAGMA foreign_key_check")).fetchall()) == 0
                assert conn.execute(text("SELECT name FROM items WHERE name='V12 Legacy Unit'")).fetchone() is not None
                assert int(conn.execute(text("SELECT COUNT(*) FROM items_fts WHERE items_fts MATCH 'Legacy'")).scalar() or 0) == 1
                assert int(conn.execute(text("SELECT COUNT(*) FROM items_fts_trigram WHERE items_fts_trigram MATCH 'gacy'")).scalar() or 0) == 1
        finally:
            eng2.dispose()

        pre_migs = sorted(backup_dir.glob("pre_migration_v12_to_v17_*.db"))
        assert len(pre_migs) == 1
        # Verify pre-migration file is SQLite DB-only (valid v12)
        c_pm = sqlite3.connect(f"file:{pre_migs[0].as_posix()}?mode=ro", uri=True)
        assert c_pm.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert int(c_pm.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]) == 12
        c_pm.close()

        # 3. Mutate uploads & create a stale WAL file, then roll back from EXPLICIT zip
        photo.write_bytes(b"post-upgrade-mutation")
        Path(f"{db_path}-wal").write_bytes(b"stale-v17-wal-bytes")
        res = svc.restore_backup(archive_path=explicit_zip, target_data_dir=data_dir, target_db_path=db_path)
        assert res["restored"] is True
        assert _sha256(photo) == photo_sha
        assert _sha256(pdf) == pdf_sha

        c_rb = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
        assert int(c_rb.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]) == 12
        assert c_rb.execute("SELECT name FROM items WHERE name='V12 Legacy Unit'").fetchone() is not None
        c_rb.close()
    finally:
        eng.dispose()
