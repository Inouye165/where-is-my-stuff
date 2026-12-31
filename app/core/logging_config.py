from contextvars import ContextVar
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re
import sys
import threading
from typing import Any, Optional
from app.core.config import settings
from app.core.isolation import is_isolated_mode_enabled, validate_isolated_paths

request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")
_SESSION_TOKEN_LOG_RE = re.compile(r"((?:/|-)sessions/)(?!active(?:/|$))[A-Za-z0-9_\-]+")


def redact_log_path(path: str) -> str:
    return _SESSION_TOKEN_LOG_RE.sub(r"\1<redacted>", path)


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_ctx.get("-")
        return True


def configure_logging() -> logging.Logger:
    logger = logging.getLogger("wims")
    if is_isolated_mode_enabled():
        validate_isolated_paths(
            settings.BASE_DIR,
            data_dir=settings.DATA_DIR,
            log_dir=settings.LOG_DIR,
            log_file=settings.LOG_DIR / "wims.log",
        )
    settings.LOG_DIR.mkdir(parents=True, exist_ok=True)
    target_log_file = (settings.LOG_DIR / "wims.log").resolve()

    if getattr(logger, "_wims_configured", False):
        old_paths: set[Path] = set()
        new_fh: Optional[RotatingFileHandler] = None
        for handler in list(logger.handlers):
            if isinstance(handler, RotatingFileHandler):
                old_path = Path(handler.baseFilename).resolve()
                if old_path != target_log_file:
                    old_paths.add(old_path)
                    logger.removeHandler(handler)
                    handler.close()
                    new_fh = RotatingFileHandler(
                        filename=target_log_file,
                        maxBytes=5 * 1024 * 1024,
                        backupCount=5,
                        encoding="utf-8",
                    )
                    new_fh.setLevel(handler.level)
                    if handler.formatter:
                        new_fh.setFormatter(handler.formatter)
                    for flt in handler.filters:
                        new_fh.addFilter(flt)
                    logger.addHandler(new_fh)
        if new_fh is not None and old_paths:
            for target_name in ("uvicorn.error", "asyncio"):
                ext_logger = logging.getLogger(target_name)
                swapped = False
                for ext_h in list(ext_logger.handlers):
                    if isinstance(ext_h, RotatingFileHandler) and Path(ext_h.baseFilename).resolve() in old_paths:
                        ext_logger.removeHandler(ext_h)
                        ext_h.close()
                        swapped = True
                if swapped and new_fh not in ext_logger.handlers:
                    ext_logger.addHandler(new_fh)
        sec_logger = logging.getLogger("wims.security")
        sec_logger.setLevel(logger.level)
        sec_logger.propagate = True
        for sec_h in list(sec_logger.handlers):
            sec_logger.removeHandler(sec_h)
        return logger
    level = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)
    logger.setLevel(level)
    logger.propagate = False

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-7s | req=%(request_id)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
    )
    req_filter = RequestIdFilter()

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(level)
    console_handler.setFormatter(formatter)
    console_handler.addFilter(req_filter)

    file_handler = RotatingFileHandler(
        filename=settings.LOG_DIR / "wims.log",
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(formatter)
    file_handler.addFilter(req_filter)

    logger.addHandler(console_handler)
    logger.addHandler(file_handler)
    logger._wims_configured = True  # type: ignore[attr-defined]

    sec_logger = logging.getLogger("wims.security")
    sec_logger.setLevel(level)
    sec_logger.propagate = True
    for sec_h in list(sec_logger.handlers):
        sec_logger.removeHandler(sec_h)

    return logger


logger = configure_logging()
security_logger = logging.getLogger("wims.security")


def log_security_event(event: str, **fields: Any) -> None:
    payload: dict[str, Any] = {
        "event": event,
        "request_id": request_id_ctx.get("-"),
    }
    for k, v in fields.items():
        if v is not None:
            payload[k] = v
    security_logger.info(json.dumps(payload, separators=(",", ":"), default=str))


def install_global_exception_logging() -> None:
    """Route uncaught process, thread, and uvicorn.error exceptions into wims.log."""
    wims_logger = configure_logging()
    file_handlers = [h for h in wims_logger.handlers if isinstance(h, RotatingFileHandler)]
    if file_handlers:
        fh = file_handlers[0]
        for target_name in ("uvicorn.error", "asyncio"):
            ext_logger = logging.getLogger(target_name)
            if fh not in ext_logger.handlers:
                ext_logger.addHandler(fh)

    if getattr(sys, "_wims_excepthook_installed", False):
        return

    prev_excepthook = sys.excepthook

    def _sys_excepthook(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            wims_logger.info("WIMS received KeyboardInterrupt; shutting down.")
        else:
            wims_logger.critical("Uncaught fatal exception", exc_info=(exc_type, exc_value, exc_tb))
        prev_excepthook(exc_type, exc_value, exc_tb)

    sys.excepthook = _sys_excepthook

    if hasattr(threading, "excepthook"):
        prev_thread_hook = threading.excepthook

        def _thread_excepthook(args: threading.ExceptHookArgs) -> None:
            exc_info_arg = (
                (args.exc_type, args.exc_value, args.exc_traceback)
                if args.exc_value is not None
                else None
            )
            wims_logger.error(
                "Uncaught exception in thread %s",
                getattr(args.thread, "name", "unknown"),
                exc_info=exc_info_arg,
            )
            prev_thread_hook(args)

        threading.excepthook = _thread_excepthook

    sys._wims_excepthook_installed = True  # type: ignore[attr-defined]

