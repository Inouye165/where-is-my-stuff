from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import threading
import time
import types
import zipfile

from PIL import Image
import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.exceptions import NotFoundError
from app.core.network import get_lan_ip, reset_lan_ip_cache
import app.core.network as network_mod
import app.core.security as security_mod
from app.db.backup import backup_service
import app.db.backup as backup_mod
from app.db.migrations import get_current_schema_version, run_migrations
from app.models.audit import AuditLog
from app.models.item import Item
from app.models.location import Location
from app.models.session import UnitSetupSessionRecord
from app.schemas.item import ItemBulkCreate, ItemCreate
from app.schemas.location import GridSlotSpec, LocationGridSave
from app.schemas.unit_setup import UnitSetupCreateUnitRequest
from app.services import document_ocr_service as ocr_mod
from app.services import label_scan_service as lss_mod
from app.services.document_ocr_service import document_ocr_service
from app.services.inventory_service import inventory_service
from app.services.location_service import location_service
from app.services.photo_service import photo_service
from app.services.unit_setup_service import unit_setup_service


def _make_wal_engine(db_path: Path):
    eng = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(eng, "connect")
    def _set_pragmas(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA busy_timeout=5000")
        cur.close()

    run_migrations(eng)
    return eng


def test_pr4_12_get_lan_ip_caches_within_ttl(monkeypatch):
    reset_lan_ip_cache()
    orig_pub = settings.PUBLIC_BASE_URL
    settings.PUBLIC_BASE_URL = None
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)

    fake_now = [1000.0]
    socket_calls = [0]

    class _FakeSocket:
        def __init__(self, *args, **kwargs):
            socket_calls[0] += 1

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def connect(self, addr):
            pass

        def getsockname(self):
            return ("192.168.1.50", 12345)

    monkeypatch.setattr(network_mod.time, "monotonic", lambda: fake_now[0])
    monkeypatch.setattr(network_mod.socket, "socket", _FakeSocket)
    try:
        for _ in range(5):
            assert get_lan_ip() == "192.168.1.50"
        assert socket_calls[0] == 1

        # Advance past 60s TTL -> re-queries socket once
        fake_now[0] += 61.0
        assert get_lan_ip() == "192.168.1.50"
        assert socket_calls[0] == 2

        # PUBLIC_BASE_URL override bypasses cache immediately
        monkeypatch.setenv("PUBLIC_BASE_URL", "https://inventory.example.com:8443")
        assert get_lan_ip() == "inventory.example.com"
        assert socket_calls[0] == 2
    finally:
        settings.PUBLIC_BASE_URL = orig_pub
        reset_lan_ip_cache()


def test_pr4_12_auth_lookup_executes_once_per_request_on_system_backups(client, monkeypatch):
    orig_mode = settings.WIMS_AUTH_MODE
    orig_bypass = settings.WIMS_AUTH_BYPASS_LOCALHOST
    orig_self_reg = settings.ALLOW_SELF_REGISTRATION
    settings.WIMS_AUTH_MODE = "accounts"
    settings.WIMS_AUTH_BYPASS_LOCALHOST = False
    settings.ALLOW_SELF_REGISTRATION = False

    try:
        reg = client.post(
            "/api/v1/auth/register",
            json={"username": "pr4admin", "password": "StrongPassword123!"},
        )
        assert reg.status_code == 201, reg.text
        login = client.post(
            "/api/v1/auth/login",
            json={"username": "pr4admin", "password": "StrongPassword123!"},
        )
        assert login.status_code == 200, login.text

        calls = [0]
        orig_get_role = security_mod._get_active_user_role_hook

        def _counting_get_role(user_id: int):
            calls[0] += 1
            return orig_get_role(user_id)

        monkeypatch.setattr(security_mod, "_get_active_user_role_hook", _counting_get_role)

        resp_backups = client.get("/api/v1/system/backups")
        assert resp_backups.status_code == 200, resp_backups.text
        assert calls[0] == 1, f"Expected 1 auth DB lookup for /system/backups, got {calls[0]}"

        resp_me = client.get("/api/v1/auth/me")
        assert resp_me.status_code == 200, resp_me.text
        assert calls[0] == 2, f"Expected 1 additional auth DB lookup for /auth/me, got {calls[0] - 1}"
    finally:
        settings.WIMS_AUTH_MODE = orig_mode
        settings.WIMS_AUTH_BYPASS_LOCALHOST = orig_bypass
        settings.ALLOW_SELF_REGISTRATION = orig_self_reg


def test_pr4_12_unit_setup_auth_uses_single_cte_not_hop_loop(client, db_session):
    unit = client.post("/api/v1/locations", json={"name": "Root Unit", "location_type": "container"}).json()
    parent_id = unit["id"]
    deep_id = parent_id
    for depth in range(1, 5):
        child = client.post(
            "/api/v1/locations",
            json={"name": f"Level {depth}", "location_type": "box", "parent_id": parent_id},
        ).json()
        parent_id = child["id"]
        deep_id = child["id"]
    outside = client.post("/api/v1/locations", json={"name": "Outside", "location_type": "container"}).json()

    now = datetime.now(timezone.utc)
    token = "pr4_cte_setup_tok"
    db_session.add(
        UnitSetupSessionRecord(
            token=token,
            room_id=None,
            status="capturing_drawers",
            unit_id=unit["id"],
            unit_name="Root Unit",
            current_drawer_index=0,
            unit_creating=False,
            created_at=now.replace(tzinfo=None),
            expires_at=(now + timedelta(minutes=30)).replace(tzinfo=None),
        )
    )
    db_session.commit()

    eng = db_session.get_bind()
    loc_selects: list[str] = []

    def _capture(_conn, _cursor, statement, _params, _ctx, _many):
        if "FROM locations" in statement:
            loc_selects.append(statement)

    event.listen(eng, "before_cursor_execute", _capture)
    try:
        assert (
            unit_setup_service.is_setup_token_authorized_for_request(
                setup_token=token,
                method="PATCH",
                path=f"/api/v1/locations/{deep_id}",
                location_id=deep_id,
            )
            is True
        )
        assert len(loc_selects) <= 2, f"Expected single recursive CTE query, got {len(loc_selects)}: {loc_selects}"
        assert any("RECURSIVE" in s.upper() for s in loc_selects)

        assert (
            unit_setup_service.is_setup_token_authorized_for_request(
                setup_token=token,
                method="PATCH",
                path=f"/api/v1/locations/{outside['id']}",
                location_id=outside["id"],
            )
            is False
        )
    finally:
        event.remove(eng, "before_cursor_execute", _capture)


def test_pr4_14_wal_race_location_delete_vs_save_grid_layout(tmp_path):
    db_file = tmp_path / "wal_race.db"
    eng = _make_wal_engine(db_file)
    LocalSession = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    try:
        with LocalSession() as setup_db:
            cont = Location(name="Race Cabinet", location_type="container", grid_rows=2, grid_cols=2)
            setup_db.add(cont)
            setup_db.commit()
            cont_id = cont.id

        barrier = threading.Barrier(2)

        def _do_delete():
            with LocalSession() as s:
                barrier.wait(timeout=5)
                location_service.delete(s, cont_id)
                s.commit()
                return "deleted"

        def _do_save_grid():
            payload = LocationGridSave(
                grid_rows=2,
                grid_cols=2,
                slots=[
                    GridSlotSpec(name="A1", grid_row=1, grid_col=1),
                    GridSlotSpec(name="B1", grid_row=1, grid_col=2),
                ],
            )
            with LocalSession() as s:
                barrier.wait(timeout=5)
                try:
                    location_service.save_grid_layout(s, cont_id, payload)
                    s.commit()
                    return "saved"
                except NotFoundError:
                    s.rollback()
                    return "not_found"

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_del = pool.submit(_do_delete)
            f_grid = pool.submit(_do_save_grid)
            del_res = f_del.result(timeout=10)
            grid_res = f_grid.result(timeout=10)

        assert del_res == "deleted"
        assert grid_res in ("saved", "not_found")

        with sqlite3.connect(str(db_file)) as conn:
            assert conn.execute("PRAGMA integrity_check;").fetchone()[0] == "ok"
            assert conn.execute("PRAGMA foreign_key_check;").fetchall() == []
            remaining = conn.execute("SELECT COUNT(*) FROM locations;").fetchone()[0]
            assert remaining == 0
    finally:
        eng.dispose()


def test_pr4_14_shared_rapidocr_singleton_and_unit_creating_crash_safety(db_session, monkeypatch):
    assert document_ocr_service._lock is lss_mod._OCR_LOCK

    orig_engine = ocr_mod._SHARED_OCR_ENGINE
    orig_failed = ocr_mod._SHARED_OCR_INIT_FAILED
    init_calls = [0]

    class _FakeRapidOCR:
        def __init__(self, **kwargs):
            init_calls[0] += 1

    fake_module = types.ModuleType("rapidocr_onnxruntime")
    fake_module.RapidOCR = _FakeRapidOCR  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "rapidocr_onnxruntime", fake_module)
    ocr_mod._SHARED_OCR_ENGINE = None
    ocr_mod._SHARED_OCR_INIT_FAILED = False
    try:
        eng_a = document_ocr_service._get_engine()
        eng_b = lss_mod._get_rapidocr()
        assert eng_a is not None
        assert eng_a is eng_b
        assert init_calls[0] == 1
    finally:
        ocr_mod._SHARED_OCR_ENGINE = orig_engine
        ocr_mod._SHARED_OCR_INIT_FAILED = orig_failed

    # Crash during unit creation must NOT leave unit_creating=True stuck on the session
    now = datetime.now(timezone.utc)
    tok = "pr4_crash_unit_tok"
    db_session.add(
        UnitSetupSessionRecord(
            token=tok,
            room_id=None,
            status="creating_unit",
            unit_id=None,
            unit_name=None,
            current_drawer_index=0,
            unit_creating=False,
            created_at=now.replace(tzinfo=None),
            expires_at=(now + timedelta(minutes=30)).replace(tzinfo=None),
        )
    )
    db_session.commit()

    orig_reserved = unit_setup_service._create_unit_reserved

    def _boom(*args, **kwargs):
        raise RuntimeError("simulated mid-create crash")

    monkeypatch.setattr(unit_setup_service, "_create_unit_reserved", _boom)
    with pytest.raises(RuntimeError, match="simulated mid-create crash"):
        unit_setup_service.create_unit_for_session(
            db_session,
            tok,
            UnitSetupCreateUnitRequest(name="CrashRack", compartment_count=2, grid_cols=2),
        )

    db_session.expire_all()
    rec = db_session.get(UnitSetupSessionRecord, tok)
    assert rec is not None
    assert rec.unit_creating is False
    assert rec.unit_id is None

    # Subsequent retry succeeds cleanly
    monkeypatch.setattr(unit_setup_service, "_create_unit_reserved", orig_reserved)
    res = unit_setup_service.create_unit_for_session(
        db_session,
        tok,
        UnitSetupCreateUnitRequest(name="RetryRack", compartment_count=2, grid_cols=2),
    )
    assert res.unit is not None
    assert res.unit.name == "RetryRack"


def test_pr4_18_v13_indexes_and_explain_query_plan(db_session):
    eng = db_session.get_bind()
    assert get_current_schema_version(eng) >= 13

    def _plan_details(sql: str) -> str:
        rows = db_session.execute(text(f"EXPLAIN QUERY PLAN {sql}")).all()
        return " | ".join(str(r[-1]) for r in rows)

    expected_queries = {
        "ix_location_photos_thumbnail_path": "SELECT COUNT(id) FROM location_photos WHERE thumbnail_path = '/uploads/thumbnails/x.webp'",
        "ix_item_attachments_thumbnail_path": "SELECT COUNT(id) FROM item_attachments WHERE thumbnail_path = '/uploads/thumbnails/x.webp'",
        "ix_items_location_last_seen": "SELECT id FROM items WHERE location_id = 1 ORDER BY last_seen_at DESC, id DESC LIMIT 20",
        "ix_audit_logs_item_recorded": "SELECT id FROM audit_logs WHERE item_id = 1 ORDER BY recorded_at DESC",
        "ix_auth_sessions_revoked_expires": "SELECT token_hash FROM auth_sessions WHERE revoked_at IS NULL AND expires_at > '2026-01-01'",
    }
    for idx_name, sql in expected_queries.items():
        plan = _plan_details(sql)
        assert idx_name in plan, f"Expected index {idx_name} in query plan, got: {plan}"

    # Specifically confirm count_photo_references SQL uses indexes for both photo_path and thumbnail_path
    lp_or_plan = _plan_details(
        "SELECT COUNT(id) FROM location_photos WHERE photo_path = '/uploads/a.jpg' OR thumbnail_path = '/uploads/a.jpg'"
    )
    assert "USING INDEX" in lp_or_plan or "USING COVERING INDEX" in lp_or_plan, lp_or_plan
    att_or_plan = _plan_details(
        "SELECT COUNT(id) FROM item_attachments WHERE file_path = '/uploads/a.jpg' OR thumbnail_path = '/uploads/a.jpg'"
    )
    assert "USING INDEX" in att_or_plan or "USING COVERING INDEX" in att_or_plan, att_or_plan


def test_pr4_18_bulk_create_50_items_batched_sql(db_session):
    loc = Location(name="Batch Bin", location_type="container")
    db_session.add(loc)
    db_session.commit()

    payload = ItemBulkCreate(
        location_id=loc.id,
        items=[ItemCreate(name=f"Resistor #{i}", quantity=10, location_id=loc.id) for i in range(50)],
    )

    eng = db_session.get_bind()
    statements: list[str] = []

    def _count_stmt(_conn, _cursor, statement, _params, _ctx, _many):
        statements.append(statement)

    event.listen(eng, "before_cursor_execute", _count_stmt)
    try:
        created = inventory_service.bulk_create(db_session, payload)
        db_session.flush()
    finally:
        event.remove(eng, "before_cursor_execute", _count_stmt)

    assert len(created) == 50
    audit_count = len(
        db_session.execute(select(AuditLog).where(AuditLog.location_id == loc.id)).scalars().all()
    )
    assert audit_count == 50
    assert len(statements) <= 10, f"Expected <= 10 SQL statements for 50-item bulk_create, got {len(statements)}: {statements}"


def test_pr4_18_photo_bytes_cache_and_thumbnail_from_downscaled(monkeypatch):
    created_urls: list[str] = []
    try:
        photo_service.invalidate_uploads_bytes_cache()
        rglob_calls = [0]
        orig_rglob = Path.rglob

        def _counting_rglob(self, pattern):
            if self == settings.UPLOAD_DIR:
                rglob_calls[0] += 1
            return orig_rglob(self, pattern)

        monkeypatch.setattr(Path, "rglob", _counting_rglob)

        first = photo_service._current_uploads_bytes()
        second = photo_service._current_uploads_bytes()
        assert first == second
        assert rglob_calls[0] == 1, f"Expected cached bytes lookup, rglob ran {rglob_calls[0]} times"

        # Writing a new file invalidates cache and reflects updated size
        meta = photo_service.save_pil_image(Image.new("RGB", (64, 64), (10, 20, 30)), ext=".jpg")
        created_urls.append(meta["original_path"])
        third = photo_service._current_uploads_bytes()
        assert third > first
        assert rglob_calls[0] == 2

        # Deleting removes file and invalidates cache
        photo_service.delete_upload_url(meta["original_path"])
        created_urls.clear()
        fourth = photo_service._current_uploads_bytes()
        assert fourth == first
        assert rglob_calls[0] == 3
    finally:
        for url in created_urls:
            photo_service.delete_upload_url(url)
        photo_service.invalidate_uploads_bytes_cache()


def test_pr4_13_full_backup_restore_verify_and_vanished_file_resilience(tmp_path, monkeypatch):
    src_db = tmp_path / "src.db"
    uploads = tmp_path / "uploads"
    backups = tmp_path / "backups"
    restore_dir = tmp_path / "restored"
    (uploads / "originals").mkdir(parents=True)
    (uploads / "attachments").mkdir(parents=True)

    eng = _make_wal_engine(src_db)
    LocalSession = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    try:
        with LocalSession() as s:
            loc = Location(name="Backup Shelf", location_type="shelf")
            s.add(loc)
            s.flush()
            item = Item(name="Scope Probe", quantity=2, location_id=loc.id, status="stored")
            s.add(item)
            s.commit()

        jpg_buf = io.BytesIO()
        Image.new("RGB", (80, 80), color=(200, 100, 50)).save(jpg_buf, format="JPEG")
        jpg_bytes = jpg_buf.getvalue()
        txt_bytes = b"calibration notes line 1\n" * 20

        (uploads / "originals" / "probe.jpg").write_bytes(jpg_bytes)
        (uploads / "attachments" / "notes.txt").write_bytes(txt_bytes)

        res = backup_service.create_full_backup_archive(
            source_db_path=src_db,
            upload_dir=uploads,
            backup_dir=backups,
        )
        zip_path = backups / res["filename"]
        assert zip_path.exists()

        with zipfile.ZipFile(zip_path, "r") as zf:
            assert zf.getinfo("inventory.db").compress_type == zipfile.ZIP_DEFLATED
            assert zf.getinfo("uploads/attachments/notes.txt").compress_type == zipfile.ZIP_DEFLATED
            assert zf.getinfo("uploads/originals/probe.jpg").compress_type == zipfile.ZIP_STORED

            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            assert manifest["integrity_ok"] is True
            assert set(manifest["files"].keys()) == {
                "inventory.db",
                "uploads/originals/probe.jpg",
                "uploads/attachments/notes.txt",
            }
            zf.extractall(restore_dir)

        for arcname, expected_sha in manifest["files"].items():
            actual_sha = hashlib.sha256((restore_dir / arcname).read_bytes()).hexdigest()
            assert actual_sha == expected_sha, f"SHA-256 mismatch for {arcname}"

        assert (restore_dir / "uploads" / "originals" / "probe.jpg").read_bytes() == jpg_bytes
        assert (restore_dir / "uploads" / "attachments" / "notes.txt").read_bytes() == txt_bytes

        restored_eng = create_engine(f"sqlite:///{(restore_dir / 'inventory.db').as_posix()}")
        try:
            with Session(bind=restored_eng) as rs:
                assert rs.execute(text("PRAGMA integrity_check;")).scalar() == "ok"
                restored_locs = rs.execute(select(Location)).scalars().all()
                restored_items = rs.execute(select(Item)).scalars().all()
                assert [l.name for l in restored_locs] == ["Backup Shelf"]
                assert [(i.name, i.quantity) for i in restored_items] == [("Scope Probe", 2)]
        finally:
            restored_eng.dispose()

        # Simulate a file vanishing mid-archive: backup succeeds and omits it from manifest & zip
        (uploads / "attachments" / "vanishing.txt").write_bytes(b"bye")
        orig_writer = backup_mod._write_file_to_zip_with_sha256

        def _vanish_writer(zf, file_path, arcname, compress_type):
            if file_path.name == "vanishing.txt":
                return None
            return orig_writer(zf, file_path, arcname, compress_type)

        monkeypatch.setattr(backup_mod, "_write_file_to_zip_with_sha256", _vanish_writer)
        res2 = backup_service.create_full_backup_archive(
            source_db_path=src_db,
            upload_dir=uploads,
            backup_dir=backups,
        )
        with zipfile.ZipFile(backups / res2["filename"], "r") as zf2:
            manifest2 = json.loads(zf2.read("manifest.json").decode("utf-8"))
            assert "uploads/attachments/vanishing.txt" not in manifest2["files"]
            assert "uploads/attachments/vanishing.txt" not in zf2.namelist()
            assert "uploads/originals/probe.jpg" in manifest2["files"]
    finally:
        eng.dispose()


def test_pr4_13_scheduled_backup_47h_drift_fix(tmp_path):
    src_db = tmp_path / "src.db"
    uploads = tmp_path / "uploads"
    backups = tmp_path / "backups"
    uploads.mkdir()

    eng = _make_wal_engine(src_db)
    try:
        created = backup_service.create_full_backup_archive(
            source_db_path=src_db,
            upload_dir=uploads,
            backup_dir=backups,
        )
        archive = backups / created["filename"]
        old_ts = time.time() - (23 * 3600)
        os.utime(archive, (old_ts, old_ts))

        skipped = backup_service.maybe_create_scheduled_backup(
            interval_hours=24,
            source_db_path=src_db,
            upload_dir=uploads,
            backup_dir=backups,
        )
        assert skipped is None

        remaining = backup_service.seconds_until_next_scheduled_backup(
            interval_hours=24,
            backup_dir=backups,
        )
        assert 3500 <= remaining <= 3700, f"Expected ~1h remaining, got {remaining:.1f}s"
    finally:
        eng.dispose()
