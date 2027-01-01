import asyncio
from contextlib import asynccontextmanager, suppress
import hashlib
import mimetypes
from pathlib import Path
from typing import AsyncIterator, Optional
import anyio
from fastapi import Depends, FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session
from starlette.types import ASGIApp, Receive, Scope, Send
from app.api import auth, documents, items, label_scan, locations, photos, search, system, unit_setup
from app.core.config import settings
from app.core.database import engine, get_db, session_scope
from app.core.exceptions import BadRequestError, NotFoundError, register_exception_handlers
from app.core.logging_config import configure_logging, install_global_exception_logging, logger
from app.core.middleware import RequestContextMiddleware, SecurityAndRateLimitMiddleware
from app.core.network import get_lan_ip, validate_http_url
from app.core.security import is_auth_enabled, register_auth_hooks
from app.db.backup import backup_service
from app.db.migrations import run_migrations
from app.services.auth_session_service import (
    bind_auth_engine,
    get_active_user_role,
    is_token_revoked,
    load_revocations_from_engine,
)
from app.services.inventory_service import inventory_service
from app.services.unit_setup_service import unit_setup_service


_SKIP_GZIP_EXTS = (
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".gif",
    ".avif",
    ".zip",
    ".db",
    ".pdf",
    ".gz",
    ".woff2",
    ".mp4",
)


class SelectiveGZipMiddleware:
    """Apply GZip compression to text/JSON/JS/CSS while skipping already-compressed/binary media."""

    def __init__(self, app: ASGIApp, minimum_size: int = 1000, compresslevel: int = 6) -> None:
        self._app = app
        self._gzip = GZipMiddleware(app, minimum_size=minimum_size, compresslevel=compresslevel)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            path = str(scope.get("path", "")).lower()
            if (
                path.startswith("/uploads/")
                or path.endswith(_SKIP_GZIP_EXTS)
                or path.endswith(("/preview", "/preview-typeset", "/qr"))
            ):
                await self._app(scope, receive, send)
                return
            enc_parts = [
                v.decode("latin-1").lower()
                for k, v in (scope.get("headers") or [])
                if k.lower() == b"accept-encoding"
            ]
            accept_enc = ",".join(enc_parts)
            if "gzip" not in accept_enc or "gzip;q=0" in accept_enc.replace(" ", ""):
                await self._app(scope, receive, send)
                return
        await self._gzip(scope, receive, send)


def compute_static_asset_version(static_dir: Path) -> str:
    hasher = hashlib.sha256()
    if not static_dir.exists():
        return "unknown"
    candidates: list[Path] = []
    for p in sorted(static_dir.rglob("*")):
        if p.is_file() and p.suffix.lower() in (".html", ".js", ".css", ".webmanifest"):
            candidates.append(p)
    for p in candidates:
        rel = p.relative_to(static_dir).as_posix()
        hasher.update(rel.encode("utf-8"))
        hasher.update(b"\0")
        hasher.update(p.read_bytes())
        hasher.update(b"\0")
    return hasher.hexdigest()[:12]


class SafeUploadsStaticFiles(StaticFiles):
    async def __call__(self, scope, receive, send) -> None:  # type: ignore[override]
        if scope.get("type") == "http":
            path = str(scope.get("path", ""))
            if any(part.startswith(".") for part in path.split("/") if part):
                raise NotFoundError("File not found.")
        await super().__call__(scope, receive, send)


class FrontendStaticFiles(StaticFiles):
    async def __call__(self, scope, receive, send) -> None:  # type: ignore[override]
        if scope.get("type") == "http" and str(scope.get("path", "")).startswith("/api/"):
            raise NotFoundError("API endpoint not found.")
        await super().__call__(scope, receive, send)


def create_app() -> FastAPI:
    from PIL import Image

    mimetypes.add_type("image/webp", ".webp")
    mimetypes.add_type("application/manifest+json", ".webmanifest")
    Image.MAX_IMAGE_PIXELS = settings.MAX_IMAGE_PIXELS
    settings.init_directories()
    bind_auth_engine(engine)
    register_auth_hooks(
        is_token_revoked_fn=is_token_revoked,
        get_active_user_role_fn=get_active_user_role,
        unit_setup_authorize_fn=unit_setup_service.is_setup_token_authorized_for_request,
    )
    uploads_mount = SafeUploadsStaticFiles(directory=str(settings.UPLOAD_DIR))

    @asynccontextmanager
    async def lifespan(_app_instance: FastAPI) -> AsyncIterator[None]:
        configure_logging()
        install_global_exception_logging()
        loop = asyncio.get_running_loop()
        prev_loop_handler = loop.get_exception_handler()

        def _loop_exception_handler(ev_loop: asyncio.AbstractEventLoop, context: dict) -> None:
            exc = context.get("exception")
            msg = context.get("message", "Unhandled asyncio error")
            if exc is not None:
                logger.error("Asyncio loop error: %s", msg, exc_info=(type(exc), exc, exc.__traceback__))
            else:
                logger.error("Asyncio loop error: %s (%r)", msg, context)
            if prev_loop_handler is not None:
                prev_loop_handler(ev_loop, context)

        loop.set_exception_handler(_loop_exception_handler)

        settings.init_directories()
        uploads_mount.directory = str(settings.UPLOAD_DIR)
        uploads_mount.all_directories = [str(settings.UPLOAD_DIR)]
        version = run_migrations(engine)
        bind_auth_engine(engine)
        load_revocations_from_engine(engine)
        if is_auth_enabled() and (settings.WIMS_AUTH_MODE or "pin").strip().lower() != "accounts":
            pin_val = (settings.WIMS_ACCESS_PIN or "").strip()
            if len(pin_val) < 12:
                logger.warning(
                    "WIMS_ACCESS_PIN is short (%d chars). Use a 16+ character passphrase for stronger protection.",
                    len(pin_val),
                )
        elif not is_auth_enabled() and (settings.HOST or "").strip().lower() not in ("127.0.0.1", "::1", "localhost"):
            logger.warning(
                "Authentication is disabled while HOST=%s (reachable beyond loopback).",
                settings.HOST,
            )
        logger.info(
            "WIMS startup complete (schema_version=%d, host=%s, port=%d)",
            version,
            settings.HOST,
            settings.PORT,
        )

        backup_task: Optional[asyncio.Task[None]] = None
        should_auto_backup = (
            settings.AUTO_BACKUP_ENABLED
            and settings.AUTO_BACKUP_INTERVAL_HOURS > 0
            and engine.dialect.name == "sqlite"
            and bool(engine.url.database)
            and engine.url.database != ":memory:"
            and settings.sqlite_db_path is not None
        )
        if should_auto_backup:
            async def _auto_backup_loop() -> None:
                while True:
                    failed = False
                    try:
                        await anyio.to_thread.run_sync(backup_service.maybe_create_scheduled_backup)
                    except Exception as exc:
                        failed = True
                        logger.warning("Scheduled automatic backup failed: %s", exc)
                    if failed:
                        next_sleep = 300.0
                    else:
                        try:
                            remaining = await anyio.to_thread.run_sync(
                                backup_service.seconds_until_next_scheduled_backup
                            )
                            next_sleep = max(5.0, remaining)
                        except Exception:
                            next_sleep = max(300.0, float(settings.AUTO_BACKUP_INTERVAL_HOURS) * 3600.0)
                    await asyncio.sleep(next_sleep)

            backup_task = asyncio.create_task(_auto_backup_loop())

        trash_purge_task: Optional[asyncio.Task[None]] = None
        if settings.TRASH_AUTO_PURGE_ENABLED:
            async def _auto_trash_purge_loop() -> None:
                while True:
                    try:
                        def _purge_batch() -> dict:
                            with session_scope(engine) as purge_db:
                                return inventory_service.purge_expired_trash(
                                    purge_db,
                                    retention_days=settings.TRASH_RETENTION_DAYS,
                                    batch_limit=200,
                                )

                        result = await anyio.to_thread.run_sync(_purge_batch)
                        if result.get("purged_count"):
                            logger.info(
                                "Auto-purged %d expired item(s) from Trash (retention=%d days, remaining=%d).",
                                result["purged_count"],
                                result["retention_days"],
                                result["remaining_expired"],
                            )
                        sleep_s = 60.0 if result.get("remaining_expired", 0) > 0 else 86400.0
                    except Exception as exc:
                        logger.warning("Scheduled Trash expiration sweep failed: %s", exc)
                        sleep_s = 3600.0
                    await asyncio.sleep(sleep_s)

            trash_purge_task = asyncio.create_task(_auto_trash_purge_loop())

        clean_exit = True
        try:
            yield
        except Exception:
            clean_exit = False
            logger.exception("WIMS server encountered an unhandled error")
            raise
        finally:
            if trash_purge_task is not None:
                trash_purge_task.cancel()
                with suppress(asyncio.CancelledError):
                    await trash_purge_task
            if backup_task is not None:
                backup_task.cancel()
                with suppress(asyncio.CancelledError):
                    await backup_task
            if clean_exit:
                logger.info("WIMS shutdown complete (clean exit)")
            else:
                logger.error("WIMS shutdown after error")

    application = FastAPI(
        title=settings.APP_NAME,
        description="Physical inventory tracking with dual-photo visual context and presence auditing",
        version="1.1.0",
        lifespan=lifespan,
    )

    register_exception_handlers(application)
    # Middleware executes LIFO: SecurityAndRateLimitMiddleware runs inside RequestContextMiddleware
    # so 401/429 responses still receive X-Request-ID, security headers, and timing logs.
    application.add_middleware(SecurityAndRateLimitMiddleware)
    application.add_middleware(RequestContextMiddleware)
    application.add_middleware(SelectiveGZipMiddleware, minimum_size=1000)

    if settings.CORS_ALLOWED_ORIGINS:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=settings.CORS_ALLOWED_ORIGINS,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["*"],
        )

    application.include_router(auth.router, prefix="/api/v1")
    application.include_router(system.router, prefix="/api/v1")
    application.include_router(locations.router, prefix="/api/v1")
    application.include_router(items.router, prefix="/api/v1")
    application.include_router(photos.router, prefix="/api/v1")
    application.include_router(search.router, prefix="/api/v1")
    application.include_router(unit_setup.router, prefix="/api/v1")
    application.include_router(label_scan.router, prefix="/api/v1")
    application.include_router(documents.router, prefix="/api/v1")

    @application.get("/phone", include_in_schema=False)
    def phone_capture_shortcut(
        request: Request,
        db: Session = Depends(get_db, scope="function"),
    ) -> RedirectResponse:
        if not is_auth_enabled():
            active = unit_setup_service.get_latest_active_session(
                db=db,
                host_header=request.headers.get("host"),
            )
            if active is not None:
                try:
                    safe_url = validate_http_url(
                        active["mobile_url"], allow_scheme_less=False, require_local_host=True
                    )
                    return RedirectResponse(url=safe_url, status_code=status.HTTP_302_FOUND)
                except BadRequestError:
                    pass
        return RedirectResponse(url="/setup.html", status_code=status.HTTP_302_FOUND)

    application.mount("/uploads", uploads_mount, name="uploads")

    static_dir = settings.BASE_DIR / "app" / "static"
    static_dir.mkdir(parents=True, exist_ok=True)
    application.mount("/", FrontendStaticFiles(directory=str(static_dir), html=True), name="static")

    application.state.asset_version = compute_static_asset_version(static_dir)
    application.state.uploads_static = uploads_mount

    default_openapi = application.openapi

    def _custom_openapi() -> dict:
        if application.openapi_schema:
            return application.openapi_schema
        schema = default_openapi()
        comps = schema.setdefault("components", {})
        schemas = comps.setdefault("schemas", {})
        schemas.setdefault(
            "ErrorDetail",
            {
                "title": "ErrorDetail",
                "type": "object",
                "required": ["code", "message"],
                "properties": {
                    "code": {"type": "string"},
                    "message": {"type": "string"},
                    "request_id": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                },
            },
        )
        schemas.setdefault(
            "ErrorResponse",
            {
                "title": "ErrorResponse",
                "type": "object",
                "required": ["detail", "error"],
                "properties": {
                    "detail": {"type": "string"},
                    "error": {"$ref": "#/components/schemas/ErrorDetail"},
                },
            },
        )
        schemas.setdefault(
            "ValidationErrorResponse",
            {
                "title": "ValidationErrorResponse",
                "type": "object",
                "required": ["detail", "error"],
                "properties": {
                    "detail": {"type": "array", "items": {"type": "object"}},
                    "error": {"$ref": "#/components/schemas/ErrorDetail"},
                },
            },
        )
        err_ref = {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/ErrorResponse"}}}}
        val_err_ref = {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/ValidationErrorResponse"}}}}
        sec_schemes = comps.setdefault("securitySchemes", {})
        sec_schemes.setdefault(
            "BearerAuth",
            {
                "type": "http",
                "scheme": "bearer",
                "description": "Access PIN bearer header (PIN mode only; disabled in accounts mode).",
            },
        )
        sec_schemes.setdefault(
            "WimsTokenHeader",
            {
                "type": "apiKey",
                "in": "header",
                "name": "X-WIMS-Token",
                "description": "Access PIN header alternative (PIN mode only; disabled in accounts mode).",
            },
        )
        sec_schemes.setdefault(
            "SessionCookie",
            {
                "type": "apiKey",
                "in": "cookie",
                "name": "wims_session",
                "description": (
                    "HttpOnly SameSite=Lax session cookie issued by /api/v1/auth/login "
                    "(or narrowly scoped unit_setup cookie from /api/v1/unit-setup/sessions/{token}/connect)."
                ),
            },
        )
        from app.core.security import _PUBLIC_API_PATHS

        for path_key, path_item in (schema.get("paths") or {}).items():
            if not isinstance(path_item, dict):
                continue
            for method_key, op in path_item.items():
                if method_key.lower() not in {"get", "post", "put", "patch", "delete"} or not isinstance(op, dict):
                    continue
                if not op.get("summary"):
                    op_id = str(op.get("operationId") or f"{method_key} {path_key}")
                    op["summary"] = op_id.replace("_", " ").capitalize()
                responses = op.setdefault("responses", {})
                # Strip empty placeholder application/json on binary responses
                resp_200 = responses.get("200")
                if isinstance(resp_200, dict) and isinstance(resp_200.get("content"), dict):
                    c200 = resp_200["content"]
                    if len(c200) > 1 and c200.get("application/json", {}).get("schema") == {}:
                        c200.pop("application/json", None)
                if path_key in _PUBLIC_API_PATHS:
                    op.setdefault("security", [])
                else:
                    op.setdefault(
                        "security",
                        [{"SessionCookie": []}, {"BearerAuth": []}, {"WimsTokenHeader": []}],
                    )
                    responses.setdefault("401", {"description": "Authentication required.", **err_ref})
                if "{" in path_key:
                    responses.setdefault("404", {"description": "Resource not found.", **err_ref})
                for code in ("400", "401", "403", "404", "409", "412"):
                    if isinstance(responses.get(code), dict) and "content" not in responses[code]:
                        responses[code].update(err_ref)
                responses["422"] = {"description": "Validation error.", **val_err_ref}
        application.openapi_schema = schema
        return schema

    application.openapi = _custom_openapi  # type: ignore[method-assign]
    return application


app = create_app()
uploads_static = app.state.uploads_static


def get_local_ip() -> str:
    return get_lan_ip()
