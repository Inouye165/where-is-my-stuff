"""Test-only ASGI wrapper exposing nonce-authenticated worker identity for telemetry.

Used exclusively by disposable endurance/telemetry harnesses via
``uvicorn scripts._test_worker_entry:app``. Never imported by ``app/`` or ``run.py``.
"""
from __future__ import annotations

import asyncio
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
import gc
import hmac
import json
import os
from pathlib import Path
import sys
import threading
import uuid
from typing import Any

from app.core.config import settings
from app.core.database import engine
from app.main import app as _wims_app

_WORKER_INSTANCE_ID = uuid.uuid4().hex
_STARTED_AT_UTC = datetime.now(timezone.utc).isoformat()
_NONCE = os.environ.get("WIMS_TEST_MONITOR_NONCE", "")
_MEM_PROBE_ENABLED = os.environ.get("WIMS_TEST_ENABLE_MEM_PROBE", "") == "1"
_ALLOC_BUFFERS: list[bytearray] = []
_ALLOC_LOCK = threading.Lock()


def _get_process_create_time_100ns() -> int | None:
    if os.name != "nt":
        return None
    kernel32 = ctypes.windll.kernel32
    ct = wintypes.FILETIME()
    et = wintypes.FILETIME()
    kt = wintypes.FILETIME()
    ut = wintypes.FILETIME()
    handle = kernel32.GetCurrentProcess()
    if not kernel32.GetProcessTimes(handle, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
        return None
    return int((ct.dwHighDateTime << 32) | ct.dwLowDateTime)


_CREATE_TIME_100NS = _get_process_create_time_100ns()


def _pool_stats() -> dict[str, int | None]:
    pool = engine.pool
    out: dict[str, int | None] = {
        "size": None,
        "checked_in": None,
        "checked_out": None,
        "overflow": None,
    }
    for key, attr in (
        ("size", "size"),
        ("checked_in", "checkedin"),
        ("checked_out", "checkedout"),
        ("overflow", "overflow"),
    ):
        fn = getattr(pool, attr, None)
        if callable(fn):
            try:
                out[key] = int(fn())
            except Exception:
                out[key] = None
    return out


def _identity_payload() -> dict[str, Any]:
    try:
        task_count = len(asyncio.all_tasks())
    except RuntimeError:
        task_count = 0
    return {
        "pid": os.getpid(),
        "ppid": os.getppid(),
        "executable": sys.executable,
        "started_at_utc": _STARTED_AT_UTC,
        "process_create_time_100ns": _CREATE_TIME_100NS,
        "worker_instance_id": _WORKER_INSTANCE_ID,
        "thread_count": threading.active_count(),
        "asyncio_tasks": task_count,
        "db_pool": _pool_stats(),
        "python_version": sys.version.split()[0],
    }


def _write_startup_identity_file() -> None:
    if os.environ.get("WIMS_ISOLATED_MODE") != "1" or not _NONCE:
        return
    try:
        log_dir = Path(settings.LOG_DIR)
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "worker_identity.json").write_text(
            json.dumps(_identity_payload(), indent=2),
            encoding="utf-8",
        )
    except OSError:
        pass


_write_startup_identity_file()


def _header_value(scope: dict[str, Any], name: bytes) -> str:
    target = name.lower()
    for k, v in scope.get("headers") or ():
        if k.lower() == target:
            return v.decode("latin-1")
    return ""


async def _send_json(send: Any, status_code: int, payload: dict[str, Any]) -> None:
    body = json.dumps(payload).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
                (b"cache-control", b"no-store"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


async def _read_body(receive: Any) -> bytes:
    chunks: list[bytes] = []
    while True:
        msg = await receive()
        chunks.append(msg.get("body", b""))
        if not msg.get("more_body", False):
            break
    return b"".join(chunks)


async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
    if scope.get("type") == "http":
        path = scope.get("path", "")
        method = scope.get("method", "GET")
        if path in ("/__test_worker_identity", "/__test_worker_alloc"):
            supplied = _header_value(scope, b"x-test-monitor-nonce")
            if not _NONCE or not supplied or not hmac.compare_digest(supplied, _NONCE):
                await _send_json(send, 404, {"detail": "Not found"})
                return
            if path == "/__test_worker_identity" and method == "GET":
                await _send_json(send, 200, _identity_payload())
                return
            if path == "/__test_worker_alloc" and method == "POST":
                if not _MEM_PROBE_ENABLED:
                    await _send_json(send, 404, {"detail": "Not found"})
                    return
                raw = await _read_body(receive)
                try:
                    data = json.loads(raw.decode("utf-8") or "{}")
                    mb = int(data.get("mb", 0))
                except (ValueError, TypeError, json.JSONDecodeError):
                    await _send_json(send, 400, {"detail": "Invalid mb parameter"})
                    return
                if mb < 0 or mb > 64:
                    await _send_json(send, 400, {"detail": "mb must be between 0 and 64"})
                    return
                with _ALLOC_LOCK:
                    if mb == 0:
                        _ALLOC_BUFFERS.clear()
                        gc.collect()
                    else:
                        buf = bytearray(mb * 1024 * 1024)
                        # Touch every 4KB page so OS commits physical working set pages.
                        for offset in range(0, len(buf), 4096):
                            buf[offset] = 1
                        _ALLOC_BUFFERS.append(buf)
                    allocated_mb = sum(len(b) for b in _ALLOC_BUFFERS) // (1024 * 1024)
                await _send_json(send, 200, {"pid": os.getpid(), "allocated_mb": allocated_mb})
                return
            await _send_json(send, 405, {"detail": "Method not allowed"})
            return

    await _wims_app(scope, receive, send)
