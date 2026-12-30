from contextlib import suppress
import errno
import io
import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Optional
import uuid
import zipfile
from fastapi import UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.exceptions import AppError, BadRequestError, NotFoundError, PayloadTooLargeError
from app.core.logging_config import logger
from app.models.item import Item
from app.models.location import Location
from app.repositories.item_repository import item_repository

ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
ALLOWED_PIL_FORMATS = {"JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF"}
ALLOWED_DOC_EXTENSIONS = {
    ".pdf", ".svg", ".csv", ".txt", ".md", ".json", ".xlsx", ".xls", ".doc", ".docx", ".zip"
}
READ_CHUNK_SIZE = 64 * 1024
MAX_ZIP_ENTRIES = 1000
MAX_ZIP_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
_OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ZIP_MAGICS = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")


def _raise_if_enospc(exc: BaseException) -> None:
    if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
        logger.error("Disk full while writing upload asset: %s", exc)
        raise AppError(
            "Server storage is full. Free disk space and try again.",
            status_code=507,
            error_code="insufficient_storage",
        ) from exc


class PhotoService:
    _UPLOADS_BYTES_CACHE_TTL_SECONDS = 30.0

    def __init__(self) -> None:
        self._cleanup_lock = threading.Lock()
        self._inflight_refs: dict[str, int] = {}
        self._uploads_bytes_lock = threading.Lock()
        self._uploads_bytes_cache: Optional[tuple[Path, tuple[int, int, int, int], int, float]] = None
        Image.MAX_IMAGE_PIXELS = settings.MAX_IMAGE_PIXELS
        settings.init_directories()

    def register_pending_reference(self, db: Session, photo_url: Optional[str]) -> None:
        """Mark a photo as referenced by an uncommitted transaction so concurrent cleanup keeps the file."""
        if not photo_url or not photo_url.startswith("/uploads/"):
            return
        mine: set[str] = db.info.setdefault("pending_refs", set())
        if photo_url in mine:
            return
        mine.add(photo_url)
        with self._cleanup_lock:
            self._inflight_refs[photo_url] = self._inflight_refs.get(photo_url, 0) + 1

    def release_pending_references(self, db: Session) -> None:
        mine = db.info.pop("pending_refs", None)
        if not mine:
            return
        with self._cleanup_lock:
            for url in mine:
                left = self._inflight_refs.get(url, 0) - 1
                if left > 0:
                    self._inflight_refs[url] = left
                else:
                    self._inflight_refs.pop(url, None)

    @staticmethod
    def _upload_dir_mtime_sig(upload_root: Path) -> tuple[int, int, int, int]:
        sig: list[int] = []
        for path in (upload_root, settings.ORIGINALS_DIR, settings.THUMBNAILS_DIR, settings.ATTACHMENTS_DIR):
            try:
                sig.append(path.stat().st_mtime_ns)
            except OSError:
                sig.append(0)
        return (sig[0], sig[1], sig[2], sig[3])

    def invalidate_uploads_bytes_cache(self) -> None:
        with self._uploads_bytes_lock:
            self._uploads_bytes_cache = None

    def _current_uploads_bytes(self) -> int:
        upload_root = settings.UPLOAD_DIR
        if not upload_root.exists():
            return 0
        sig = self._upload_dir_mtime_sig(upload_root)
        now = time.monotonic()
        with self._uploads_bytes_lock:
            cached = self._uploads_bytes_cache
            if cached is not None and cached[0] == upload_root and cached[1] == sig and now < cached[3]:
                return cached[2]

        total = 0
        for p in upload_root.rglob("*"):
            if p.is_file() and not p.name.startswith("."):
                with suppress(OSError):
                    total += p.stat().st_size

        with self._uploads_bytes_lock:
            self._uploads_bytes_cache = (upload_root, sig, total, time.monotonic() + self._UPLOADS_BYTES_CACHE_TTL_SECONDS)
        return total

    def _enforce_upload_quota(self, incoming_bytes: int) -> None:
        cap_mb = int(getattr(settings, "MAX_TOTAL_UPLOADS_MB", 0) or 0)
        if cap_mb <= 0:
            return
        max_total = cap_mb * 1024 * 1024
        if self._current_uploads_bytes() + max(0, int(incoming_bytes)) > max_total:
            raise PayloadTooLargeError("Storage upload quota exceeded.")

    def _read_upload_bounded(self, file: UploadFile) -> bytes:
        max_bytes = int(settings.MAX_IMAGE_UPLOAD_SIZE_MB) * 1024 * 1024
        chunks: list[bytes] = []
        total = 0
        file.file.seek(0)
        while True:
            chunk = file.file.read(READ_CHUNK_SIZE)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise PayloadTooLargeError(
                    f"Image upload exceeds maximum allowed size of {settings.MAX_IMAGE_UPLOAD_SIZE_MB} MB."
                )
            chunks.append(chunk)
        if total == 0:
            raise BadRequestError("Uploaded image file is empty.")
        return b"".join(chunks)

    def resolve_safe_upload_path(self, photo_url: str) -> Path:
        if not photo_url or not photo_url.startswith("/uploads/"):
            raise BadRequestError("Invalid upload path prefix.")
        if ".." in photo_url or "\\" in photo_url or "\x00" in photo_url:
            raise BadRequestError("Path traversal sequence detected in upload path.")

        rel_part = photo_url[len("/uploads/"):].lstrip("/")
        upload_root = settings.UPLOAD_DIR.resolve()
        candidate = (upload_root / rel_part).resolve()
        if not candidate.is_relative_to(upload_root):
            raise BadRequestError("Resolved path escapes upload root directory.")
        return candidate

    def process_and_save(
        self,
        file: UploadFile,
        max_dimension: Optional[int] = None,
        jpeg_quality: int = 82,
    ) -> dict[str, Any]:
        settings.ORIGINALS_DIR.mkdir(parents=True, exist_ok=True)
        settings.THUMBNAILS_DIR.mkdir(parents=True, exist_ok=True)
        filename = file.filename or ""
        ext = Path(filename).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            raise BadRequestError(
                f"Unsupported file extension '{ext}'. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
            )

        raw_bytes = self._read_upload_bounded(file)
        self._enforce_upload_quota(len(raw_bytes))

        try:
            with Image.open(io.BytesIO(raw_bytes)) as verify_img:
                fmt = (verify_img.format or "").upper()
                if fmt not in ALLOWED_PIL_FORMATS:
                    raise BadRequestError(f"Unsupported or disguised image content format '{fmt or 'unknown'}'.")
                if verify_img.width * verify_img.height > settings.MAX_IMAGE_PIXELS:
                    raise BadRequestError("Image dimensions exceed maximum allowed pixel count.")
                verify_img.verify()
        except BadRequestError:
            raise
        except Exception as exc:
            logger.warning("Failed to validate uploaded image content: %s", exc)
            raise BadRequestError("Uploaded file is not a valid or readable image.") from exc

        unique_id = uuid.uuid4().hex
        save_ext = ".png" if ext in (".tif", ".tiff") else ext
        orig_filename = f"{unique_id}{save_ext}"
        thumb_filename = f"{unique_id}_thumb.webp"

        orig_path = settings.ORIGINALS_DIR / orig_filename
        thumb_path = settings.THUMBNAILS_DIR / thumb_filename
        tmp_orig = settings.ORIGINALS_DIR / f".{orig_filename}.tmp"
        tmp_thumb = settings.THUMBNAILS_DIR / f".{thumb_filename}.tmp"

        pil_save_format = {
            ".jpg": "JPEG",
            ".jpeg": "JPEG",
            ".png": "PNG",
            ".webp": "WEBP",
            ".gif": "GIF",
            ".bmp": "BMP",
            ".tif": "PNG",
            ".tiff": "PNG",
        }[ext]

        try:
            with Image.open(io.BytesIO(raw_bytes)) as opened:
                transposed = ImageOps.exif_transpose(opened)
                max_dim = int(max_dimension) if max_dimension and max_dimension > 0 else settings.MAX_IMAGE_DIMENSION
                clamped_quality = max(50, min(95, int(jpeg_quality)))

                save_image = transposed.copy()
                if save_image.width > max_dim or save_image.height > max_dim:
                    save_image.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

                if pil_save_format == "JPEG" and save_image.mode not in ("RGB", "L"):
                    save_image = save_image.convert("RGB")

                save_kwargs: dict[str, Any] = {}
                if pil_save_format == "JPEG":
                    save_kwargs = {"quality": clamped_quality, "optimize": True}
                elif pil_save_format == "WEBP":
                    save_kwargs = {"quality": clamped_quality}

                save_image.save(tmp_orig, format=pil_save_format, **save_kwargs)

                thumb_img = save_image.copy()
                if thumb_img.mode not in ("RGB", "L"):
                    thumb_img = thumb_img.convert("RGB")
                thumb_img.thumbnail(
                    (settings.THUMBNAIL_MAX_DIMENSION, settings.THUMBNAIL_MAX_DIMENSION),
                    Image.Resampling.LANCZOS,
                )
                thumb_img.save(tmp_thumb, format="WEBP", quality=82)

            os.replace(tmp_orig, orig_path)
            os.replace(tmp_thumb, thumb_path)
            self.invalidate_uploads_bytes_cache()
        except OSError as exc:
            tmp_orig.unlink(missing_ok=True)
            tmp_thumb.unlink(missing_ok=True)
            orig_path.unlink(missing_ok=True)
            thumb_path.unlink(missing_ok=True)
            _raise_if_enospc(exc)
            logger.warning("Failed to process uploaded image: %s", exc)
            raise BadRequestError("Failed to process image file.") from exc
        except Exception as exc:
            tmp_orig.unlink(missing_ok=True)
            tmp_thumb.unlink(missing_ok=True)
            orig_path.unlink(missing_ok=True)
            thumb_path.unlink(missing_ok=True)
            logger.warning("Failed to process uploaded image: %s", exc)
            raise BadRequestError("Failed to process image file.") from exc

        return {
            "original_path": f"/uploads/originals/{orig_filename}",
            "thumbnail_path": f"/uploads/thumbnails/{thumb_filename}",
            "filename": orig_filename,
        }

    def save_pil_image(
        self,
        image: Image.Image,
        *,
        ext: str = ".jpg",
        max_dimension: Optional[int] = None,
        jpeg_quality: int = 92,
        prefix: str = "",
    ) -> dict[str, Any]:
        """Atomically save a PIL image to originals + WebP thumbnail and return path + dimension metadata."""
        if image is None or image.width < 1 or image.height < 1:
            raise BadRequestError("Cannot save empty image.")
        norm_ext = ext.lower()
        if norm_ext not in (".jpg", ".jpeg", ".png", ".webp"):
            norm_ext = ".jpg"
        pil_format = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP"}[norm_ext]

        settings.ORIGINALS_DIR.mkdir(parents=True, exist_ok=True)
        settings.THUMBNAILS_DIR.mkdir(parents=True, exist_ok=True)
        unique_id = uuid.uuid4().hex
        safe_prefix = re.sub(r"[^a-zA-Z0-9_\-]", "", prefix or "")[:24]
        orig_filename = f"{safe_prefix}{unique_id}{norm_ext}"
        thumb_filename = f"{safe_prefix}{unique_id}_thumb.webp"

        orig_path = settings.ORIGINALS_DIR / orig_filename
        thumb_path = settings.THUMBNAILS_DIR / thumb_filename
        tmp_orig = settings.ORIGINALS_DIR / f".{orig_filename}.tmp"
        tmp_thumb = settings.THUMBNAILS_DIR / f".{thumb_filename}.tmp"

        try:
            save_image = ImageOps.exif_transpose(image).copy()
            if max_dimension and max_dimension > 0:
                max_dim = int(max_dimension)
                if save_image.width > max_dim or save_image.height > max_dim:
                    save_image.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

            if pil_format == "JPEG" and save_image.mode not in ("RGB", "L"):
                save_image = save_image.convert("RGB")
            elif pil_format == "PNG" and save_image.mode not in ("RGB", "RGBA", "L"):
                save_image = save_image.convert("RGB")

            save_kwargs: dict[str, Any] = {}
            clamped_quality = max(50, min(98, int(jpeg_quality)))
            if pil_format == "JPEG":
                save_kwargs = {"quality": clamped_quality, "optimize": True}
            elif pil_format == "WEBP":
                save_kwargs = {"quality": clamped_quality}

            save_image.save(tmp_orig, format=pil_format, **save_kwargs)

            thumb_img = save_image.copy()
            if thumb_img.mode not in ("RGB", "L"):
                thumb_img = thumb_img.convert("RGB")
            thumb_img.thumbnail(
                (settings.THUMBNAIL_MAX_DIMENSION, settings.THUMBNAIL_MAX_DIMENSION),
                Image.Resampling.LANCZOS,
            )
            thumb_img.save(tmp_thumb, format="WEBP", quality=82)
            self._enforce_upload_quota(tmp_orig.stat().st_size + tmp_thumb.stat().st_size)

            os.replace(tmp_orig, orig_path)
            os.replace(tmp_thumb, thumb_path)
            self.invalidate_uploads_bytes_cache()
            out_w, out_h = save_image.size
        except PayloadTooLargeError:
            tmp_orig.unlink(missing_ok=True)
            tmp_thumb.unlink(missing_ok=True)
            orig_path.unlink(missing_ok=True)
            thumb_path.unlink(missing_ok=True)
            raise
        except Exception as exc:
            tmp_orig.unlink(missing_ok=True)
            tmp_thumb.unlink(missing_ok=True)
            orig_path.unlink(missing_ok=True)
            thumb_path.unlink(missing_ok=True)
            _raise_if_enospc(exc)
            raise BadRequestError(f"Failed to save processed image: {exc}") from exc

        return {
            "original_path": f"/uploads/originals/{orig_filename}",
            "thumbnail_path": f"/uploads/thumbnails/{thumb_filename}",
            "filename": orig_filename,
            "width": out_w,
            "height": out_h,
        }

    def save_attachment_bytes(
        self,
        raw: bytes,
        filename: str,
        content_type: str = "application/pdf",
        attachment_type: str = "pdf",
        ext: str = ".pdf",
    ) -> dict[str, Any]:
        """Atomically save generated attachment bytes to ATTACHMENTS_DIR and return metadata."""
        if not raw:
            raise BadRequestError("Generated attachment payload is empty.")
        self._enforce_upload_quota(len(raw))
        clean_ext = ext.lower() if ext.startswith(".") else f".{ext.lower()}"
        settings.ATTACHMENTS_DIR.mkdir(parents=True, exist_ok=True)
        file_id = uuid.uuid4().hex
        stored_name = f"{file_id}{clean_ext}"
        target_path = (settings.ATTACHMENTS_DIR / stored_name).resolve()
        tmp_path = (settings.ATTACHMENTS_DIR / f".{stored_name}.tmp").resolve()
        if not target_path.is_relative_to(settings.ATTACHMENTS_DIR.resolve()):
            raise BadRequestError("Invalid attachment filename.")

        safe_filename = re.sub(r"[^A-Za-z0-9._\- ]+", "_", (filename or "Document").strip()).strip(" ._") or "Document"
        if not safe_filename.lower().endswith(clean_ext):
            safe_filename = f"{safe_filename[:240]}{clean_ext}"

        try:
            tmp_path.write_bytes(raw)
            os.replace(tmp_path, target_path)
            self.invalidate_uploads_bytes_cache()
        except Exception as exc:
            tmp_path.unlink(missing_ok=True)
            target_path.unlink(missing_ok=True)
            _raise_if_enospc(exc)
            raise BadRequestError(f"Failed to save generated attachment: {exc}") from exc

        return {
            "file_path": f"/uploads/attachments/{stored_name}",
            "thumbnail_path": None,
            "filename": safe_filename[:255],
            "content_type": content_type,
            "attachment_type": attachment_type,
            "size_bytes": len(raw),
        }

    def _crop_from_image(self, img: Image.Image, bbox: list[float], coord_mode: str = "auto") -> Optional[str]:
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            return None
        try:
            coords = [float(c) for c in bbox]
        except (TypeError, ValueError):
            return None

        w, h = img.size
        if w < 16 or h < 16:
            return None

        x1, y1, x2, y2 = coords
        if coord_mode == "pixels":
            pass
        elif coord_mode == "norm_1" or (coord_mode == "auto" and max(coords) <= 1.0):
            x1, y1, x2, y2 = x1 * w, y1 * h, x2 * w, y2 * h
        elif coord_mode == "norm_1000" or (coord_mode == "auto" and max(coords) <= 1000.0):
            x1, y1, x2, y2 = (x1 / 1000.0) * w, (y1 / 1000.0) * h, (x2 / 1000.0) * w, (y2 / 1000.0) * h

        left, right = min(x1, x2), max(x1, x2)
        top, bottom = min(y1, y2), max(y1, y2)
        if (right - left) < 12 or (bottom - top) < 12:
            return None

        pad_x = max(8.0, (right - left) * 0.06)
        pad_y = max(8.0, (bottom - top) * 0.06)
        box = (
            max(0, int(round(left - pad_x))),
            max(0, int(round(top - pad_y))),
            min(w, int(round(right + pad_x))),
            min(h, int(round(bottom + pad_y))),
        )
        if box[2] - box[0] < 12 or box[3] - box[1] < 12:
            return None

        cropped = img.crop(box)
        return self.save_pil_crop(cropped)

    def save_pil_crop(self, cropped: Image.Image) -> Optional[str]:
        """Atomically save a PIL image crop as an ai_crop JPEG + WebP thumbnail."""
        if cropped is None or cropped.width < 12 or cropped.height < 12:
            return None
        if cropped.mode in ("RGBA", "P", "LA"):
            cropped = cropped.convert("RGB")
        elif cropped.mode not in ("RGB", "L"):
            cropped = cropped.convert("RGB")

        settings.ORIGINALS_DIR.mkdir(parents=True, exist_ok=True)
        settings.THUMBNAILS_DIR.mkdir(parents=True, exist_ok=True)
        unique_id = uuid.uuid4().hex
        # "_crop_" marks AI crops so they can later be replaced by a real product photo.
        orig_filename = f"ai_crop_{unique_id}.jpg"
        thumb_filename = f"ai_crop_{unique_id}_thumb.webp"
        orig_path = settings.ORIGINALS_DIR / orig_filename
        thumb_path = settings.THUMBNAILS_DIR / thumb_filename
        tmp_orig = settings.ORIGINALS_DIR / f".{orig_filename}.tmp"
        tmp_thumb = settings.THUMBNAILS_DIR / f".{thumb_filename}.tmp"

        try:
            cropped.save(tmp_orig, format="JPEG", quality=85, optimize=True)
            thumb_img = cropped.copy()
            thumb_img.thumbnail(
                (settings.THUMBNAIL_MAX_DIMENSION, settings.THUMBNAIL_MAX_DIMENSION),
                Image.Resampling.LANCZOS,
            )
            thumb_img.save(tmp_thumb, format="WEBP", quality=82)
            self._enforce_upload_quota(tmp_orig.stat().st_size + tmp_thumb.stat().st_size)
            os.replace(tmp_orig, orig_path)
            os.replace(tmp_thumb, thumb_path)
            self.invalidate_uploads_bytes_cache()
        except PayloadTooLargeError:
            tmp_orig.unlink(missing_ok=True)
            tmp_thumb.unlink(missing_ok=True)
            orig_path.unlink(missing_ok=True)
            thumb_path.unlink(missing_ok=True)
            raise
        except Exception:
            tmp_orig.unlink(missing_ok=True)
            tmp_thumb.unlink(missing_ok=True)
            orig_path.unlink(missing_ok=True)
            thumb_path.unlink(missing_ok=True)
            return None

        return f"/uploads/originals/{orig_filename}"

    def crop_and_save(self, source_path: Path, bbox: list[float], coord_mode: str = "auto") -> Optional[str]:
        """Crop a [x1, y1, x2, y2] region (0-1, 0-1000, or pixels) from source_path and save it."""
        if not source_path or not source_path.exists():
            return None
        try:
            with Image.open(source_path) as opened:
                img = ImageOps.exif_transpose(opened)
                return self._crop_from_image(img, bbox, coord_mode=coord_mode)
        except Exception as exc:
            logger.warning("Failed to crop bounding box from %s: %s", source_path, exc)
            return None

    def crop_many_and_save(
        self,
        source_path: Path,
        bboxes: list[Optional[list[float]]],
        coord_mode: str = "auto",
    ) -> list[Optional[str]]:
        """Open and orient source_path once, then crop all bounding boxes in memory."""
        if not source_path or not source_path.exists() or not bboxes:
            return [None for _ in bboxes]
        try:
            with Image.open(source_path) as opened:
                img = ImageOps.exif_transpose(opened)
                return [
                    self._crop_from_image(img, bbox, coord_mode=coord_mode) if bbox is not None else None
                    for bbox in bboxes
                ]
        except Exception as exc:
            logger.warning("Failed to batch-crop bounding boxes from %s: %s", source_path, exc)
            return [None for _ in bboxes]

    def delete_upload_url(self, file_url: Optional[str]) -> bool:
        if not file_url or not file_url.startswith("/uploads/"):
            return False
        try:
            resolved = self.resolve_safe_upload_path(file_url)
        except BadRequestError:
            return False

        removed = False
        if resolved.exists() and resolved.is_file():
            resolved.unlink(missing_ok=True)
            removed = True

        if file_url.startswith("/uploads/originals/"):
            thumb_candidate = (settings.THUMBNAILS_DIR / f"{resolved.stem}_thumb.webp").resolve()
            if thumb_candidate.is_relative_to(settings.UPLOAD_DIR.resolve()) and thumb_candidate.exists():
                thumb_candidate.unlink(missing_ok=True)
                removed = True
        if removed:
            self.invalidate_uploads_bytes_cache()
        return removed

    def cleanup_unreferenced_photo(self, db: Session, photo_url: Optional[str]) -> bool:
        if not photo_url or not photo_url.startswith("/uploads/"):
            return False

        with self._cleanup_lock:
            if self._inflight_refs.get(photo_url, 0) > 0:
                return False
            if item_repository.count_photo_references(db, photo_url) > 0:
                return False
            removed = self.delete_upload_url(photo_url)

        if removed:
            logger.info("Cleaned up unreferenced photo asset: %s", Path(photo_url).name)
        return removed

    def schedule_photo_cleanup(self, db: Session, photo_url: Optional[str]) -> None:
        if photo_url and photo_url.startswith("/uploads/"):
            db.info.setdefault("pending_photo_cleanups", set()).add(photo_url)

    def schedule_attachment_cleanup(
        self,
        db: Session,
        file_path: Optional[str],
        thumbnail_path: Optional[str] = None,
    ) -> None:
        if not file_path or not file_path.startswith("/uploads/"):
            return
        self.schedule_photo_cleanup(db, file_path)
        if (
            thumbnail_path
            and thumbnail_path.startswith("/uploads/")
            and not file_path.startswith("/uploads/originals/")
        ):
            self.schedule_photo_cleanup(db, thumbnail_path)

    def schedule_rollback_cleanup(self, db: Session, *file_urls: Optional[str]) -> None:
        rollback_files = db.info.setdefault("rollback_file_deletes", set())
        for url in file_urls:
            if url and url.startswith("/uploads/"):
                rollback_files.add(url)

    @staticmethod
    def _validate_document_bytes(ext: str, raw: bytes) -> None:
        if ext == ".pdf":
            if not raw.startswith(b"%PDF-"):
                raise BadRequestError("Uploaded file is not a valid PDF document.")
            return

        if ext in {".zip", ".docx", ".xlsx"}:
            if not any(raw.startswith(sig) for sig in _ZIP_MAGICS):
                raise BadRequestError(f"Uploaded file is not a valid {ext.upper().lstrip('.')} archive.")
            try:
                with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                    infos = zf.infolist()
                    if len(infos) > MAX_ZIP_ENTRIES:
                        raise BadRequestError("Archive contains too many entries.")
                    if sum(info.file_size for info in infos) > MAX_ZIP_UNCOMPRESSED_BYTES:
                        raise BadRequestError("Archive uncompressed size exceeds allowed limit.")
            except BadRequestError:
                raise
            except (zipfile.BadZipFile, OSError) as exc:
                raise BadRequestError(f"Corrupted or invalid {ext.upper().lstrip('.')} archive.") from exc
            return

        if ext in {".doc", ".xls"}:
            if not raw.startswith(_OLE2_MAGIC):
                raise BadRequestError(f"Uploaded file is not a valid {ext.upper().lstrip('.')} document.")
            return

        if ext in {".json", ".svg", ".txt", ".md", ".csv"}:
            if b"\x00" in raw:
                raise BadRequestError("Text attachment contains invalid binary null bytes.")
            try:
                decoded = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise BadRequestError("Text attachment must be valid UTF-8.") from exc
            if ext == ".json":
                try:
                    json.loads(decoded)
                except json.JSONDecodeError as exc:
                    raise BadRequestError("Uploaded JSON file is not valid JSON.") from exc
            elif ext == ".svg":
                if "<svg" not in decoded.lower():
                    raise BadRequestError("Uploaded SVG file does not contain an <svg> element.")

    def process_and_save_attachment(self, file: UploadFile) -> dict[str, Any]:
        if not file or not file.filename:
            raise BadRequestError("No file provided.")

        original_name = Path(file.filename).name
        ext = Path(original_name).suffix.lower()
        if ext in ALLOWED_EXTENSIONS:
            saved = self.process_and_save(file)
            saved_disk_path = settings.ORIGINALS_DIR / saved["filename"]
            size_bytes = saved_disk_path.stat().st_size if saved_disk_path.exists() else 0
            return {
                "file_path": saved["original_path"],
                "thumbnail_path": saved["thumbnail_path"],
                "filename": original_name[:255],
                "content_type": file.content_type or "image/jpeg",
                "attachment_type": "image",
                "size_bytes": size_bytes,
            }

        if ext not in ALLOWED_DOC_EXTENSIONS:
            raise BadRequestError(
                f"Unsupported file type '{ext}'. Allowed: images, PDF, SVG, CSV, TXT, MD, JSON, Office docs, ZIP."
            )

        raw = self._read_upload_bounded(file)
        if not raw:
            raise BadRequestError("Uploaded file is empty.")
        self._enforce_upload_quota(len(raw))
        self._validate_document_bytes(ext, raw)

        settings.ATTACHMENTS_DIR.mkdir(parents=True, exist_ok=True)
        file_id = uuid.uuid4().hex
        stored_name = f"{file_id}{ext}"
        target_path = (settings.ATTACHMENTS_DIR / stored_name).resolve()
        tmp_path = (settings.ATTACHMENTS_DIR / f".{stored_name}.tmp").resolve()
        if not target_path.is_relative_to(settings.ATTACHMENTS_DIR.resolve()):
            raise BadRequestError("Invalid attachment filename.")

        try:
            tmp_path.write_bytes(raw)
            os.replace(tmp_path, target_path)
            self.invalidate_uploads_bytes_cache()
        except Exception as exc:
            tmp_path.unlink(missing_ok=True)
            target_path.unlink(missing_ok=True)
            _raise_if_enospc(exc)
            logger.warning("Failed to save uploaded attachment: %s", exc)
            raise BadRequestError("Failed to save uploaded attachment.") from exc
        attachment_type = "pdf" if ext == ".pdf" else ("chart" if ext in {".svg", ".csv"} else "document")
        return {
            "file_path": f"/uploads/attachments/{stored_name}",
            "thumbnail_path": None,
            "filename": original_name[:255],
            "content_type": file.content_type or "application/octet-stream",
            "attachment_type": attachment_type,
            "size_bytes": len(raw),
        }

    def convert_photos_to_pdf_attachment(
        self,
        photo_paths: list[str],
        filename: str,
        max_dimension: int = 1400,
    ) -> dict[str, Any]:
        if not photo_paths:
            raise BadRequestError("Select at least one photo to convert to PDF.")

        pages: list[Image.Image] = []
        try:
            for photo_url in photo_paths:
                disk_path = self.resolve_safe_upload_path(photo_url)
                if not disk_path.exists() or not disk_path.is_file():
                    raise NotFoundError(f"Photo not found: {photo_url}")
                try:
                    with Image.open(disk_path) as src_im:
                        transposed = ImageOps.exif_transpose(src_im)
                        rgb = transposed.convert("RGB")
                        if rgb.width > max_dimension or rgb.height > max_dimension:
                            rgb.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)
                        pages.append(rgb)
                except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as exc:
                    raise BadRequestError(f"Could not read image for PDF conversion: {Path(photo_url).name}") from exc

            settings.ATTACHMENTS_DIR.mkdir(parents=True, exist_ok=True)
            file_id = uuid.uuid4().hex
            stored_name = f"{file_id}.pdf"
            target_path = (settings.ATTACHMENTS_DIR / stored_name).resolve()
            tmp_path = (settings.ATTACHMENTS_DIR / f".{stored_name}.tmp").resolve()
            if not target_path.is_relative_to(settings.ATTACHMENTS_DIR.resolve()):
                raise BadRequestError("Invalid attachment filename.")

            try:
                pages[0].save(
                    tmp_path,
                    format="PDF",
                    resolution=150.0,
                    save_all=True,
                    append_images=pages[1:],
                    quality=75,
                    optimize=True,
                )
                self._enforce_upload_quota(tmp_path.stat().st_size)
                os.replace(tmp_path, target_path)
                self.invalidate_uploads_bytes_cache()
            except PayloadTooLargeError:
                tmp_path.unlink(missing_ok=True)
                target_path.unlink(missing_ok=True)
                raise
            except Exception as exc:
                tmp_path.unlink(missing_ok=True)
                target_path.unlink(missing_ok=True)
                _raise_if_enospc(exc)
                logger.warning("Failed to generate PDF from photos: %s", exc)
                raise BadRequestError("Failed to generate PDF.") from exc
        finally:
            for im in pages:
                with suppress(Exception):
                    im.close()

        safe_filename = re.sub(r"[^A-Za-z0-9._\- ]+", "_", (filename or "Document").strip()).strip(" ._") or "Document"
        if not safe_filename.lower().endswith(".pdf"):
            safe_filename = f"{safe_filename[:240]}.pdf"
        size_bytes = target_path.stat().st_size if target_path.exists() else 0
        return {
            "file_path": f"/uploads/attachments/{stored_name}",
            "thumbnail_path": None,
            "filename": safe_filename[:255],
            "content_type": "application/pdf",
            "attachment_type": "pdf",
            "size_bytes": size_bytes,
        }

    def sweep_orphan_ai_crops(self, db: Session, max_age_seconds: float = 24 * 3600, dry_run: bool = False) -> int:
        """Count (dry_run) or delete old AI-detection crops that nothing references. Manual use only.

        Refuses to run against a database with no items or locations, since every file would look orphaned.
        """
        if db.execute(select(func.count(Item.id))).scalar() == 0 and db.execute(
            select(func.count(Location.id))
        ).scalar() == 0:
            return 0
        removed = 0
        cutoff = time.time() - max_age_seconds
        for path in settings.ORIGINALS_DIR.glob("ai_crop_*"):
            try:
                if not path.is_file() or path.name.startswith(".") or path.stat().st_mtime > cutoff:
                    continue
            except OSError:
                continue
            url = f"/uploads/originals/{path.name}"
            if dry_run:
                with self._cleanup_lock:
                    if self._inflight_refs.get(url, 0) == 0 and item_repository.count_photo_references(db, url) == 0:
                        removed += 1
                continue
            if self.cleanup_unreferenced_photo(db, url):
                removed += 1
        return removed

    def sweep_orphan_uploads(
        self,
        db: Session,
        *,
        min_age_hours: float = 72.0,
        dry_run: bool = True,
        sample_limit: int = 50,
    ) -> dict[str, Any]:
        """Conservatively report (dry_run=True) or delete aged, unreferenced upload files.

        Covers doc_*, stitch_*, scan_*, ai_crop_*, and any other unreferenced files in
        originals/ and attachments/. Active capture_sessions and label_scan_sessions are
        treated as live references. Refuses to run against an empty database.
        """
        effective_min_age_hours = max(0.0, float(min_age_hours))
        summary: dict[str, Any] = {
            "dry_run": bool(dry_run),
            "min_age_hours": effective_min_age_hours,
            "scanned_count": 0,
            "candidate_count": 0,
            "deleted_count": 0,
            "bytes_reclaimed": 0,
            "would_reclaim_bytes": 0,
            "skipped_referenced_count": 0,
            "skipped_recent_count": 0,
            "sample_paths": [],
        }
        has_items = (db.execute(select(func.count(Item.id))).scalar() or 0) > 0
        has_locations = (db.execute(select(func.count(Location.id))).scalar() or 0) > 0
        if not has_items and not has_locations:
            return summary

        referenced_urls = item_repository.collect_all_referenced_upload_urls(db)
        cutoff = time.time() - (effective_min_age_hours * 3600.0)
        targets = (
            (settings.ORIGINALS_DIR, "/uploads/originals/"),
            (settings.ATTACHMENTS_DIR, "/uploads/attachments/"),
        )
        for directory, url_prefix in targets:
            if not directory.exists():
                continue
            for path in sorted(directory.iterdir(), key=lambda p: p.name):
                try:
                    if path.is_symlink() or not path.is_file() or path.name.startswith("."):
                        continue
                    stat_info = path.stat()
                except OSError:
                    continue

                summary["scanned_count"] += 1
                if stat_info.st_mtime > cutoff:
                    summary["skipped_recent_count"] += 1
                    continue

                url = f"{url_prefix}{path.name}"
                entry_bytes = stat_info.st_size
                if url_prefix == "/uploads/originals/":
                    thumb_candidate = settings.THUMBNAILS_DIR / f"{path.stem}_thumb.webp"
                    if thumb_candidate.exists() and thumb_candidate.is_file() and not thumb_candidate.is_symlink():
                        with suppress(OSError):
                            entry_bytes += thumb_candidate.stat().st_size

                with self._cleanup_lock:
                    if self._inflight_refs.get(url, 0) > 0 or url in referenced_urls:
                        summary["skipped_referenced_count"] += 1
                        continue
                    summary["candidate_count"] += 1
                    summary["would_reclaim_bytes"] += entry_bytes
                    if len(summary["sample_paths"]) < sample_limit:
                        summary["sample_paths"].append(url)
                    if not dry_run and self.delete_upload_url(url):
                        summary["deleted_count"] += 1
                        summary["bytes_reclaimed"] += entry_bytes

        if not dry_run and summary["deleted_count"]:
            logger.info(
                "Orphan upload sweep removed %d file(s), reclaimed %d bytes (min_age_hours=%.1f).",
                summary["deleted_count"],
                summary["bytes_reclaimed"],
                effective_min_age_hours,
            )
        return summary

    def delete_attachment_files(self, db: Session, file_path: Optional[str], thumbnail_path: Optional[str] = None) -> None:
        if not file_path or not file_path.startswith("/uploads/"):
            return
        self.cleanup_unreferenced_photo(db, file_path)
        if (
            thumbnail_path
            and thumbnail_path.startswith("/uploads/")
            and not file_path.startswith("/uploads/originals/")
        ):
            self.cleanup_unreferenced_photo(db, thumbnail_path)


photo_service = PhotoService()


@event.listens_for(Session, "after_commit")
def _run_deferred_session_file_cleanups(session: Session) -> None:
    photo_service.release_pending_references(session)
    session.info.pop("rollback_file_deletes", None)
    direct_files = list(session.info.pop("pending_file_deletes", ()))
    photo_urls = list(session.info.pop("pending_photo_cleanups", ()))

    for file_url in direct_files:
        try:
            photo_service.delete_upload_url(file_url)
        except Exception as exc:
            logger.warning("Deferred file cleanup failed for %s: %s", Path(file_url).name, exc)

    if photo_urls:
        try:
            bind = session.get_bind()
            with Session(bind=bind) as check_db:
                for photo_url in photo_urls:
                    try:
                        photo_service.cleanup_unreferenced_photo(check_db, photo_url)
                    except Exception as exc:
                        logger.warning("Deferred photo cleanup failed for %s: %s", Path(photo_url).name, exc)
        except Exception as exc:
            logger.warning("Deferred photo cleanup session failed: %s", exc)


@event.listens_for(Session, "after_rollback")
def _run_rollback_session_file_cleanups(session: Session) -> None:
    photo_service.release_pending_references(session)
    session.info.pop("pending_file_deletes", None)
    session.info.pop("pending_photo_cleanups", None)
    rollback_files = list(session.info.pop("rollback_file_deletes", ()))
    for file_url in rollback_files:
        try:
            photo_service.delete_upload_url(file_url)
        except Exception as exc:
            logger.warning("Rollback file cleanup failed for %s: %s", Path(file_url).name, exc)
