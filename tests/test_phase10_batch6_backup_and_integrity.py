"""Phase 10 Batch 6 backup, SAF-12 pruning, and synthetic off-device mirror tests.

NOTE: These tests use physically separate disposable temporary directories to
simulate off-device backup replication and failure modes. They are synthetic
simulations and do NOT configure or validate an owner's real external backup target.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import sqlite3
import time
import zipfile

import pytest

from app.core.exceptions import BadRequestError
from app.db.backup import BackupService


def _make_sample_db(db_path: Path) -> None:
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
    conn.execute("INSERT INTO items (id, name) VALUES (1, 'Backup Drill Multimeter')")
    conn.commit()
    conn.close()


def _mirror_backup_to_target(local_archive: Path, off_device_dir: Path) -> Path:
    if not off_device_dir.exists() or not off_device_dir.is_dir():
        raise OSError(f"Off-device destination unavailable: {off_device_dir}")
    dest = off_device_dir / local_archive.name
    tmp = off_device_dir / f".{local_archive.name}.tmp"
    shutil.copy2(local_archive, tmp)
    os.replace(tmp, dest)
    return dest


def test_saf12_deterministic_pruning_and_pre_migration_retention(tmp_path: Path):
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    svc = BackupService()

    # Create 6 hot backups with identical mtime to test filename tie-breaker determinism
    fixed_ts = time.time() - 100
    for i in range(6):
        p = backup_dir / f"inventory_backup_20261201T00000{i}Z_aa000{i}.db"
        p.write_bytes(b"db")
        os.utime(p, (fixed_ts, fixed_ts))
    svc._prune_old_backups(backup_dir, max_keep=3, pattern="inventory_backup_*.db")
    remaining = sorted(p.name for p in backup_dir.glob("inventory_backup_*.db"))
    assert len(remaining) == 3
    assert remaining == [
        "inventory_backup_20261201T000003Z_aa0003.db",
        "inventory_backup_20261201T000004Z_aa0004.db",
        "inventory_backup_20261201T000005Z_aa0005.db",
    ]

    # Create 8 pre_migration backups -> pruned conservatively to max(5, max_keep)
    for i in range(8):
        p = backup_dir / f"pre_migration_v16_to_v17_20261201T00000{i}Z.db"
        p.write_bytes(b"premig")
        os.utime(p, (fixed_ts + i, fixed_ts + i))
    svc._prune_old_backups(backup_dir, max_keep=5, pattern="pre_migration_*.db")
    assert len(list(backup_dir.glob("pre_migration_*.db"))) == 5


def test_synthetic_off_device_backup_simulation_and_failure_preservation(tmp_path: Path):
    src_db = tmp_path / "local" / "inventory.db"
    src_db.parent.mkdir(parents=True)
    uploads = tmp_path / "local" / "uploads"
    (uploads / "originals").mkdir(parents=True)
    (uploads / "originals" / "sample.jpg").write_bytes(b"\xff\xd8\xff\xe0synthetic-jpeg")
    local_backups = tmp_path / "local" / "backups"
    off_device_ok = tmp_path / "synthetic_off_device_ok"
    off_device_ok.mkdir()
    off_device_missing = tmp_path / "synthetic_off_device_missing"

    _make_sample_db(src_db)
    svc = BackupService()

    # 1. Create valid full backup locally and replicate to isolated synthetic off-device dir
    meta = svc.create_full_backup_archive(
        source_db_path=src_db,
        upload_dir=uploads,
        backup_dir=local_backups,
        max_keep=2,
    )
    local_zip = local_backups / meta["filename"]
    assert local_zip.is_file()
    mirrored = _mirror_backup_to_target(local_zip, off_device_ok)
    assert mirrored.is_file()
    assert svc.restore_backup(mirrored, tmp_path / "verify_ok", verify_only=True)["verified"] is True

    # 2. Unavailable off-device destination must fail loudly while preserving local last-known-good backup
    with pytest.raises(OSError):
        _mirror_backup_to_target(local_zip, off_device_missing)
    assert local_zip.is_file()
    assert svc.restore_backup(local_zip, tmp_path / "verify_after_miss", verify_only=True)["verified"] is True

    # 3. Corrupted archive in off-device target is rejected on verify/restore; local copy remains valid
    corrupt_copy = off_device_ok / "corrupt_mirror.zip"
    corrupt_copy.write_bytes(local_zip.read_bytes()[:-64])
    with pytest.raises((BadRequestError, zipfile.BadZipFile)):
        svc.restore_backup(corrupt_copy, tmp_path / "verify_corrupt", verify_only=True)
    assert svc.restore_backup(local_zip, tmp_path / "verify_good_still", verify_only=True)["verified"] is True

    # 4. Failed local backup attempt (unwritable/file-blocked target) does NOT destroy last known good backup
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("blocker", encoding="utf-8")
    with pytest.raises(OSError):
        svc.create_full_backup_archive(
            source_db_path=src_db,
            upload_dir=uploads,
            backup_dir=blocker,
        )
    assert svc.get_runtime_status()["consecutive_failures"] >= 1
    assert local_zip.is_file()


def test_reviewer_e_isolation_guards_and_settings_data_dir_derivation(tmp_path: Path):
    from app.core.config import Settings
    from app.core.isolation import validate_isolated_paths

    # \\?\UNC\localhost\D$\... must be rejected as targeting loopback admin share (Windows path semantics)
    if os.name == "nt":
        with pytest.raises(RuntimeError):
            validate_isolated_paths(
                Path(r"D:\inventory"),
                data_dir=Path(r"\\?\UNC\localhost\D$\inventory\data"),
                log_dir=tmp_path / "l",
                database_url="sqlite:///:memory:",
                upload_dir=tmp_path / "u",
                backup_dir=tmp_path / "b",
                certs_dir=tmp_path / "c",
            )

    # Subdir override pointing at production root must be rejected (cross-platform)
    prod_root = tmp_path / "fake_prod_root"
    with pytest.raises(RuntimeError):
        validate_isolated_paths(
            prod_root,
            data_dir=tmp_path / "iso_data",
            log_dir=tmp_path / "iso_data" / "logs",
            database_url="sqlite:///:memory:",
            upload_dir=tmp_path / "iso_data" / "uploads",
            backup_dir=tmp_path / "iso_data" / "backups",
            certs_dir=tmp_path / "iso_data" / "certs",
            originals_dir=prod_root / "data" / "uploads" / "originals",
        )

    # Settings(DATA_DIR=...) & str assignment derive upload subdirs consistently
    d1 = tmp_path / "cfg_init"
    s = Settings(DATA_DIR=d1)
    assert s.ORIGINALS_DIR == d1 / "uploads" / "originals"
    assert s.THUMBNAILS_DIR == d1 / "uploads" / "thumbnails"
    assert s.ATTACHMENTS_DIR == d1 / "uploads" / "attachments"

    d2 = tmp_path / "cfg_str"
    s.DATA_DIR = str(d2)  # type: ignore[assignment]
    assert s.ORIGINALS_DIR == d2 / "uploads" / "originals"
    assert s.THUMBNAILS_DIR == d2 / "uploads" / "thumbnails"
    assert s.ATTACHMENTS_DIR == d2 / "uploads" / "attachments"


def test_reviewer_e_pruning_protected_numeric_tiebreak_and_sidecar_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    svc = BackupService()
    backup_dir = tmp_path / "bkp"
    backup_dir.mkdir()
    now_ts = time.time()

    # 1. max_keep=0 disables pruning
    for i in range(3):
        p = backup_dir / f"inventory_backup_20261201T00000{i}Z_aa000{i}.db"
        p.write_bytes(b"db")
    svc._prune_old_backups(backup_dir, max_keep=0, pattern="inventory_backup_*.db")
    assert len(list(backup_dir.glob("inventory_backup_*.db"))) == 3

    # 2. Protected newly-created backup survives even when an older file has a future mtime
    old_future = backup_dir / "inventory_backup_20261201T000009Z_ff0009.db"
    old_future.write_bytes(b"future")
    os.utime(old_future, (now_ts + 86400, now_ts + 86400))
    newest_protected = backup_dir / "inventory_backup_20261201T000000Z_000000.db"
    newest_protected.write_bytes(b"protected")
    os.utime(newest_protected, (now_ts - 10, now_ts - 10))
    svc._prune_old_backups(backup_dir, max_keep=1, pattern="inventory_backup_*.db", protected=newest_protected)
    assert newest_protected.is_file()

    # 3. Numeric pre_migration version tie-breaker: v10_to_v11 > v9_to_v10 on equal mtime
    pm9 = backup_dir / "pre_migration_v9_to_v10_20261201T000000Z.db"
    pm10 = backup_dir / "pre_migration_v10_to_v11_20261201T000000Z.db"
    pm9.write_bytes(b"v9")
    pm10.write_bytes(b"v10")
    os.utime(pm9, (now_ts, now_ts))
    os.utime(pm10, (now_ts, now_ts))
    svc._prune_old_backups(backup_dir, max_keep=1, pattern="pre_migration_*.db")
    assert pm10.is_file() and not pm9.exists()

    # 4. restore_backup (.db and .zip) preserves original DB and -wal/-shm sidecars on post-swap verification failure
    src_db = tmp_path / "src" / "inventory.db"
    src_db.parent.mkdir(parents=True)
    _make_sample_db(src_db)
    uploads = tmp_path / "src" / "uploads"
    uploads.mkdir(parents=True)
    zip_meta = svc.create_full_backup_archive(source_db_path=src_db, upload_dir=uploads, backup_dir=backup_dir)
    zip_path = backup_dir / zip_meta["filename"]

    for fmt, archive in (("db", src_db), ("zip", zip_path)):
        target_dir = tmp_path / f"target_{fmt}"
        target_dir.mkdir(parents=True)
        target_db = target_dir / "inventory.db"
        target_db.write_bytes(b"ORIG_DB")
        wal = Path(f"{target_db}-wal")
        shm = Path(f"{target_db}-shm")
        wal.write_bytes(b"ORIG_WAL")
        shm.write_bytes(b"ORIG_SHM")

        real_verify = svc._verify_sqlite_file
        call_count = [0]

        def _fail_post_swap(db_p: Path, _rc=call_count, _rv=real_verify, _tdb=target_db) -> bool:
            if db_p.resolve() == _tdb.resolve():
                _rc[0] += 1
                return False
            return _rv(db_p)

        monkeypatch.setattr(svc, "_verify_sqlite_file", _fail_post_swap)
        with pytest.raises(BadRequestError):
            svc.restore_backup(archive, target_dir, target_db_path=target_db)
        monkeypatch.setattr(svc, "_verify_sqlite_file", real_verify)

        assert target_db.read_bytes() == b"ORIG_DB", f"{fmt}: original DB not restored"
        assert wal.read_bytes() == b"ORIG_WAL", f"{fmt}: original WAL not restored"
        assert shm.read_bytes() == b"ORIG_SHM", f"{fmt}: original SHM not restored"
