from collections import deque
import math
import re
import threading
import time
from typing import Dict, Optional, Tuple
from app.core.config import settings

_VISION_ANALYZE_RE = re.compile(r"^/api/v1/locations/\d+/analyze-photo$")
_VISION_ANALYZE_PDF_RE = re.compile(r"^/api/v1/locations/\d+/analyze-pdf$")
_ITEM_FIND_IMAGE_RE = re.compile(r"^/api/v1/items/\d+/find-image$")
_LOC_FIND_IMAGES_RE = re.compile(r"^/api/v1/locations/\d+/find-item-images$")
_LOC_PHOTOS_RE = re.compile(r"^/api/v1/locations/\d+/photos(?:/attach)?$")
_ITEM_ATTACHMENTS_RE = re.compile(r"^/api/v1/items/\d+/attachments(?:/from-photos-pdf)?$")
_DOCUMENTS_PROCESS_RE = re.compile(r"^/api/v1/documents/(?:scan|detect-corners|enhance|preview-typeset|stitch-patch)$")
_ITEM_DOCUMENTS_RE = re.compile(r"^/api/v1/items/\d+/documents$")
_ITEM_ATTACHMENT_TYPESET_RE = re.compile(r"^/api/v1/items/\d+/attachments/\d+/(?:typeset|rotate)$")
_CAPTURE_UPLOAD_RE = re.compile(r"^/api/v1/photos/capture-sessions/[A-Za-z0-9_\-]+/upload$")
_UNIT_SETUP_CONNECT_RE = re.compile(r"^/api/v1/unit-setup/sessions/[A-Za-z0-9_\-]+/connect$")
_UNIT_SETUP_UNIT_RE = re.compile(r"^/api/v1/unit-setup/sessions/[A-Za-z0-9_\-]+/unit$")
_UNIT_SETUP_PROGRESS_RE = re.compile(r"^/api/v1/unit-setup/sessions/[A-Za-z0-9_\-]+/progress$")
_QR_GET_RE = re.compile(
    r"^/api/v1/(?:locations/\d+/qr|(?:photos/capture-sessions|unit-setup/sessions|label-scan/sessions)/[A-Za-z0-9_\-]+/qr)$"
)
_ITEM_ATTACHMENT_PREVIEW_RE = re.compile(r"^/api/v1/items/\d+/attachments/\d+/preview$")
_LABEL_SCAN_UPLOAD_RE = re.compile(r"^/api/v1/label-scan/sessions/[A-Za-z0-9_\-]+/upload$")
_LABEL_SCAN_ANALYZE_RE = re.compile(r"^/api/v1/label-scan/sessions/[A-Za-z0-9_\-]+/analyze$")
_BACKUP_DOWNLOAD_RE = re.compile(r"^/api/v1/system/backups/[^/]+$")
_AUTH_SESSION_DELETE_RE = re.compile(r"^/api/v1/auth/sessions/\d+$")


class SlidingWindowRateLimiter:
    """Thread-safe in-memory per-IP sliding-window rate limiter."""

    MAX_KEYS = 10_000

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: Dict[Tuple[str, str], deque[float]] = {}

    def check(
        self,
        client_ip: str,
        bucket: str,
        limit: int,
        window_seconds: float = 60.0,
    ) -> Tuple[bool, int]:
        if limit <= 0:
            return True, 0
        now = time.monotonic()
        cutoff = now - window_seconds
        key = (client_ip or "unknown", bucket)

        with self._lock:
            dq = self._hits.get(key)
            if dq is None:
                if len(self._hits) >= self.MAX_KEYS:
                    self._prune_stale_locked(cutoff)
                dq = deque()
                self._hits[key] = dq

            while dq and dq[0] <= cutoff:
                dq.popleft()

            if len(dq) >= limit:
                retry_after = max(1, math.ceil(dq[0] + window_seconds - now))
                return False, retry_after

            dq.append(now)
            return True, 0

    def is_limited(
        self,
        client_ip: str,
        bucket: str,
        limit: int,
        window_seconds: float = 60.0,
    ) -> Tuple[bool, int]:
        if limit <= 0:
            return False, 0
        now = time.monotonic()
        cutoff = now - window_seconds
        key = (client_ip or "unknown", bucket)

        with self._lock:
            dq = self._hits.get(key)
            if not dq:
                return False, 0
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                retry_after = max(1, math.ceil(dq[0] + window_seconds - now))
                return True, retry_after
            return False, 0

    def _prune_stale_locked(self, cutoff: float) -> None:
        stale_keys = [
            k for k, dq in self._hits.items()
            if not dq or dq[-1] <= cutoff
        ]
        for k in stale_keys:
            del self._hits[k]
        if len(self._hits) >= self.MAX_KEYS:
            # Evict least-recently-active entries so actively blocked attackers stay limited.
            drop_count = len(self._hits) - (self.MAX_KEYS // 2)
            oldest = sorted(self._hits.items(), key=lambda kv: kv[1][-1] if kv[1] else 0.0)[:drop_count]
            for k, _ in oldest:
                del self._hits[k]

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


def match_rate_limit_bucket(method: str, path: str) -> Optional[Tuple[str, int]]:
    upper = method.upper()
    if path == "/api/v1/health":
        return None
    if upper == "GET":
        if path == "/api/v1/documents/scanners":
            return ("system", settings.RATE_LIMIT_SYSTEM_PER_MIN)
        if _BACKUP_DOWNLOAD_RE.match(path):
            return ("backup_download", settings.RATE_LIMIT_BACKUP_DOWNLOAD_PER_MIN)
        if path in ("/api/v1/auth/status", "/api/v1/auth/me", "/api/v1/auth/sessions"):
            return ("auth_session", settings.RATE_LIMIT_AUTH_SESSION_PER_MIN)
        if _QR_GET_RE.match(path):
            return ("qr", settings.RATE_LIMIT_QR_PER_MIN)
        if _ITEM_ATTACHMENT_PREVIEW_RE.match(path):
            return ("preview", settings.RATE_LIMIT_PREVIEW_PER_MIN)
        if path.startswith("/api/v1/"):
            return ("api_read", settings.RATE_LIMIT_API_READ_PER_MIN)
        return None
    if upper == "PATCH":
        if _UNIT_SETUP_PROGRESS_RE.match(path):
            return ("upload", settings.RATE_LIMIT_UPLOAD_PER_MIN)
        if path.startswith("/api/v1/"):
            return ("api_write", settings.RATE_LIMIT_API_WRITE_PER_MIN)
        return None
    if upper == "DELETE":
        if _AUTH_SESSION_DELETE_RE.match(path):
            return ("auth_session", settings.RATE_LIMIT_AUTH_SESSION_PER_MIN)
        if path.startswith("/api/v1/"):
            return ("api_write", settings.RATE_LIMIT_API_WRITE_PER_MIN)
        return None
    if upper == "PUT":
        if path.startswith("/api/v1/"):
            return ("api_write", settings.RATE_LIMIT_API_WRITE_PER_MIN)
        return None
    if upper != "POST":
        return None
    if path in ("/api/v1/auth/login", "/api/v1/auth/register"):
        return ("auth", settings.RATE_LIMIT_AUTH_PER_MIN)
    if path == "/api/v1/auth/logout":
        return ("auth_logout", settings.RATE_LIMIT_AUTH_PER_MIN)
    if path == "/api/v1/auth/sessions/revoke-all":
        return ("auth_session", settings.RATE_LIMIT_AUTH_SESSION_PER_MIN)
    if _UNIT_SETUP_CONNECT_RE.match(path):
        return ("unit_setup_connect", settings.RATE_LIMIT_AUTH_PER_MIN)
    if (
        path in ("/api/v1/search/photo", "/api/v1/items/analyze-bundle")
        or _VISION_ANALYZE_RE.match(path)
        or _VISION_ANALYZE_PDF_RE.match(path)
        or _LABEL_SCAN_ANALYZE_RE.match(path)
    ):
        return ("vision", settings.RATE_LIMIT_VISION_PER_MIN)
    if (
        path in ("/api/v1/system/backup", "/api/v1/system/cleanup-unused-crops", "/api/v1/system/cleanup-orphan-uploads")
        or _ITEM_FIND_IMAGE_RE.match(path)
        or _LOC_FIND_IMAGES_RE.match(path)
    ):
        return ("system", settings.RATE_LIMIT_SYSTEM_PER_MIN)
    if (
        path
        in (
            "/api/v1/photos/upload",
            "/api/v1/photos/capture-sessions",
            "/api/v1/unit-setup/sessions",
            "/api/v1/label-scan/sessions",
            "/api/v1/items/bulk",
            "/api/v1/items/from-bundle",
        )
        or _CAPTURE_UPLOAD_RE.match(path)
        or _UNIT_SETUP_UNIT_RE.match(path)
        or _LABEL_SCAN_UPLOAD_RE.match(path)
        or _LOC_PHOTOS_RE.match(path)
        or _ITEM_ATTACHMENTS_RE.match(path)
        or _DOCUMENTS_PROCESS_RE.match(path)
        or _ITEM_DOCUMENTS_RE.match(path)
        or _ITEM_ATTACHMENT_TYPESET_RE.match(path)
    ):
        return ("upload", settings.RATE_LIMIT_UPLOAD_PER_MIN)
    if path.startswith("/api/v1/"):
        return ("api_write", settings.RATE_LIMIT_API_WRITE_PER_MIN)
    return None


rate_limiter = SlidingWindowRateLimiter()
