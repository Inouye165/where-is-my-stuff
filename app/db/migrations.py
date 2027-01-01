from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import sys
import threading
import time
from typing import Callable, Iterator, List, Optional, Tuple, TypedDict
from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Engine
from app.core.database import Base, format_sqlite_utc
from app.core.logging_config import logger
import app.models  # noqa: F401 - ensure all models are registered on Base.metadata


MigrationStep = Tuple[int, str, Callable[[Connection], None]]


def _migration_001_initial_schema(conn: Connection) -> None:
    Base.metadata.create_all(bind=conn)

    inspector = inspect(conn)
    if "items" in inspector.get_table_names():
        existing_cols = {col["name"] for col in inspector.get_columns("items")}
        if "status" not in existing_cols:
            conn.execute(text("ALTER TABLE items ADD COLUMN status VARCHAR(32) NOT NULL DEFAULT 'stored'"))
        if "status_note" not in existing_cols:
            conn.execute(text("ALTER TABLE items ADD COLUMN status_note VARCHAR(250)"))


def _migration_002_performance_indexes(conn: Connection) -> None:
    index_statements = [
        "CREATE INDEX IF NOT EXISTS ix_locations_parent_id ON locations (parent_id)",
        "CREATE INDEX IF NOT EXISTS ix_locations_location_type ON locations (location_type)",
        "CREATE INDEX IF NOT EXISTS ix_locations_name ON locations (name)",
        "CREATE INDEX IF NOT EXISTS ix_items_location_id ON items (location_id)",
        "CREATE INDEX IF NOT EXISTS ix_items_status ON items (status)",
        "CREATE INDEX IF NOT EXISTS ix_items_category ON items (category)",
        "CREATE INDEX IF NOT EXISTS ix_items_last_seen_at ON items (last_seen_at)",
        "CREATE INDEX IF NOT EXISTS ix_items_updated_at ON items (updated_at)",
        "CREATE INDEX IF NOT EXISTS ix_items_serial_or_part_number ON items (serial_or_part_number)",
        "CREATE INDEX IF NOT EXISTS ix_audit_logs_item_id ON audit_logs (item_id)",
        "CREATE INDEX IF NOT EXISTS ix_audit_logs_location_id ON audit_logs (location_id)",
        "CREATE INDEX IF NOT EXISTS ix_audit_logs_recorded_at ON audit_logs (recorded_at)",
    ]
    for stmt in index_statements:
        conn.execute(text(stmt))


def _migration_003_location_grid_layout(conn: Connection) -> None:
    inspector = inspect(conn)
    if "locations" not in inspector.get_table_names():
        return
    existing_cols = {col["name"] for col in inspector.get_columns("locations")}
    new_cols = [
        ("grid_rows", "INTEGER"),
        ("grid_cols", "INTEGER"),
        ("grid_config", "TEXT"),
        ("grid_row", "INTEGER"),
        ("grid_col", "INTEGER"),
        ("grid_row_span", "INTEGER"),
        ("grid_col_span", "INTEGER"),
    ]
    for col_name, col_type in new_cols:
        if col_name not in existing_cols:
            conn.execute(text(f"ALTER TABLE locations ADD COLUMN {col_name} {col_type}"))


def _migration_004_location_photos(conn: Connection) -> None:
    Base.metadata.create_all(bind=conn)
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_location_photos_location_id ON location_photos (location_id)"))

    inspector = inspect(conn)
    if "locations" not in inspector.get_table_names() or "location_photos" not in inspector.get_table_names():
        return

    existing_pairs = {
        (int(r[0]), str(r[1]))
        for r in conn.execute(text("SELECT location_id, photo_path FROM location_photos")).fetchall()
    }
    now_iso = format_sqlite_utc(datetime.now(timezone.utc))
    rows = conn.execute(text("SELECT id, container_photo, context_photo FROM locations")).fetchall()
    for loc_id, container_photo, context_photo in rows:
        for photo_path, photo_type in ((container_photo, "container"), (context_photo, "context")):
            if photo_path and (int(loc_id), str(photo_path)) not in existing_pairs:
                conn.execute(
                    text(
                        "INSERT INTO location_photos (location_id, photo_path, thumbnail_path, photo_type, created_at) "
                        "VALUES (:location_id, :photo_path, :thumbnail_path, :photo_type, :created_at)"
                    ),
                    {
                        "location_id": int(loc_id),
                        "photo_path": str(photo_path),
                        "thumbnail_path": None,
                        "photo_type": photo_type,
                        "created_at": now_iso,
                    },
                )
                existing_pairs.add((int(loc_id), str(photo_path)))


def _migration_005_item_attachments(conn: Connection) -> None:
    Base.metadata.create_all(bind=conn)
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_item_attachments_item_id ON item_attachments (item_id)"))


def _migration_006_location_label(conn: Connection) -> None:
    inspector = inspect(conn)
    if "locations" not in inspector.get_table_names():
        return
    existing_cols = {col["name"] for col in inspector.get_columns("locations")}
    if "label" not in existing_cols:
        conn.execute(text("ALTER TABLE locations ADD COLUMN label VARCHAR(40)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_locations_label ON locations (label)"))


def _migration_007_grid_slot_unique_index(conn: Connection) -> None:
    inspector = inspect(conn)
    if "locations" not in inspector.get_table_names():
        return
    # Skip creating the unique index if legacy rows already contain duplicate grid coords.
    dup_rows = conn.execute(
        text(
            "SELECT parent_id, grid_row, grid_col, COUNT(*) AS cnt FROM locations "
            "WHERE parent_id IS NOT NULL AND grid_row IS NOT NULL AND grid_col IS NOT NULL "
            "GROUP BY parent_id, grid_row, grid_col HAVING COUNT(*) > 1"
        )
    ).fetchall()
    if not dup_rows:
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_locations_parent_grid_pos "
                "ON locations (parent_id, grid_row, grid_col) "
                "WHERE parent_id IS NOT NULL AND grid_row IS NOT NULL AND grid_col IS NOT NULL"
            )
        )
    else:
        logger.warning(
            "Skipping uq_locations_parent_grid_pos unique index because %d duplicate grid coordinate group(s) exist",
            len(dup_rows),
        )


def _migration_008_persistent_sessions(conn: Connection) -> None:
    Base.metadata.create_all(bind=conn)
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_capture_sessions_expires_at ON capture_sessions (expires_at)"))
    conn.execute(
        text("CREATE INDEX IF NOT EXISTS ix_unit_setup_sessions_expires_at ON unit_setup_sessions (expires_at)")
    )


def _migration_009_label_scan_sessions(conn: Connection) -> None:
    Base.metadata.create_all(bind=conn)
    conn.execute(
        text("CREATE INDEX IF NOT EXISTS ix_label_scan_sessions_expires_at ON label_scan_sessions (expires_at)")
    )
    conn.execute(
        text("CREATE INDEX IF NOT EXISTS ix_label_scan_sessions_container_id ON label_scan_sessions (container_id)")
    )


def _migration_010_photo_path_indexes(conn: Connection) -> None:
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_items_item_photo ON items (item_photo)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_locations_container_photo ON locations (container_photo)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_locations_context_photo ON locations (context_photo)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_location_photos_photo_path ON location_photos (photo_path)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_item_attachments_file_path ON item_attachments (file_path)"))


def _migration_011_placement_spot(conn: Connection) -> None:
    inspector = inspect(conn)
    table_names = set(inspector.get_table_names())
    if "locations" in table_names:
        loc_cols = {col["name"] for col in inspector.get_columns("locations")}
        if "placement" not in loc_cols:
            conn.execute(text("ALTER TABLE locations ADD COLUMN placement VARCHAR(200)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_locations_placement ON locations (placement)"))
    if "items" in table_names:
        item_cols = {col["name"] for col in inspector.get_columns("items")}
        if "placement" not in item_cols:
            conn.execute(text("ALTER TABLE items ADD COLUMN placement VARCHAR(200)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_items_placement ON items (placement)"))


def _migration_012_auth_sessions_and_users(conn: Connection) -> None:
    Base.metadata.create_all(bind=conn)
    conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_username ON users (username)"))
    conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_auth_sessions_token_hash ON auth_sessions (token_hash)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_auth_sessions_expires_at ON auth_sessions (expires_at)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_auth_sessions_revoked_at ON auth_sessions (revoked_at)"))


def _migration_013_query_perf_indexes(conn: Connection) -> None:
    table_names = set(inspect(conn).get_table_names())
    if "location_photos" in table_names:
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_location_photos_thumbnail_path ON location_photos (thumbnail_path)")
        )
    if "item_attachments" in table_names:
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_item_attachments_thumbnail_path ON item_attachments (thumbnail_path)")
        )
    if "items" in table_names:
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_items_location_last_seen ON items (location_id, last_seen_at, id)")
        )
    if "audit_logs" in table_names:
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_audit_logs_item_recorded ON audit_logs (item_id, recorded_at)")
        )
    if "auth_sessions" in table_names:
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_auth_sessions_revoked_expires ON auth_sessions (revoked_at, expires_at)")
        )


def _normalize_table_timestamps_sqlite(conn: Connection, table_name: str, columns: List[str]) -> None:
    inspector = inspect(conn)
    if table_name not in inspector.get_table_names():
        return
    existing = {c["name"] for c in inspector.get_columns(table_name)}
    for col in columns:
        if col not in existing:
            continue
        rows = conn.execute(
            text(
                f"SELECT rowid, {col} FROM {table_name} "  # noqa: S608
                f"WHERE {col} IS NOT NULL AND {col} NOT GLOB "
                "'[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9] [0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]'"
            )
        ).fetchall()
        for rowid, raw_val in rows:
            if not raw_val or not isinstance(raw_val, str):
                continue
            try:
                parsed = datetime.fromisoformat(raw_val.replace("Z", "+00:00"))
            except ValueError:
                continue
            canonical = format_sqlite_utc(parsed)
            conn.execute(
                text(f"UPDATE {table_name} SET {col} = :val WHERE rowid = :rid"),  # noqa: S608
                {"val": canonical, "rid": rowid},
            )


def _migration_014_session_fks_and_utc_timestamps(conn: Connection) -> None:
    inspector = inspect(conn)
    table_names = set(inspector.get_table_names())
    dialect_name = conn.dialect.name

    # Clean up dangling session location references before enforcing foreign keys.
    if "locations" in table_names:
        if "capture_sessions" in table_names:
            res = conn.execute(
                text(
                    "UPDATE capture_sessions SET location_id = NULL "
                    "WHERE location_id IS NOT NULL AND location_id NOT IN (SELECT id FROM locations)"
                )
            )
            if res.rowcount:
                logger.warning("Migration v14 cleared %d dangling capture_sessions.location_id ref(s)", res.rowcount)
        if "unit_setup_sessions" in table_names:
            res_r = conn.execute(
                text(
                    "UPDATE unit_setup_sessions SET room_id = NULL "
                    "WHERE room_id IS NOT NULL AND room_id NOT IN (SELECT id FROM locations)"
                )
            )
            res_u = conn.execute(
                text(
                    "UPDATE unit_setup_sessions SET unit_id = NULL "
                    "WHERE unit_id IS NOT NULL AND unit_id NOT IN (SELECT id FROM locations)"
                )
            )
            if res_r.rowcount or res_u.rowcount:
                logger.warning(
                    "Migration v14 cleared %d dangling unit_setup_sessions room_id and %d unit_id ref(s)",
                    res_r.rowcount or 0,
                    res_u.rowcount or 0,
                )
        if "label_scan_sessions" in table_names:
            res_l = conn.execute(
                text(
                    "DELETE FROM label_scan_sessions "
                    "WHERE container_id NOT IN (SELECT id FROM locations)"
                )
            )
            if res_l.rowcount:
                logger.warning("Migration v14 deleted %d dangling label_scan_sessions row(s)", res_l.rowcount)

    if dialect_name == "sqlite":
        # Rebuild the 3 session tables only if any expected FK is missing.
        def _has_fk(tbl: str, col: str, ref: str, on_delete: str) -> bool:
            return any(
                r[2] == ref
                and r[3] == col
                and r[4] == "id"
                and str(r[6] or "").upper() == on_delete.upper()
                for r in conn.execute(text(f"PRAGMA foreign_key_list({tbl})")).fetchall()
            )

        if "capture_sessions" in table_names and not _has_fk("capture_sessions", "location_id", "locations", "SET NULL"):
            conn.execute(
                text(
                    "CREATE TABLE capture_sessions_new ("
                    "token VARCHAR(64) PRIMARY KEY, "
                    "label VARCHAR(80) NOT NULL, "
                    "location_id INTEGER REFERENCES locations(id) ON DELETE SET NULL, "
                    "status VARCHAR(32) NOT NULL DEFAULT 'pending', "
                    "photos_json TEXT NOT NULL DEFAULT '[]', "
                    "created_at DATETIME NOT NULL, "
                    "expires_at DATETIME NOT NULL)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO capture_sessions_new (token, label, location_id, status, photos_json, created_at, expires_at) "
                    "SELECT token, label, location_id, status, photos_json, created_at, expires_at FROM capture_sessions"
                )
            )
            conn.execute(text("DROP TABLE capture_sessions"))
            conn.execute(text("ALTER TABLE capture_sessions_new RENAME TO capture_sessions"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_capture_sessions_expires_at ON capture_sessions (expires_at)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_capture_sessions_location_id ON capture_sessions (location_id)"))

        if "unit_setup_sessions" in table_names and (
            not _has_fk("unit_setup_sessions", "room_id", "locations", "SET NULL")
            or not _has_fk("unit_setup_sessions", "unit_id", "locations", "SET NULL")
        ):
            conn.execute(
                text(
                    "CREATE TABLE unit_setup_sessions_new ("
                    "token VARCHAR(64) PRIMARY KEY, "
                    "room_id INTEGER REFERENCES locations(id) ON DELETE SET NULL, "
                    "room_name VARCHAR(120), "
                    "status VARCHAR(32) NOT NULL DEFAULT 'waiting_for_phone', "
                    "unit_id INTEGER REFERENCES locations(id) ON DELETE SET NULL, "
                    "unit_name VARCHAR(120), "
                    "current_drawer_index INTEGER NOT NULL DEFAULT 0, "
                    "unit_creating BOOLEAN NOT NULL DEFAULT 0, "
                    "created_at DATETIME NOT NULL, "
                    "expires_at DATETIME NOT NULL)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO unit_setup_sessions_new "
                    "(token, room_id, room_name, status, unit_id, unit_name, current_drawer_index, unit_creating, created_at, expires_at) "
                    "SELECT token, room_id, room_name, status, unit_id, unit_name, current_drawer_index, unit_creating, created_at, expires_at "
                    "FROM unit_setup_sessions"
                )
            )
            conn.execute(text("DROP TABLE unit_setup_sessions"))
            conn.execute(text("ALTER TABLE unit_setup_sessions_new RENAME TO unit_setup_sessions"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_unit_setup_sessions_expires_at ON unit_setup_sessions (expires_at)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_unit_setup_sessions_room_id ON unit_setup_sessions (room_id)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_unit_setup_sessions_unit_id ON unit_setup_sessions (unit_id)"))

        if "label_scan_sessions" in table_names and not _has_fk("label_scan_sessions", "container_id", "locations", "CASCADE"):
            conn.execute(
                text(
                    "CREATE TABLE label_scan_sessions_new ("
                    "token VARCHAR(64) PRIMARY KEY, "
                    "container_id INTEGER NOT NULL REFERENCES locations(id) ON DELETE CASCADE, "
                    "container_name VARCHAR(120) NOT NULL, "
                    "status VARCHAR(32) NOT NULL DEFAULT 'waiting_for_photo', "
                    "overview_photo_path VARCHAR(300), "
                    "active_zone_json TEXT, "
                    "closeup_photos_json TEXT NOT NULL DEFAULT '[]', "
                    "results_json TEXT NOT NULL DEFAULT '[]', "
                    "created_at DATETIME NOT NULL, "
                    "expires_at DATETIME NOT NULL)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO label_scan_sessions_new "
                    "(token, container_id, container_name, status, overview_photo_path, active_zone_json, closeup_photos_json, results_json, created_at, expires_at) "
                    "SELECT token, container_id, container_name, status, overview_photo_path, active_zone_json, closeup_photos_json, results_json, created_at, expires_at "
                    "FROM label_scan_sessions"
                )
            )
            conn.execute(text("DROP TABLE label_scan_sessions"))
            conn.execute(text("ALTER TABLE label_scan_sessions_new RENAME TO label_scan_sessions"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_label_scan_sessions_expires_at ON label_scan_sessions (expires_at)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_label_scan_sessions_container_id ON label_scan_sessions (container_id)"))

        # Normalize any legacy ISO 'T'/'+'/Z timestamps to canonical naive UTC strings.
        for tbl, cols in (
            ("locations", ["created_at", "updated_at"]),
            ("location_photos", ["created_at"]),
            ("items", ["last_seen_at", "created_at", "updated_at"]),
            ("item_attachments", ["created_at"]),
            ("audit_logs", ["recorded_at"]),
            ("users", ["created_at"]),
            ("auth_sessions", ["created_at", "expires_at", "revoked_at"]),
            ("capture_sessions", ["created_at", "expires_at"]),
            ("unit_setup_sessions", ["created_at", "expires_at"]),
            ("label_scan_sessions", ["created_at", "expires_at"]),
        ):
            _normalize_table_timestamps_sqlite(conn, tbl, cols)
    elif dialect_name == "postgresql":
        # Add foreign keys idempotently on PostgreSQL without duplicating ORM-created constraints.
        pg_inspector = inspect(conn)
        for tbl, col, cname, on_del in (
            ("capture_sessions", "location_id", "fk_capture_sessions_location_id", "SET NULL"),
            ("unit_setup_sessions", "room_id", "fk_unit_setup_sessions_room_id", "SET NULL"),
            ("unit_setup_sessions", "unit_id", "fk_unit_setup_sessions_unit_id", "SET NULL"),
            ("label_scan_sessions", "container_id", "fk_label_scan_sessions_container_id", "CASCADE"),
        ):
            if tbl not in table_names:
                continue
            existing_fks = pg_inspector.get_foreign_keys(tbl)
            already = any(
                fk.get("referred_table") == "locations" and col in (fk.get("constrained_columns") or [])
                for fk in existing_fks
            )
            if not already:
                conn.execute(
                    text(
                        f"ALTER TABLE {tbl} ADD CONSTRAINT {cname} "
                        f"FOREIGN KEY ({col}) REFERENCES locations(id) ON DELETE {on_del}"
                    )
                )


def sqlite_has_fts5(conn: Connection) -> bool:
    if conn.dialect.name != "sqlite":
        return False
    try:
        rows = conn.execute(text("PRAGMA compile_options")).fetchall()
        if any("ENABLE_FTS5" in str(r[0]).upper() for r in rows):
            return True
    except Exception as exc:
        logger.debug("SQLite PRAGMA compile_options probe failed: %s", exc)
    try:
        conn.execute(text("CREATE VIRTUAL TABLE IF NOT EXISTS _wims_fts5_probe USING fts5(x)"))
        conn.execute(text("DROP TABLE IF EXISTS _wims_fts5_probe"))
        return True
    except Exception:
        return False


def _ensure_sqlite_fts5(conn: Connection, *, recreate_triggers: bool = False) -> bool:
    if not sqlite_has_fts5(conn):
        logger.warning("SQLite FTS5 not available; search will use indexed ILIKE fallback.")
        return False
    inspector = inspect(conn)
    if "items" not in inspector.get_table_names():
        return False
    cols = {c["name"] for c in inspector.get_columns("items")}
    has_deleted_at = "deleted_at" in cols

    conn.execute(
        text(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
                name,
                description,
                category,
                tags,
                serial_or_part_number,
                placement,
                content='items',
                content_rowid='id',
                tokenize="unicode61 tokenchars '-_.'"
            )
            """
        )
    )
    if recreate_triggers:
        conn.execute(text("DROP TRIGGER IF EXISTS items_ai"))
        conn.execute(text("DROP TRIGGER IF EXISTS items_ad"))
        conn.execute(text("DROP TRIGGER IF EXISTS items_au"))
    if has_deleted_at:
        conn.execute(
            text(
                """
                CREATE TRIGGER IF NOT EXISTS items_ai AFTER INSERT ON items WHEN new.deleted_at IS NULL BEGIN
                    INSERT INTO items_fts(rowid, name, description, category, tags, serial_or_part_number, placement)
                    VALUES (new.id, new.name, new.description, new.category, new.tags, new.serial_or_part_number, new.placement);
                END
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TRIGGER IF NOT EXISTS items_ad AFTER DELETE ON items WHEN old.deleted_at IS NULL BEGIN
                    INSERT INTO items_fts(items_fts, rowid, name, description, category, tags, serial_or_part_number, placement)
                    VALUES ('delete', old.id, old.name, old.description, old.category, old.tags, old.serial_or_part_number, old.placement);
                END
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TRIGGER IF NOT EXISTS items_au AFTER UPDATE OF name, description, category, tags, serial_or_part_number, placement, deleted_at ON items BEGIN
                    INSERT INTO items_fts(items_fts, rowid, name, description, category, tags, serial_or_part_number, placement)
                    SELECT 'delete', old.id, old.name, old.description, old.category, old.tags, old.serial_or_part_number, old.placement
                    WHERE old.deleted_at IS NULL;
                    INSERT INTO items_fts(rowid, name, description, category, tags, serial_or_part_number, placement)
                    SELECT new.id, new.name, new.description, new.category, new.tags, new.serial_or_part_number, new.placement
                    WHERE new.deleted_at IS NULL;
                END
                """
            )
        )
        # Rebuild only live rows so soft-deleted items are excluded from items_fts.
        conn.execute(text("INSERT INTO items_fts(items_fts) VALUES('delete-all')"))
        conn.execute(
            text(
                """
                INSERT INTO items_fts(rowid, name, description, category, tags, serial_or_part_number, placement)
                SELECT id, name, description, category, tags, serial_or_part_number, placement
                FROM items
                WHERE deleted_at IS NULL
                """
            )
        )
    else:
        conn.execute(
            text(
                """
                CREATE TRIGGER IF NOT EXISTS items_ai AFTER INSERT ON items BEGIN
                    INSERT INTO items_fts(rowid, name, description, category, tags, serial_or_part_number, placement)
                    VALUES (new.id, new.name, new.description, new.category, new.tags, new.serial_or_part_number, new.placement);
                END
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TRIGGER IF NOT EXISTS items_ad AFTER DELETE ON items BEGIN
                    INSERT INTO items_fts(items_fts, rowid, name, description, category, tags, serial_or_part_number, placement)
                    VALUES ('delete', old.id, old.name, old.description, old.category, old.tags, old.serial_or_part_number, old.placement);
                END
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TRIGGER IF NOT EXISTS items_au AFTER UPDATE OF name, description, category, tags, serial_or_part_number, placement ON items BEGIN
                    INSERT INTO items_fts(items_fts, rowid, name, description, category, tags, serial_or_part_number, placement)
                    VALUES ('delete', old.id, old.name, old.description, old.category, old.tags, old.serial_or_part_number, old.placement);
                    INSERT INTO items_fts(rowid, name, description, category, tags, serial_or_part_number, placement)
                    VALUES (new.id, new.name, new.description, new.category, new.tags, new.serial_or_part_number, new.placement);
                END
                """
            )
        )
        conn.execute(text("INSERT INTO items_fts(items_fts) VALUES('rebuild')"))
    return True


PG_TSV_SQL = (
    "("
    "setweight(to_tsvector('simple', coalesce(items.name, '')), 'A') || "
    "setweight(to_tsvector('simple', coalesce(items.serial_or_part_number, '')), 'A') || "
    "setweight(to_tsvector('simple', coalesce(items.category, '')), 'B') || "
    "setweight(to_tsvector('simple', coalesce(items.tags, '')), 'B') || "
    "setweight(to_tsvector('simple', coalesce(items.placement, '')), 'C') || "
    "setweight(to_tsvector('simple', coalesce(items.description, '')), 'D')"
    ")"
)

_PG_TSV_INDEX_EXPR = PG_TSV_SQL.replace("items.", "")


def _ensure_pg_search_gin(conn: Connection, *, recreate: bool = False) -> bool:
    inspector = inspect(conn)
    if "items" not in inspector.get_table_names():
        return False
    if recreate:
        conn.execute(text("DROP INDEX IF EXISTS ix_items_search_tsv_gin"))
    conn.execute(
        text(
            f"CREATE INDEX IF NOT EXISTS ix_items_search_tsv_gin ON items "  # noqa: S608
            f"USING gin ({_PG_TSV_INDEX_EXPR})"
        )
    )
    return True


def sqlite_has_fts5_trigram(conn: Connection) -> bool:
    if conn.dialect.name != "sqlite" or not sqlite_has_fts5(conn):
        return False
    try:
        with conn.begin_nested():
            conn.execute(text('CREATE VIRTUAL TABLE IF NOT EXISTS _wims_trigram_probe USING fts5(x, tokenize="trigram")'))
            conn.execute(text("DROP TABLE IF EXISTS _wims_trigram_probe"))
        return True
    except Exception:
        return False


def _ensure_sqlite_fts5_trigram(conn: Connection, *, recreate_triggers: bool = False) -> bool:
    if not sqlite_has_fts5_trigram(conn):
        logger.warning("SQLite FTS5 trigram tokenizer unavailable; mid-token search will use ILIKE fallback.")
        return False
    inspector = inspect(conn)
    if "items" not in inspector.get_table_names():
        return False
    cols = {c["name"] for c in inspector.get_columns("items")}
    has_deleted_at = "deleted_at" in cols
    conn.execute(
        text(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS items_fts_trigram USING fts5(
                name,
                description,
                category,
                tags,
                serial_or_part_number,
                placement,
                content='items',
                content_rowid='id',
                tokenize="trigram"
            )
            """
        )
    )
    if recreate_triggers:
        conn.execute(text("DROP TRIGGER IF EXISTS items_trigram_ai"))
        conn.execute(text("DROP TRIGGER IF EXISTS items_trigram_ad"))
        conn.execute(text("DROP TRIGGER IF EXISTS items_trigram_au"))
    if has_deleted_at:
        conn.execute(
            text(
                """
                CREATE TRIGGER IF NOT EXISTS items_trigram_ai AFTER INSERT ON items WHEN new.deleted_at IS NULL BEGIN
                    INSERT INTO items_fts_trigram(rowid, name, description, category, tags, serial_or_part_number, placement)
                    VALUES (new.id, new.name, new.description, new.category, new.tags, new.serial_or_part_number, new.placement);
                END
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TRIGGER IF NOT EXISTS items_trigram_ad AFTER DELETE ON items WHEN old.deleted_at IS NULL BEGIN
                    INSERT INTO items_fts_trigram(items_fts_trigram, rowid, name, description, category, tags, serial_or_part_number, placement)
                    VALUES ('delete', old.id, old.name, old.description, old.category, old.tags, old.serial_or_part_number, old.placement);
                END
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TRIGGER IF NOT EXISTS items_trigram_au AFTER UPDATE OF name, description, category, tags, serial_or_part_number, placement, deleted_at ON items BEGIN
                    INSERT INTO items_fts_trigram(items_fts_trigram, rowid, name, description, category, tags, serial_or_part_number, placement)
                    SELECT 'delete', old.id, old.name, old.description, old.category, old.tags, old.serial_or_part_number, old.placement
                    WHERE old.deleted_at IS NULL;
                    INSERT INTO items_fts_trigram(rowid, name, description, category, tags, serial_or_part_number, placement)
                    SELECT new.id, new.name, new.description, new.category, new.tags, new.serial_or_part_number, new.placement
                    WHERE new.deleted_at IS NULL;
                END
                """
            )
        )
        conn.execute(text("INSERT INTO items_fts_trigram(items_fts_trigram) VALUES('delete-all')"))
        conn.execute(
            text(
                """
                INSERT INTO items_fts_trigram(rowid, name, description, category, tags, serial_or_part_number, placement)
                SELECT id, name, description, category, tags, serial_or_part_number, placement
                FROM items
                WHERE deleted_at IS NULL
                """
            )
        )
    else:
        conn.execute(text("INSERT INTO items_fts_trigram(items_fts_trigram) VALUES('rebuild')"))
    return True


def _ensure_sqlite_integrity_triggers(conn: Connection) -> None:
    insp = inspect(conn)
    tables = set(insp.get_table_names())
    if "items" in tables:
        item_cols = {c["name"] for c in insp.get_columns("items")}
        if {"name", "quantity", "status"}.issubset(item_cols):
            for op in ("INSERT", "UPDATE"):
                tname = f"trg_items_ck_{op.lower()}"
                conn.execute(text(f"DROP TRIGGER IF EXISTS {tname}"))
                conn.execute(
                    text(
                        f"""
                        CREATE TRIGGER {tname} BEFORE {op} ON items
                        BEGIN
                            SELECT RAISE(ABORT, 'CHECK constraint failed: ck_items_name_nonblank')
                            WHERE NEW.name IS NULL OR length(trim(NEW.name)) = 0;
                            SELECT RAISE(ABORT, 'CHECK constraint failed: ck_items_quantity_nonneg')
                            WHERE NEW.quantity IS NOT NULL AND NEW.quantity < 0;
                            SELECT RAISE(ABORT, 'CHECK constraint failed: ck_items_status_valid')
                            WHERE NEW.status NOT IN ('stored', 'in_use');
                        END
                        """
                    )
                )
    if "locations" in tables:
        loc_cols = {c["name"] for c in insp.get_columns("locations")}
        if {"name", "grid_row", "grid_col", "grid_rows", "grid_cols", "grid_row_span", "grid_col_span", "parent_id"}.issubset(loc_cols):
            for op in ("INSERT", "UPDATE"):
                tname = f"trg_locations_ck_{op.lower()}"
                conn.execute(text(f"DROP TRIGGER IF EXISTS {tname}"))
                conn.execute(
                    text(
                        f"""
                        CREATE TRIGGER {tname} BEFORE {op} ON locations
                        BEGIN
                            SELECT RAISE(ABORT, 'CHECK constraint failed: ck_locations_name_nonblank')
                            WHERE NEW.name IS NULL OR length(trim(NEW.name)) = 0;
                            SELECT RAISE(ABORT, 'CHECK constraint failed: ck_locations_grid_pair')
                            WHERE (NEW.grid_row IS NULL) != (NEW.grid_col IS NULL);
                            SELECT RAISE(ABORT, 'CHECK constraint failed: ck_locations_grid_rows_pos')
                            WHERE NEW.grid_rows IS NOT NULL AND NEW.grid_rows < 1;
                            SELECT RAISE(ABORT, 'CHECK constraint failed: ck_locations_grid_cols_pos')
                            WHERE NEW.grid_cols IS NOT NULL AND NEW.grid_cols < 1;
                            SELECT RAISE(ABORT, 'CHECK constraint failed: ck_locations_grid_row_pos')
                            WHERE NEW.grid_row IS NOT NULL AND NEW.grid_row < 1;
                            SELECT RAISE(ABORT, 'CHECK constraint failed: ck_locations_grid_col_pos')
                            WHERE NEW.grid_col IS NOT NULL AND NEW.grid_col < 1;
                            SELECT RAISE(ABORT, 'CHECK constraint failed: ck_locations_grid_row_span_pos')
                            WHERE NEW.grid_row_span IS NOT NULL AND NEW.grid_row_span < 1;
                            SELECT RAISE(ABORT, 'CHECK constraint failed: ck_locations_grid_col_span_pos')
                            WHERE NEW.grid_col_span IS NOT NULL AND NEW.grid_col_span < 1;
                            SELECT RAISE(ABORT, 'CHECK constraint failed: ck_locations_no_self_parent')
                            WHERE NEW.parent_id IS NOT NULL AND NEW.id IS NOT NULL AND NEW.parent_id = NEW.id;
                        END
                        """
                    )
                )
    if "item_attachments" in tables:
        att_cols = {c["name"] for c in insp.get_columns("item_attachments")}
        if "size_bytes" in att_cols:
            for op in ("INSERT", "UPDATE"):
                tname = f"trg_item_attachments_ck_{op.lower()}"
                conn.execute(text(f"DROP TRIGGER IF EXISTS {tname}"))
                conn.execute(
                    text(
                        f"""
                        CREATE TRIGGER {tname} BEFORE {op} ON item_attachments
                        BEGIN
                            SELECT RAISE(ABORT, 'CHECK constraint failed: ck_item_attachments_size_nonneg')
                            WHERE NEW.size_bytes IS NOT NULL AND NEW.size_bytes < 0;
                        END
                        """
                    )
                )


def _ensure_pg_check_constraints(conn: Connection) -> None:
    insp = inspect(conn)
    tables = set(insp.get_table_names())
    specs: List[Tuple[str, str, str]] = []
    if "items" in tables:
        specs.extend(
            [
                ("items", "ck_items_quantity_nonneg", "quantity IS NULL OR quantity >= 0"),
                ("items", "ck_items_status_valid", "status IN ('stored', 'in_use')"),
                ("items", "ck_items_name_nonblank", "length(trim(name)) > 0"),
            ]
        )
    if "locations" in tables:
        specs.extend(
            [
                ("locations", "ck_locations_name_nonblank", "length(trim(name)) > 0"),
                ("locations", "ck_locations_grid_pair", "(grid_row IS NULL) = (grid_col IS NULL)"),
                ("locations", "ck_locations_grid_rows_pos", "grid_rows IS NULL OR grid_rows >= 1"),
                ("locations", "ck_locations_grid_cols_pos", "grid_cols IS NULL OR grid_cols >= 1"),
                ("locations", "ck_locations_grid_row_pos", "grid_row IS NULL OR grid_row >= 1"),
                ("locations", "ck_locations_grid_col_pos", "grid_col IS NULL OR grid_col >= 1"),
                ("locations", "ck_locations_grid_row_span_pos", "grid_row_span IS NULL OR grid_row_span >= 1"),
                ("locations", "ck_locations_grid_col_span_pos", "grid_col_span IS NULL OR grid_col_span >= 1"),
                ("locations", "ck_locations_no_self_parent", "parent_id IS NULL OR parent_id != id"),
            ]
        )
    if "item_attachments" in tables:
        specs.append(("item_attachments", "ck_item_attachments_size_nonneg", "size_bytes >= 0"))

    for tbl, cname, expr in specs:
        sql = (
            f"DO $$ BEGIN "  # noqa: S608
            f"IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = '{cname}' AND conrelid = '{tbl}'::regclass) THEN "
            f"ALTER TABLE {tbl} ADD CONSTRAINT {cname} CHECK ({expr}) NOT VALID; "
            f"END IF; END $$;"
        )
        conn.execute(text(sql))


def _migration_015_search_indexes_and_query_perf(conn: Connection) -> None:
    inspector = inspect(conn)
    if "items" not in inspector.get_table_names():
        return
    cols = {c["name"] for c in inspector.get_columns("items")}
    # Composite pagination/filter indexes (PERF-08) — guard columns for minimal synthetic schemas
    if {"name", "id"}.issubset(cols):
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_items_lower_name_id ON items (lower(name), id)"))
    if {"quantity", "id"}.issubset(cols):
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_items_qty_id ON items (coalesce(quantity, 0), id)"))
    if {"category", "id"}.issubset(cols):
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_items_category_id ON items (category, id)"))

    fts_required = {"name", "description", "category", "tags", "serial_or_part_number", "placement"}
    if not fts_required.issubset(cols):
        return
    if conn.dialect.name == "sqlite":
        _ensure_sqlite_fts5(conn)
    elif conn.dialect.name == "postgresql":
        _ensure_pg_search_gin(conn)


def _migration_016_item_soft_delete(conn: Connection) -> None:
    inspector = inspect(conn)
    if "items" not in inspector.get_table_names():
        return
    cols = {c["name"] for c in inspector.get_columns("items")}
    if "deleted_at" not in cols:
        col_type = "TIMESTAMP WITH TIME ZONE" if conn.dialect.name == "postgresql" else "DATETIME"
        conn.execute(text(f"ALTER TABLE items ADD COLUMN deleted_at {col_type}"))
    # Replace full ix_items_deleted_at with partial indexes so the planner never
    # chooses deleted_at for live-row ORDER BY / GROUP BY queries.
    conn.execute(text("DROP INDEX IF EXISTS ix_items_deleted_at"))
    conn.execute(
        text(
            "CREATE INDEX IF NOT EXISTS ix_items_deleted_at_trash "
            "ON items (deleted_at) WHERE deleted_at IS NOT NULL"
        )
    )
    cols_after = {c["name"] for c in inspect(conn).get_columns("items")}
    if {"last_seen_at", "id"}.issubset(cols_after):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_items_live_last_seen_id "
                "ON items (last_seen_at DESC, id DESC) WHERE deleted_at IS NULL"
            )
        )
    if {"updated_at", "id"}.issubset(cols_after):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_items_live_updated_id "
                "ON items (updated_at DESC, id DESC) WHERE deleted_at IS NULL"
            )
        )
    if "location_id" in cols_after:
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_items_live_location_id "
                "ON items (location_id) WHERE deleted_at IS NULL"
            )
        )
    if {"category", "id"}.issubset(cols_after):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_items_live_category_id "
                "ON items (category, id) WHERE deleted_at IS NULL"
            )
        )
    if {"name", "id"}.issubset(cols_after):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_items_live_lower_name_id "
                "ON items (lower(name), id) WHERE deleted_at IS NULL"
            )
        )
    if {"quantity", "id"}.issubset(cols_after):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_items_live_qty_id "
                "ON items (coalesce(quantity, 0), id) WHERE deleted_at IS NULL"
            )
        )
    fts_required = {"name", "description", "category", "tags", "serial_or_part_number", "placement"}
    if conn.dialect.name == "sqlite" and fts_required.issubset(cols_after):
        _ensure_sqlite_fts5(conn, recreate_triggers=True)


def _migration_017_batch6_trash_search_integrity(conn: Connection) -> None:
    Base.metadata.create_all(bind=conn)
    inspector = inspect(conn)
    tables = set(inspector.get_table_names())
    if "items" in tables:
        cols = {c["name"] for c in inspector.get_columns("items")}
        if "deleted_from_path" not in cols:
            conn.execute(text("ALTER TABLE items ADD COLUMN deleted_from_path VARCHAR(500)"))
        fts_required = {"name", "description", "category", "tags", "serial_or_part_number", "placement"}
        if conn.dialect.name == "sqlite" and fts_required.issubset(cols):
            _ensure_sqlite_fts5_trigram(conn, recreate_triggers=True)
        elif conn.dialect.name == "postgresql" and fts_required.issubset(cols):
            _ensure_pg_search_gin(conn, recreate=True)

    if "idempotency_keys" in tables:
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_idempotency_keys_expires_at ON idempotency_keys (expires_at)")
        )

    if conn.dialect.name == "sqlite":
        _ensure_sqlite_integrity_triggers(conn)
    elif conn.dialect.name == "postgresql":
        _ensure_pg_check_constraints(conn)


def is_grid_unique_index_present(bind: Engine | Connection) -> Optional[bool]:
    """Return True if uq_locations_parent_grid_pos exists on locations, False if missing, None if unavailable."""

    def _check(conn: Connection) -> Optional[bool]:
        try:
            insp = inspect(conn)
            if "locations" not in insp.get_table_names():
                return None
            if conn.dialect.name == "sqlite":
                rows = conn.execute(text("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='locations'")).fetchall()
                return any(str(r[0]) == "uq_locations_parent_grid_pos" for r in rows)
            if conn.dialect.name == "postgresql":
                rows = conn.execute(
                    text(
                        "SELECT indexname FROM pg_indexes "
                        "WHERE schemaname = current_schema() AND tablename='locations' "
                        "AND indexname='uq_locations_parent_grid_pos'"
                    )
                ).fetchall()
                return len(rows) > 0
            return None
        except Exception as exc:
            logger.debug("Grid unique index health probe failed: %s", exc)
            return None

    if isinstance(bind, Connection):
        return _check(bind)
    with bind.connect() as conn:
        return _check(conn)


class RebuildSearchIndexResult(TypedDict):
    engine: str
    rebuilt: bool
    indexed_items: int


def rebuild_search_index(bind: Engine | Connection) -> RebuildSearchIndexResult:
    """Rebuild derived search index from authoritative items rows."""

    def _run(conn: Connection) -> RebuildSearchIndexResult:
        if conn.dialect.name == "sqlite":
            ok = _ensure_sqlite_fts5(conn, recreate_triggers=True)
            _ensure_sqlite_fts5_trigram(conn, recreate_triggers=True)
            if not ok:
                return {"engine": "sqlite_like_fallback", "rebuilt": False, "indexed_items": 0}
            count = int(conn.execute(text("SELECT COUNT(*) FROM items WHERE deleted_at IS NULL")).scalar() or 0)
            return {"engine": "sqlite_fts5", "rebuilt": True, "indexed_items": count}
        if conn.dialect.name == "postgresql":
            ok = _ensure_pg_search_gin(conn, recreate=False)
            if not ok:
                return {"engine": "postgresql_missing_items", "rebuilt": False, "indexed_items": 0}
            conn.execute(text("REINDEX INDEX ix_items_search_tsv_gin"))
            count = int(conn.execute(text("SELECT COUNT(*) FROM items WHERE deleted_at IS NULL")).scalar() or 0)
            return {"engine": "postgresql_tsvector_gin", "rebuilt": True, "indexed_items": count}
        return {"engine": conn.dialect.name, "rebuilt": False, "indexed_items": 0}

    if isinstance(bind, Connection):
        return _run(bind)
    with bind.begin() as conn:
        return _run(conn)


MIGRATIONS: List[MigrationStep] = [
    (1, "001_initial_schema", _migration_001_initial_schema),
    (2, "002_performance_indexes", _migration_002_performance_indexes),
    (3, "003_location_grid_layout", _migration_003_location_grid_layout),
    (4, "004_location_photos", _migration_004_location_photos),
    (5, "005_item_attachments", _migration_005_item_attachments),
    (6, "006_location_label", _migration_006_location_label),
    (7, "007_grid_slot_unique_index", _migration_007_grid_slot_unique_index),
    (8, "008_persistent_sessions", _migration_008_persistent_sessions),
    (9, "009_label_scan_sessions", _migration_009_label_scan_sessions),
    (10, "010_photo_path_indexes", _migration_010_photo_path_indexes),
    (11, "011_placement_spot", _migration_011_placement_spot),
    (12, "012_auth_sessions_and_users", _migration_012_auth_sessions_and_users),
    (13, "013_query_perf_indexes", _migration_013_query_perf_indexes),
    (14, "014_session_fks_and_utc_timestamps", _migration_014_session_fks_and_utc_timestamps),
    (15, "015_search_indexes_and_query_perf", _migration_015_search_indexes_and_query_perf),
    (16, "016_item_soft_delete", _migration_016_item_soft_delete),
    (17, "017_batch6_trash_search_integrity", _migration_017_batch6_trash_search_integrity),
]

LATEST_SCHEMA_VERSION: int = MIGRATIONS[-1][0]


def _ensure_migrations_table(conn: Connection) -> None:
    conn.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name VARCHAR(120) NOT NULL,
                applied_at VARCHAR(64) NOT NULL
            )
            """
        )
    )


def get_current_schema_version(bind: Engine | Connection) -> int:
    def _read_version(conn: Connection) -> int:
        inspector = inspect(conn)
        if "schema_migrations" not in inspector.get_table_names():
            return 0
        row = conn.execute(text("SELECT COALESCE(MAX(version), 0) FROM schema_migrations")).scalar()
        return int(row or 0)

    if isinstance(bind, Connection):
        return _read_version(bind)
    with bind.connect() as conn:
        return _read_version(conn)


_MIGRATION_LOCK = threading.Lock()


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        process_query_limited_info = 0x1000
        still_active = 259
        handle = kernel32.OpenProcess(process_query_limited_info, False, int(pid))
        if not handle:
            # ERROR_ACCESS_DENIED (5) means the process exists but belongs to another user.
            return int(kernel32.GetLastError()) == 5
        try:
            exit_code = ctypes.c_ulong(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return True
            return int(exit_code.value) == still_active
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _read_lock_pid(lock_path: Path) -> Optional[int]:
    try:
        raw = lock_path.read_text(encoding="ascii", errors="ignore").strip()
    except OSError:
        return None
    if raw.startswith("pid="):
        raw = raw[4:].strip()
    return int(raw) if raw.isdigit() else None


def _create_pre_migration_backup(db_file: Path, current_version: int, target_version: int) -> Optional[Path]:
    import errno
    import sqlite3

    backup_dir = db_file.parent / "backups"
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = backup_dir / f"pre_migration_v{current_version}_to_v{target_version}_{ts}.db"
    tmp_path = backup_dir / f".{backup_path.name}.tmp"
    src_conn: Optional[sqlite3.Connection] = None
    dst_conn: Optional[sqlite3.Connection] = None
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        src_conn = sqlite3.connect(f"file:{db_file.as_posix()}?mode=ro", uri=True, timeout=10.0)
        dst_conn = sqlite3.connect(str(tmp_path), timeout=10.0)
        src_conn.backup(dst_conn, pages=100)
        dst_conn.commit()
        row = dst_conn.execute("PRAGMA integrity_check;").fetchone()
        if not (row and row[0] == "ok"):
            raise RuntimeError("Pre-migration backup failed integrity_check.")
        dst_conn.close()
        dst_conn = None
        os.replace(tmp_path, backup_path)
        logger.info("Created pre-migration backup %s", backup_path.name)
        return backup_path
    except OSError as exc:
        tmp_path.unlink(missing_ok=True)
        if exc.errno == errno.ENOSPC:
            raise
        logger.warning("Could not create pre-migration backup for %s: %s", db_file.name, exc)
        return None
    except Exception as exc:
        tmp_path.unlink(missing_ok=True)
        logger.warning("Could not create pre-migration backup for %s: %s", db_file.name, exc)
        return None
    finally:
        if dst_conn is not None:
            dst_conn.close()
        if src_conn is not None:
            src_conn.close()


@contextmanager
def _cross_process_migration_lock(
    engine: Engine,
    timeout_seconds: float = 60.0,
    stale_lock_seconds: float = 300.0,
) -> Iterator[None]:
    """Acquire an exclusive lock file for file-backed SQLite databases across worker processes."""
    lock_path: Optional[Path] = None
    if engine.dialect.name == "sqlite" and engine.url.database and engine.url.database != ":memory:":
        lock_path = Path(f"{engine.url.database}.migrate.lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + timeout_seconds
        while True:
            try:
                fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
                os.write(fd, f"pid={os.getpid()}".encode("ascii"))
                os.close(fd)
                break
            except FileExistsError:
                evicted = False
                try:
                    if lock_path.exists():
                        age = time.time() - lock_path.stat().st_mtime
                        owner_pid = _read_lock_pid(lock_path)
                        if owner_pid is not None and not _is_pid_alive(owner_pid):
                            logger.warning("Evicting stale migration lock from dead PID %d: %s", owner_pid, lock_path)
                            lock_path.unlink(missing_ok=True)
                            evicted = True
                        elif age > stale_lock_seconds:
                            logger.warning(
                                "Evicting migration lock older than %.0fs (pid=%s): %s",
                                stale_lock_seconds,
                                owner_pid,
                                lock_path,
                            )
                            lock_path.unlink(missing_ok=True)
                            evicted = True
                except OSError:
                    pass
                if evicted:
                    continue
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Timed out waiting for migration lock: {lock_path}") from None
                time.sleep(0.05)

    try:
        yield
    finally:
        if lock_path is not None:
            lock_path.unlink(missing_ok=True)


def run_migrations(engine: Engine) -> int:
    with _MIGRATION_LOCK, _cross_process_migration_lock(engine):
        db_file: Optional[Path] = None
        if engine.dialect.name == "sqlite" and engine.url.database and engine.url.database != ":memory:":
            candidate = Path(engine.url.database)
            if candidate.exists():
                db_file = candidate

        if db_file is not None:
            pre_ver = get_current_schema_version(engine)
            if 1 <= pre_ver < LATEST_SCHEMA_VERSION:
                _create_pre_migration_backup(db_file, pre_ver, LATEST_SCHEMA_VERSION)

        with engine.begin() as conn:
            if engine.dialect.name == "sqlite":
                conn.execute(text("BEGIN IMMEDIATE"))
            elif engine.dialect.name == "postgresql":
                conn.execute(text("SELECT pg_advisory_xact_lock(79194421)"))
            _ensure_migrations_table(conn)
            conn.execute(text("DELETE FROM schema_migrations WHERE version < 0"))
            applied_rows = conn.execute(text("SELECT version FROM schema_migrations")).fetchall()
            applied_versions = {int(r[0]) for r in applied_rows}

            for version, name, step_fn in MIGRATIONS:
                if version in applied_versions:
                    continue
                logger.info("Applying database migration v%d (%s)", version, name)
                step_fn(conn)
                now_iso = format_sqlite_utc(datetime.now(timezone.utc))
                conn.execute(
                    text(
                        "INSERT INTO schema_migrations (version, name, applied_at) "
                        "VALUES (:version, :name, :applied_at)"
                    ),
                    {"version": version, "name": name, "applied_at": now_iso},
                )

            if engine.dialect.name == "sqlite":
                inspector = inspect(conn)
                if "locations" in inspector.get_table_names():
                    idx_names = {idx["name"] for idx in inspector.get_indexes("locations")}
                    if "uq_locations_parent_grid_pos" not in idx_names:
                        logger.warning(
                            "Unique index uq_locations_parent_grid_pos is missing on locations "
                            "(likely due to duplicate grid coordinates in legacy rows)."
                        )

            current = conn.execute(text("SELECT COALESCE(MAX(version), 0) FROM schema_migrations")).scalar()
            return int(current or 0)

