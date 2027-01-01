"""Phase 10 Batch 6B regression tests for RC diff verification (64e73ca -> c4f7a48 -> RC).

Covers:
1. InventoryService.check_or_replay_idempotency(): ORM delete(IdempotencyKey) with
   expired and non-expired rows loaded in db.identity_map (SQLite tz-aware vs naive regression).
2. Idempotency delete rollback and concurrent request replay / 409 conflict behavior.
3. DELETE /api/v1/auth/sessions/{id} SessionRevokeResponse validation and OpenAPI schema.
4. BackupService.restore_backup() sidecar rollback when failure occurs after staging.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.core.exceptions import ConflictError
from app.core.security import create_session_token
from app.db.backup import BackupService
from app.models.session import AuthSessionRecord, IdempotencyKey
from app.schemas.auth import SessionRevokeResponse
from app.services.inventory_service import InventoryService


def _make_sqlite_engine(db_path: Path | None = None):
    url = f"sqlite:///{db_path.as_posix()}" if db_path is not None else "sqlite:///:memory:"
    eng = create_engine(url, connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _pragmas(dbapi_conn, _rec):
        if isinstance(dbapi_conn, sqlite3.Connection):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=5000")
            cur.close()

    Base.metadata.create_all(bind=eng)
    return eng


def test_idempotency_delete_evicts_loaded_expired_row_without_tz_typeerror(tmp_path: Path):
    eng = _make_sqlite_engine(tmp_path / "idem.db")
    SessionLocal = sessionmaker(bind=eng, autocommit=False, autoflush=False)
    now = datetime.now(timezone.utc)

    try:
        with SessionLocal() as db:
            db.add_all(
                [
                    IdempotencyKey(
                        endpoint="/api/v1/items/bulk",
                        key="k-expired",
                        request_hash="hash-exp",
                        status_code=201,
                        response_json='{"expired": true}',
                        created_at=now - timedelta(hours=3),
                        expires_at=now - timedelta(hours=1),
                    ),
                    IdempotencyKey(
                        endpoint="/api/v1/items/bulk",
                        key="k-live",
                        request_hash="hash-live",
                        status_code=201,
                        response_json='{"live": true}',
                        created_at=now,
                        expires_at=now + timedelta(hours=12),
                    ),
                ]
            )
            db.commit()

        # Load BOTH rows into identity_map before invoking check_or_replay_idempotency.
        with SessionLocal() as db:
            loaded_exp = db.get(IdempotencyKey, ("/api/v1/items/bulk", "k-expired"))
            loaded_live = db.get(IdempotencyKey, ("/api/v1/items/bulk", "k-live"))
            assert loaded_exp is not None and loaded_exp.expires_at.tzinfo is not None
            assert loaded_live is not None and loaded_live.expires_at.tzinfo is not None

            # Previously raised: TypeError: can't compare offset-naive and offset-aware datetimes
            _req_hash, replayed = InventoryService.check_or_replay_idempotency(
                db, endpoint="/api/v1/items/bulk", key="k-expired", payload_obj={"items": [1]}
            )
            assert replayed is None
            # Expired row must be evicted from identity_map and absent from DB query
            assert db.get(IdempotencyKey, ("/api/v1/items/bulk", "k-expired")) is None
            remaining = db.scalars(select(IdempotencyKey.key)).all()
            assert remaining == ["k-live"]
            db.commit()

        # Confirm live row is still preserved and replays correctly when hash matches
        with SessionLocal() as db:
            loaded_live = db.get(IdempotencyKey, ("/api/v1/items/bulk", "k-live"))
            assert loaded_live is not None
            req_hash, rep_none = InventoryService.check_or_replay_idempotency(
                db, endpoint="/api/v1/items/bulk", key="k-live-2", payload_obj={"a": 1}
            )
            assert rep_none is None
            InventoryService.store_idempotency_response(
                db,
                endpoint="/api/v1/items/bulk",
                key="k-live-2",
                request_hash=req_hash,
                status_code=201,
                response_obj={"ok": True},
            )
            db.commit()

        with SessionLocal() as db:
            _h1, rep1 = InventoryService.check_or_replay_idempotency(
                db, endpoint="/api/v1/items/bulk", key="k-live-2", payload_obj={"a": 1}
            )
            assert rep1 == (201, {"ok": True})
            # Non-matching payload must raise ConflictError
            with pytest.raises(ConflictError):
                InventoryService.check_or_replay_idempotency(
                    db, endpoint="/api/v1/items/bulk", key="k-live-2", payload_obj={"different": True}
                )
    finally:
        eng.dispose()


def test_idempotency_delete_rollback_and_concurrency(tmp_path: Path):
    eng = _make_sqlite_engine(tmp_path / "idem_conc.db")
    SessionLocal = sessionmaker(bind=eng, autocommit=False, autoflush=False)
    now = datetime.now(timezone.utc)

    try:
        with SessionLocal() as db:
            db.add(
                IdempotencyKey(
                    endpoint="/api/v1/items/bulk",
                    key="k-rollback-exp",
                    request_hash="old",
                    status_code=201,
                    response_json="{}",
                    created_at=now - timedelta(hours=5),
                    expires_at=now - timedelta(hours=2),
                )
            )
            db.commit()

        # Rollback must restore deleted expired rows
        with SessionLocal() as db:
            _loaded = db.get(IdempotencyKey, ("/api/v1/items/bulk", "k-rollback-exp"))
            assert _loaded is not None
            InventoryService.check_or_replay_idempotency(
                db, endpoint="/api/v1/items/bulk", key="k-new-rolled-back", payload_obj={"x": 1}
            )
            assert db.get(IdempotencyKey, ("/api/v1/items/bulk", "k-rollback-exp")) is None
            db.rollback()

        with SessionLocal() as db:
            restored = db.get(IdempotencyKey, ("/api/v1/items/bulk", "k-rollback-exp"))
            assert restored is not None

        # Concurrent requests checking/storing the same key: exactly one stores, others replay or conflict cleanly
        def _run_worker(payload: dict):
            with SessionLocal() as s:
                try:
                    req_hash, cached = InventoryService.check_or_replay_idempotency(
                        s, endpoint="/api/v1/items/bulk", key="k-race", payload_obj=payload
                    )
                    if cached is not None:
                        return ("replay", cached[0])
                    InventoryService.store_idempotency_response(
                        s,
                        endpoint="/api/v1/items/bulk",
                        key="k-race",
                        request_hash=req_hash,
                        status_code=201,
                        response_obj={"created": 1},
                    )
                    s.commit()
                    return ("stored", 201)
                except ConflictError:
                    s.rollback()
                    return ("conflict", 409)

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(_run_worker, [{"items": ["A"]}, {"items": ["A"]}, {"items": ["B"]}, {"items": ["A"]}]))

        outcomes = [r[0] for r in results]
        assert outcomes.count("stored") == 1
        assert "conflict" in outcomes
    finally:
        eng.dispose()


def test_auth_revoke_session_response_validation_and_openapi(client: TestClient, db_session, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "WIMS_ACCESS_PIN", "1234567890123456")
    monkeypatch.setattr(settings, "WIMS_AUTH_BYPASS_LOCALHOST", False)

    login = client.post(
        "/api/v1/auth/login",
        json={"pin": "1234567890123456"},
        headers={"Origin": "http://testserver"},
    )
    assert login.status_code == 200
    sessions = client.get("/api/v1/auth/sessions").json()["sessions"]
    assert len(sessions) >= 1
    sid = sessions[0]["id"]

    resp = client.delete(f"/api/v1/auth/sessions/{sid}", headers={"Origin": "http://testserver"})
    assert resp.status_code == 200
    parsed = SessionRevokeResponse.model_validate(resp.json())
    assert parsed.status == "revoked"

    db_session.expire_all()
    revoked_row = db_session.get(AuthSessionRecord, sid)
    assert revoked_row is not None and revoked_row.revoked_at is not None

    openapi = client.app.openapi()
    op = openapi["paths"]["/api/v1/auth/sessions/{session_id}"]["delete"]
    schema_ref = op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
    assert schema_ref.endswith("/SessionRevokeResponse")


def test_backup_restore_sidecar_rollback_on_failure(tmp_path: Path):
    src_data = tmp_path / "src_data"
    src_data.mkdir()
    src_uploads = src_data / "uploads"
    for sub in ("originals", "thumbnails", "attachments"):
        (src_uploads / sub).mkdir(parents=True)
    (src_uploads / "originals" / "sample.jpg").write_bytes(b"img-bytes-v1")
    src_db = src_data / "inventory.db"
    eng = _make_sqlite_engine(src_db)
    with eng.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE marker (val TEXT PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO marker VALUES ('from-backup')")
    eng.dispose()

    svc = BackupService()
    backup_dir = tmp_path / "backups"
    _meta = svc.create_full_backup_archive(source_db_path=src_db, upload_dir=src_uploads, backup_dir=backup_dir)
    archive = backup_dir / _meta["filename"]

    tgt_data = tmp_path / "tgt_data"
    tgt_uploads = tgt_data / "uploads"
    for sub in ("originals", "thumbnails", "attachments"):
        (tgt_uploads / sub).mkdir(parents=True)
    (tgt_uploads / "originals" / "orig.jpg").write_bytes(b"original-live-img")
    tgt_db = tgt_data / "inventory.db"
    tgt_wal = Path(f"{tgt_db}-wal")
    tgt_shm = Path(f"{tgt_db}-shm")
    tgt_jrn = Path(f"{tgt_db}-journal")

    eng2 = _make_sqlite_engine(tgt_db)
    with eng2.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE marker (val TEXT PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO marker VALUES ('original-live-db')")
    eng2.dispose()
    # Create explicit synthetic sidecars to verify rollback restores every sidecar
    tgt_wal.write_bytes(b"wal-marker")
    tgt_shm.write_bytes(b"shm-marker")
    tgt_jrn.write_bytes(b"jrn-marker")

    # Force post-swap verification to fail so full rollback executes including sidecar restoration.
    orig_verify = svc._verify_sqlite_file
    call_count = {"n": 0}

    def _fail_last_verify(path: Path) -> bool:
        call_count["n"] += 1
        if call_count["n"] >= 3:
            return False
        return orig_verify(path)

    with patch.object(svc, "_verify_sqlite_file", side_effect=_fail_last_verify):
        with pytest.raises(Exception):
            svc.restore_backup(archive_path=archive, target_data_dir=tgt_data, target_db_path=tgt_db)

    # Confirm all three sidecars AND uploads were restored intact BEFORE opening SQLite
    # (opening SQLite in WAL mode cleans up synthetic non-WAL bytes in -wal/-shm/-journal).
    assert (tgt_uploads / "originals" / "orig.jpg").read_bytes() == b"original-live-img"
    assert tgt_wal.read_bytes() == b"wal-marker"
    assert tgt_shm.read_bytes() == b"shm-marker"
    assert tgt_jrn.read_bytes() == b"jrn-marker"
    tgt_wal.unlink()
    tgt_shm.unlink()
    tgt_jrn.unlink()
    c = sqlite3.connect(str(tgt_db))
    val = c.execute("SELECT val FROM marker").fetchone()[0]
    c.close()
    assert val == "original-live-db"
