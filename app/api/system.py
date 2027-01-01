import os
from pathlib import Path
import threading
import time
import uuid
from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.database import get_db
from app.core.logging_config import log_security_event
from app.db.backup import backup_service
from app.db.migrations import LATEST_SCHEMA_VERSION, get_current_schema_version, is_grid_unique_index_present, rebuild_search_index
from app.schemas.system import (
    BackupResponse,
    BackupStatusResponse,
    BackupSummary,
    CleanupOrphanUploadsResponse,
    CleanupUnusedCropsResponse,
    HealthResponse,
    RebuildSearchIndexResponse,
)
from app.services.photo_service import photo_service

router = APIRouter(tags=["System"])

_HEALTH_PROBE_LOCK = threading.Lock()
_HEALTH_PROBE_TTL_SECONDS = 5.0
_HEALTH_PROBE_CACHE: dict[tuple[str, object], float] = {}


def _check_uploads_writable() -> bool:
    subdirs = (
        settings.ORIGINALS_DIR,
        settings.THUMBNAILS_DIR,
        settings.ATTACHMENTS_DIR,
    )
    probes: list[Path] = []
    try:
        settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        if not settings.UPLOAD_DIR.is_dir():
            return False
        root_probe = settings.UPLOAD_DIR / f".health_probe_{os.getpid()}_{uuid.uuid4().hex}"
        probes.append(root_probe)
        root_probe.write_bytes(b"ok")

        for sub in subdirs:
            sub.mkdir(parents=True, exist_ok=True)
            if not sub.is_dir():
                return False
            sub_probe = sub / f".health_probe_{os.getpid()}_{uuid.uuid4().hex}"
            probes.append(sub_probe)
            fd = os.open(str(sub_probe), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, b"ok")
            finally:
                os.close(fd)
        return True
    except OSError:
        return False
    finally:
        for probe in probes:
            try:
                probe.unlink(missing_ok=True)
            except OSError:
                pass


def _check_uploads_writable_cached() -> bool:
    cache_key = (str(settings.UPLOAD_DIR), _check_uploads_writable)
    now = time.monotonic()
    with _HEALTH_PROBE_LOCK:
        expires_at = _HEALTH_PROBE_CACHE.get(cache_key)
        if expires_at is not None and now < expires_at:
            return True

    is_writable = _check_uploads_writable()
    if is_writable:
        with _HEALTH_PROBE_LOCK:
            _HEALTH_PROBE_CACHE[cache_key] = time.monotonic() + _HEALTH_PROBE_TTL_SECONDS
    else:
        with _HEALTH_PROBE_LOCK:
            _HEALTH_PROBE_CACHE.pop(cache_key, None)
    return is_writable


@router.get("/health", response_model=HealthResponse)
def health_check(
    request: Request,
    db: Session = Depends(get_db, scope="function"),
) -> HealthResponse | JSONResponse:
    db.execute(text("SELECT 1"))
    bind = db.get_bind()
    schema_ver = get_current_schema_version(bind)
    uploads_ok = _check_uploads_writable_cached()
    schema_ok = schema_ver >= LATEST_SCHEMA_VERSION
    overall = "healthy" if uploads_ok and schema_ok else "degraded"
    payload = HealthResponse(
        status=overall,
        database="ok",
        uploads_writable=uploads_ok,
        schema_version=schema_ver,
        expected_schema_version=LATEST_SCHEMA_VERSION,
        asset_version=getattr(request.app.state, "asset_version", None),
        grid_unique_index_present=is_grid_unique_index_present(db.connection()),
    )
    if overall != "healthy":
        return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content=payload.model_dump())
    return payload


@router.post("/system/backup", response_model=BackupResponse, status_code=status.HTTP_201_CREATED)
def trigger_hot_backup(
    include_uploads: bool = Query(default=True, description="Bundle SQLite DB + uploads/ into a checksummed .zip archive."),
) -> BackupResponse:
    meta = (
        backup_service.create_full_backup_archive()
        if include_uploads
        else backup_service.create_hot_backup()
    )
    log_security_event("backup_created", filename=meta.get("filename"), include_uploads=include_uploads)
    return BackupResponse(**meta)


@router.get("/system/backups", response_model=BackupStatusResponse)
def list_system_backups() -> BackupStatusResponse:
    entries = [BackupSummary(**item) for item in backup_service.list_backups()]
    runtime_status = backup_service.get_runtime_status()
    return BackupStatusResponse(
        auto_backup_enabled=settings.AUTO_BACKUP_ENABLED,
        interval_hours=settings.AUTO_BACKUP_INTERVAL_HOURS,
        retention_count=settings.BACKUP_RETENTION_COUNT,
        latest_backup=entries[0] if entries else None,
        backups=entries,
        **runtime_status,
    )


@router.get(
    "/system/backups/{filename}",
    responses={
        200: {
            "description": "Downloadable backup archive (.zip or .db).",
            "content": {
                "application/zip": {"schema": {"type": "string", "format": "binary"}},
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}},
            },
        }
    },
)
def download_system_backup(filename: str) -> FileResponse:
    file_path = backup_service.resolve_backup_file(filename)
    log_security_event("backup_downloaded", filename=file_path.name)
    media_type = "application/zip" if file_path.suffix.lower() == ".zip" else "application/octet-stream"
    return FileResponse(
        path=file_path,
        filename=file_path.name,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{file_path.name}"'},
    )


@router.post("/system/cleanup-unused-crops", response_model=CleanupUnusedCropsResponse)
def cleanup_unused_crops(
    dry_run: bool = Query(default=True, description="Only count unused crops; pass false to delete them."),
    min_age_hours: float = Query(default=24.0, ge=1.0, le=24.0 * 365),
    db: Session = Depends(get_db, scope="function"),
) -> CleanupUnusedCropsResponse:
    count = photo_service.sweep_orphan_ai_crops(db, max_age_seconds=min_age_hours * 3600, dry_run=dry_run)
    return CleanupUnusedCropsResponse(dry_run=dry_run, unused_crops=count)


@router.post("/system/cleanup-orphan-uploads", response_model=CleanupOrphanUploadsResponse)
def cleanup_orphan_uploads(
    dry_run: bool = Query(default=True, description="Report orphan uploads without deleting; pass false to delete."),
    min_age_hours: float = Query(default=72.0, ge=1.0, le=24.0 * 365),
    db: Session = Depends(get_db, scope="function"),
) -> CleanupOrphanUploadsResponse:
    result = photo_service.sweep_orphan_uploads(
        db,
        min_age_hours=min_age_hours,
        dry_run=dry_run,
    )
    log_security_event(
        "cleanup_orphan_uploads",
        dry_run=result["dry_run"],
        min_age_hours=result["min_age_hours"],
        candidate_count=result["candidate_count"],
        deleted_count=result["deleted_count"],
        bytes_reclaimed=result["bytes_reclaimed"],
    )
    return CleanupOrphanUploadsResponse(**result)


@router.post("/system/rebuild-search-index", response_model=RebuildSearchIndexResponse)
def rebuild_search_index_endpoint(
    db: Session = Depends(get_db, scope="function"),
) -> RebuildSearchIndexResponse:
    result = rebuild_search_index(db.connection())
    log_security_event(
        "search_index_rebuilt",
        engine=result["engine"],
        rebuilt=result["rebuilt"],
        indexed_items=result["indexed_items"],
    )
    return RebuildSearchIndexResponse(**result)

