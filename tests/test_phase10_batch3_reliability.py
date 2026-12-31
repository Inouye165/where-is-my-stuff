"""Phase 10 Batch 3 tests for TEST-05, TEST-06, TEST-08, and REL-03."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import io
from pathlib import Path
import shutil
import socket
import subprocess
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient
from PIL import Image
import pytest
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas as pdf_canvas
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.database import Base, get_db
from app.core.tls import ensure_lan_tls_cert
from app.db.backup import BackupService
from app.db.migrations import run_migrations
from app.main import create_app
from app.models.item import Item
from app.models.location import Location
from app.schemas.document import AttachmentTypesetRequest
from app.services import auth_session_service as auth_svc
from app.services.document_workflow_service import document_workflow_service
from app.services.item_bundle_service import item_bundle_service
from app.services.label_scan_service import _run_rapidocr_on_crop, _run_rapidocr_tiled
from app.services.vision_service import vision_service
import run as run_mod


def _jpeg_bytes(color=(30, 140, 220)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (120, 80), color=color).save(buf, format="JPEG")
    return buf.getvalue()


def _scanned_pdf_bytes() -> bytes:
    img_buf = io.BytesIO()
    Image.new("RGB", (200, 120), color=(245, 245, 245)).save(img_buf, format="PNG")
    img_buf.seek(0)
    pdf_buf = io.BytesIO()
    c = pdf_canvas.Canvas(pdf_buf, pagesize=(200, 120))
    c.drawImage(ImageReader(img_buf), 0, 0, width=200, height=120)
    c.showPage()
    c.save()
    return pdf_buf.getvalue()


# --- TEST-05: Operational runtime paths ---

def test_test05_get_db_commits_and_rolls_back_on_error(tmp_path: Path, monkeypatch):
    from app.core import database as db_mod

    db_file = tmp_path / "get_db_test.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    run_migrations(eng)
    local_sess = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    monkeypatch.setattr(db_mod, "SessionLocal", local_sess)

    # Normal exit commits.
    gen = get_db()
    sess = next(gen)
    sess.add(Location(name="CommittedRoom", location_type="room"))
    with pytest.raises(StopIteration):
        next(gen)

    # Exception rolls back.
    gen2 = get_db()
    sess2 = next(gen2)
    sess2.add(Location(name="RolledBackRoom", location_type="room"))
    sess2.flush()
    with pytest.raises(RuntimeError, match="boom"):
        gen2.throw(RuntimeError("boom"))

    with Session(eng) as reader:
        names = [r.name for r in reader.execute(select(Location)).scalars().all()]
        assert names == ["CommittedRoom"]
    eng.dispose()


def test_test05_tls_cert_generation_reuse_and_san_regeneration(tmp_path: Path):
    certs_dir = tmp_path / "certs"
    cert1, key1 = ensure_lan_tls_cert(certs_dir, "192.168.10.20")
    assert cert1.exists() and key1.exists()
    first_bytes = cert1.read_bytes()

    # Same LAN IP reuses existing certificate.
    cert2, _ = ensure_lan_tls_cert(certs_dir, "192.168.10.20")
    assert cert2.read_bytes() == first_bytes

    # Different LAN IP regenerates certificate with new SAN.
    cert3, _ = ensure_lan_tls_cert(certs_dir, "192.168.10.99")
    assert cert3.read_bytes() != first_bytes


def test_test05_restore_and_boot_create_app(tmp_path: Path, monkeypatch):
    from app.core import database as db_mod
    import app.main as main_mod

    src_data = tmp_path / "src"
    dst_data = tmp_path / "dst"
    for d in (
        src_data / "uploads" / "originals",
        src_data / "uploads" / "thumbnails",
        src_data / "uploads" / "attachments",
        src_data / "backups",
        dst_data / "backups",
    ):
        d.mkdir(parents=True, exist_ok=True)

    src_db = src_data / "inventory.db"
    eng_src = create_engine(f"sqlite:///{src_db.as_posix()}", connect_args={"check_same_thread": False})
    run_migrations(eng_src)
    photo_name = "restore_boot_sample.jpg"
    (src_data / "uploads" / "originals" / photo_name).write_bytes(_jpeg_bytes())
    with Session(eng_src) as s:
        loc = Location(name="Boot Room", location_type="room", container_photo=f"/uploads/originals/{photo_name}")
        s.add(loc)
        s.flush()
        s.add(Item(name="Boot Item", location_id=loc.id, quantity=2))
        s.commit()
    eng_src.dispose()

    svc_src = BackupService()
    monkeypatch.setattr(settings, "DATA_DIR", src_data)
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite:///{src_db.as_posix()}")
    monkeypatch.setattr(settings, "UPLOAD_DIR", src_data / "uploads")
    monkeypatch.setattr(settings, "ORIGINALS_DIR", src_data / "uploads" / "originals")
    monkeypatch.setattr(settings, "THUMBNAILS_DIR", src_data / "uploads" / "thumbnails")
    monkeypatch.setattr(settings, "ATTACHMENTS_DIR", src_data / "uploads" / "attachments")
    monkeypatch.setattr(settings, "BACKUP_DIR", src_data / "backups")
    archive_info = svc_src.create_full_backup_archive()
    archive_path = src_data / "backups" / archive_info["filename"]
    assert archive_path.exists()

    # Restore into clean dst_data and boot a fresh create_app() against it.
    dst_db = dst_data / "inventory.db"
    monkeypatch.setattr(settings, "DATA_DIR", dst_data)
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite:///{dst_db.as_posix()}")
    monkeypatch.setattr(settings, "UPLOAD_DIR", dst_data / "uploads")
    monkeypatch.setattr(settings, "ORIGINALS_DIR", dst_data / "uploads" / "originals")
    monkeypatch.setattr(settings, "THUMBNAILS_DIR", dst_data / "uploads" / "thumbnails")
    monkeypatch.setattr(settings, "ATTACHMENTS_DIR", dst_data / "uploads" / "attachments")
    monkeypatch.setattr(settings, "BACKUP_DIR", dst_data / "backups")
    monkeypatch.setattr(settings, "AUTO_BACKUP_ENABLED", False)

    res = svc_src.restore_backup(archive_path, dst_data)
    assert res["uploads_restored"] is True

    eng_dst = create_engine(f"sqlite:///{dst_db.as_posix()}", connect_args={"check_same_thread": False})
    sess_dst = sessionmaker(autocommit=False, autoflush=False, bind=eng_dst)
    monkeypatch.setattr(db_mod, "engine", eng_dst)
    monkeypatch.setattr(db_mod, "SessionLocal", sess_dst)
    monkeypatch.setattr(main_mod, "engine", eng_dst)

    booted = create_app()
    with TestClient(booted) as c:
        health = c.get("/api/v1/health")
        assert health.status_code == 200
        assert health.json()["status"] == "healthy"
        items = c.get("/api/v1/items")
        assert items.status_code == 200
        assert any(i["name"] == "Boot Item" for i in items.json())
        img_resp = c.get(f"/uploads/originals/{photo_name}")
        assert img_resp.status_code == 200
    eng_dst.dispose()


def test_test05_auto_backup_loop_invoked_on_lifespan(tmp_path: Path, monkeypatch):
    from app.core import database as db_mod
    import app.main as main_mod

    db_file = tmp_path / "auto_bak.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    monkeypatch.setattr(db_mod, "engine", eng)
    monkeypatch.setattr(main_mod, "engine", eng)
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setattr(settings, "AUTO_BACKUP_ENABLED", True)
    monkeypatch.setattr(settings, "AUTO_BACKUP_INTERVAL_HOURS", 24)
    import threading

    called = threading.Event()

    def _fake_backup():
        called.set()
        return None

    monkeypatch.setattr(main_mod.backup_service, "maybe_create_scheduled_backup", _fake_backup)
    monkeypatch.setattr(main_mod.backup_service, "seconds_until_next_scheduled_backup", lambda: 3600.0)

    app_inst = create_app()
    with TestClient(app_inst):
        assert called.wait(timeout=5.0), "Scheduled auto-backup loop did not invoke backup callback"
    eng.dispose()


def test_test05_run_prebind_check_detects_busy_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        busy_port = sock.getsockname()[1]
        with pytest.raises(SystemExit):
            run_mod._verify_port_available("127.0.0.1", busy_port)


# --- TEST-06: OCR crop/tiled, vision PDF, bundle cloud, scanned PDF typesetting ---

def test_test06_label_scan_rapidocr_crop_and_tiled(monkeypatch):
    fake_engine = MagicMock(return_value=([([[0, 0], [10, 0], [10, 10], [0, 10]], "M3 Screws", 0.92)], None))
    monkeypatch.setattr("app.services.label_scan_service._get_rapidocr", lambda: fake_engine)

    crop = Image.new("RGB", (100, 60), color=(255, 255, 255))
    res = _run_rapidocr_on_crop(crop)
    assert res is not None
    assert "M3 Screws" in res[0]
    assert res[1] > 0.8

    rectified = Image.new("RGB", (300, 200), color=(255, 255, 255))
    fake_tiled = MagicMock(
        return_value=([([[10, 10], [40, 10], [40, 30], [10, 30]], "Bolts", 0.88)], None)
    )
    monkeypatch.setattr("app.services.label_scan_service._get_rapidocr", lambda: fake_tiled)
    tiled = _run_rapidocr_tiled(rectified, [("0:0", 0, 0, 150, 100)], [0.0, 100.0, 200.0], [0.0, 150.0, 300.0], 2, 2)
    assert isinstance(tiled, dict)
    assert "0:0" in tiled and "Bolts" in tiled["0:0"][0]


@pytest.mark.asyncio
async def test_test06_vision_pdf_and_bundle_cloud_error_branches(tmp_path: Path, monkeypatch):
    # Vision PDF Gemini HTTP 500 fallback
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-gem-key")
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "test-oai-key")
    err_resp = MagicMock(status_code=500, text="server error")
    monkeypatch.setattr(vision_service, "_post_vision_json", AsyncMock(return_value=err_resp))
    pdf_res = await vision_service._analyze_pdf_text("10x M3 Bolts", filename="list.pdf", provider="gemini")
    assert pdf_res.status == "fallback"
    assert "500" in pdf_res.message

    # Item bundle Gemini & OpenAI HTTP 500 error branches
    mock_client = AsyncMock()
    mock_client.post.return_value = MagicMock(status_code=500, text="bad")
    mock_cm = AsyncMock()
    mock_cm.__aenter__.return_value = mock_client
    mock_cm.__aexit__.return_value = False
    with patch("app.services.item_bundle_service.httpx.AsyncClient", return_value=mock_cm):
        with pytest.raises(RuntimeError, match="Gemini returned HTTP 500"):
            await item_bundle_service._invoke_bundle_ai("extract", [], provider="gemini")
        with pytest.raises(RuntimeError, match="OpenAI returned HTTP 500"):
            await item_bundle_service._invoke_bundle_ai("extract", [], provider="openai")


@pytest.mark.slow
def test_test06_document_workflow_scanned_pdf_typeset(client, db_session, monkeypatch):
    item_resp = client.post("/api/v1/items", json={"name": "Scanned Manual Item"})
    assert item_resp.status_code == 201
    item_id = item_resp.json()["id"]

    att_resp = client.post(
        f"/api/v1/items/{item_id}/attachments",
        files={"file": ("scan.pdf", _scanned_pdf_bytes(), "application/pdf")},
    )
    assert att_resp.status_code == 201
    att_id = att_resp.json()["id"]

    monkeypatch.setattr(
        "app.services.document_pdf_service.document_pdf_service.build_typeset_pdf",
        lambda paths, mode="layout", include_graphics=True: (b"%PDF-1.4\n%typeset\n", 10, True, []),
    )
    for enhance_first in (False, True):
        out = document_workflow_service.create_typeset_from_attachment(
            db_session,
            item_id,
            att_id,
            AttachmentTypesetRequest(typeset_mode="clean_reflow", enhance_first=enhance_first),
        )
        assert out.typeset_pdf is not None
        assert out.typeset_pdf.attachment_type == "pdf"


# --- TEST-08: Consolidated node --check & WAL concurrency ---

def test_test08_all_js_modules_pass_node_syntax_check():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    static_dir = Path(__file__).resolve().parent.parent / "app" / "static"
    targets = sorted((static_dir / "js").glob("*.js")) + [static_dir / "sw.js"]
    assert len(targets) >= 37
    failures = []
    for f in targets:
        proc = subprocess.run([node, "--check", str(f)], capture_output=True, text=True)
        if proc.returncode != 0:
            failures.append(f"{f.name}: {proc.stderr.strip()}")
    assert failures == [], "\n".join(failures)


def test_test08_wal_concurrent_session_revocation_and_item_updates(tmp_path: Path):
    db_file = tmp_path / "wal_conc.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    run_migrations(eng)
    LocalSession = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    with LocalSession() as s:
        it = Item(name="Concurrent Item", quantity=1)
        s.add(it)
        s.commit()
        item_id = it.id

    def _update_item(idx: int):
        with LocalSession() as s:
            row = s.get(Item, item_id)
            assert row is not None
            row.status_note = f"note-{idx}"
            s.commit()

    def _revoke_token(idx: int):
        with LocalSession() as s:
            auth_svc.auth_session_service.record_session(
                s, token=f"tok-{idx}-abcdef1234567890", scope="full", ttl_seconds=3600
            )
            s.commit()
        with LocalSession() as s:
            auth_svc.auth_session_service.revoke_session_by_token(s, f"tok-{idx}-abcdef1234567890")
            s.commit()

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(_update_item, i) for i in range(6)] + [
            pool.submit(_revoke_token, i) for i in range(6)
        ]
        for f in futs:
            f.result(timeout=15)

    with LocalSession() as s:
        reloaded = s.get(Item, item_id)
        assert reloaded is not None
        assert reloaded.status_note in {f"note-{i}" for i in range(6)}
        from app.models.session import AuthSessionRecord
        sessions = s.execute(select(AuthSessionRecord)).scalars().all()
        assert len(sessions) == 6
        assert all(rec.revoked_at is not None for rec in sessions)
    eng.dispose()


def test_rel03_windows_task_script_dry_run():
    script = Path(__file__).resolve().parent.parent / "scripts" / "install_windows_task.ps1"
    assert script.exists()
    text = script.read_text(encoding="utf-8")
    assert "RestartCount" in text
    assert "$DryRun" in text
    if shutil.which("powershell"):
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-DryRun"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert proc.returncode == 0, proc.stderr
        assert "[DryRun]" in proc.stdout
