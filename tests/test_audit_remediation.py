"""Regression tests for Deep Audit (2026-12-27) remediation fixes."""
import errno
import io
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import zipfile
from unittest.mock import patch

import httpx
from PIL import Image
import pytest
from sqlalchemy import create_engine, text

from app.core.config import settings
from app.core.exceptions import AppError, BadRequestError
from app.core.logging_config import configure_logging
from app.core.rate_limit import rate_limiter
from app.core.security import verify_pin
from app.db.backup import BackupService
from app.db.migrations import run_migrations
from app.services.vision_service import (
    MAX_DETECTED_ITEMS,
    MAX_ESTIMATED_QTY,
    _extract_provider_text,
    _parse_detected_items,
)

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "app" / "static"
JS_DIR = STATIC_DIR / "js"


def _make_jpeg_bytes(color=(40, 120, 200), size=(64, 64)) -> io.BytesIO:
    buf = io.BytesIO()
    Image.new("RGB", size, color=color).save(buf, format="JPEG")
    buf.seek(0)
    return buf


# ---------------------------------------------------------------------------
# TEST-02 / ARCH-02 / REL-06: wims.security follows LOG_DIR swap
# ---------------------------------------------------------------------------

def test_security_logger_propagates_and_follows_log_dir_swap(tmp_path, monkeypatch):
    orig_dir = settings.LOG_DIR
    alt_dir = tmp_path / "alt_logs"
    monkeypatch.setattr(settings, "LOG_DIR", alt_dir)
    configure_logging()

    sec_logger = logging.getLogger("wims.security")
    assert sec_logger.propagate is True
    assert sec_logger.handlers == []
    sec_logger.info("audit_remediation_probe_event")

    alt_log = alt_dir / "wims.log"
    assert alt_log.exists()
    assert "audit_remediation_probe_event" in alt_log.read_text(encoding="utf-8")

    wims_logger = logging.getLogger("wims")
    file_handlers = [h for h in wims_logger.handlers if isinstance(h, RotatingFileHandler)]
    assert all(Path(h.baseFilename).resolve() == alt_log.resolve() for h in file_handlers)

    # Restore original test log dir
    monkeypatch.setattr(settings, "LOG_DIR", orig_dir)
    configure_logging()


# ---------------------------------------------------------------------------
# SAF-01: clean_and_rebuild_db.py refuses to run without explicit guards
# ---------------------------------------------------------------------------

def test_clean_and_rebuild_script_refuses_without_guards():
    script = ROOT / "clean_and_rebuild_db.py"
    if not script.exists():
        pytest.skip("clean_and_rebuild_db.py is local/git-ignored (imports private RAW_DATA)")
    proc = subprocess.run(
        [sys.executable, str(script)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode != 0
    assert "yes-wipe-all-data" in proc.stderr


def test_restore_backup_cli_verify_only_and_missing_archive_guard(tmp_path):
    """Tracked, non-skipping CLI safety check covering restore_backup.py on CI and local."""
    missing = tmp_path / "does_not_exist.zip"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "restore_backup.py"), str(missing), "--verify-only"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode != 0


# ---------------------------------------------------------------------------
# SEC-02 / SEC-04 / SEC-08: unified auth bucket, logout separate, non-ASCII PIN
# ---------------------------------------------------------------------------

def test_non_ascii_pin_returns_401_not_500(client, monkeypatch):
    monkeypatch.setattr(settings, "WIMS_ACCESS_PIN", "4821")
    monkeypatch.setattr(settings, "WIMS_AUTH_BYPASS_LOCALHOST", False)
    assert verify_pin("é123") is False
    resp = client.post("/api/v1/auth/login", json={"pin": "é123"})
    assert resp.status_code == 401


def test_auth_login_and_bearer_header_share_single_rate_limit_bucket(client, monkeypatch):
    rate_limiter.reset()
    monkeypatch.setattr(settings, "WIMS_ACCESS_PIN", "4821")
    monkeypatch.setattr(settings, "WIMS_AUTH_BYPASS_LOCALHOST", False)
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_AUTH_PER_MIN", 4)

    # 2 failed /auth/login attempts + 2 failed Bearer attempts = 4 total -> 5th is 429
    assert client.post("/api/v1/auth/login", json={"pin": "0001"}).status_code == 401
    assert client.post("/api/v1/auth/login", json={"pin": "0002"}).status_code == 401
    assert client.get("/api/v1/items", headers={"Authorization": "Bearer 0003"}).status_code == 401
    assert client.get("/api/v1/items", headers={"Authorization": "Bearer 0004"}).status_code == 401

    assert client.post("/api/v1/auth/login", json={"pin": "0005"}).status_code == 429
    assert client.get("/api/v1/items", headers={"Authorization": "Bearer 0006"}).status_code == 429


def test_logout_does_not_consume_login_rate_limit(client, monkeypatch):
    rate_limiter.reset()
    monkeypatch.setattr(settings, "WIMS_ACCESS_PIN", "4821")
    monkeypatch.setattr(settings, "WIMS_AUTH_BYPASS_LOCALHOST", False)
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_AUTH_PER_MIN", 2)

    assert client.post("/api/v1/auth/logout").status_code == 200
    assert client.post("/api/v1/auth/logout").status_code == 200
    assert client.post("/api/v1/auth/login", json={"pin": "4821"}).status_code == 200


# ---------------------------------------------------------------------------
# DI-01: clearing container_photo removes only matching cover row
# ---------------------------------------------------------------------------

def test_patch_location_null_cover_preserves_other_gallery_photos(client):
    unit = client.post("/api/v1/locations", json={"name": "Gallery Unit", "location_type": "container"}).json()
    p1 = client.post(
        f"/api/v1/locations/{unit['id']}/photos",
        files={"file": ("p1.jpg", _make_jpeg_bytes((10, 20, 30)), "image/jpeg")},
    ).json()
    p2 = client.post(
        f"/api/v1/locations/{unit['id']}/photos",
        files={"file": ("p2.jpg", _make_jpeg_bytes((200, 100, 40)), "image/jpeg")},
    ).json()

    p1_disk = settings.ORIGINALS_DIR / p1["photo_path"].split("/")[-1]
    p2_disk = settings.ORIGINALS_DIR / p2["photo_path"].split("/")[-1]
    assert p1_disk.exists() and p2_disk.exists()

    # Clear cover photo (which points to p1)
    cleared = client.patch(f"/api/v1/locations/{unit['id']}", json={"container_photo": None})
    assert cleared.status_code == 200
    remaining_paths = [p["photo_path"] for p in cleared.json()["photos"]]
    assert p1["photo_path"] not in remaining_paths
    assert p2["photo_path"] in remaining_paths
    assert not p1_disk.exists()
    assert p2_disk.exists()


# ---------------------------------------------------------------------------
# DI-04: optimistic concurrency expected_updated_at returns 409 on stale edit
# ---------------------------------------------------------------------------

def test_item_patch_optimistic_concurrency_conflict(client):
    loc = client.post("/api/v1/locations", json={"name": "OC Room", "location_type": "room"}).json()
    item = client.post(
        "/api/v1/items",
        json={"name": "OC Widget", "location_id": loc["id"], "quantity": 1},
    ).json()
    stale_ts = item["updated_at"]

    # First update advances updated_at
    u1 = client.patch(
        f"/api/v1/items/{item['id']}",
        json={"name": "OC Widget v2", "expected_updated_at": stale_ts},
    )
    assert u1.status_code == 200

    # Stale timestamp must conflict
    u2 = client.patch(
        f"/api/v1/items/{item['id']}",
        json={"name": "OC Widget stale", "expected_updated_at": stale_ts},
    )
    assert u2.status_code == 409

    # Current timestamp succeeds
    u3 = client.patch(
        f"/api/v1/items/{item['id']}",
        json={"name": "OC Widget v3", "expected_updated_at": u1.json()["updated_at"]},
    )
    assert u3.status_code == 200
    assert u3.json()["name"] == "OC Widget v3"


# ---------------------------------------------------------------------------
# DI-09: deleted location path logged in audit notes; unplaced shelf kept
# ---------------------------------------------------------------------------

def test_location_delete_records_path_and_grid_preserves_unplaced_shelf(client):
    site = client.post("/api/v1/locations", json={"name": "Site X", "location_type": "site"}).json()
    room = client.post(
        "/api/v1/locations",
        json={"name": "Room Y", "location_type": "room", "parent_id": site["id"]},
    ).json()
    unit = client.post(
        "/api/v1/locations",
        json={"name": "Unit Z", "location_type": "container", "parent_id": room["id"], "grid_rows": 1, "grid_cols": 1},
    ).json()
    unplaced_shelf = client.post(
        "/api/v1/locations",
        json={"name": "Loose Shelf", "location_type": "shelf", "parent_id": unit["id"]},
    ).json()
    placed_drawer = client.post(
        f"/api/v1/locations/{unit['id']}/grid/slot",
        json={"name": "A1", "grid_row": 1, "grid_col": 1},
    ).json()

    # Save grid omitting unplaced shelf — shelf must be preserved
    save_res = client.put(
        f"/api/v1/locations/{unit['id']}/grid",
        json={
            "grid_rows": 1,
            "grid_cols": 1,
            "slots": [
                {
                    "id": placed_drawer["id"],
                    "name": "A1",
                    "location_type": "drawer",
                    "grid_row": 1,
                    "grid_col": 1,
                    "grid_row_span": 1,
                    "grid_col_span": 1,
                }
            ],
        },
    )
    assert save_res.status_code == 200
    assert client.get(f"/api/v1/locations/{unplaced_shelf['id']}").status_code == 200

    # Delete drawer holding an item — audit note must mention deleted location path
    item = client.post(
        "/api/v1/items",
        json={"name": "Orphaned Bolt", "location_id": placed_drawer["id"], "quantity": 2},
    ).json()
    assert client.delete(f"/api/v1/locations/{placed_drawer['id']}").status_code == 204
    detail = client.get(f"/api/v1/items/{item['id']}").json()
    moved_notes = [a["notes"] for a in detail["audit_logs"] if a["action"] == "moved"]
    assert any("Site X > Room Y > Unit Z > A1" in (n or "") for n in moved_notes)


# ---------------------------------------------------------------------------
# DI-03 / REL-01 / REL-02 / SAF-07 / SAF-12: backup defaults, restore, ENOSPC
# ---------------------------------------------------------------------------

def test_default_backup_api_creates_full_zip_and_restore_verifies(client, tmp_path, monkeypatch):
    sample_db = tmp_path / "src.db"
    conn = sqlite3.connect(str(sample_db))
    conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO items (name) VALUES ('Backup Widget')")
    conn.commit()
    conn.close()

    uploads_src = tmp_path / "src_uploads"
    (uploads_src / "originals").mkdir(parents=True)
    (uploads_src / "originals" / "sample.jpg").write_bytes(b"\xff\xd8\xff\xe0samplejpeg")

    bdir = tmp_path / "backups"
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite:///{sample_db.as_posix()}")
    monkeypatch.setattr(settings, "UPLOAD_DIR", uploads_src)
    monkeypatch.setattr(settings, "BACKUP_DIR", bdir)

    resp = client.post("/api/v1/system/backup")
    assert resp.status_code == 201
    fname = resp.json()["filename"]
    assert fname.endswith(".zip")

    archive_path = bdir / fname
    svc = BackupService()
    verify = svc.restore_backup(archive_path, tmp_path / "restore_target", verify_only=True)
    assert verify["verified"] is True
    assert verify["restored"] is False
    assert verify["files_verified"] >= 2

    restored = svc.restore_backup(archive_path, tmp_path / "restore_target")
    assert restored["restored"] is True
    assert (tmp_path / "restore_target" / "uploads" / "originals" / "sample.jpg").exists()

    # Verify DB contents in restored target
    rconn = sqlite3.connect(str(tmp_path / "restore_target" / "inventory.db"))
    rows = rconn.execute("SELECT name FROM items").fetchall()
    rconn.close()
    assert rows == [("Backup Widget",)]

    # Reject tampered archive
    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(archive_path, "r") as zin, zipfile.ZipFile(tampered, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == "uploads/originals/sample.jpg":
                data = b"tampered-bytes"
            zout.writestr(info, data)
    with pytest.raises(BadRequestError, match="SHA-256"):
        svc.restore_backup(tampered, tmp_path / "restore_bad", verify_only=True)

    # Reject path traversal zip entry
    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zout:
        zout.writestr("manifest.json", '{"files":{"inventory.db":"abc"}}')
        zout.writestr("inventory.db", b"x")
        zout.writestr("../escape.txt", b"boom")
    with pytest.raises(BadRequestError, match="Unsafe"):
        svc.restore_backup(evil_zip, tmp_path / "restore_evil", verify_only=True)


def test_hot_backup_cleans_tmp_on_enospc_and_records_status(tmp_path, monkeypatch):
    sample_db = tmp_path / "src.db"
    conn = sqlite3.connect(str(sample_db))
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()
    bdir = tmp_path / "backups"
    svc = BackupService()

    def _boom(*_args, **_kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr("app.db.backup.os.replace", _boom)
    with pytest.raises(OSError):
        svc.create_hot_backup(source_db_path=sample_db, backup_dir=bdir)

    assert list(bdir.glob("*.tmp")) == []
    status = svc.get_runtime_status()
    assert status["consecutive_failures"] == 1
    assert "OSError" in (status["last_error"] or "")


def test_photo_upload_returns_507_on_enospc(client):
    from app.services.photo_service import photo_service

    def _enospc(*_args, **_kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    with patch("app.services.photo_service.os.replace", side_effect=_enospc):
        resp = client.post(
            "/api/v1/photos/upload",
            files={"file": ("ok.jpg", _make_jpeg_bytes(), "image/jpeg")},
        )
    assert resp.status_code == 507
    assert resp.json()["error"]["code"] == "insufficient_storage"
    # Ensure no leftover .tmp files remain
    assert list(settings.ORIGINALS_DIR.glob("*.tmp")) == []
    assert list(settings.THUMBNAILS_DIR.glob("*.tmp")) == []
    assert photo_service is not None


# ---------------------------------------------------------------------------
# SAF-06 / SAF-11: vision response caps and validation
# ---------------------------------------------------------------------------

def test_vision_parse_caps_items_qty_and_validates_schema():
    raw = {
        "items": [
            {"name": f"Part {i}", "estimated_qty": 99_999_999 if i == 0 else 2}
            for i in range(MAX_DETECTED_ITEMS + 50)
        ]
    }
    parsed = _parse_detected_items(raw)
    assert len(parsed) == MAX_DETECTED_ITEMS
    assert parsed[0].estimated_qty == MAX_ESTIMATED_QTY

    with pytest.raises(ValueError, match="list"):
        _parse_detected_items({"items": "not-a-list"})

    with pytest.raises(ValueError, match="Malformed Ollama"):
        _extract_provider_text({"message": "not-a-dict"}, "local")


# ---------------------------------------------------------------------------
# TEST-01: populated legacy pre-v4 schema upgrades cleanly to v13
# ---------------------------------------------------------------------------

def test_legacy_populated_pre_v4_db_upgrades_to_v13(tmp_path):
    legacy_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(legacy_db))
    conn.executescript(
        """
        CREATE TABLE schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL
        );
        CREATE TABLE locations (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT,
            location_type TEXT NOT NULL DEFAULT 'room',
            parent_id INTEGER REFERENCES locations(id) ON DELETE SET NULL,
            container_photo TEXT,
            context_photo TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE items (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT,
            category TEXT,
            tags TEXT,
            quantity INTEGER,
            unit TEXT,
            serial_or_part_number TEXT,
            item_photo TEXT,
            location_id INTEGER REFERENCES locations(id) ON DELETE SET NULL,
            status TEXT NOT NULL DEFAULT 'stored',
            status_note TEXT,
            last_seen_at TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE audit_logs (
            id INTEGER PRIMARY KEY,
            item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
            location_id INTEGER REFERENCES locations(id) ON DELETE SET NULL,
            action TEXT NOT NULL,
            notes TEXT,
            recorded_at TEXT NOT NULL
        );
        INSERT INTO schema_migrations (version, name, applied_at) VALUES (1, '001_initial_schema', '2026-01-01T00:00:00+00:00');
        INSERT INTO locations (id, name, location_type, container_photo, context_photo, created_at, updated_at)
            VALUES (1, 'Legacy Bin', 'container', '/uploads/originals/legacy_c.jpg', '/uploads/originals/legacy_ctx.jpg', '2026-01-01 00:00:00', '2026-01-01 00:00:00');
        INSERT INTO items (id, name, quantity, location_id, status, last_seen_at, created_at, updated_at)
            VALUES (1, 'Legacy Bolt', 5, 1, 'stored', '2026-01-01 00:00:00', '2026-01-01 00:00:00', '2026-01-01 00:00:00');
        INSERT INTO audit_logs (id, item_id, location_id, action, notes, recorded_at)
            VALUES (1, 1, 1, 'created', 'Initial', '2026-01-01 00:00:00');
        """
    )
    conn.commit()
    conn.close()

    from app.db.migrations import LATEST_SCHEMA_VERSION
    eng = create_engine(f"sqlite:///{legacy_db.as_posix()}")
    ver = run_migrations(eng)
    assert ver == LATEST_SCHEMA_VERSION
    # Idempotent re-run
    assert run_migrations(eng) == LATEST_SCHEMA_VERSION

    with eng.connect() as c:
        items = c.execute(text("SELECT name, quantity FROM items")).fetchall()
        assert items == [("Legacy Bolt", 5)]
        photos = c.execute(text("SELECT location_id, photo_path, photo_type FROM location_photos ORDER BY photo_type")).fetchall()
        assert photos == [
            (1, "/uploads/originals/legacy_c.jpg", "container"),
            (1, "/uploads/originals/legacy_ctx.jpg", "context"),
        ]
        # Verify v13 columns exist
        cols = {r[1] for r in c.execute(text("PRAGMA table_info(items)")).fetchall()}
        assert "placement" in cols
        loc_cols = {r[1] for r in c.execute(text("PRAGMA table_info(locations)")).fetchall()}
        assert {"label", "placement", "grid_rows", "grid_cols", "grid_config"}.issubset(loc_cols)
    eng.dispose()


# ---------------------------------------------------------------------------
# DI-02: Depends(get_db, scope="function") commits before HTTP response sent
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_get_db_function_scope_commits_before_response_sent():
    from fastapi import Depends, FastAPI
    from app.core.database import get_db as _real_get_db

    events: list[str] = []

    def _tracked_dep():
        events.append("dep_enter")
        try:
            yield "ok"
            events.append("dep_commit")
        finally:
            events.append("dep_close")

    probe = FastAPI()

    @probe.post("/probe")
    def _route(db=Depends(_tracked_dep, scope="function")):
        events.append("route_return")
        return {"ok": True}

    assert _real_get_db is not None
    # Verify ASGI streaming order using raw httpx ASGITransport + response completion
    transport = httpx.ASGITransport(app=probe)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
        resp = await ac.post("/probe")
        assert resp.status_code == 200
    assert events == ["dep_enter", "route_return", "dep_commit", "dep_close"]

    # Verify all router endpoints use scope="function" (no bare Depends(get_db) left)
    for py_file in list((ROOT / "app" / "api").glob("*.py")) + [ROOT / "app" / "main.py"]:
        src = py_file.read_text(encoding="utf-8")
        assert "Depends(get_db)" not in src, f"Bare Depends(get_db) left in {py_file.name}"


# ---------------------------------------------------------------------------
# Frontend static assertions: UX-01/02/03/04/06/10/13, SAF-04/08/10, DI-05
# ---------------------------------------------------------------------------

def test_frontend_remediation_guards_and_a11y_contracts():
    index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    capture_html = (STATIC_DIR / "capture.html").read_text(encoding="utf-8")
    label_html = (STATIC_DIR / "label-capture.html").read_text(encoding="utf-8")
    grid_js = (JS_DIR / "grid-designer.js").read_text(encoding="utf-8")
    wizard_js = (JS_DIR / "unit-setup-wizard.js").read_text(encoding="utf-8")
    box_js = (JS_DIR / "box-actions.js").read_text(encoding="utf-8")
    comp_js = (JS_DIR / "compartment-actions.js").read_text(encoding="utf-8")
    app_js = (JS_DIR / "app.js").read_text(encoding="utf-8")
    a11y_js = (JS_DIR / "a11y.js").read_text(encoding="utf-8")
    dom_js = (JS_DIR / "dom.js").read_text(encoding="utf-8")

    # UX-02: Sign out / revoke UI & restore command note
    assert "signOutCurrentSession" in index_html and "signOutCurrentSession" in app_js
    assert "revokeAllSessions" in index_html and "revokeAllSessions" in app_js
    assert "restore_backup.py" in index_html
    assert "more-backup-error" in index_html and "last_error" in app_js

    # UX-01 & UX-13: Grid Designer keyboard move/swap + aria-label
    assert "nudgeSelectedDesignerSlot" in grid_js and "nudgeSelectedDesignerSlot" in app_js
    assert 'aria-label="Scan photo with AI"' in grid_js

    # UX-03: unlabeled controls now labeled
    assert 'id="rapid-llm-prompt-preview"' in index_html and 'aria-label="AI prompt preview"' in index_html
    assert 'aria-label="Paste AI JSON output"' in index_html

    # UX-04 & UX-06: accessible status pills and reduced-motion / focus-visible on label-capture.html
    assert "#047857" in capture_html and "#b91c1c" in capture_html
    assert "#047857" in label_html and "#0369a1" in label_html and "#b91c1c" in label_html
    assert "prefers-reduced-motion" in label_html
    assert ":focus-visible" in label_html

    # UX-10 & UX-11: autofocus + nested focus restore + toast pause
    assert 'id="app-confirm-cancel-btn" class="btn btn-secondary" autofocus' in index_html
    assert "prevOpener.focus()" in a11y_js
    assert "pointerenter" in dom_js and "focusin" in dom_js

    # SAF-04, SAF-08, SAF-10, DI-05
    assert 'id="usw-scan-all-btn" class="btn btn-primary' in wizard_js
    assert "Scan & save without review?" in wizard_js
    assert "Confirm deletions" in wizard_js
    assert "keepEl.checked = true" in box_js
    assert "pendingQuickAddLocations" in comp_js
