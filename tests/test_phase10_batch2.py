"""Regression tests for Phase 10 Batch 2: Batch 1 review fixes, safety, reliability, usability & a11y."""
from datetime import datetime, timedelta, timezone
import errno
import hashlib
import io
import logging
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import zipfile
from unittest.mock import AsyncMock, patch

from fastapi import UploadFile
import httpx
from PIL import Image
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.api import system as system_api
from app.core.config import settings
from app.core.exceptions import AppError, BadRequestError
from app.db.backup import BackupService
from app.db.migrations import (
    LATEST_SCHEMA_VERSION,
    _cross_process_migration_lock,
    _migration_007_grid_slot_unique_index,
    run_migrations,
)
from app.models.audit import AuditLog
from app.models.item import Item, ItemAttachment
from app.models.location import Location, LocationPhoto
from app.services.capture_session_service import CaptureSession, CaptureSessionService
from app.services import image_lookup_service
from app.services.label_scan_service import LabelScanService
from app.services.photo_service import photo_service
from app.services.unit_setup_service import UnitSetupService
from app.services.vision_service import vision_service
import run as wims_run

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "app" / "static"
JS_DIR = STATIC_DIR / "js"
JS_POSIX = JS_DIR.as_posix()


def _make_jpeg_bytes(color=(30, 110, 190), size=(64, 64)) -> io.BytesIO:
    buf = io.BytesIO()
    Image.new("RGB", size, color=color).save(buf, format="JPEG")
    buf.seek(0)
    return buf


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _upload_photo(client, filename="test.jpg", color=(30, 110, 190)) -> dict:
    resp = client.post(
        "/api/v1/photos/upload",
        files={"file": (filename, _make_jpeg_bytes(color=color), "image/jpeg")},
    )
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


# ---------------------------------------------------------------------------
# B1-1: Replaced location cover photo cleans up unreferenced old file
# ---------------------------------------------------------------------------

def test_b1_1_location_cover_photo_replacement_cleans_up_old_file(client, db_session):
    photo_a = _upload_photo(client, "a.jpg", color=(200, 40, 40))
    photo_b = _upload_photo(client, "b.jpg", color=(40, 200, 40))
    photo_c = _upload_photo(client, "c.jpg", color=(40, 40, 200))

    path_a = photo_service.resolve_safe_upload_path(photo_a["original_path"])
    path_b = photo_service.resolve_safe_upload_path(photo_b["original_path"])
    path_c = photo_service.resolve_safe_upload_path(photo_c["original_path"])
    assert path_a.exists() and path_b.exists() and path_c.exists()

    loc_resp = client.post(
        "/api/v1/locations",
        json={
            "name": "SYNTH Cover Cabinet",
            "location_type": "container",
            "container_photo": photo_a["original_path"],
        },
    )
    assert loc_resp.status_code == 201, loc_resp.text
    loc_id = loc_resp.json()["id"]

    # Attach extra gallery photo C
    att_resp = client.post(
        f"/api/v1/locations/{loc_id}/photos",
        files={"file": ("gallery.jpg", _make_jpeg_bytes(color=(120, 120, 40)), "image/jpeg")},
        data={"photo_type": "container"},
    )
    assert att_resp.status_code == 201, att_resp.text
    gallery_path = photo_service.resolve_safe_upload_path(att_resp.json()["photo_path"])

    # Remove any gallery row for cover photo A so its only reference is locations.container_photo (tests B1-1)
    from sqlalchemy import delete as sa_delete

    db_session.execute(
        sa_delete(LocationPhoto).where(
            LocationPhoto.location_id == loc_id,
            LocationPhoto.photo_path == photo_a["original_path"],
        )
    )
    db_session.commit()

    # Replace cover photo A -> B; A is unreferenced and must be removed from disk
    patch_resp = client.patch(
        f"/api/v1/locations/{loc_id}",
        json={"container_photo": photo_b["original_path"]},
    )
    assert patch_resp.status_code == 200, patch_resp.text
    assert not path_a.exists(), "Replaced cover photo A leaked on disk!"
    assert path_b.exists(), "New cover photo B must remain on disk!"
    assert gallery_path.exists(), "Unrelated gallery photo must remain on disk!"

    # Clearing cover photo B -> None must remove only B and leave gallery photo intact
    clear_resp = client.patch(
        f"/api/v1/locations/{loc_id}",
        json={"container_photo": None},
    )
    assert clear_resp.status_code == 200, clear_resp.text
    assert not path_b.exists(), "Cleared cover photo B should be cleaned up!"
    assert gallery_path.exists(), "Gallery photo must survive cover photo clear!"


# ---------------------------------------------------------------------------
# B1-2: Populated full backup & restore round-trip + manifest/empty-upload checks
# ---------------------------------------------------------------------------

def test_b1_2_populated_full_backup_and_restore_roundtrip(tmp_path):
    src_data = tmp_path / "source_data"
    src_uploads = src_data / "uploads"
    src_backups = src_data / "backups"
    for sub in ("originals", "thumbnails", "attachments"):
        (src_uploads / sub).mkdir(parents=True, exist_ok=True)
    src_db = src_data / "inventory.db"

    # Write real synthetic media & attachment files
    orig_bytes = _make_jpeg_bytes(color=(90, 140, 210)).getvalue()
    loc_orig_bytes = _make_jpeg_bytes(color=(210, 140, 90)).getvalue()
    pdf_bytes = b"%PDF-1.4\n%SYNTH\n%%EOF\n"

    (src_uploads / "originals" / "synth_item.jpg").write_bytes(orig_bytes)
    (src_uploads / "thumbnails" / "synth_item_thumb.webp").write_bytes(b"RIFF_SYNTH_THUMB")
    (src_uploads / "originals" / "synth_loc.jpg").write_bytes(loc_orig_bytes)
    (src_uploads / "thumbnails" / "synth_loc_thumb.webp").write_bytes(b"RIFF_LOC_THUMB")
    (src_uploads / "attachments" / "synth_manual.pdf").write_bytes(pdf_bytes)

    expected_hashes = {
        "originals/synth_item.jpg": _sha256(src_uploads / "originals" / "synth_item.jpg"),
        "thumbnails/synth_item_thumb.webp": _sha256(src_uploads / "thumbnails" / "synth_item_thumb.webp"),
        "originals/synth_loc.jpg": _sha256(src_uploads / "originals" / "synth_loc.jpg"),
        "thumbnails/synth_loc_thumb.webp": _sha256(src_uploads / "thumbnails" / "synth_loc_thumb.webp"),
        "attachments/synth_manual.pdf": _sha256(src_uploads / "attachments" / "synth_manual.pdf"),
    }

    src_engine = create_engine(f"sqlite:///{src_db.as_posix()}", future=True)
    try:
        run_migrations(src_engine)
        now = datetime.now(timezone.utc)
        with Session(src_engine) as db:
            site = Location(name="SYNTH Site Alpha", location_type="site")
            db.add(site)
            db.flush()
            room = Location(name="SYNTH Room 1", location_type="room", parent_id=site.id)
            db.add(room)
            db.flush()
            rack = Location(
                name="SYNTH Rack 2x2",
                location_type="container",
                parent_id=room.id,
                grid_rows=2,
                grid_cols=2,
                container_photo="/uploads/originals/synth_loc.jpg",
            )
            db.add(rack)
            db.flush()
            drawer_a1 = Location(
                name="A1",
                location_type="drawer",
                parent_id=rack.id,
                grid_row=1,
                grid_col=1,
                grid_row_span=1,
                grid_col_span=1,
            )
            drawer_b1 = Location(
                name="B1",
                location_type="drawer",
                parent_id=rack.id,
                grid_row=1,
                grid_col=2,
                grid_row_span=1,
                grid_col_span=1,
            )
            shelf = Location(name="SYNTH Shelf", location_type="shelf", parent_id=rack.id)
            db.add_all([drawer_a1, drawer_b1, shelf])
            db.flush()

            subbox = Location(name="SYNTH SubBox", location_type="box", parent_id=drawer_a1.id)
            db.add(subbox)
            db.flush()

            db.add_all([
                LocationPhoto(
                    location_id=rack.id,
                    photo_path="/uploads/originals/synth_loc.jpg",
                    thumbnail_path="/uploads/thumbnails/synth_loc_thumb.webp",
                    photo_type="container",
                ),
                LocationPhoto(
                    location_id=room.id,
                    photo_path="/uploads/originals/synth_loc.jpg",
                    thumbnail_path="/uploads/thumbnails/synth_loc_thumb.webp",
                    photo_type="context",
                ),
            ])

            item1 = Item(
                name="SYNTH Torque Wrench",
                category="Tools",
                tags="synth,wrench",
                quantity=1,
                unit="pcs",
                serial_or_part_number="TW-100",
                placement="front",
                item_photo="/uploads/originals/synth_item.jpg",
                location_id=subbox.id,
                last_seen_at=now,
                created_at=now,
                updated_at=now,
            )
            item2 = Item(
                name="SYNTH M3 Screws",
                category="Fasteners",
                quantity=50,
                unit="pcs",
                location_id=drawer_b1.id,
                last_seen_at=now,
                created_at=now,
                updated_at=now,
            )
            db.add_all([item1, item2])
            db.flush()

            db.add_all([
                ItemAttachment(
                    item_id=item1.id,
                    file_path="/uploads/originals/synth_item.jpg",
                    thumbnail_path="/uploads/thumbnails/synth_item_thumb.webp",
                    filename="synth_item.jpg",
                    content_type="image/jpeg",
                    attachment_type="image",
                    size_bytes=len(orig_bytes),
                ),
                ItemAttachment(
                    item_id=item1.id,
                    file_path="/uploads/attachments/synth_manual.pdf",
                    thumbnail_path=None,
                    filename="synth_manual.pdf",
                    content_type="application/pdf",
                    attachment_type="pdf",
                    size_bytes=len(pdf_bytes),
                ),
            ])
            db.add_all([
                AuditLog(item_id=item1.id, location_id=subbox.id, action="created", notes="SYNTH seed", recorded_at=now),
                AuditLog(item_id=item1.id, location_id=subbox.id, action="moved", notes="Moved to subbox", recorded_at=now),
                AuditLog(item_id=item2.id, location_id=drawer_b1.id, action="verified", notes="Verified", recorded_at=now),
            ])
            db.commit()
    finally:
        src_engine.dispose()

    svc = BackupService()
    meta = svc.create_full_backup_archive(
        source_db_path=src_db,
        upload_dir=src_uploads,
        backup_dir=src_backups,
        max_keep=5,
    )
    archive = src_backups / meta["filename"]
    assert archive.exists()

    # Prepare decoy target directory with stale post-backup orphan upload
    target_data = tmp_path / "target_data"
    orphan = target_data / "uploads" / "originals" / "post_backup_orphan.jpg"
    orphan.parent.mkdir(parents=True, exist_ok=True)
    orphan.write_bytes(b"stale_orphan_bytes")
    decoy_db = target_data / "inventory.db"
    decoy_conn = sqlite3.connect(str(decoy_db))
    decoy_conn.execute("CREATE TABLE decoy (id INTEGER PRIMARY KEY)")
    decoy_conn.commit()
    decoy_conn.close()

    env = os.environ.copy()
    env["DATA_DIR"] = str(target_data)
    env["LOG_DIR"] = str(tmp_path / "target_logs")

    verify_proc = subprocess.run(
        [sys.executable, str(ROOT / "restore_backup.py"), str(archive), "--verify-only", "--data-dir", str(target_data)],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert verify_proc.returncode == 0, verify_proc.stderr or verify_proc.stdout
    assert orphan.exists(), "--verify-only must not modify target_data"

    restore_proc = subprocess.run(
        [sys.executable, str(ROOT / "restore_backup.py"), str(archive), "--yes", "--data-dir", str(target_data)],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert restore_proc.returncode == 0, restore_proc.stderr or restore_proc.stdout

    # Verify restored SQLite integrity, FK integrity, and exact row relationships
    restored_conn = sqlite3.connect(str(target_data / "inventory.db"))
    try:
        assert restored_conn.execute("PRAGMA integrity_check;").fetchone()[0] == "ok"
        assert restored_conn.execute("PRAGMA foreign_key_check;").fetchall() == []
        assert restored_conn.execute("SELECT COUNT(*) FROM locations").fetchone()[0] == 7
        assert restored_conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 2
        assert restored_conn.execute("SELECT COUNT(*) FROM location_photos").fetchone()[0] == 2
        assert restored_conn.execute("SELECT COUNT(*) FROM item_attachments").fetchone()[0] == 2
        assert restored_conn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0] == 3
        subbox_parent = restored_conn.execute(
            "SELECT p.name FROM locations c JOIN locations p ON c.parent_id = p.id WHERE c.name = 'SYNTH SubBox'"
        ).fetchone()[0]
        assert subbox_parent == "A1"
    finally:
        restored_conn.close()

    # Verify every upload file hash matches & post-backup orphan is removed
    for rel, expected_hash in expected_hashes.items():
        restored_file = target_data / "uploads" / rel
        assert restored_file.exists(), f"Missing restored file: {rel}"
        assert _sha256(restored_file) == expected_hash
    assert not orphan.exists(), "Post-backup orphan file survived full zip restore!"


def test_b1_2_restore_rejects_unlisted_zip_entries_and_empty_uploads_cleans_stale_files(tmp_path):
    src_data = tmp_path / "src_empty"
    (src_data / "uploads").mkdir(parents=True, exist_ok=True)
    src_db = src_data / "inventory.db"
    eng = create_engine(f"sqlite:///{src_db.as_posix()}", future=True)
    try:
        run_migrations(eng)
    finally:
        eng.dispose()

    svc = BackupService()
    meta = svc.create_full_backup_archive(
        source_db_path=src_db,
        upload_dir=src_data / "uploads",
        backup_dir=src_data / "backups",
    )
    clean_zip = src_data / "backups" / meta["filename"]

    # Tamper a copy by appending an extra file not declared in manifest.json
    tampered_zip = tmp_path / "tampered.zip"
    shutil.copy2(clean_zip, tampered_zip)
    with zipfile.ZipFile(tampered_zip, "a") as zf:
        zf.writestr("uploads/originals/sneaky.jpg", b"not_in_manifest")

    target_data = tmp_path / "target_empty"
    stale = target_data / "uploads" / "originals" / "stale.jpg"
    stale.parent.mkdir(parents=True, exist_ok=True)
    stale.write_bytes(b"stale")

    with pytest.raises(BadRequestError, match="not declared in manifest.json"):
        svc.restore_backup(tampered_zip, target_data_dir=target_data)
    assert stale.exists(), "Failed restore must not modify target uploads"

    # Now restore the legitimate empty-uploads archive; stale file must be cleared
    svc.restore_backup(clean_zip, target_data_dir=target_data)
    assert not stale.exists(), "Restoring empty-uploads zip must clean stale target uploads"
    for sub in ("originals", "thumbnails", "attachments"):
        assert (target_data / "uploads" / sub).is_dir()


# ---------------------------------------------------------------------------
# B1-3: ENOSPC maps to HTTP 507 across all PhotoService writers
# ---------------------------------------------------------------------------

def test_b1_3_enospc_returns_507_across_all_photo_service_writers(tmp_path, monkeypatch):
    enospc = OSError(errno.ENOSPC, "No space left on device")

    # 1. save_pil_image
    img = Image.new("RGB", (32, 32), color=(10, 20, 30))
    with patch.object(Image.Image, "save", side_effect=enospc):
        with pytest.raises(AppError) as exc_info:
            photo_service.save_pil_image(img)
    assert exc_info.value.status_code == 507
    assert exc_info.value.error_code == "insufficient_storage"

    # 2. save_attachment_bytes
    with patch.object(Path, "write_bytes", side_effect=enospc):
        with pytest.raises(AppError) as exc_info:
            photo_service.save_attachment_bytes(b"%PDF-1.4\n%%EOF", "doc.pdf")
    assert exc_info.value.status_code == 507
    assert exc_info.value.error_code == "insufficient_storage"

    # 3. process_and_save_attachment
    pdf_upload = UploadFile(filename="manual.pdf", file=io.BytesIO(b"%PDF-1.4\n%%EOF"))
    with patch.object(Path, "write_bytes", side_effect=enospc):
        with pytest.raises(AppError) as exc_info:
            photo_service.process_and_save_attachment(pdf_upload)
    assert exc_info.value.status_code == 507
    assert exc_info.value.error_code == "insufficient_storage"

    # 4. convert_photos_to_pdf_attachment
    saved = photo_service.save_pil_image(img)
    with patch.object(Image.Image, "save", side_effect=enospc):
        with pytest.raises(AppError) as exc_info:
            photo_service.convert_photos_to_pdf_attachment([saved["original_path"]], "out.pdf")
    assert exc_info.value.status_code == 507
    assert exc_info.value.error_code == "insufficient_storage"

    assert list(settings.ATTACHMENTS_DIR.glob("*.tmp")) == []


# ---------------------------------------------------------------------------
# DI-02: Commit failure happens before HTTP response send (returns 500, not 201)
# ---------------------------------------------------------------------------

def test_di02_commit_failure_surfaces_server_error_instead_of_201(client):
    def _boom(_self):
        raise OperationalError("COMMIT", {}, Exception("disk I/O error"))

    with patch.object(Session, "commit", _boom):
        resp = client.post("/api/v1/items", json={"name": "SYNTH Commit Fail Item"})
    assert resp.status_code in (500, 503), f"Expected 5xx on commit failure, got {resp.status_code}"


# ---------------------------------------------------------------------------
# REL-08: /api/v1/health verifies LATEST_SCHEMA_VERSION & upload subdirs
# ---------------------------------------------------------------------------

def test_rel08_health_checks_latest_schema_version_and_upload_subdirs(client, tmp_path, monkeypatch):
    with system_api._HEALTH_PROBE_LOCK:
        system_api._HEALTH_PROBE_CACHE.clear()

    ok = client.get("/api/v1/health")
    assert ok.status_code == 200
    body = ok.json()
    assert body["status"] == "healthy"
    assert body["expected_schema_version"] == LATEST_SCHEMA_VERSION
    assert body["schema_version"] >= LATEST_SCHEMA_VERSION

    # Block ATTACHMENTS_DIR with a regular file -> degraded 503
    blocker = tmp_path / "attachments_blocker"
    blocker.write_text("not a dir", encoding="utf-8")
    monkeypatch.setattr(settings, "ATTACHMENTS_DIR", blocker)
    with system_api._HEALTH_PROBE_LOCK:
        system_api._HEALTH_PROBE_CACHE.clear()

    degraded = client.get("/api/v1/health")
    assert degraded.status_code == 503
    assert degraded.json()["status"] == "degraded"
    assert degraded.json()["uploads_writable"] is False

    # Lagging schema version -> degraded 503
    with patch("app.api.system.get_current_schema_version", return_value=LATEST_SCHEMA_VERSION - 1):
        with patch("app.api.system._check_uploads_writable_cached", return_value=True):
            lagging = client.get("/api/v1/health")
    assert lagging.status_code == 503
    assert lagging.json()["status"] == "degraded"


# ---------------------------------------------------------------------------
# REL-09 & DOC-10: Runner port pre-bind check and accurate loopback banner
# ---------------------------------------------------------------------------

def test_rel09_and_doc10_runner_port_precheck_and_loopback_banner(capsys):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as busy:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            busy.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        busy.bind(("127.0.0.1", 0))
        busy.listen(1)
        bound_port = busy.getsockname()[1]
        with pytest.raises(SystemExit) as exc_info:
            wims_run._verify_port_available("127.0.0.1", bound_port)
        assert exc_info.value.code == 1
        assert "Cannot bind 127.0.0.1" in capsys.readouterr().err

    wims_run._print_banner(
        host="127.0.0.1",
        local_ip="192.168.1.50",
        port=8000,
        active_https_port=None,
        preferred_https_port=8443,
        pin_status="ENABLED",
    )
    out = capsys.readouterr().out
    assert "Local only (loopback)" in out
    assert "http://192.168.1.50:8000" not in out


# ---------------------------------------------------------------------------
# REL-10: Migration lock preserves live PID lock & evicts dead PID lock
# ---------------------------------------------------------------------------

def test_rel10_migration_lock_preserves_live_pid_and_evicts_dead_pid(tmp_path):
    db_file = tmp_path / "lock_test.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", future=True)
    lock_file = Path(f"{eng.url.database}.migrate.lock")
    try:
        lock_file.write_text(f"pid={os.getpid()}", encoding="ascii")
        old_time = datetime.now().timestamp() - 5.0
        os.utime(lock_file, (old_time, old_time))

        with pytest.raises(TimeoutError):
            with _cross_process_migration_lock(eng, timeout_seconds=0.15, stale_lock_seconds=300.0):
                pass
        assert lock_file.exists(), "Live-PID migration lock was prematurely evicted!"

        # Dead PID lock must be evicted immediately
        lock_file.write_text("pid=99999999", encoding="ascii")
        with _cross_process_migration_lock(eng, timeout_seconds=1.0, stale_lock_seconds=300.0):
            assert f"pid={os.getpid()}" in lock_file.read_text(encoding="ascii")
        assert not lock_file.exists()
    finally:
        eng.dispose()


# ---------------------------------------------------------------------------
# REL-11: Photo search surfaces vision_error & image lookup retries transient 503
# ---------------------------------------------------------------------------

def test_rel11_photo_search_surfaces_vision_error_and_lookup_retries(client, monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_LOCAL_OLLAMA", True)
    monkeypatch.setattr(settings, "VISION_PROVIDER", "local")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", None)
    monkeypatch.setattr(settings, "OPENAI_API_KEY", None)

    with patch.object(vision_service, "_post_vision_json", AsyncMock(side_effect=httpx.ReadTimeout("timeout"))):
        resp = client.post(
            "/api/v1/search/photo",
            files={"file": ("caliper.jpg", _make_jpeg_bytes(), "image/jpeg")},
        )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["query"] == "caliper"
    assert data["vision_error"] and "timed out" in data["vision_error"].lower()

    # Transient 503 retry in image_lookup_service._get_with_retry
    import asyncio

    mock_client = AsyncMock()
    mock_client.get.side_effect = [
        httpx.Response(503, request=httpx.Request("GET", "https://example.com")),
        httpx.Response(200, request=httpx.Request("GET", "https://example.com"), json={"ok": True}),
    ]
    with patch("app.services.image_lookup_service.asyncio.sleep", AsyncMock()):
        retried = asyncio.run(image_lookup_service._get_with_retry(mock_client, "https://example.com"))
    assert retried.status_code == 200
    assert mock_client.get.await_count == 2


# ---------------------------------------------------------------------------
# SEC-05: Capture session photo cap & max lifetime cap
# ---------------------------------------------------------------------------

def test_sec05_session_photo_cap_and_max_lifetime_cap(db_session):
    cap_svc = CaptureSessionService()
    created = cap_svc.create_session(db_session, label="SYNTH Cap")
    token = created["token"]
    thirty = [{"original_path": f"/uploads/originals/p{i}.jpg", "thumbnail_path": f"/uploads/thumbnails/p{i}.webp", "filename": f"p{i}.jpg"} for i in range(cap_svc.MAX_PHOTOS_PER_SESSION)]
    fake_sess = CaptureSession(
        token=token,
        label="SYNTH Cap",
        created_at=datetime.now(timezone.utc),
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
        status="uploaded",
        photos=thirty,
    )
    upload = UploadFile(filename="extra.jpg", file=_make_jpeg_bytes())
    with patch.object(cap_svc, "require_active_session", return_value=fake_sess):
        with pytest.raises(BadRequestError, match="Maximum photos reached"):
            cap_svc.process_upload(db_session, token, upload)

    base_created = datetime.now(timezone.utc) - timedelta(hours=4)
    now = datetime.now(timezone.utc)
    for svc in (UnitSetupService(), LabelScanService()):
        clamped = svc._clamped_expiry(db_session, base_created, now)
        clamped_utc = clamped.replace(tzinfo=timezone.utc) if clamped.tzinfo is None else clamped.astimezone(timezone.utc)
        assert clamped_utc <= base_created + timedelta(seconds=svc.MAX_LIFETIME_SECONDS)


# ---------------------------------------------------------------------------
# DI-08, DI-12, REL-05 & SAF-11
# ---------------------------------------------------------------------------

def test_di08_di12_rel05_and_saf11_hardening(client, tmp_path, caplog):
    # DI-12: unpaired grid coord / no parent rejected
    r_unpaired = client.post("/api/v1/locations", json={"name": "SYNTH Orphan Slot", "grid_row": 1})
    assert r_unpaired.status_code == 400

    c1 = client.post("/api/v1/locations", json={"name": "SYNTH C1", "location_type": "container"}).json()["id"]
    c2 = client.post("/api/v1/locations", json={"name": "SYNTH C2", "location_type": "container"}).json()["id"]
    foreign_child = client.post(
        "/api/v1/locations",
        json={"name": "SYNTH Foreign Drawer", "location_type": "drawer", "parent_id": c2},
    ).json()["id"]
    r_foreign = client.put(
        f"/api/v1/locations/{c1}/grid",
        json={
            "grid_rows": 1,
            "grid_cols": 1,
            "slots": [{"id": foreign_child, "grid_row": 1, "grid_col": 1, "location_type": "drawer", "name": "Hijack"}],
        },
    )
    assert r_foreign.status_code == 400

    # REL-05: pre-migration hot backup when upgrading existing DB from v12 -> latest
    upgrade_db = tmp_path / "upgrade.db"
    eng = create_engine(f"sqlite:///{upgrade_db.as_posix()}", future=True)
    try:
        run_migrations(eng)
        with eng.begin() as conn:
            conn.execute(text(f"DELETE FROM schema_migrations WHERE version >= {LATEST_SCHEMA_VERSION}"))
        run_migrations(eng)
        backups = list((tmp_path / "backups").glob(f"pre_migration_v{LATEST_SCHEMA_VERSION - 1}_to_v{LATEST_SCHEMA_VERSION}_*.db"))
        assert len(backups) == 1
        bc = sqlite3.connect(str(backups[0]))
        try:
            assert bc.execute("PRAGMA integrity_check;").fetchone()[0] == "ok"
        finally:
            bc.close()
    finally:
        eng.dispose()

    # DI-08: migration 007 logs warning when legacy duplicates prevent unique index
    dup_db = tmp_path / "dup.db"
    dup_eng = create_engine(f"sqlite:///{dup_db.as_posix()}", future=True)
    try:
        with dup_eng.begin() as conn:
            conn.execute(text("CREATE TABLE locations (id INTEGER PRIMARY KEY, parent_id INTEGER, grid_row INTEGER, grid_col INTEGER)"))
            conn.execute(text("INSERT INTO locations (id, parent_id, grid_row, grid_col) VALUES (1, NULL, NULL, NULL), (2, 1, 1, 1), (3, 1, 1, 1)"))
            with caplog.at_level(logging.WARNING, logger="wims"):
                _migration_007_grid_slot_unique_index(conn)
        assert any("uq_locations_parent_grid_pos" in rec.message for rec in caplog.records)
    finally:
        dup_eng.dispose()

    # SAF-11: truncated JSON recovery appends truncation notice to VisionAnalysisResponse.message
    import asyncio

    truncated = '{"items": [{"name": "SYNTH Bolt", "quantity": 4}, {"name": "Cut'
    fake_resp = httpx.Response(
        200,
        request=httpx.Request("POST", "http://localhost:11434/api/chat"),
        json={"message": {"content": truncated}},
    )
    with patch.object(vision_service, "_post_vision_json", AsyncMock(return_value=fake_resp)):
        res = asyncio.run(vision_service._analyze_with_ollama([("aGVsbG8=", "image/jpeg")], "llava"))
    assert res.status == "success"
    assert len(res.items) == 1
    assert "truncated" in (res.message or "").lower()


# ---------------------------------------------------------------------------
# Frontend Batch 2 Verification: SAF-05, B1-4, B1-6, SAF-09, SAF-13, SAF-14,
# UX-05, UX-07, UX-08, UX-09, UX-14
# ---------------------------------------------------------------------------

def test_batch2_frontend_unsaved_guard_conflict_a11y_and_ux_in_node():
    # Static HTML/CSS/JS invariants
    index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    capture_html = (STATIC_DIR / "capture.html").read_text(encoding="utf-8")
    setup_html = (STATIC_DIR / "setup.html").read_text(encoding="utf-8")
    label_html = (STATIC_DIR / "label-capture.html").read_text(encoding="utf-8")
    sw_js = (STATIC_DIR / "sw.js").read_text(encoding="utf-8")
    app_css = (STATIC_DIR / "css" / "app.css").read_text(encoding="utf-8")

    # SAF-05 wiring
    for fname in ("document-studio.js", "photo-editor.js", "label-scan.js", "unit-setup-wizard.js"):
        src = (JS_DIR / fname).read_text(encoding="utf-8")
        assert "registerModalDirtyCheck(" in src, f"{fname} missing registerModalDirtyCheck"

    # B1-6: unit-setup-wizard imports confirmAction and has no stray autoSave in click handler
    usw_src = (JS_DIR / "unit-setup-wizard.js").read_text(encoding="utf-8")
    assert re.search(r"import\s*\{[^}]*\bconfirmAction\b[^}]*\}\s*from\s*'\./dom\.js'", usw_src)
    assert "if (autoSave) {" in usw_src
    assert usw_src.count("Scan & save without review?") == 1

    # SAF-09 cloud privacy disclosure
    assert "sends photo to Google" in index_html
    assert "sends photo to OpenAI" in index_html
    assert 'id="rapid-vision-privacy-note"' in index_html
    assert 'id="bundle-vision-privacy-note"' in index_html
    assert 'id="usw-vision-privacy-note"' in usw_src

    # SAF-13 phone handoff isolation & retry
    lcap_js = (JS_DIR / "label-capture-page.js").read_text(encoding="utf-8")
    cap_js = (JS_DIR / "capture-page.js").read_text(encoding="utf-8")
    mus_js = (JS_DIR / "mobile-unit-setup.js").read_text(encoding="utf-8")
    assert "tryAutoJoinActiveSetupSession" not in lcap_js
    assert "Retry Upload" in lcap_js and "Retry Upload" in cap_js
    assert "data-retry-upload" in mus_js

    # SAF-14 offline banner + SW bump
    for name, html in (
        ("index.html", index_html),
        ("capture.html", capture_html),
        ("setup.html", setup_html),
        ("label-capture.html", label_html),
    ):
        assert 'id="offline-banner"' in html, f"{name} missing #offline-banner"
    sw_ver_match = re.search(r"wims-shell-v(\d+)", sw_js)
    assert sw_ver_match and int(sw_ver_match.group(1)) >= 75
    assert not re.search(r'data-action="closeModal"\s+data-args=\'\[[^\]]*,\s*true\s*\]\'', index_html), (
        "Found closeModal button bypassing unsaved-changes guard with force=true"
    )

    # UX-05 touch target minimums >= 24px
    for selector in (".gd-break-btn", ".cgrid-quick-btn", ".drawer-compact-slide-del", ".doc-crop-handle"):
        m = re.search(rf"{re.escape(selector)}\s*\{{([^}}]+)\}}", app_css)
        assert m, f"Missing CSS rule for {selector}"
        block = m.group(1)
        w = int(re.search(r"(?:min-)?width:\s*(\d+)px", block).group(1))
        h = int(re.search(r"(?:min-)?height:\s*(\d+)px", block).group(1))
        assert w >= 24 and h >= 24, f"{selector} smaller than 24x24: {w}x{h}"

    # UX-07 non-drag Document Studio controls
    assert 'id="doc-camera-crop-box"' in index_html and 'tabindex="0"' in index_html
    assert 'id="doc-compare-split-range"' in index_html
    assert 'id="doc-quad-a11y-bar"' in index_html
    assert 'id="doc-studio-canvas" tabindex="0"' in index_html
    ds_js = (JS_DIR / "document-studio.js").read_text(encoding="utf-8")
    assert "doc-compare-split-range" in ds_js
    assert "doc-quad-a11y-bar" in ds_js

    # UX-14 no blocking window.prompt in rapid-entry-modal.js
    rapid_js = (JS_DIR / "rapid-entry-modal.js").read_text(encoding="utf-8")
    assert "window.prompt" not in rapid_js

    # Node ESM behavioral verification for unsaved-guard, a11y, home-view, catalog-view, rapid-entry-modal, 409 recovery
    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not installed")

    script = f"""
globalThis.localStorage = {{ getItem: () => null, setItem() {{}}, removeItem() {{}} }};
globalThis.BroadcastChannel = undefined;
globalThis.requestAnimationFrame = () => 1;
globalThis.window = {{
  location: {{ host: 'localhost:8000', hash: '#/', origin: 'http://localhost:8000', protocol: 'http:' }},
  innerWidth: 1440,
  innerHeight: 900,
  addEventListener() {{}},
  matchMedia: () => ({{ matches: false, addEventListener() {{}} }}),
  getSelection: () => ({{ selectAllChildren() {{}} }}),
}};
Object.defineProperty(globalThis, 'navigator', {{
  value: {{ userAgent: 'Mozilla/5.0 Windows NT 10.0', maxTouchPoints: 0, clipboard: {{ writeText: async () => {{ throw new Error('denied'); }} }} }},
  configurable: true,
}});
globalThis.history = {{ replaceState() {{}}, pushState() {{}} }};

const els = {{}};
const listeners = {{}};
function makeEl(id, extra = {{}}) {{
  const cls = new Set();
  const attrs = {{}};
  const obj = {{
    id, value: '', textContent: '', innerHTML: '', style: {{}}, dataset: {{}}, hidden: false, disabled: false,
    classList: {{
      add: (...c) => c.forEach(x => cls.add(x)),
      remove: (...c) => c.forEach(x => cls.delete(x)),
      toggle: (c, f) => (f === undefined ? (cls.has(c) ? (cls.delete(c), false) : (cls.add(c), true)) : (f ? cls.add(c) : cls.delete(c), f)),
      contains: (c) => cls.has(c),
    }},
    setAttribute: (k, v) => {{ attrs[k] = String(v); }},
    getAttribute: (k) => (k in attrs ? attrs[k] : null),
    removeAttribute: (k) => {{ delete attrs[k]; }},
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener() {{}},
    focus() {{ globalThis.document.activeElement = obj; }},
    select() {{ obj._selected = true; }},
    click() {{ obj._clicked = (obj._clicked || 0) + 1; }},
    closest: () => null,
    contains: (other) => other === obj,
    appendChild() {{}},
    removeChild() {{}},
    remove() {{}},
    ...extra,
  }};
  return obj;
}}
const el = (id) => (els[id] ||= makeEl(id));
globalThis.document = {{
  readyState: 'complete',
  activeElement: null,
  documentElement: {{ setAttribute() {{}}, classList: {{ toggle() {{}} }} }},
  getElementById: el,
  querySelector: () => null,
  querySelectorAll: () => [],
  addEventListener: (ev, fn) => {{ (listeners[ev] ||= []).push(fn); }},
  createElement: (tag) => makeEl(tag),
  execCommand: () => false,
}};
globalThis.fetch = async () => ({{ ok: true, status: 200, json: async () => ({{}}) }});

// 1. SAF-05: registerModalDirtyCheck & canSave: false hides save button
const ug = await import('file://{JS_POSIX}/unsaved-guard.js');
el('document-studio-modal').classList.add('open');
el('unsaved-save-btn');
ug.registerModalDirtyCheck('document-studio-modal', {{
  isDirty: () => true,
  canSave: () => false,
}});
if (!ug.isModalDirty('document-studio-modal')) throw new Error('Expected custom dirty modal to report dirty');
if (!ug.hasAnyUnsavedChanges()) throw new Error('Expected hasAnyUnsavedChanges() true');
const promptPromise = ug.showUnsavedPrompt('Unsaved', {{ canSave: false }});
if (!el('unsaved-save-btn').hidden) throw new Error('Expected #unsaved-save-btn hidden when canSave is false');
ug.resolveUnsavedPrompt('cancel');
await promptPromise;

// 2. UX-08: menu arrow-key + Escape handling in a11y.js
const a11y = await import('file://{JS_POSIX}/a11y.js');
const trigger = makeEl('menu-trigger');
trigger.setAttribute('aria-haspopup', 'menu');
trigger.setAttribute('aria-expanded', 'true');
trigger.setAttribute('aria-controls', 'test-menu');
const item1 = makeEl('mi-1');
const item2 = makeEl('mi-2');
const menu = makeEl('test-menu');
menu.setAttribute('role', 'menu');
menu.querySelectorAll = (sel) => (sel.includes('menuitem') ? [item1, item2] : []);
item1.closest = (sel) => (sel === '[role="menu"]' ? menu : null);
item2.closest = (sel) => (sel === '[role="menu"]' ? menu : null);
globalThis.document.querySelector = (sel) => (sel === '[aria-controls="test-menu"]' ? trigger : null);
a11y.initDialogA11y(globalThis.document);
item1.focus();
for (const fn of listeners.keydown || []) fn({{ key: 'ArrowDown', preventDefault() {{}}, stopPropagation() {{}} }});
if (globalThis.document.activeElement !== item2) throw new Error('ArrowDown did not move focus to item2');
for (const fn of listeners.keydown || []) fn({{ key: 'Escape', preventDefault() {{}}, stopPropagation() {{}} }});
if (globalThis.document.activeElement !== trigger || !menu.hidden) throw new Error('Escape did not close menu and restore trigger focus');

// 3. UX-08 & UX-09: Home & Catalog views heading structure + <nav> pagination
const stateMod = await import('file://{JS_POSIX}/state.js');
const home = await import('file://{JS_POSIX}/home-view.js');
const catalog = await import('file://{JS_POSIX}/catalog-view.js');
stateMod.state.locations = Array.from({{ length: 14 }}, (_, i) => ({{
  id: i + 1, name: `SYNTH Room ${{i + 1}}`, location_type: 'room', parent_id: null, children: [], total_item_count: 0
}}));
stateMod.indexLocations();
stateMod.state.items = [{{ id: 1, name: 'SYNTH Item 1', location_id: 1, quantity: 1, unit: 'pcs' }}];
stateMod.state.itemsTotal = 1;
stateMod.state.catalogPage.items = stateMod.state.items.slice();
stateMod.state.catalogPage.total = 1;
stateMod.state.catalogPage.loaded = true;
stateMod.state.catalogPage._sig = JSON.stringify(['', '', '', stateMod.state.selectedSort || 'name_asc']);
home.renderHomePlacesView();
const homeWs = el('app-workspace').innerHTML;
if (!homeWs.includes('<h1 class="sr-only">')) throw new Error('Home view missing <h1>');
const homeStage = el('home-stage-body').innerHTML;
if (!homeStage.includes('<nav class="home-page-dots"') || !homeStage.includes('aria-current="page"') || homeStage.includes('role="tablist"')) {{
  throw new Error('Home pagination must use <nav> + aria-current="page" without role="tablist"');
}}
catalog.renderCatalogView();
const catWs = el('app-workspace').innerHTML;
const catRes = el('items-catalog-results').innerHTML;
if (!catWs.includes('<h1 class="sr-only">')) throw new Error('Catalog view missing <h1>');
if (!catRes.includes('<h2 class="item-card-name">')) throw new Error('Catalog card should use <h2>');

// 4. UX-14: clipboard failure selects preview without window.prompt
const rapid = await import('file://{JS_POSIX}/rapid-entry-modal.js');
el('rapid-llm-prompt-preview');
await rapid.copyLlmInventoryPrompt();
if (!el('rapid-llm-prompt-preview')._selected) throw new Error('Expected prompt preview to be selected on clipboard fallback');

// 5. B1-4: 409 conflict keeps #add-item-modal open and refreshes updated_at
const modals = await import('file://{JS_POSIX}/item-storage-modals.js');
stateMod.state.items = [{{ id: 42, name: 'SYNTH Item', updated_at: '2026-01-01T00:00:00Z' }}];
el('add-item-modal').classList.add('open');
el('edit-item-id').value = '42';
el('item-name').value = 'SYNTH Edited Name';
el('item-location-select').value = '';
el('item-quantity').value = '2';
el('item-unit').value = 'pcs';
el('item-category').value = '';
el('item-serial').value = '';
el('item-tags').value = '';
el('item-description').value = '';
let patchCount = 0;
globalThis.fetch = async (url, opts) => {{
  if (opts?.method === 'PATCH') {{
    patchCount += 1;
    if (patchCount === 1) {{
      return {{ ok: false, status: 409, json: async () => ({{ detail: 'Conflict' }}) }};
    }}
    const sent = JSON.parse(opts.body);
    if (sent.expected_updated_at !== '2026-02-02T00:00:00Z') {{
      throw new Error('Retry did not send refreshed expected_updated_at: ' + sent.expected_updated_at);
    }}
    return {{ ok: true, status: 200, json: async () => ({{ id: 42, name: 'SYNTH Edited Name', updated_at: '2026-03-03T00:00:00Z' }}) }};
  }}
  return {{ ok: true, status: 200, json: async () => ({{ id: 42, updated_at: '2026-02-02T00:00:00Z' }}) }};
}};
await modals.handleItemFormSubmit({{ preventDefault() {{}} }});
if (!el('add-item-modal').classList.contains('open')) throw new Error('409 should keep modal open');
if (el('item-name').value !== 'SYNTH Edited Name') throw new Error('409 should preserve user input');
if (stateMod.state.items[0].updated_at !== '2026-02-02T00:00:00Z') throw new Error('409 should refresh cached updated_at');
await modals.handleItemFormSubmit({{ preventDefault() {{}} }});
if (patchCount !== 2) throw new Error('Expected second save attempt to succeed');

// 6. B2-LIVE-1 & B2-LIVE-2: delegated events.js trailing (event, el) must NOT trigger Edit Item or force-close
const eventsMod = await import('file://{JS_POSIX}/events.js');
const domMod = await import('file://{JS_POSIX}/dom.js');
eventsMod.registerActions({{
  openAddItemModal: modals.openAddItemModal,
  closeModal: domMod.closeModal,
}});
let clickHandler = null;
const mockRoot = {{
  addEventListener(type, fn) {{
    if (type === 'click') clickHandler = fn;
  }},
}};
eventsMod.initDelegatedEvents(mockRoot);
stateMod.state.locations = [{{ id: 2, name: 'SYNTH Rack', location_type: 'container', parent_id: null, children: [] }}];
stateMod.indexLocations();
const addBtn = makeEl('unit-add-item-btn');
addBtn.dataset = {{ action: 'openAddItemModal', args: '[2]' }};
addBtn.closest = (sel) => (sel === '[data-action]' ? addBtn : null);
clickHandler({{ target: addBtn, preventDefault() {{}}, stopPropagation() {{}} }});
if (el('item-modal-title').textContent !== 'Add Item Manually') {{
  throw new Error('openAddItemModal via events.js opened wrong mode: ' + el('item-modal-title').textContent);
}}
if (el('edit-item-id').value !== '') {{
  throw new Error('openAddItemModal via events.js set edit-item-id: ' + el('edit-item-id').value);
}}
el('add-item-modal').dataset.dirty = 'true';
el('add-item-modal').classList.add('open');
const closeBtn = makeEl('modal-x-btn');
closeBtn.dataset = {{ action: 'closeModal', args: '["add-item-modal"]' }};
closeBtn.closest = (sel) => (sel === '[data-action]' ? closeBtn : null);
clickHandler({{ target: closeBtn, preventDefault() {{}}, stopPropagation() {{}} }});
await new Promise((r) => setTimeout(r, 10));
if (!el('unsaved-confirm-modal').classList.contains('open') || !el('add-item-modal').classList.contains('open')) {{
  throw new Error('closeModal via events.js bypassed unsaved-changes guard!');
}}
ug.resolveUnsavedPrompt('cancel');

console.log('NODE_BATCH2_OK');
"""
    proc = subprocess.run([node_exe, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=25)
    assert proc.returncode == 0, proc.stderr or proc.stdout
    assert "NODE_BATCH2_OK" in proc.stdout
