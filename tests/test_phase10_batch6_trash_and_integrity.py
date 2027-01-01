"""Phase 10 Batch 6 TDD tests: SAF-02 Trash/Retention, DI-04 ETag/delta, DI-05 Idempotency, DI-12 DB constraints."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import Base, utc_now
from app.db.backup import BackupService
from app.db.migrations import LATEST_SCHEMA_VERSION, run_migrations
from app.models.item import Item, ItemAttachment
from app.models.location import Location
from app.services.inventory_service import inventory_service


def _save_fake_upload(subdir: str, filename: str, content: bytes) -> str:
    root = {
        "originals": settings.ORIGINALS_DIR,
        "thumbnails": settings.THUMBNAILS_DIR,
        "attachments": settings.ATTACHMENTS_DIR,
    }[subdir]
    root.mkdir(parents=True, exist_ok=True)
    path = root / filename
    path.write_bytes(content)
    return f"/uploads/{subdir}/{filename}"


def test_migration_v17_schema_trigram_and_constraints(tmp_path: Path):
    db_file = tmp_path / "m17.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(bind=engine)
    ver = run_migrations(engine)
    assert ver == LATEST_SCHEMA_VERSION
    assert ver >= 17

    insp = inspect(engine)
    item_cols = {c["name"] for c in insp.get_columns("items")}
    assert "deleted_from_path" in item_cols
    assert "idempotency_keys" in insp.get_table_names()

    with engine.connect() as conn:
        tables = {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'")).fetchall()}
        assert "items_fts_trigram" in tables

    # DI-12 DB-level CHECK/trigger enforcement on SQLite
    with engine.begin() as conn:
        with pytest.raises(IntegrityError):
            conn.execute(
                text(
                    "INSERT INTO items (name, quantity, status, last_seen_at, created_at, updated_at) "
                    "VALUES ('Bad Qty', -1, 'stored', '2026-01-01 00:00:00', '2026-01-01 00:00:00', '2026-01-01 00:00:00')"
                )
            )
    with engine.begin() as conn:
        with pytest.raises(IntegrityError):
            conn.execute(
                text(
                    "INSERT INTO items (name, quantity, status, last_seen_at, created_at, updated_at) "
                    "VALUES ('   ', 1, 'stored', '2026-01-01 00:00:00', '2026-01-01 00:00:00', '2026-01-01 00:00:00')"
                )
            )
    with engine.begin() as conn:
        with pytest.raises(IntegrityError):
            conn.execute(
                text(
                    "INSERT INTO items (name, quantity, status, last_seen_at, created_at, updated_at) "
                    "VALUES ('Bad Status', 1, 'teleported', '2026-01-01 00:00:00', '2026-01-01 00:00:00', '2026-01-01 00:00:00')"
                )
            )
    with engine.begin() as conn:
        with pytest.raises(IntegrityError):
            conn.execute(
                text(
                    "INSERT INTO locations (name, location_type, grid_row, grid_col, created_at, updated_at) "
                    "VALUES ('Half Grid', 'drawer', 1, NULL, '2026-01-01 00:00:00', '2026-01-01 00:00:00')"
                )
            )
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO items (id, name, quantity, status, last_seen_at, created_at, updated_at) "
                "VALUES (1, 'Valid Item', 1, 'stored', '2026-01-01 00:00:00', '2026-01-01 00:00:00', '2026-01-01 00:00:00')"
            )
        )
        with pytest.raises(IntegrityError):
            conn.execute(
                text(
                    "INSERT INTO item_attachments (item_id, file_path, filename, attachment_type, size_bytes, created_at) "
                    "VALUES (1, '/uploads/attachments/a.pdf', 'a.pdf', 'pdf', -5, '2026-01-01 00:00:00')"
                )
            )
    engine.dispose()


def test_saf02_soft_delete_former_path_missing_loc_and_idempotent_restore(client: TestClient):
    room = client.post("/api/v1/locations", json={"name": "Lab Room", "location_type": "room"}).json()
    box = client.post(
        "/api/v1/locations",
        json={"name": "Bin Alpha", "location_type": "drawer", "parent_id": room["id"]},
    ).json()
    item = client.post(
        "/api/v1/items",
        json={"name": "Logic Analyzer", "location_id": box["id"], "quantity": 1},
    ).json()

    # Soft delete preserves former location path
    assert client.delete(f"/api/v1/items/{item['id']}").status_code == 204
    summary = client.get("/api/v1/items/summary").json()
    assert summary["total_items"] == 0
    assert summary["trashed_items"] == 1

    # Excluded from search & catalog
    assert client.get("/api/v1/search", params={"q": "Logic Analyzer"}).json()["total"] == 0
    assert client.get("/api/v1/items/page", params={"q": "Logic Analyzer"}).json()["total"] == 0

    trash = client.get("/api/v1/items/trash").json()
    assert trash["total"] == 1
    assert trash["retention_days"] == settings.TRASH_RETENTION_DAYS
    assert trash["auto_purge_enabled"] is False
    row = trash["items"][0]
    assert row["deleted_from_path"] == "Lab Room > Bin Alpha"
    assert row["original_location_exists"] is True
    assert row["days_remaining"] >= 29

    # Delete the source box while the item is in Trash
    assert client.delete(f"/api/v1/locations/{box['id']}").status_code == 204
    trash_after = client.get("/api/v1/items/trash").json()
    row_after = trash_after["items"][0]
    assert row_after["deleted_from_path"] == "Lab Room > Bin Alpha"
    assert row_after["original_location_exists"] is False

    # Restore safely falls back to unassigned ("Needs a home")
    restored = client.post(f"/api/v1/items/{item['id']}/restore").json()
    assert restored["location_id"] is None
    assert restored["restored_to_unassigned"] is True

    # Multiple restore attempts are idempotent
    restored_again = client.post(f"/api/v1/items/{item['id']}/restore").json()
    assert restored_again["id"] == item["id"]
    assert restored_again["restored_to_unassigned"] is False

    # Search and summary counts synchronize immediately
    assert client.get("/api/v1/search", params={"q": "Logic Analyzer"}).json()["total"] == 1
    summary2 = client.get("/api/v1/items/summary").json()
    assert summary2["total_items"] == 1
    assert summary2["trashed_items"] == 0


def test_saf02_shared_attachment_and_photo_preserved_on_permanent_delete(client: TestClient, db_session: Session):
    shared_photo = _save_fake_upload("originals", "shared_saf02.jpg", b"jpeg-bytes-shared")
    _save_fake_upload("thumbnails", "shared_saf02_thumb.webp", b"webp-thumb-shared")
    excl_photo = _save_fake_upload("originals", "excl_saf02.jpg", b"jpeg-bytes-excl")
    shared_att = _save_fake_upload("attachments", "shared_manual.pdf", b"%PDF-1.4\nshared")
    excl_att = _save_fake_upload("attachments", "excl_manual.pdf", b"%PDF-1.4\nexcl")

    a = client.post("/api/v1/items", json={"name": "Board A", "item_photo": shared_photo}).json()
    b = client.post("/api/v1/items", json={"name": "Board B", "item_photo": shared_photo}).json()
    c = client.post("/api/v1/items", json={"name": "Board C", "item_photo": excl_photo}).json()

    db_session.add_all(
        [
            ItemAttachment(
                item_id=a["id"],
                file_path=shared_att,
                filename="shared_manual.pdf",
                attachment_type="pdf",
                size_bytes=16,
            ),
            ItemAttachment(
                item_id=b["id"],
                file_path=shared_att,
                filename="shared_manual.pdf",
                attachment_type="pdf",
                size_bytes=16,
            ),
            ItemAttachment(
                item_id=c["id"],
                file_path=excl_att,
                filename="excl_manual.pdf",
                attachment_type="pdf",
                size_bytes=14,
            ),
        ]
    )
    db_session.commit()

    # Soft-delete B (keeps photo/attachment alive)
    assert client.delete(f"/api/v1/items/{b['id']}").status_code == 204
    assert (settings.ORIGINALS_DIR / "shared_saf02.jpg").exists()
    assert (settings.ATTACHMENTS_DIR / "shared_manual.pdf").exists()

    # Permanently delete A while B is still recoverable in Trash -> shared files MUST remain!
    assert client.delete(f"/api/v1/items/{a['id']}?permanent=true").status_code == 204
    assert (settings.ORIGINALS_DIR / "shared_saf02.jpg").exists()
    assert (settings.ATTACHMENTS_DIR / "shared_manual.pdf").exists()

    # Permanently delete C -> exclusive files MUST be cleaned up
    assert client.delete(f"/api/v1/items/{c['id']}?permanent=true").status_code == 204
    assert not (settings.ORIGINALS_DIR / "excl_saf02.jpg").exists()
    assert not (settings.ATTACHMENTS_DIR / "excl_manual.pdf").exists()


def test_saf02_retention_purge_expired_only(client: TestClient, db_session: Session):
    old_item = client.post("/api/v1/items", json={"name": "Expired Item"}).json()
    new_item = client.post("/api/v1/items", json={"name": "Recent Trash Item"}).json()
    client.delete(f"/api/v1/items/{old_item['id']}")
    client.delete(f"/api/v1/items/{new_item['id']}")

    now = datetime(2027, 2, 1, 12, 0, 0, tzinfo=timezone.utc)
    db_old = db_session.get(Item, old_item["id"])
    db_new = db_session.get(Item, new_item["id"])
    assert db_old is not None and db_new is not None
    db_old.deleted_at = now - timedelta(days=31)
    db_new.deleted_at = now - timedelta(days=5)
    db_session.commit()

    res = inventory_service.purge_expired_trash(db_session, retention_days=30, now=now, batch_limit=100)
    db_session.commit()
    assert res["purged_count"] == 1
    assert res["remaining_expired"] == 0

    trash = client.get("/api/v1/items/trash").json()
    assert trash["total"] == 1
    assert trash["items"][0]["id"] == new_item["id"]

    # Also verify HTTP endpoint works cleanly
    resp = client.post("/api/v1/items/trash/purge-expired")
    assert resp.status_code == 200
    assert "purged_count" in resp.json()


def test_saf02_transaction_rollback_and_backup_roundtrip_preserve_trash(tmp_path: Path):
    from sqlalchemy.orm import sessionmaker

    db_file = tmp_path / "live_trash.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    run_migrations(engine)
    LocalSession = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    with LocalSession() as s:
        loc = Location(name="Cabinet", location_type="container")
        s.add(loc)
        s.flush()
        it = Item(name="Oscilloscope Probe", location_id=loc.id)
        s.add(it)
        s.commit()
        item_id = it.id

    # Rollback on interrupted soft-delete leaves item live
    with LocalSession() as s:
        inventory_service.delete(s, item_id, permanent=False)
        s.rollback()
    with LocalSession() as s:
        row = s.get(Item, item_id)
        assert row is not None and row.deleted_at is None

    # Delete, commit, backup, restore into clean dir -> Trash state preserved!
    with LocalSession() as s:
        inventory_service.delete(s, item_id, permanent=False)
        s.commit()

    uploads_dir = tmp_path / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    svc = BackupService()
    meta = svc.create_full_backup_archive(
        source_db_path=db_file,
        upload_dir=uploads_dir,
        backup_dir=tmp_path / "bkp",
    )
    restore_dir = tmp_path / "restored"
    svc.restore_backup(tmp_path / "bkp" / meta["filename"], restore_dir)
    r_engine = create_engine(f"sqlite:///{(restore_dir / 'inventory.db').as_posix()}")
    with Session(r_engine) as r_db:
        restored_row = r_db.get(Item, item_id)
        assert restored_row is not None
        assert restored_row.deleted_at is not None
        assert restored_row.deleted_from_path == "Cabinet"
    r_engine.dispose()
    engine.dispose()


def test_saf02_concurrent_delete_during_edit(client: TestClient):
    it = client.post("/api/v1/items", json={"name": "Multimeter", "quantity": 1}).json()
    get_resp = client.get(f"/api/v1/items/{it['id']}")
    assert get_resp.status_code == 200
    etag = get_resp.headers.get("etag")
    assert etag

    assert client.delete(f"/api/v1/items/{it['id']}").status_code == 204
    edit_resp = client.patch(
        f"/api/v1/items/{it['id']}",
        json={"name": "Renamed Multimeter"},
        headers={"If-Match": etag},
    )
    assert edit_resp.status_code == 404


def test_di04_etag_if_match_and_atomic_quantity_delta(client: TestClient):
    it = client.post("/api/v1/items", json={"name": "Hex Bolts", "quantity": 10}).json()
    g1 = client.get(f"/api/v1/items/{it['id']}")
    etag1 = g1.headers.get("etag")
    assert etag1 and etag1.startswith('W/"item-')

    # Stale If-Match returns 412 Precondition Failed
    bad = client.patch(
        f"/api/v1/items/{it['id']}",
        json={"name": "Hex Bolts Updated"},
        headers={"If-Match": 'W/"item-999-0"'},
    )
    assert bad.status_code == 412

    # Valid If-Match succeeds and rotates ETag
    ok = client.patch(
        f"/api/v1/items/{it['id']}",
        json={"name": "Hex Bolts Updated"},
        headers={"If-Match": etag1},
    )
    assert ok.status_code == 200
    assert ok.headers.get("etag")

    # Atomic quantity delta
    d1 = client.post(f"/api/v1/items/{it['id']}/quantity", json={"delta": 5, "note": "Restocked"})
    assert d1.status_code == 200
    assert d1.json()["quantity"] == 15

    d2 = client.post(f"/api/v1/items/{it['id']}/quantity", json={"delta": -20})
    assert d2.status_code == 400
    assert client.get(f"/api/v1/items/{it['id']}").json()["quantity"] == 15


def test_di05_bulk_create_idempotency_key(client: TestClient):
    loc = client.post("/api/v1/locations", json={"name": "Drawer 1", "location_type": "drawer"}).json()
    payload = {
        "location_id": loc["id"],
        "items": [{"name": "Resistor 10k", "quantity": 50}],
    }
    headers = {"Idempotency-Key": "batch6-bulk-key-001"}
    r1 = client.post("/api/v1/items/bulk", json=payload, headers=headers)
    assert r1.status_code == 201
    r2 = client.post("/api/v1/items/bulk", json=payload, headers=headers)
    assert r2.status_code == 201
    assert r1.json() == r2.json()
    assert client.get("/api/v1/items/summary").json()["total_items"] == 1

    # Different payload with same key -> 409 Conflict
    diff_payload = {
        "location_id": loc["id"],
        "items": [{"name": "Resistor 220 ohm", "quantity": 10}],
    }
    r3 = client.post("/api/v1/items/bulk", json=diff_payload, headers=headers)
    assert r3.status_code == 409


def test_di04_nested_location_delete_preserves_containers_and_items(client: TestClient, db_session: Session):
    room = client.post("/api/v1/locations", json={"name": "Room X", "location_type": "room"}).json()
    unit = client.post("/api/v1/locations", json={"name": "Rack 1", "location_type": "container", "parent_id": room["id"]}).json()
    drawer = client.post("/api/v1/locations", json={"name": "Drawer A", "location_type": "drawer", "parent_id": unit["id"]}).json()
    live_in_drawer = client.post("/api/v1/items", json={"name": "Relay", "location_id": drawer["id"]}).json()
    live_in_room = client.post("/api/v1/items", json={"name": "Tripod", "location_id": room["id"]}).json()
    trashed_in_room = client.post("/api/v1/items", json={"name": "Old Tripod", "location_id": room["id"]}).json()
    client.delete(f"/api/v1/items/{trashed_in_room['id']}")

    # Deleting room detaches container (preserving drawer & live_in_drawer), moves live_in_room to unassigned,
    # and keeps deleted_from_path on trashed_in_room.
    assert client.delete(f"/api/v1/locations/{room['id']}").status_code == 204
    assert client.get(f"/api/v1/locations/{unit['id']}").json()["parent_id"] is None
    assert client.get(f"/api/v1/items/{live_in_drawer['id']}").json()["location_id"] == drawer["id"]
    assert client.get(f"/api/v1/items/{live_in_room['id']}").json()["location_id"] is None

    db_trashed = db_session.get(Item, trashed_in_room["id"])
    assert db_trashed is not None
    assert db_trashed.deleted_at is not None
    assert db_trashed.deleted_from_path == "Room X"
    assert utc_now() is not None
    assert Location.__tablename__ == "locations"


def test_reviewer_a_purge_race_and_adjust_quantity_bounds(client: TestClient, db_session: Session):
    # 1. adjust_quantity rejects > 1_000_000 (422 schema guard + 400 service cap) and returns 404 on soft-deleted item
    it = client.post("/api/v1/items", json={"name": "Bolts", "quantity": 10}).json()
    assert client.post(f"/api/v1/items/{it['id']}/quantity", json={"delta": 2_000_000}).status_code == 422
    assert client.post(f"/api/v1/items/{it['id']}/quantity", json={"delta": 999_990}).status_code == 200
    assert client.post(f"/api/v1/items/{it['id']}/quantity", json={"delta": 100}).status_code == 400
    assert client.delete(f"/api/v1/items/{it['id']}").status_code == 204
    assert client.post(f"/api/v1/items/{it['id']}/quantity", json={"delta": 1}).status_code == 404

    # 2. purge_expired_trash re-checks deleted_at under lock and skips concurrently restored items
    now = datetime(2027, 3, 1, 12, 0, 0, tzinfo=timezone.utc)
    r_item = client.post("/api/v1/items", json={"name": "Saved From Purge"}).json()
    assert client.delete(f"/api/v1/items/{r_item['id']}").status_code == 204
    row = db_session.get(Item, r_item["id"])
    assert row is not None
    row.deleted_at = now - timedelta(days=40)
    db_session.commit()

    from unittest.mock import patch
    from app.services import inventory_service as inv_mod

    orig_lock = inv_mod.acquire_write_lock

    def _restore_during_lock(db, key):
        if key == f"wims_item_{r_item['id']}":
            live_row = db.get(Item, r_item["id"])
            if live_row is not None:
                live_row.deleted_at = None
                db.flush()
        return orig_lock(db, key)

    with patch.object(inv_mod, "acquire_write_lock", side_effect=_restore_during_lock):
        res = inventory_service.purge_expired_trash(db_session, retention_days=30, now=now, batch_limit=100)
        db_session.commit()

    # Bolts (id=it['id']) was genuinely expired and purged; Saved From Purge (restored under race) survived!
    assert res["purged_count"] == 1
    assert db_session.get(Item, it["id"]) is None
    still_there = db_session.get(Item, r_item["id"])
    assert still_there is not None and still_there.deleted_at is None
