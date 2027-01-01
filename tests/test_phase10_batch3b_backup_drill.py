"""Full isolated synthetic backup/restore drill & fault simulations (DI-03 / REL-01)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import zipfile

from fastapi.testclient import TestClient
from PIL import Image
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.database import Base
from app.core.exceptions import BadRequestError
from app.db.backup import BackupService
from app.db.migrations import run_migrations
import app.main as main_mod
from app.models.item import Item, ItemAttachment
from app.models.location import Location


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_full_isolated_backup_restore_drill_and_app_boot(tmp_path, monkeypatch):
    src_data = tmp_path / "src_data"
    src_uploads = src_data / "uploads"
    src_orig = src_uploads / "originals"
    src_thumb = src_uploads / "thumbnails"
    src_att = src_uploads / "attachments"
    src_backups = src_data / "backups"
    for d in (src_orig, src_thumb, src_att, src_backups):
        d.mkdir(parents=True)

    db_file = src_data / "inventory.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    run_migrations(eng)

    orig_file = src_orig / "drill_item.jpg"
    thumb_file = src_thumb / "drill_item_thumb.webp"
    att_file = src_att / "drill_manual.pdf"
    im = Image.new("RGB", (320, 240), (15, 110, 180))
    im.save(orig_file, format="JPEG", quality=88)
    t = im.copy()
    t.thumbnail((160, 160))
    t.save(thumb_file, format="WEBP", quality=80)
    att_file.write_bytes(b"%PDF-1.4\n%Synthetic manual for restore drill\n%%EOF\n")

    orig_hash = _sha256(orig_file)
    thumb_hash = _sha256(thumb_file)
    att_hash = _sha256(att_file)

    SessionCls = sessionmaker(bind=eng)
    with SessionCls() as s:
        room = Location(name="Drill Room", location_type="room")
        s.add(room)
        s.flush()
        box = Location(name="Drill Box", location_type="box", parent_id=room.id)
        s.add(box)
        s.flush()
        item = Item(
            name="Drill Multimeter",
            location_id=box.id,
            quantity=3,
            item_photo="/uploads/originals/drill_item.jpg",
        )
        s.add(item)
        s.flush()
        s.add(
            ItemAttachment(
                item_id=item.id,
                file_path="/uploads/attachments/drill_manual.pdf",
                filename="drill_manual.pdf",
                content_type="application/pdf",
                attachment_type="pdf",
                size_bytes=att_file.stat().st_size,
            )
        )
        s.commit()
    eng.dispose()

    svc = BackupService()
    monkeypatch.setattr(settings, "DATA_DIR", src_data)
    monkeypatch.setattr(settings, "UPLOAD_DIR", src_uploads)
    monkeypatch.setattr(settings, "ORIGINALS_DIR", src_orig)
    monkeypatch.setattr(settings, "THUMBNAILS_DIR", src_thumb)
    monkeypatch.setattr(settings, "ATTACHMENTS_DIR", src_att)
    monkeypatch.setattr(settings, "BACKUP_DIR", src_backups)
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite:///{db_file.as_posix()}")

    backup_info = svc.create_full_backup_archive(
        source_db_path=db_file,
        upload_dir=src_uploads,
        backup_dir=src_backups,
    )
    archive = src_backups / backup_info["filename"]
    assert archive.exists() and archive.suffix == ".zip"

    # CLI verify-only must pass on a valid archive
    import subprocess
    import sys

    root = Path(__file__).resolve().parent.parent
    cli = subprocess.run(
        [sys.executable, str(root / "restore_backup.py"), str(archive), "--verify-only"],
        cwd=str(root),
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert cli.returncode == 0, f"stderr={cli.stderr}\nstdout={cli.stdout}"

    # Restore into a brand-new empty target environment
    dst_data = tmp_path / "dst_data"
    dst_uploads = dst_data / "uploads"
    dst_orig = dst_uploads / "originals"
    dst_thumb = dst_uploads / "thumbnails"
    dst_att = dst_uploads / "attachments"
    dst_db = dst_data / "inventory.db"
    dst_data.mkdir(parents=True)

    restore_res = svc.restore_backup(
        archive,
        target_data_dir=dst_data,
        target_db_path=dst_db,
        verify_only=False,
    )
    assert restore_res["uploads_restored"] is True
    assert restore_res["files_verified"] >= 4
    assert _sha256(dst_orig / "drill_item.jpg") == orig_hash
    assert _sha256(dst_thumb / "drill_item_thumb.webp") == thumb_hash
    assert _sha256(dst_att / "drill_manual.pdf") == att_hash

    # Boot real FastAPI app against restored DB and verify API usability
    dst_eng = create_engine(f"sqlite:///{dst_db.as_posix()}", connect_args={"check_same_thread": False})
    monkeypatch.setattr(settings, "DATA_DIR", dst_data)
    monkeypatch.setattr(settings, "UPLOAD_DIR", dst_uploads)
    monkeypatch.setattr(settings, "ORIGINALS_DIR", dst_orig)
    monkeypatch.setattr(settings, "THUMBNAILS_DIR", dst_thumb)
    monkeypatch.setattr(settings, "ATTACHMENTS_DIR", dst_att)
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite:///{dst_db.as_posix()}")
    monkeypatch.setattr(settings, "AUTO_BACKUP_ENABLED", False)
    monkeypatch.setattr(main_mod, "engine", dst_eng)

    from app.core import database as db_mod

    monkeypatch.setattr(db_mod, "SessionLocal", sessionmaker(bind=dst_eng))
    monkeypatch.setattr(db_mod, "engine", dst_eng)

    with TestClient(main_mod.create_app()) as c:
        assert c.get("/api/v1/health").status_code == 200
        search = c.get("/api/v1/search?q=Multimeter").json()
        assert any(it["name"] == "Drill Multimeter" and it["quantity"] == 3 for it in search["items"])
        assert c.get("/uploads/originals/drill_item.jpg").status_code == 200
        assert c.get("/uploads/thumbnails/drill_item_thumb.webp").status_code == 200
        assert c.get("/uploads/attachments/drill_manual.pdf").status_code == 200
    dst_eng.dispose()


def test_backup_fault_simulations_unavailable_crc_symlink_extra_and_sha(tmp_path, monkeypatch):
    svc = BackupService()
    src_data = tmp_path / "fault_data"
    src_uploads = src_data / "uploads"
    src_uploads.mkdir(parents=True)
    db_file = src_data / "inventory.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(eng)
    eng.dispose()

    # 1. Unavailable / non-writable destination must record failure for BOTH hot and full backups
    blocking_file = tmp_path / "not_a_dir"
    blocking_file.write_bytes(b"block")
    monkeypatch.setattr(settings, "BACKUP_DIR", blocking_file)
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    with pytest.raises((OSError, FileExistsError, NotADirectoryError)):
        svc.create_hot_backup(source_db_path=db_file, backup_dir=blocking_file)
    assert svc.get_runtime_status()["consecutive_failures"] == 1
    with pytest.raises((OSError, FileExistsError, NotADirectoryError)):
        svc.create_full_backup_archive(source_db_path=db_file, upload_dir=src_uploads, backup_dir=blocking_file)
    assert svc.get_runtime_status()["consecutive_failures"] == 2

    # 2. Valid baseline archive for tampering tests
    good_dir = tmp_path / "good_backups"
    good_dir.mkdir()
    monkeypatch.setattr(settings, "BACKUP_DIR", good_dir)
    monkeypatch.setattr(settings, "UPLOAD_DIR", src_uploads)
    good_info = svc.create_full_backup_archive(
        source_db_path=db_file,
        upload_dir=src_uploads,
        backup_dir=good_dir,
    )
    good_zip = good_dir / good_info["filename"]
    dst_dir = tmp_path / "dst"
    dst_db = dst_dir / "inventory.db"

    # 3. Truncated / interrupted zip archive must be rejected cleanly
    trunc_zip = tmp_path / "truncated.zip"
    raw = good_zip.read_bytes()
    trunc_zip.write_bytes(raw[: max(10, len(raw) // 2)])
    with pytest.raises((BadRequestError, zipfile.BadZipFile)):
        svc.restore_backup(trunc_zip, target_data_dir=dst_dir, target_db_path=dst_db, verify_only=False)
    assert not dst_db.exists()

    # 4. Corrupt CRC inside an otherwise valid zip (flip a byte inside stored payload)
    crc_zip = tmp_path / "bad_crc.zip"
    with zipfile.ZipFile(good_zip, "r") as zin, zipfile.ZipFile(crc_zip, "w", compression=zipfile.ZIP_STORED) as zout:
        for item in zin.infolist():
            zout.writestr(item.filename, zin.read(item.filename))
    crc_bytes = bytearray(crc_zip.read_bytes())
    with zipfile.ZipFile(crc_zip, "r") as zchk:
        target_info = zchk.getinfo("manifest.json")
        offset = target_info.header_offset + 30 + len(target_info.filename.encode("utf-8"))
        crc_bytes[offset] ^= 0xFF
    crc_zip.write_bytes(bytes(crc_bytes))
    with pytest.raises(BadRequestError, match="CRC"):
        svc.restore_backup(crc_zip, target_data_dir=dst_dir, target_db_path=dst_db, verify_only=False)
    assert not dst_db.exists()

    # 5. Symlink entry traversal must be rejected
    sym_zip = tmp_path / "symlink.zip"
    with zipfile.ZipFile(good_zip, "r") as zin, zipfile.ZipFile(sym_zip, "w") as zout:
        for item in zin.infolist():
            zout.writestr(item, zin.read(item.filename))
        sym_info = zipfile.ZipInfo("uploads/evil_link")
        sym_info.external_attr = 0o120777 << 16
        zout.writestr(sym_info, "/etc/passwd")
    with pytest.raises(BadRequestError, match="symlink"):
        svc.restore_backup(sym_zip, target_data_dir=dst_dir, target_db_path=dst_db, verify_only=False)
    assert not dst_db.exists()

    # 6. Extra undeclared file not in manifest.json must be rejected
    extra_zip = tmp_path / "extra.zip"
    with zipfile.ZipFile(good_zip, "r") as zin, zipfile.ZipFile(extra_zip, "w") as zout:
        for item in zin.infolist():
            zout.writestr(item, zin.read(item.filename))
        zout.writestr("uploads/undeclared.txt", b"sneaky")
    with pytest.raises(BadRequestError, match="not declared in manifest"):
        svc.restore_backup(extra_zip, target_data_dir=dst_dir, target_db_path=dst_db, verify_only=False)
    assert not dst_db.exists()

    # 7. Tampered SHA-256 manifest entry must be rejected cleanly
    bad_sha_zip = tmp_path / "bad_sha.zip"
    with zipfile.ZipFile(good_zip, "r") as zin, zipfile.ZipFile(bad_sha_zip, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "manifest.json":
                m = json.loads(data.decode("utf-8"))
                for k in list((m.get("files") or {}).keys()):
                    m["files"][k] = "0" * 64
                data = json.dumps(m).encode("utf-8")
            zout.writestr(item, data)
    with pytest.raises(BadRequestError, match="SHA-256"):
        svc.restore_backup(bad_sha_zip, target_data_dir=dst_dir, target_db_path=dst_db, verify_only=False)
    assert not dst_db.exists()
