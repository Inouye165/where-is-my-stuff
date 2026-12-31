"""Disposable PostgreSQL integration test suite (Batch 3B).

Skipped locally when TEST_POSTGRES_URL is unset; executed in CI against a
disposable postgres:16 service container. Never connects to production DBs.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

TEST_POSTGRES_URL = os.getenv("TEST_POSTGRES_URL", "").strip()
if not TEST_POSTGRES_URL:
    pytest.skip("TEST_POSTGRES_URL not configured (runs in CI postgres-integration job)", allow_module_level=True)


def _fresh_pg_engine():
    eng = create_engine(TEST_POSTGRES_URL, pool_pre_ping=True)
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;"))
    return eng


def test_postgres_migrations_v1_to_v14_and_idempotency():
    from app.db.migrations import LATEST_SCHEMA_VERSION, run_migrations

    eng = _fresh_pg_engine()
    try:
        v1 = run_migrations(eng)
        assert v1 == LATEST_SCHEMA_VERSION
        # Running twice must be idempotent
        v2 = run_migrations(eng)
        assert v2 == LATEST_SCHEMA_VERSION

        insp = inspect(eng)
        for tbl in ("locations", "items", "audit_logs", "capture_sessions", "unit_setup_sessions", "label_scan_sessions"):
            assert tbl in insp.get_table_names()

        # Verify v14 session FKs exist on PostgreSQL
        cap_fks = {fk["constrained_columns"][0] for fk in insp.get_foreign_keys("capture_sessions") if fk["constrained_columns"]}
        assert "location_id" in cap_fks
        us_fks = {fk["constrained_columns"][0] for fk in insp.get_foreign_keys("unit_setup_sessions") if fk["constrained_columns"]}
        assert {"room_id", "unit_id"}.issubset(us_fks)
        ls_fks = {fk["constrained_columns"][0] for fk in insp.get_foreign_keys("label_scan_sessions") if fk["constrained_columns"]}
        assert "container_id" in ls_fks
    finally:
        eng.dispose()


def test_postgres_utc_datetime_and_advisory_lock_and_fk_enforcement():
    from app.core.database import acquire_write_lock
    from app.db.migrations import run_migrations
    from app.models.item import Item
    from app.models.location import Location
    from app.models.session import LabelScanSessionRecord

    eng = _fresh_pg_engine()
    SessionCls = sessionmaker(bind=eng)
    try:
        run_migrations(eng)
        with SessionCls() as s:
            acquire_write_lock(s, "wims_location_tree")
            loc = Location(name="PG Test Room", location_type="room")
            s.add(loc)
            s.flush()
            non_utc = datetime(2026, 6, 1, 10, 0, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
            it = Item(name="PG Wrench", location_id=loc.id, last_seen_at=non_utc)
            s.add(it)
            s.commit()

        with SessionCls() as s:
            loaded = s.query(Item).filter(Item.name == "PG Wrench").one()
            assert loaded.last_seen_at.tzinfo is not None
            assert loaded.last_seen_at.utcoffset() == timedelta(0)
            assert loaded.last_seen_at.hour == 4 and loaded.last_seen_at.minute == 30

        # Verify v15 GIN tsvector search index & search_items() on PostgreSQL
        from app.db.migrations import rebuild_search_index
        from app.repositories.item_repository import item_repository

        pg_insp = inspect(eng)
        pg_indexes = {ix["name"] for ix in pg_insp.get_indexes("items")}
        assert "ix_items_search_tsv_gin" in pg_indexes
        assert "ix_items_lower_name_id" in pg_indexes

        with SessionCls() as s:
            loc = Location(name="PG Search Room", location_type="room")
            s.add(loc)
            s.flush()
            s.add(
                Item(
                    name="ESP32-S3 DevKit",
                    serial_or_part_number="TP4056",
                    category="Electronics",
                    tags="microcontroller,100uF",
                    location_id=loc.id,
                )
            )
            s.commit()

        with SessionCls() as s:
            hits = item_repository.search_items(s, ["esp32-s3"], set(), limit=10)
            assert any(h.name == "ESP32-S3 DevKit" for h in hits)
            sub_hits = item_repository.search_items(s, ["4056"], set(), limit=10)
            assert any(h.name == "ESP32-S3 DevKit" for h in sub_hits)
            rebuilt = rebuild_search_index(s.connection())
            assert rebuilt["engine"] == "postgresql_tsvector_gin"
            assert rebuilt["rebuilt"] is True

        # Verify v17 weighted PG ts_rank_cd (name/part# outranks description) and CHECK constraints
        with SessionCls() as s:
            name_hit = Item(name="UniqueCalibratorX", description="Ordinary note")
            desc_hit = Item(name="Ordinary Item", description="Mentions UniqueCalibratorX in description only")
            s.add_all([desc_hit, name_hit])
            s.commit()

        with SessionCls() as s:
            ranked = item_repository.search_items(s, ["uniquecalibratorx"], set(), limit=10)
            assert len(ranked) >= 2
            assert ranked[0].name == "UniqueCalibratorX"

        with SessionCls() as s:
            s.add(Item(name="Bad PG Qty", quantity=-5))
            with pytest.raises(IntegrityError):
                s.flush()
            s.rollback()

        # Verify v16/v17 soft-delete and restore on PostgreSQL
        from app.services.inventory_service import inventory_service

        with SessionCls() as s:
            target = s.query(Item).filter(Item.name == "ESP32-S3 DevKit").one()
            inventory_service.delete(s, target.id, permanent=False)
            s.commit()
            tid = target.id

        with SessionCls() as s:
            assert item_repository.get_by_id(s, tid) is None
            assert not any(h.id == tid for h in item_repository.search_items(s, ["esp32-s3"], set(), limit=10))
            assert any(h.id == tid for h in inventory_service.list_trash(s))
            inventory_service.restore_item(s, tid)
            s.commit()

        with SessionCls() as s:
            assert item_repository.get_by_id(s, tid) is not None
            assert any(h.id == tid for h in item_repository.search_items(s, ["esp32-s3"], set(), limit=10))

        # Invalid FK on label_scan_sessions must be rejected by PostgreSQL (SQLSTATE 23503)
        with SessionCls() as s:
            s.add(
                LabelScanSessionRecord(
                    token="bad-fk-token-pg",
                    container_id=999999,
                    container_name="Missing Container",
                    expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                )
            )
            with pytest.raises(IntegrityError) as exc_info:
                s.flush()
            pgcode = getattr(exc_info.value.orig, "pgcode", None)
            assert pgcode == "23503" or "foreign key" in str(exc_info.value).lower()
            s.rollback()
    finally:
        eng.dispose()
