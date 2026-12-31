from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import threading
import time
from typing import Any, Optional
import uuid
import zipfile
from app.core.config import settings
from app.core.exceptions import BadRequestError, NotFoundError
from app.core.logging_config import logger

_SAFE_BACKUP_NAME_RE = re.compile(r"^inventory_(?:full_)?backup_[0-9TZ]+_[a-f0-9]+\.(?:db|zip)$")
_PRECOMPRESSED_EXTS = frozenset({".jpg", ".jpeg", ".webp", ".png", ".gif", ".pdf", ".zip", ".gz", ".mp4"})


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_file_to_zip_with_sha256(
    zf: zipfile.ZipFile,
    file_path: Path,
    arcname: str,
    compress_type: int,
) -> Optional[str]:
    hasher = hashlib.sha256()
    try:
        zinfo = zipfile.ZipInfo.from_file(file_path, arcname=arcname)
        zinfo.compress_type = compress_type
        with file_path.open("rb") as src_fh:
            with zf.open(zinfo, "w") as dst_fh:
                for chunk in iter(lambda: src_fh.read(65536), b""):
                    hasher.update(chunk)
                    dst_fh.write(chunk)
    except FileNotFoundError:
        return None
    return hasher.hexdigest()


class BackupService:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._status_lock = threading.Lock()
        self._last_attempt_at: Optional[str] = None
        self._last_success_at: Optional[str] = None
        self._last_error: Optional[str] = None
        self._last_error_at: Optional[str] = None
        self._consecutive_failures: int = 0

    def _record_backup_success(self, ts_iso: str) -> None:
        with self._status_lock:
            self._last_attempt_at = ts_iso
            self._last_success_at = ts_iso
            self._last_error = None
            self._last_error_at = None
            self._consecutive_failures = 0

    def _record_backup_failure(self, err: Exception) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        msg = f"{err.__class__.__name__}: {err}"[:300]
        with self._status_lock:
            self._last_attempt_at = now_iso
            self._last_error = msg
            self._last_error_at = now_iso
            self._consecutive_failures += 1

    def get_runtime_status(self) -> dict[str, Any]:
        with self._status_lock:
            return {
                "last_attempt_at": self._last_attempt_at,
                "last_success_at": self._last_success_at,
                "last_error": self._last_error,
                "last_error_at": self._last_error_at,
                "consecutive_failures": self._consecutive_failures,
            }

    def _write_verified_sqlite_snapshot(self, src: Path, target_db: Path) -> bool:
        src_conn: Optional[sqlite3.Connection] = None
        dst_conn: Optional[sqlite3.Connection] = None
        completed = False
        integrity_ok = False
        try:
            src_conn = sqlite3.connect(f"file:{src.as_posix()}?mode=ro", uri=True, timeout=10.0)
            dst_conn = sqlite3.connect(str(target_db), timeout=10.0)
            src_conn.backup(dst_conn, pages=100)
            dst_conn.commit()
            integrity_row = dst_conn.execute("PRAGMA integrity_check;").fetchone()
            integrity_ok = bool(integrity_row and integrity_row[0] == "ok")
            completed = True
        finally:
            if dst_conn is not None:
                dst_conn.close()
            if src_conn is not None:
                src_conn.close()
            if not completed:
                target_db.unlink(missing_ok=True)
        return integrity_ok

    def create_hot_backup(
        self,
        source_db_path: Optional[Path] = None,
        backup_dir: Optional[Path] = None,
        max_keep: Optional[int] = None,
    ) -> dict[str, Any]:
        with self._lock:
            src = source_db_path or settings.sqlite_db_path
            if src is None or not src.exists():
                raise BadRequestError("Hot SQLite backup requires an existing file-backed SQLite database.")

            target_dir = backup_dir or settings.BACKUP_DIR
            try:
                target_dir.mkdir(parents=True, exist_ok=True)
            except Exception as exc:
                self._record_backup_failure(exc)
                raise
            keep = max_keep if max_keep is not None else settings.BACKUP_RETENTION_COUNT

            ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            filename = f"inventory_backup_{ts}_{uuid.uuid4().hex[:6]}.db"
            temp_path = target_dir / f".{filename}.tmp"
            final_path = target_dir / filename

            try:
                integrity_ok = self._write_verified_sqlite_snapshot(src, temp_path)
                if not integrity_ok:
                    raise BadRequestError("Backup integrity check failed.")
                os.replace(temp_path, final_path)
            except Exception as exc:
                temp_path.unlink(missing_ok=True)
                self._record_backup_failure(exc)
                raise

            size_bytes = final_path.stat().st_size
            created_at = datetime.now(timezone.utc).isoformat()
            self._record_backup_success(created_at)
            try:
                self._prune_old_backups(target_dir, keep, pattern="inventory_backup_*.db", protected=final_path)
                if keep > 0:
                    self._prune_old_backups(
                        target_dir, max(5, keep), pattern="pre_migration_*.db", protected=final_path
                    )
            except OSError as exc:
                logger.warning("Backup %s succeeded but pruning failed: %s", final_path.name, exc)

            logger.info("Created SQLite hot backup %s (%d bytes)", final_path.name, size_bytes)
            return {
                "filename": filename,
                "size_bytes": size_bytes,
                "integrity_ok": integrity_ok,
                "created_at": created_at,
            }

    def create_full_backup_archive(
        self,
        source_db_path: Optional[Path] = None,
        upload_dir: Optional[Path] = None,
        backup_dir: Optional[Path] = None,
        max_keep: Optional[int] = None,
    ) -> dict[str, Any]:
        """Bundle a verified SQLite hot backup, uploaded media/attachments, and SHA-256 manifest into a zip."""
        with self._lock:
            return self._create_full_backup_archive_unlocked(
                source_db_path=source_db_path,
                upload_dir=upload_dir,
                backup_dir=backup_dir,
                max_keep=max_keep,
            )

    def _create_full_backup_archive_unlocked(
        self,
        source_db_path: Optional[Path] = None,
        upload_dir: Optional[Path] = None,
        backup_dir: Optional[Path] = None,
        max_keep: Optional[int] = None,
    ) -> dict[str, Any]:
        src = source_db_path or settings.sqlite_db_path
        if src is None or not src.exists():
            raise BadRequestError("Full backup requires an existing file-backed SQLite database.")

        target_dir = backup_dir or settings.BACKUP_DIR
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            self._record_backup_failure(exc)
            raise
        uploads_root = upload_dir or settings.UPLOAD_DIR
        keep = max_keep if max_keep is not None else settings.BACKUP_RETENTION_COUNT

        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        suffix = uuid.uuid4().hex[:6]
        db_stage_path = target_dir / f".stage_inventory_{ts}_{suffix}.db"
        zip_filename = f"inventory_full_backup_{ts}_{suffix}.zip"
        zip_tmp_path = target_dir / f".{zip_filename}.tmp"
        zip_final_path = target_dir / zip_filename

        try:
            integrity_ok = self._write_verified_sqlite_snapshot(src, db_stage_path)
            if not integrity_ok:
                raise BadRequestError("Backup integrity check failed.")

            manifest_files: dict[str, str] = {}
            with zipfile.ZipFile(zip_tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                db_digest = _write_file_to_zip_with_sha256(
                    zf, db_stage_path, "inventory.db", zipfile.ZIP_DEFLATED
                )
                if db_digest is None:
                    raise BadRequestError("Staged backup database disappeared before archiving.")
                manifest_files["inventory.db"] = db_digest
                if uploads_root.exists():
                    for file_path in sorted(uploads_root.rglob("*")):
                        try:
                            if file_path.is_symlink() or not file_path.is_file():
                                continue
                        except FileNotFoundError:
                            continue
                        rel_parts = file_path.relative_to(uploads_root).parts
                        if any(part.startswith(".") for part in rel_parts):
                            continue
                        arcname = f"uploads/{'/'.join(rel_parts)}"
                        compress_type = (
                            zipfile.ZIP_STORED
                            if file_path.suffix.lower() in _PRECOMPRESSED_EXTS
                            else zipfile.ZIP_DEFLATED
                        )
                        digest = _write_file_to_zip_with_sha256(zf, file_path, arcname, compress_type)
                        if digest is None:
                            logger.debug("Skipped vanished upload during backup archive: %s", arcname)
                            continue
                        manifest_files[arcname] = digest

                manifest_payload = {
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "integrity_ok": True,
                    "files": manifest_files,
                }
                zf.writestr("manifest.json", json.dumps(manifest_payload, indent=2))

            with zipfile.ZipFile(zip_tmp_path, "r") as zf_check:
                bad_member = zf_check.testzip()
                if bad_member is not None:
                    raise BadRequestError(f"Backup archive CRC verification failed on '{bad_member}'.")

            os.replace(zip_tmp_path, zip_final_path)
        except Exception as exc:
            zip_tmp_path.unlink(missing_ok=True)
            self._record_backup_failure(exc)
            raise
        finally:
            db_stage_path.unlink(missing_ok=True)

        size_bytes = zip_final_path.stat().st_size
        created_at = datetime.now(timezone.utc).isoformat()
        self._record_backup_success(created_at)
        try:
            self._prune_old_backups(target_dir, keep, pattern="inventory_full_backup_*.zip", protected=zip_final_path)
            if keep > 0:
                self._prune_old_backups(
                    target_dir, max(5, keep), pattern="pre_migration_*.db", protected=zip_final_path
                )
        except OSError as exc:
            logger.warning("Full backup %s succeeded but pruning failed: %s", zip_final_path.name, exc)
        logger.info("Created full backup archive %s (%d bytes, %d files)", zip_final_path.name, size_bytes, len(manifest_files))
        return {
            "filename": zip_filename,
            "size_bytes": size_bytes,
            "integrity_ok": True,
            "created_at": created_at,
        }

    def list_backups(self, backup_dir: Optional[Path] = None) -> list[dict[str, Any]]:
        target_dir = backup_dir or settings.BACKUP_DIR
        if not target_dir.exists():
            return []

        candidates: list[Path] = []
        for path in target_dir.iterdir():
            if path.is_file() and _SAFE_BACKUP_NAME_RE.match(path.name):
                candidates.append(path)

        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        out: list[dict[str, Any]] = []
        for path in candidates:
            st = path.stat()
            out.append(
                {
                    "filename": path.name,
                    "size_bytes": int(st.st_size),
                    "created_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
                    "includes_uploads": path.suffix.lower() == ".zip",
                }
            )
        return out

    def resolve_backup_file(self, filename: str, backup_dir: Optional[Path] = None) -> Path:
        if not filename or not _SAFE_BACKUP_NAME_RE.match(filename):
            raise BadRequestError("Invalid backup filename.")
        target_dir = (backup_dir or settings.BACKUP_DIR).resolve()
        candidate = (target_dir / filename).resolve()
        if not candidate.is_relative_to(target_dir):
            raise BadRequestError("Invalid backup filename.")
        if not candidate.exists() or not candidate.is_file():
            raise NotFoundError("Backup archive not found.")
        return candidate

    @staticmethod
    def _latest_full_backup_mtime(target_dir: Path) -> Optional[float]:
        if not target_dir.exists():
            return None
        latest: Optional[float] = None
        for p in target_dir.glob("inventory_full_backup_*.zip"):
            try:
                if not p.is_file() or not _SAFE_BACKUP_NAME_RE.match(p.name):
                    continue
                mtime = p.stat().st_mtime
            except FileNotFoundError:
                continue
            if latest is None or mtime > latest:
                latest = mtime
        return latest

    def seconds_until_next_scheduled_backup(
        self,
        *,
        interval_hours: Optional[float] = None,
        backup_dir: Optional[Path] = None,
        now: Optional[float] = None,
    ) -> float:
        hours = float(interval_hours if interval_hours is not None else settings.AUTO_BACKUP_INTERVAL_HOURS)
        if hours <= 0:
            return 0.0
        interval_seconds = hours * 3600.0
        target_dir = backup_dir or settings.BACKUP_DIR
        with self._lock:
            latest_mtime = self._latest_full_backup_mtime(target_dir)
        if latest_mtime is None:
            return 0.0
        current_time = time.time() if now is None else float(now)
        elapsed = max(0.0, current_time - latest_mtime)
        return max(0.0, interval_seconds - elapsed)

    def maybe_create_scheduled_backup(
        self,
        *,
        interval_hours: Optional[float] = None,
        source_db_path: Optional[Path] = None,
        upload_dir: Optional[Path] = None,
        backup_dir: Optional[Path] = None,
        max_keep: Optional[int] = None,
    ) -> Optional[dict[str, Any]]:
        hours = float(interval_hours if interval_hours is not None else settings.AUTO_BACKUP_INTERVAL_HOURS)
        if hours <= 0:
            return None
        interval_seconds = hours * 3600.0
        target_dir = backup_dir or settings.BACKUP_DIR

        with self._lock:
            latest_mtime = self._latest_full_backup_mtime(target_dir)
            if latest_mtime is not None and (time.time() - latest_mtime) < interval_seconds:
                return None
            return self._create_full_backup_archive_unlocked(
                source_db_path=source_db_path,
                upload_dir=upload_dir,
                backup_dir=target_dir,
                max_keep=max_keep,
            )

    @staticmethod
    def _verify_sqlite_file(db_path: Path) -> bool:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=10.0)
            row = conn.execute("PRAGMA integrity_check;").fetchone()
            if not (row and row[0] == "ok"):
                return False
            fk_rows = conn.execute("PRAGMA foreign_key_check;").fetchall()
            if fk_rows:
                logger.warning("SQLite foreign_key_check failed on %s: %s", db_path.name, fk_rows[:3])
                return False
            return True
        except sqlite3.Error:
            return False
        finally:
            if conn is not None:
                conn.close()

    @staticmethod
    def _validate_zip_member_name(name: str) -> str:
        norm = name.replace("\\", "/")
        if not norm or norm.startswith("/") or ":" in norm.split("/")[0]:
            raise BadRequestError(f"Unsafe archive entry path: {name!r}")
        parts = [p for p in norm.split("/") if p]
        if any(p in (".", "..") for p in parts):
            raise BadRequestError(f"Unsafe archive entry path: {name!r}")
        return "/".join(parts)

    def restore_backup(
        self,
        archive_path: Path,
        target_data_dir: Path,
        target_db_path: Optional[Path] = None,
        *,
        verify_only: bool = False,
    ) -> dict[str, Any]:
        """Verify and optionally restore a .zip full backup archive or .db hot snapshot."""
        src = Path(archive_path).resolve()
        if not src.exists() or not src.is_file():
            raise NotFoundError(f"Backup archive not found: {src}")

        data_root = Path(target_data_dir).resolve()
        db_target = Path(target_db_path).resolve() if target_db_path else (data_root / "inventory.db")
        suffix = src.suffix.lower()
        if suffix not in (".zip", ".db"):
            raise BadRequestError("Backup archive must be a .zip or .db file.")

        if suffix == ".db":
            if not self._verify_sqlite_file(src):
                raise BadRequestError("SQLite backup integrity check failed.")
            if verify_only:
                return {
                    "archive": src.name,
                    "format": "db",
                    "verified": True,
                    "restored": False,
                    "files_verified": 1,
                    "uploads_restored": False,
                }
            db_target.parent.mkdir(parents=True, exist_ok=True)
            swap_id = uuid.uuid4().hex[:8]
            tmp_db = db_target.parent / f".restore_{swap_id}.db.tmp"
            db_prev = db_target.parent / f".inventory_prev_{swap_id}.db"
            sidecar_backups: list[tuple[Path, Path]] = []
            db_swapped = False
            had_prev_db = False
            try:
                shutil.copy2(src, tmp_db)
                if not self._verify_sqlite_file(tmp_db):
                    raise BadRequestError("Staged SQLite database failed integrity check.")
                if db_target.exists():
                    shutil.copy2(db_target, db_prev)
                    had_prev_db = True
                for sidecar in (Path(f"{db_target}-wal"), Path(f"{db_target}-shm"), Path(f"{db_target}-journal")):
                    if sidecar.exists():
                        sc_prev = db_target.parent / f".prev_{swap_id}_{sidecar.name}"
                        os.replace(sidecar, sc_prev)
                        sidecar_backups.append((sidecar, sc_prev))
                os.replace(tmp_db, db_target)
                db_swapped = True
                if not self._verify_sqlite_file(db_target):
                    raise BadRequestError("Restored SQLite database failed integrity check.")
            except Exception:
                tmp_db.unlink(missing_ok=True)
                if db_swapped and had_prev_db and db_prev.exists():
                    os.replace(db_prev, db_target)
                for orig_sc, sc_prev in sidecar_backups:
                    if sc_prev.exists():
                        os.replace(sc_prev, orig_sc)
                db_prev.unlink(missing_ok=True)
                raise
            else:
                db_prev.unlink(missing_ok=True)
                for _, sc_prev in sidecar_backups:
                    sc_prev.unlink(missing_ok=True)
            return {
                "archive": src.name,
                "format": "db",
                "verified": True,
                "restored": True,
                "files_verified": 1,
                "uploads_restored": False,
                "db_path": str(db_target),
            }

        # .zip full backup archive
        with tempfile.TemporaryDirectory(prefix="wims_restore_") as stage_str:
            stage_root = Path(stage_str).resolve()
            with zipfile.ZipFile(src, "r") as zf:
                bad_member = zf.testzip()
                if bad_member is not None:
                    raise BadRequestError(f"Backup archive CRC check failed on '{bad_member}'.")
                names = set(zf.namelist())
                if "manifest.json" not in names or "inventory.db" not in names:
                    raise BadRequestError("Backup archive is missing manifest.json or inventory.db.")
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                manifest_files = manifest.get("files")
                if not isinstance(manifest_files, dict) or "inventory.db" not in manifest_files:
                    raise BadRequestError("Backup manifest.json is invalid.")

                archive_file_names: set[str] = set()
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    mode = (info.external_attr >> 16) & 0o170000
                    if mode == 0o120000:
                        raise BadRequestError(f"Archive contains unsupported symlink entry: {info.filename!r}")
                    clean_name = self._validate_zip_member_name(info.filename)
                    archive_file_names.add(clean_name)
                    dest = (stage_root / clean_name).resolve()
                    if not dest.is_relative_to(stage_root):
                        raise BadRequestError(f"Unsafe archive extraction path: {info.filename!r}")
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as in_fh, dest.open("wb") as out_fh:
                        shutil.copyfileobj(in_fh, out_fh)

            declared_names = {self._validate_zip_member_name(k) for k in manifest_files}
            extra_files = archive_file_names - {"manifest.json"} - declared_names
            if extra_files:
                sample = sorted(extra_files)[0]
                raise BadRequestError(f"Archive contains file not declared in manifest.json: {sample!r}")

            verified_count = 0
            for rel_name, expected_sha in manifest_files.items():
                clean_name = self._validate_zip_member_name(rel_name)
                extracted = (stage_root / clean_name).resolve()
                if not extracted.is_relative_to(stage_root) or not extracted.is_file():
                    raise BadRequestError(f"Manifest entry missing from archive: {rel_name}")
                actual_sha = _sha256_file(extracted)
                if actual_sha.lower() != str(expected_sha).lower():
                    raise BadRequestError(f"SHA-256 mismatch for '{rel_name}'.")
                verified_count += 1

            staged_db = stage_root / "inventory.db"
            if not self._verify_sqlite_file(staged_db):
                raise BadRequestError("Archived inventory.db failed integrity or foreign-key check.")

            staged_uploads = stage_root / "uploads"
            has_uploads = staged_uploads.is_dir()

            if verify_only:
                return {
                    "archive": src.name,
                    "format": "zip",
                    "verified": True,
                    "restored": False,
                    "files_verified": verified_count,
                    "uploads_restored": False,
                    "has_uploads": has_uploads,
                }

            db_target.parent.mkdir(parents=True, exist_ok=True)
            data_root.mkdir(parents=True, exist_ok=True)
            swap_id = uuid.uuid4().hex[:8]
            tmp_db = db_target.parent / f".restore_{swap_id}.db.tmp"
            db_prev = db_target.parent / f".inventory_prev_{swap_id}.db"
            uploads_target = data_root / "uploads"
            uploads_stage_new = data_root / f".uploads_restore_{swap_id}"
            uploads_prev = data_root / f".uploads_prev_{swap_id}"
            db_swapped = False
            uploads_swapped = False
            had_prev_db = False
            sidecar_backups: list[tuple[Path, Path]] = []

            try:
                shutil.copy2(staged_db, tmp_db)
                if not self._verify_sqlite_file(tmp_db):
                    raise BadRequestError("Staged SQLite database failed integrity or foreign-key check.")

                if has_uploads:
                    shutil.copytree(staged_uploads, uploads_stage_new)
                else:
                    uploads_stage_new.mkdir(parents=True, exist_ok=True)
                for sub in ("originals", "thumbnails", "attachments"):
                    (uploads_stage_new / sub).mkdir(parents=True, exist_ok=True)

                if db_target.exists():
                    shutil.copy2(db_target, db_prev)
                    had_prev_db = True

                for sidecar in (Path(f"{db_target}-wal"), Path(f"{db_target}-shm"), Path(f"{db_target}-journal")):
                    if sidecar.exists():
                        sc_prev = db_target.parent / f".prev_{swap_id}_{sidecar.name}"
                        os.replace(sidecar, sc_prev)
                        sidecar_backups.append((sidecar, sc_prev))

                os.replace(tmp_db, db_target)
                db_swapped = True

                if uploads_target.exists():
                    os.replace(uploads_target, uploads_prev)
                os.replace(uploads_stage_new, uploads_target)
                uploads_swapped = True

                if not self._verify_sqlite_file(db_target):
                    raise BadRequestError("Restored SQLite database failed integrity or foreign-key check.")
            except Exception:
                tmp_db.unlink(missing_ok=True)
                if uploads_stage_new.exists():
                    shutil.rmtree(uploads_stage_new, ignore_errors=True)
                if uploads_prev.exists() and (not uploads_target.exists() or uploads_swapped):
                    if uploads_swapped and uploads_target.exists():
                        shutil.rmtree(uploads_target, ignore_errors=True)
                    os.replace(uploads_prev, uploads_target)
                if db_swapped and had_prev_db and db_prev.exists():
                    os.replace(db_prev, db_target)
                for orig_sc, sc_prev in sidecar_backups:
                    if sc_prev.exists():
                        os.replace(sc_prev, orig_sc)
                db_prev.unlink(missing_ok=True)
                raise
            else:
                if uploads_prev.exists():
                    shutil.rmtree(uploads_prev, ignore_errors=True)
                db_prev.unlink(missing_ok=True)
                for _, sc_prev in sidecar_backups:
                    sc_prev.unlink(missing_ok=True)

            return {
                "archive": src.name,
                "format": "zip",
                "verified": True,
                "restored": True,
                "files_verified": verified_count,
                "uploads_restored": True,
                "has_uploads": has_uploads,
                "db_path": str(db_target),
                "uploads_path": str(uploads_target),
            }

    @staticmethod
    def _prune_old_backups(
        backup_dir: Path,
        max_keep: int,
        pattern: str = "inventory_backup_*.db",
        *,
        protected: Optional[Path] = None,
    ) -> None:
        if max_keep <= 0:
            return

        pre_mig_re = re.compile(r"^pre_migration_v(\d+)_to_v(\d+)_([0-9TZ]+)\.db$")
        protected_resolved: Optional[Path] = None
        if protected is not None:
            try:
                protected_resolved = protected.resolve()
            except OSError:
                protected_resolved = protected

        def _sort_key(p: Path) -> tuple[int, int, int, str]:
            try:
                mtime_ns = p.stat().st_mtime_ns
            except OSError:
                mtime_ns = 0
            m = pre_mig_re.match(p.name)
            if m:
                return (mtime_ns, int(m.group(2)), int(m.group(1)), m.group(3))
            return (mtime_ns, 0, 0, p.name)

        backups = sorted(
            (p for p in backup_dir.glob(pattern) if p.is_file()),
            key=_sort_key,
            reverse=True,
        )
        kept = 0
        for candidate in backups:
            is_protected = False
            if protected_resolved is not None:
                try:
                    is_protected = candidate.resolve() == protected_resolved
                except OSError:
                    is_protected = candidate.name == protected_resolved.name
            if is_protected or kept < max_keep:
                kept += 1
                continue
            try:
                candidate.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("Failed to prune stale backup %s: %s", candidate.name, exc)


backup_service = BackupService()
