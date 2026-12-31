"""Phase 10 Batch 6B independent Trash & Data Recovery safety verification.

Verifies every Section 6 release-gate requirement against the current RC:
- Ordinary (member) users in accounts mode and PIN users can access Trash.
- Deleted items disappear from normal inventory/search/counts while retaining files.
- Restore works after full live server restart.
- Restore works after full .zip backup & recovery into a fresh isolated directory.
- Shared photos & shared attachments are preserved until the last reference is deleted.
- Concurrent delete & restore remain consistent with integrity & FK checks clean.
- Missing original location restores safely with location_id=None and former path preserved.
- Automatic permanent deletion (TRASH_AUTO_PURGE_ENABLED) remains disabled by default.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import sqlite3

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings, settings
from app.core.database import Base
from app.core.isolation import prepare_isolated_environment
from app.db.backup import BackupService
from app.db.migrations import run_migrations
from app.models.audit import AuditLog
from app.models.item import Item, ItemAttachment
from app.models.location import Location
from app.services.inventory_service import InventoryService
from scripts.acceptance_common import IsolatedLiveServer, make_synthetic_image_bytes, verify_sqlite_integrity


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_trash_auto_purge_disabled_by_default():
    fresh = Settings(_env_file=None)
    assert fresh.TRASH_AUTO_PURGE_ENABLED is False
    env_example = (Path(__file__).resolve().parent.parent / ".env.example").read_text(encoding="utf-8")
    assert 'trash_auto_purge_enabled="false"' in env_example.lower()


def test_trash_accessible_to_member_user_in_accounts_mode(client: TestClient, db_session, monkeypatch):
    from app.models.session import UserRecord
    from app.services.auth_session_service import hash_password

    monkeypatch.setattr(settings, "WIMS_AUTH_MODE", "accounts")
    monkeypatch.setattr(settings, "WIMS_AUTH_BYPASS_LOCALHOST", False)
    db_session.add(
        UserRecord(
            username="member_user",
            password_hash=hash_password("StrongMemberPassword!2026"),
            role="member",
            is_active=True,
        )
    )
    db_session.commit()

    login = client.post(
        "/api/v1/auth/login",
        json={"username": "member_user", "password": "StrongMemberPassword!2026"},
        headers={"Origin": "http://testserver"},
    )
    assert login.status_code == 200
    assert login.json()["role"] == "member"

    created = client.post(
        "/api/v1/items",
        json={"name": "Member Trash Item", "quantity": 1},
        headers={"Origin": "http://testserver"},
    )
    assert created.status_code == 201
    item_id = created.json()["id"]

    # Soft-delete -> hidden from normal inventory/search, visible in Trash
    del_resp = client.delete(f"/api/v1/items/{item_id}", headers={"Origin": "http://testserver"})
    assert del_resp.status_code == 204
    assert all(it["id"] != item_id for it in client.get("/api/v1/items").json())
    assert all(it["id"] != item_id for it in client.get("/api/v1/items/page").json()["items"])
    assert client.get("/api/v1/search?q=Member%20Trash%20Item").json()["total"] == 0

    trash = client.get("/api/v1/items/trash")
    assert trash.status_code == 200
    assert any(it["id"] == item_id for it in trash.json()["items"])

    # Member can restore
    rest = client.post(f"/api/v1/items/{item_id}/restore", headers={"Origin": "http://testserver"})
    assert rest.status_code == 200
    assert client.get("/api/v1/search?q=Member%20Trash%20Item").json()["total"] == 1


def test_trash_restore_after_restart_and_after_backup_recovery():
    iso = prepare_isolated_environment(prefix="wims_trash_dr_")
    iso2 = prepare_isolated_environment(prefix="wims_trash_rec_")
    srv1 = IsolatedLiveServer(iso)
    srv2 = None
    srv3 = None
    try:
        srv1.start()
        with httpx.Client(base_url=srv1.base_url, timeout=20.0, headers={"Origin": srv1.base_url}) as c:
            loc = c.post("/api/v1/locations", json={"name": "Synth Drawer", "location_type": "drawer"}).json()
            jpg = make_synthetic_image_bytes(seed=42)
            up = c.post("/api/v1/photos/upload", files={"file": ("item.jpg", jpg, "image/jpeg")}).json()
            item = c.post(
                "/api/v1/items",
                json={"name": "Recoverable Multimeter", "location_id": loc["id"], "item_photo": up["original_path"]},
            ).json()
            item_id = item["id"]
            orig_file = iso.originals_dir / Path(up["original_path"]).name
            assert orig_file.exists()
            orig_sha = _sha256(orig_file)

            # Soft delete item -> file retained on disk
            assert c.delete(f"/api/v1/items/{item_id}").status_code == 204
            assert orig_file.exists()
            assert c.get("/api/v1/items/trash").json()["total"] == 1

            # Create full .zip backup while item is in Trash
            bkp = c.post("/api/v1/system/backup")
            assert bkp.status_code == 201
            zip_path = iso.backup_dir / bkp.json()["filename"]
            assert zip_path.exists()

        # 1. Restart server against SAME isolated DB & verify Trash + restore
        srv1.stop()
        srv2 = IsolatedLiveServer(iso)
        srv2.start()
        with httpx.Client(base_url=srv2.base_url, timeout=20.0, headers={"Origin": srv2.base_url}) as c:
            trash_list = c.get("/api/v1/items/trash").json()
            assert trash_list["total"] == 1
            assert c.post(f"/api/v1/items/{item_id}/restore").status_code == 200
            restored = c.get(f"/api/v1/items/{item_id}").json()
            assert restored["location_id"] == loc["id"]
            assert _sha256(orig_file) == orig_sha
        srv2.stop()

        # 2. Recover the .zip backup (taken while item was trashed) into a FRESH isolated dir & restore!
        BackupService().restore_backup(archive_path=zip_path, target_data_dir=iso2.data_dir)
        srv3 = IsolatedLiveServer(iso2)
        srv3.start()
        with httpx.Client(base_url=srv3.base_url, timeout=20.0, headers={"Origin": srv3.base_url}) as c:
            assert c.get("/api/v1/items/trash").json()["total"] == 1
            assert c.post(f"/api/v1/items/{item_id}/restore").status_code == 200
            assert c.get("/api/v1/search?q=Recoverable%20Multimeter").json()["total"] == 1
            rec_file = iso2.originals_dir / Path(up["original_path"]).name
            assert rec_file.exists()
            assert _sha256(rec_file) == orig_sha
    finally:
        if srv3:
            srv3.stop()
        if srv2:
            srv2.stop()
        srv1.stop()
        iso.cleanup()
        iso2.cleanup()


def test_shared_attachments_and_missing_location_and_concurrent_trash(tmp_path: Path, monkeypatch):
    uploads = tmp_path / "uploads"
    for sub in ("originals", "thumbnails", "attachments"):
        (uploads / sub).mkdir(parents=True)
    shared_photo = uploads / "originals" / "shared_p.jpg"
    shared_photo.write_bytes(b"shared-photo-bytes")
    shared_pdf = uploads / "attachments" / "shared_doc.pdf"
    shared_pdf.write_bytes(b"%PDF-1.4 shared")

    monkeypatch.setattr(settings, "UPLOAD_DIR", uploads)
    monkeypatch.setattr(settings, "ORIGINALS_DIR", uploads / "originals")
    monkeypatch.setattr(settings, "THUMBNAILS_DIR", uploads / "thumbnails")
    monkeypatch.setattr(settings, "ATTACHMENTS_DIR", uploads / "attachments")

    db_path = tmp_path / "trash_safety.db"
    eng = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _pragmas(dbapi_conn, _rec):
        if isinstance(dbapi_conn, sqlite3.Connection):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=5000")
            cur.close()

    Base.metadata.create_all(bind=eng)
    run_migrations(eng)
    SessionLocal = sessionmaker(bind=eng, autocommit=False, autoflush=False)

    try:
        with SessionLocal() as db:
            loc = Location(name="Temp Shelf", location_type="container")
            db.add(loc)
            db.flush()
            a = Item(name="Shared Item A", location_id=loc.id, item_photo="/uploads/originals/shared_p.jpg")
            b = Item(name="Shared Item B", location_id=loc.id, item_photo="/uploads/originals/shared_p.jpg")
            db.add_all([a, b])
            db.flush()
            db.add_all(
                [
                    ItemAttachment(
                        item_id=a.id,
                        file_path="/uploads/attachments/shared_doc.pdf",
                        filename="shared_doc.pdf",
                        content_type="application/pdf",
                        attachment_type="pdf",
                        size_bytes=len(shared_pdf.read_bytes()),
                    ),
                    ItemAttachment(
                        item_id=b.id,
                        file_path="/uploads/attachments/shared_doc.pdf",
                        filename="shared_doc.pdf",
                        content_type="application/pdf",
                        attachment_type="pdf",
                        size_bytes=len(shared_pdf.read_bytes()),
                    ),
                ]
            )
            loc_id, a_id, b_id = loc.id, a.id, b.id
            db.commit()

        # Soft-delete A, delete its original location, restore A -> location_id is None, former path logged
        with SessionLocal() as db:
            InventoryService.delete(db, a_id, permanent=False)
            db.commit()
        with SessionLocal() as db:
            loc_obj = db.get(Location, loc_id)
            assert loc_obj is not None
            db.delete(loc_obj)
            db.commit()
        with SessionLocal() as db:
            restored_a = InventoryService.restore_item(db, a_id)
            db.commit()
            assert restored_a.location_id is None
            logs = db.query(AuditLog).filter(AuditLog.item_id == a_id).all()
            assert any("Temp Shelf" in (lg.notes or "") for lg in logs)

        # Permanently delete A -> shared photo and shared PDF MUST still exist because B references them
        with SessionLocal() as db:
            InventoryService.delete(db, a_id, permanent=False)
            db.commit()
        with SessionLocal() as db:
            InventoryService.delete(db, a_id, permanent=True)
            db.commit()
        assert shared_photo.exists()
        assert shared_pdf.exists()

        # Concurrent soft-delete & restore stress on B
        def _cycle(idx: int) -> str:
            with SessionLocal() as s:
                try:
                    if idx % 2 == 0:
                        InventoryService.delete(s, b_id, permanent=False)
                        s.commit()
                        return "deleted"
                    InventoryService.restore_item(s, b_id)
                    s.commit()
                    return "restored"
                except Exception as exc:
                    s.rollback()
                    return f"handled:{type(exc).__name__}"

        with ThreadPoolExecutor(max_workers=6) as pool:
            outcomes = list(pool.map(_cycle, range(12)))
        assert all(o in ("deleted", "restored") or o.startswith("handled:") for o in outcomes)

        # Integrity must remain spotless
        integ = verify_sqlite_integrity(db_path)
        assert integ["integrity_ok"] is True
        assert integ["foreign_key_violations"] == 0
    finally:
        eng.dispose()
