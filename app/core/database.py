from contextlib import contextmanager
from datetime import datetime, timezone
import sqlite3
from typing import Any, Generator, Optional
from sqlalchemy import DateTime, TypeDecorator, create_engine, event, text
from sqlalchemy.engine import Dialect, Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from app.core.config import settings
from app.core.isolation import is_isolated_mode_enabled, validate_isolated_paths


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def normalize_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def db_timestamp(db: Session, value: datetime) -> datetime:
    utc_dt = normalize_utc(value)
    if db.get_bind().dialect.name == "sqlite":
        return utc_dt.replace(tzinfo=None)
    return utc_dt


def format_sqlite_utc(value: datetime) -> str:
    return normalize_utc(value).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S.%f")


class UTCDateTimeType(TypeDecorator[datetime]):
    """Store canonical naive UTC timestamps on SQLite and tz-aware UTC on PostgreSQL."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: Optional[datetime], dialect: Dialect) -> Optional[datetime]:
        if value is None:
            return None
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            value = parsed
        utc_val = normalize_utc(value)
        if dialect.name == "sqlite":
            return utc_val.replace(tzinfo=None)
        return utc_val

    def process_result_value(self, value: Any, dialect: Dialect) -> Optional[datetime]:
        if value is None:
            return None
        if isinstance(value, str):
            raw = value.strip()
            if raw.endswith("Z"):
                raw = raw[:-1] + "+00:00"
            value = datetime.fromisoformat(raw)
        if isinstance(value, datetime):
            return normalize_utc(value)
        return value  # type: ignore[no-any-return]


class Base(DeclarativeBase):
    pass


@event.listens_for(Engine, "connect")
def set_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()


def acquire_write_lock(db: Session, lock_name: str = "wims_write") -> None:
    """Acquire a transaction-scoped cross-process write lock on SQLite or PostgreSQL."""
    bind = db.get_bind()
    dialect_name = bind.dialect.name
    if dialect_name == "sqlite":
        conn = db.connection()
        raw_conn = getattr(conn.connection, "driver_connection", None) or getattr(
            conn.connection, "dbapi_connection", None
        )
        if isinstance(raw_conn, sqlite3.Connection):
            # In-memory / single-connection StaticPool already serializes inside the process.
            db_file = bind.engine.url.database
            if db_file and db_file != ":memory:" and not raw_conn.in_transaction:
                try:
                    raw_conn.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as exc:
                    raise OperationalError("BEGIN IMMEDIATE", {}, exc) from exc
    elif dialect_name == "postgresql":
        db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_name, 0))"),
            {"lock_name": lock_name},
        )


if is_isolated_mode_enabled():
    validate_isolated_paths(
        settings.BASE_DIR,
        data_dir=settings.DATA_DIR,
        log_dir=settings.LOG_DIR,
        database_url=settings.DATABASE_URL,
    )

engine = create_engine(
    settings.DATABASE_URL,
    connect_args={"check_same_thread": False} if settings.DATABASE_URL.startswith("sqlite") else {},
    pool_pre_ping=True,
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@contextmanager
def session_scope(bind: Any = None) -> Generator[Session, None, None]:
    """Short-lived synchronous session scope safe to open inside worker threads."""
    db = Session(bind=bind) if bind is not None else SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
