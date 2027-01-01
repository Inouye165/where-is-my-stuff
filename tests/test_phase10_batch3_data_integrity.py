"""Phase 10 Batch 3 TDD tests for DI-06, DI-07, DI-10, DI-11, and DI-13."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.database import Base, acquire_write_lock, set_sqlite_pragma
from app.db.migrations import LATEST_SCHEMA_VERSION, run_migrations
from app.models.item import Item
from app.models.location import Location
from app.models.session import (
    CaptureSessionRecord,
    LabelScanSessionRecord,
    UnitSetupSessionRecord,
)
from app.schemas.location import GridSlotEnsureRequest, LocationCreate, LocationType
from app.services.auth_session_service import auth_session_service
from app.services.location_service import location_service


def _make_file_session_factory(db_path: Path):
    eng = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    run_migrations(eng)
    return eng, sessionmaker(autocommit=False, autoflush=False, bind=eng)


def test_di06_location_service_does_not_commit_caller_pending_writes(db_session: Session):
    """Calling location_service.create/update/delete/grid methods must not commit caller work."""
    parent = Location(name="DI06 Parent", location_type="container", grid_rows=2, grid_cols=2)
    db_session.add(parent)
    db_session.flush()
    db_session.commit()

    # Unrelated pending item in caller's transaction.
    pending_item = Item(name="DI06 Uncommitted Caller Item", quantity=1)
    db_session.add(pending_item)
    db_session.flush()

    created = location_service.create(
        db_session,
        LocationCreate(
            name="DI06 Drawer 1",
            location_type=LocationType.drawer,
            parent_id=parent.id,
            grid_row=1,
            grid_col=1,
        ),
    )
    assert created.id is not None

    # Caller rolls back: BOTH the unrelated item AND the drawer must disappear.
    db_session.rollback()

    assert db_session.execute(
        select(Item).where(Item.name == "DI06 Uncommitted Caller Item")
    ).scalar_one_or_none() is None
    assert db_session.execute(
        select(Location).where(Location.name == "DI06 Drawer 1")
    ).scalar_one_or_none() is None


def test_di06_fault_injection_rollback_preserves_consistency(db_session: Session, monkeypatch):
    """Fault injected during save_grid_layout must leave prior grid state intact after rollback."""
    parent = Location(name="DI06 Grid Fault", location_type="container", grid_rows=2, grid_cols=2)
    db_session.add(parent)
    db_session.flush()
    slot_a = Location(
        name="Slot A",
        location_type="drawer",
        parent_id=parent.id,
        grid_row=1,
        grid_col=1,
        grid_row_span=1,
        grid_col_span=1,
    )
    db_session.add(slot_a)
    db_session.flush()
    item = Item(name="Safe Item", location_id=slot_a.id, quantity=3)
    db_session.add(item)
    db_session.commit()
    parent_id, slot_a_id, item_id = parent.id, slot_a.id, item.id

    def _boom(*args, **kwargs):
        raise RuntimeError("injected fault during cleanup")

    from app.services import photo_service as ps_mod
    from app.schemas.location import GridSlotSpec, LocationGridSave

    monkeypatch.setattr(ps_mod.photo_service, "schedule_photo_cleanup", _boom)

    # Save layout dropping slot_a -> triggers _move_items_with_audit + delete + schedule_photo_cleanup
    slot_a.container_photo = "/uploads/originals/di06_fake.jpg"
    db_session.commit()

    with pytest.raises(RuntimeError, match="injected fault"):
        location_service.save_grid_layout(
            db_session,
            parent_id,
            LocationGridSave(
                grid_rows=2,
                grid_cols=2,
                slots=[
                    GridSlotSpec(
                        name="New Slot B",
                        location_type=LocationType.drawer,
                        grid_row=1,
                        grid_col=2,
                        grid_row_span=1,
                        grid_col_span=1,
                    )
                ],
            ),
        )
    db_session.rollback()

    # Slot A, New Slot B absence, and item location must all be untouched.
    assert db_session.get(Location, slot_a_id) is not None
    assert db_session.execute(
        select(Location).where(Location.parent_id == parent_id, Location.name == "New Slot B")
    ).scalar_one_or_none() is None
    reloaded_item = db_session.get(Item, item_id)
    assert reloaded_item is not None and reloaded_item.location_id == slot_a_id


def test_di06_register_user_locked_isolated_from_caller_tx(db_session: Session):
    """register_user_locked must not commit unrelated pending writes in caller's session."""
    pending = Item(name="DI06 Pending Before Register", quantity=1)
    db_session.add(pending)
    db_session.flush()

    user = auth_session_service.register_user_locked(
        db_session,
        username="di06user",
        password="strong-password-123",
        desired_role="member",
        accounts_mode=True,
        allow_self_registration=True,
        caller_is_admin=False,
        auth_enabled=True,
    )
    assert user.id is not None
    db_session.rollback()

    assert db_session.execute(
        select(Item).where(Item.name == "DI06 Pending Before Register")
    ).scalar_one_or_none() is None


def test_di07_cross_process_overlapping_grid_slots_blocked(tmp_path: Path):
    """Two separate OS processes racing ensure_grid_slot with overlapping spans cannot both persist."""
    db_path = tmp_path / "di07_race.db"
    eng, SessionFactory = _make_file_session_factory(db_path)
    with SessionFactory() as db:
        container = Location(name="DI07 Box", location_type="container", grid_rows=3, grid_cols=3)
        db.add(container)
        db.commit()
        cid = container.id
    eng.dispose()

    worker_code = textwrap.dedent(
        f"""
        import sys, time
        from pathlib import Path
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from app.services.location_service import location_service
        from app.schemas.location import GridSlotEnsureRequest

        db_path = Path({str(db_path)!r})
        cid = {cid}
        role = sys.argv[1]
        barrier_dir = Path({str(tmp_path)!r})
        (barrier_dir / f"ready_{{role}}").write_text("1")
        deadline = time.monotonic() + 10.0
        while not ((barrier_dir / "ready_a").exists() and (barrier_dir / "ready_b").exists()):
            if time.monotonic() > deadline:
                break
            time.sleep(0.005)

        eng = create_engine(f"sqlite:///{{db_path.as_posix()}}", connect_args={{"check_same_thread": False}})
        Sess = sessionmaker(autocommit=False, autoflush=False, bind=eng)
        req = (
            GridSlotEnsureRequest(grid_row=1, grid_col=1, grid_row_span=2, grid_col_span=2, name="ProcA")
            if role == "a"
            else GridSlotEnsureRequest(grid_row=2, grid_col=2, grid_row_span=1, grid_col_span=1, name="ProcB")
        )
        with Sess() as db:
            try:
                slot, created = location_service.ensure_grid_slot(db, cid, req)
                db.commit()
                print(f"OK:{{slot.name}}:{{created}}")
            except Exception as exc:
                db.rollback()
                print(f"ERR:{{type(exc).__name__}}:{{exc}}")
        eng.dispose()
        """
    )

    p1 = subprocess.Popen(
        [sys.executable, "-c", worker_code, "a"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    p2 = subprocess.Popen(
        [sys.executable, "-c", worker_code, "b"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    out1, err1 = p1.communicate(timeout=20)
    out2, err2 = p2.communicate(timeout=20)
    assert p1.returncode == 0, err1
    assert p2.returncode == 0, err2

    eng2 = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False})
    with Session(eng2) as db:
        slots = db.execute(
            select(Location).where(Location.parent_id == cid, Location.grid_row.is_not(None))
        ).scalars().all()
        # No two persisted slots may overlap.
        for i in range(len(slots)):
            for j in range(i + 1, len(slots)):
                a, b = slots[i], slots[j]
                ar, ac = a.grid_row or 0, a.grid_col or 0
                br, bc = b.grid_row or 0, b.grid_col or 0
                ars, acs = a.grid_row_span or 1, a.grid_col_span or 1
                brs, bcs = b.grid_row_span or 1, b.grid_col_span or 1
                overlaps = ar < br + brs and ar + ars > br and ac < bc + bcs and ac + acs > bc
                assert not overlaps, f"Overlapping slots persisted across processes: {out1.strip()} | {out2.strip()}"
        assert len(slots) == 1, f"Expected 1 non-overlapping slot, got {len(slots)}: {[(s.name, s.grid_row, s.grid_col, s.grid_row_span, s.grid_col_span) for s in slots]}"
    eng2.dispose()


def test_di10_session_tables_enforce_foreign_keys_fresh_and_v13_upgrade(tmp_path: Path):
    """Session tables have FKs to locations on fresh DB and after upgrading populated v13 DB."""
    # Fresh DB check
    fresh_db = tmp_path / "di10_fresh.db"
    eng_fresh, SessFresh = _make_file_session_factory(fresh_db)
    assert LATEST_SCHEMA_VERSION >= 14
    with eng_fresh.connect() as conn:
        for tbl, expected_col, expected_on_del in (
            ("capture_sessions", "location_id", "SET NULL"),
            ("unit_setup_sessions", "room_id", "SET NULL"),
            ("unit_setup_sessions", "unit_id", "SET NULL"),
            ("label_scan_sessions", "container_id", "CASCADE"),
        ):
            fks = conn.execute(text(f"PRAGMA foreign_key_list({tbl})")).fetchall()
            matched = [r for r in fks if r[3] == expected_col and r[2] == "locations"]
            assert matched, f"Missing FK on {tbl}.{expected_col}: {fks}"
            assert matched[0][6].upper() == expected_on_del, f"Unexpected ON DELETE on {tbl}.{expected_col}: {matched[0]}"

    with SessFresh() as db:
        room = Location(name="DI10 Room", location_type="room")
        unit = Location(name="DI10 Unit", location_type="container")
        db.add_all([room, unit])
        db.flush()
        exp = datetime.now(timezone.utc) + timedelta(hours=1)
        db.add(CaptureSessionRecord(token="cap-1", label="Cap 1", location_id=unit.id, expires_at=exp))
        db.add(UnitSetupSessionRecord(token="us-1", room_id=room.id, unit_id=unit.id, expires_at=exp))
        db.add(LabelScanSessionRecord(token="ls-1", container_id=unit.id, container_name="DI10 Unit", expires_at=exp))
        db.commit()
        unit_id, room_id = unit.id, room.id

        db.delete(db.get(Location, unit_id))
        db.commit()

        cap = db.get(CaptureSessionRecord, "cap-1")
        us = db.get(UnitSetupSessionRecord, "us-1")
        ls = db.get(LabelScanSessionRecord, "ls-1")
        assert cap is not None and cap.location_id is None
        assert us is not None and us.unit_id is None and us.room_id == room_id
        assert ls is None
    eng_fresh.dispose()

    # Legacy v13 DB with dangling IDs upgrades cleanly to v14
    legacy_db = tmp_path / "di10_v13.db"
    eng_leg = create_engine(f"sqlite:///{legacy_db.as_posix()}", connect_args={"check_same_thread": False})
    with eng_leg.begin() as conn:
        conn.execute(text("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, name VARCHAR(120) NOT NULL, applied_at VARCHAR(64) NOT NULL)"))
        for v in range(1, 14):
            conn.execute(
                text("INSERT INTO schema_migrations (version, name, applied_at) VALUES (:v, :n, :t)"),
                {"v": v, "n": f"m{v}", "t": "2026-12-01T10:00:00+00:00"},
            )
        conn.execute(text("CREATE TABLE locations (id INTEGER PRIMARY KEY, name VARCHAR(120) NOT NULL, location_type VARCHAR(50) NOT NULL, created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL)"))
        conn.execute(text("INSERT INTO locations (id, name, location_type, created_at, updated_at) VALUES (1, 'Keep Room', 'room', '2026-12-01T10:00:00+00:00', '2026-12-01 12:00:00.000000')"))
        conn.execute(text("CREATE TABLE capture_sessions (token VARCHAR(64) PRIMARY KEY, label VARCHAR(80) NOT NULL, location_id INTEGER, status VARCHAR(32) NOT NULL DEFAULT 'pending', photos_json TEXT NOT NULL DEFAULT '[]', created_at DATETIME NOT NULL, expires_at DATETIME NOT NULL)"))
        conn.execute(text("INSERT INTO capture_sessions VALUES ('c_valid', 'ok', 1, 'pending', '[]', '2026-12-01T09:00:00+00:00', '2026-12-01T10:00:00+00:00')"))
        conn.execute(text("INSERT INTO capture_sessions VALUES ('c_dangling', 'bad', 999, 'pending', '[]', '2026-12-01T09:00:00+00:00', '2026-12-01T10:00:00+00:00')"))
        conn.execute(text("CREATE TABLE unit_setup_sessions (token VARCHAR(64) PRIMARY KEY, room_id INTEGER, room_name VARCHAR(120), status VARCHAR(32) NOT NULL DEFAULT 'waiting_for_phone', unit_id INTEGER, unit_name VARCHAR(120), current_drawer_index INTEGER NOT NULL DEFAULT 0, unit_creating BOOLEAN NOT NULL DEFAULT 0, created_at DATETIME NOT NULL, expires_at DATETIME NOT NULL)"))
        conn.execute(text("INSERT INTO unit_setup_sessions VALUES ('u_dangling', 1, 'Keep Room', 'waiting_for_phone', 999, 'Gone', 0, 0, '2026-12-01 09:00:00.000000', '2026-12-01 10:00:00.000000')"))
        conn.execute(text("CREATE TABLE label_scan_sessions (token VARCHAR(64) PRIMARY KEY, container_id INTEGER NOT NULL, container_name VARCHAR(120) NOT NULL, status VARCHAR(32) NOT NULL DEFAULT 'waiting_for_photo', overview_photo_path VARCHAR(300), active_zone_json TEXT, closeup_photos_json TEXT NOT NULL DEFAULT '[]', results_json TEXT NOT NULL DEFAULT '[]', created_at DATETIME NOT NULL, expires_at DATETIME NOT NULL)"))
        conn.execute(text("INSERT INTO label_scan_sessions VALUES ('l_valid', 1, 'Keep Room', 'waiting_for_photo', NULL, NULL, '[]', '[]', '2026-12-01 09:00:00.000000', '2026-12-01 10:00:00.000000')"))
        conn.execute(text("INSERT INTO label_scan_sessions VALUES ('l_dangling', 999, 'Gone', 'waiting_for_photo', NULL, NULL, '[]', '[]', '2026-12-01 09:00:00+00:00', '2026-12-01 10:00:00+00:00')"))

    ver = run_migrations(eng_leg)
    assert ver == LATEST_SCHEMA_VERSION
    with eng_leg.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
        c_valid = conn.execute(text("SELECT location_id, created_at FROM capture_sessions WHERE token='c_valid'")).fetchone()
        c_dang = conn.execute(text("SELECT location_id FROM capture_sessions WHERE token='c_dangling'")).fetchone()
        u_dang = conn.execute(text("SELECT room_id, unit_id FROM unit_setup_sessions WHERE token='u_dangling'")).fetchone()
        l_rows = [r[0] for r in conn.execute(text("SELECT token FROM label_scan_sessions")).fetchall()]
        loc_ts = conn.execute(text("SELECT created_at FROM locations WHERE id=1")).scalar()
        assert c_valid[0] == 1
        assert "T" not in str(c_valid[1]) and "+" not in str(c_valid[1])
        assert c_dang[0] is None
        assert u_dang[0] == 1 and u_dang[1] is None
        assert l_rows == ["l_valid"]
        assert "T" not in str(loc_ts) and "+" not in str(loc_ts)
    eng_leg.dispose()


def test_di11_utc_datetime_normalizes_non_utc_offsets_and_sorts_canonically(tmp_path: Path):
    """Aware non-UTC datetime (+05:30) is stored as canonical UTC and sorts accurately in SQLite."""
    db_path = tmp_path / "di11.db"
    eng, Sess = _make_file_session_factory(db_path)

    tz_plus_530 = timezone(timedelta(hours=5, minutes=30))
    # 15:30+05:30 == 10:00 UTC (EARLIER than 12:00 UTC!)
    t_earlier = datetime(2026, 12, 27, 15, 30, 0, tzinfo=tz_plus_530)
    t_later = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)

    with Sess() as db:
        i_earlier = Item(name="EarlierUTC", last_seen_at=t_earlier, created_at=t_earlier, updated_at=t_earlier)
        i_later = Item(name="LaterUTC", last_seen_at=t_later, created_at=t_later, updated_at=t_later)
        db.add_all([i_earlier, i_later])
        db.commit()

    with eng.connect() as conn:
        raw_earlier = conn.execute(text("SELECT last_seen_at FROM items WHERE name='EarlierUTC'")).scalar()
        raw_later = conn.execute(text("SELECT last_seen_at FROM items WHERE name='LaterUTC'")).scalar()
        assert str(raw_earlier).startswith("2026-12-27 10:00:00"), f"Offset not converted to UTC: {raw_earlier}"
        assert "T" not in str(raw_earlier) and "+" not in str(raw_earlier)
        assert str(raw_later).startswith("2026-12-27 12:00:00"), raw_later

        ordered = [
            r[0]
            for r in conn.execute(text("SELECT name FROM items ORDER BY last_seen_at DESC, id DESC")).fetchall()
        ]
        assert ordered == ["LaterUTC", "EarlierUTC"]

    with Sess() as db:
        got = db.execute(select(Item).where(Item.name == "EarlierUTC")).scalar_one()
        assert got.last_seen_at.tzinfo == timezone.utc
        assert got.last_seen_at.hour == 10
    eng.dispose()


def test_di07_acquire_write_lock_supports_connection_bind_and_translates_busy(tmp_path: Path):
    import sqlite3
    from sqlalchemy.exc import OperationalError as SAOperationalError

    db_path = tmp_path / "di07_conn.db"
    eng, _ = _make_file_session_factory(db_path)

    # Session(bind=conn) must not crash on missing conn.url
    with eng.connect() as conn:
        with Session(bind=conn) as sess:
            acquire_write_lock(sess, "wims_location_tree")
            sess.rollback()

    # Holding a write lock in another connection past busy_timeout raises SQLAlchemy OperationalError (HTTP 503 handler)
    holder = sqlite3.connect(str(db_path), timeout=0.2)
    holder.execute("BEGIN IMMEDIATE")
    eng_fast = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False, "timeout": 0.1})
    # Override busy_timeout to fail fast in test
    from sqlalchemy import event

    @event.listens_for(eng_fast, "connect")
    def _short_timeout(dbapi_conn, _rec):
        dbapi_conn.execute("PRAGMA busy_timeout=50")

    try:
        with Session(eng_fast) as sess:
            with pytest.raises(SAOperationalError):
                acquire_write_lock(sess, "wims_location_tree")
    finally:
        holder.rollback()
        holder.close()
        eng_fast.dispose()
        eng.dispose()


def test_di11_v14_normalizes_negative_offsets_and_missing_microseconds(tmp_path: Path):
    legacy_db = tmp_path / "di11_neg.db"
    eng = create_engine(f"sqlite:///{legacy_db.as_posix()}", connect_args={"check_same_thread": False})
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, name VARCHAR(120) NOT NULL, applied_at VARCHAR(64) NOT NULL)"))
        for v in range(1, 14):
            conn.execute(
                text("INSERT INTO schema_migrations (version, name, applied_at) VALUES (:v, :n, :t)"),
                {"v": v, "n": f"m{v}", "t": "2026-12-01T10:00:00+00:00"},
            )
        conn.execute(text("CREATE TABLE items (id INTEGER PRIMARY KEY, name VARCHAR(160) NOT NULL, last_seen_at DATETIME NOT NULL, created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL)"))
        conn.execute(text("INSERT INTO items VALUES (1, 'NegOffset', '2026-12-01 10:00:00-08:00', '2026-12-01 10:00:00', '2026-12-01T10:00:00Z')"))

    assert run_migrations(eng) == LATEST_SCHEMA_VERSION
    with eng.connect() as conn:
        ls, ca, ua = conn.execute(text("SELECT last_seen_at, created_at, updated_at FROM items WHERE id=1")).fetchone()
        assert ls == "2026-12-01 18:00:00.000000"
        assert ca == "2026-12-01 10:00:00.000000"
        assert ua == "2026-12-01 10:00:00.000000"
    eng.dispose()

