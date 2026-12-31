import re
import time
import uuid
from typing import Optional
import anyio
from fastapi import status
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from app.core.config import settings
from app.core.exceptions import _error_payload
from app.core.logging_config import log_security_event, logger, redact_log_path, request_id_ctx
from app.core.rate_limit import match_rate_limit_bucket, rate_limiter
from app.core.security import (
    SESSION_SCOPE_FULL,
    SessionIdentity,
    has_pin_header_credentials,
    is_allowed_request_host,
    is_auth_enabled,
    is_effective_https,
    is_public_or_qr_scoped_path,
    is_request_authenticated,
    is_request_authorized,
    is_same_origin_mutation,
    resolve_client_ip,
    resolve_request_identity,
)

SAFE_REQUEST_ID_RE = re.compile(r"^[a-zA-Z0-9._\-]{1,64}$")
_DOWNLOAD_ONLY_ATTACHMENT_EXTS = (".zip", ".doc", ".docx", ".xls", ".xlsx", ".svg")
_EMBEDDABLE_DOC_EXTS = (".pdf", ".txt", ".md", ".csv", ".json")


class SecurityAndRateLimitMiddleware:
    """Pure ASGI middleware enforcing optional PIN auth and per-IP sliding-window rate limits."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method", "GET"))
        path = str(scope.get("path", ""))
        client_tuple = scope.get("client")
        client_ip = str(client_tuple[0]) if client_tuple and client_tuple[0] else "unknown"
        headers = Headers(scope=scope)
        effective_ip = resolve_client_ip(client_ip, headers)
        upper_method = method.upper()

        if (
            path.startswith("/api/")
            or path.startswith("/uploads/")
            or upper_method in ("POST", "PUT", "PATCH", "DELETE")
        ):
            host_header = headers.get("host")
            if host_header is not None and not is_allowed_request_host(host_header, client_ip):
                log_security_event("invalid_host", client_ip=effective_ip, path=redact_log_path(path))
                resp = JSONResponse(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    content=_error_payload("invalid_host", "Untrusted Host header."),
                )
                await resp(scope, receive, send)
                return

        if upper_method in ("POST", "PUT", "PATCH", "DELETE"):
            scheme = str(scope.get("scheme", "http"))
            if not is_same_origin_mutation(headers, scheme, client_ip):
                log_security_event("csrf_rejected", client_ip=effective_ip, method=upper_method, path=redact_log_path(path))
                resp = JSONResponse(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content=_error_payload("csrf_rejected", "Cross-origin state-changing request rejected."),
                )
                await resp(scope, receive, send)
                return

        if settings.RATE_LIMIT_ENABLED:
            bucket_info = match_rate_limit_bucket(method, path)
            if bucket_info is not None:
                bucket, limit = bucket_info
                allowed, retry_after = rate_limiter.check(effective_ip, bucket, limit)
                if not allowed:
                    log_security_event("rate_limited", client_ip=effective_ip, bucket=bucket, path=redact_log_path(path))
                    resp = JSONResponse(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        content=_error_payload(
                            "rate_limited",
                            "Too many requests. Please slow down and try again.",
                        ),
                        headers={"Retry-After": str(retry_after)},
                    )
                    await resp(scope, receive, send)
                    return

        if is_auth_enabled():
            # PERF-09: resolve identity at most ONCE per request and reuse across header/auth/RBAC checks.
            ident_resolved = False
            ident: Optional[SessionIdentity] = None

            if settings.RATE_LIMIT_ENABLED and has_pin_header_credentials(headers):
                blocked, retry_after = rate_limiter.is_limited(
                    effective_ip, "auth", settings.RATE_LIMIT_AUTH_PER_MIN
                )
                if blocked:
                    log_security_event("auth_header_rate_limited", client_ip=effective_ip, path=redact_log_path(path))
                    resp = JSONResponse(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        content=_error_payload(
                            "rate_limited",
                            "Too many requests. Please slow down and try again.",
                        ),
                        headers={"Retry-After": str(retry_after)},
                    )
                    await resp(scope, receive, send)
                    return
                ident = await anyio.to_thread.run_sync(resolve_request_identity, scope, headers, client_ip)
                ident_resolved = True
                if not is_request_authenticated(headers, client_ip, identity=ident):
                    allowed, retry_after = rate_limiter.check(
                        effective_ip, "auth", settings.RATE_LIMIT_AUTH_PER_MIN
                    )
                    if not allowed:
                        log_security_event("auth_header_rate_limited", client_ip=effective_ip, path=redact_log_path(path))
                        resp = JSONResponse(
                            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            content=_error_payload(
                                "rate_limited",
                                "Too many requests. Please slow down and try again.",
                            ),
                            headers={"Retry-After": str(retry_after)},
                        )
                        await resp(scope, receive, send)
                        return
                    if not is_public_or_qr_scoped_path(method, path):
                        log_security_event("auth_unauthorized", client_ip=effective_ip, path=redact_log_path(path))
                        resp = JSONResponse(
                            status_code=status.HTTP_401_UNAUTHORIZED,
                            content=_error_payload("unauthorized", "Authentication required."),
                        )
                        await resp(scope, receive, send)
                        return

            if not is_public_or_qr_scoped_path(method, path):
                if not ident_resolved:
                    ident = await anyio.to_thread.run_sync(resolve_request_identity, scope, headers, client_ip)
                    ident_resolved = True
                # identity=ident is already resolved — no extra threadpool/DB hop needed
                if not is_request_authorized(headers, client_ip, method, path, identity=ident):
                    log_security_event("auth_unauthorized", client_ip=effective_ip, path=redact_log_path(path))
                    resp = JSONResponse(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        content=_error_payload("unauthorized", "Authentication required."),
                    )
                    await resp(scope, receive, send)
                    return

            if path.startswith("/api/v1/system/"):
                if not ident_resolved:
                    ident = await anyio.to_thread.run_sync(resolve_request_identity, scope, headers, client_ip)
                    ident_resolved = True
                if ident is None or ident.scope != SESSION_SCOPE_FULL or ident.role != "admin":
                    log_security_event(
                        "rbac_forbidden",
                        client_ip=effective_ip,
                        user_id=ident.user_id if ident else None,
                        role=ident.role if ident else None,
                        path=redact_log_path(path),
                    )
                    resp = JSONResponse(
                        status_code=status.HTTP_403_FORBIDDEN,
                        content=_error_payload("forbidden", "Administrator privileges required."),
                    )
                    await resp(scope, receive, send)
                    return

        await self.app(scope, receive, send)


class RequestContextMiddleware:
    """Pure ASGI middleware for request-ID correlation, timing logs, and security headers."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        incoming_id = (headers.get("X-Request-ID") or "").strip()
        req_id = incoming_id if SAFE_REQUEST_ID_RE.match(incoming_id) else uuid.uuid4().hex[:16]
        token = request_id_ctx.set(req_id)
        start = time.perf_counter()
        method = scope.get("method", "")
        raw_path = str(scope.get("path", ""))
        lower_path = raw_path.lower()
        status_code = 500
        client_tuple = scope.get("client")
        client_ip = str(client_tuple[0]) if client_tuple and client_tuple[0] else "unknown"
        scheme = str(scope.get("scheme", "http"))
        effective_https = is_effective_https(scheme, headers, client_ip)

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message.get("status", 200))
                resp_headers = MutableHeaders(scope=message)
                resp_headers["X-Request-ID"] = req_id
                resp_headers["X-Content-Type-Options"] = "nosniff"
                resp_headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
                resp_headers["Permissions-Policy"] = "geolocation=(), microphone=()"

                if (lower_path.startswith("/uploads/") and lower_path.endswith(_EMBEDDABLE_DOC_EXTS)) or (
                    lower_path.startswith("/api/v1/items/") and lower_path.endswith("/preview")
                ):
                    resp_headers["X-Frame-Options"] = "SAMEORIGIN"
                    resp_headers["Content-Security-Policy"] = "frame-ancestors 'self'"
                else:
                    resp_headers["X-Frame-Options"] = "DENY"

                if lower_path.startswith("/uploads/") and lower_path.endswith(".svg"):
                    resp_headers["Content-Security-Policy"] = (
                        "default-src 'none'; style-src 'unsafe-inline'; sandbox"
                    )
                elif lower_path in ("/capture.html", "/setup.html", "/label-capture.html"):
                    resp_headers["Content-Security-Policy"] = (
                        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                        "img-src 'self' data: blob:; media-src 'self' blob: mediastream:; "
                        "connect-src 'self'; object-src 'none'; "
                        "base-uri 'self'; frame-ancestors 'none'"
                    )
                elif lower_path in ("/", "/index.html"):
                    resp_headers["Content-Security-Policy"] = (
                        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                        "img-src 'self' data: blob:; media-src 'self' blob: mediastream:; "
                        "frame-src 'self' blob:; connect-src 'self'; object-src 'none'; "
                        "base-uri 'self'; frame-ancestors 'none'"
                    )
                elif lower_path in ("/docs", "/redoc", "/docs/oauth2-redirect"):
                    resp_headers["Content-Security-Policy"] = (
                        "default-src 'self'; "
                        "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
                        "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
                        "font-src 'self' https://fonts.gstatic.com data:; "
                        "img-src 'self' https://fastapi.tiangolo.com https://cdn.jsdelivr.net data:; "
                        "worker-src 'self' blob:; "
                        "connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
                    )
                if effective_https:
                    resp_headers["Strict-Transport-Security"] = "max-age=31536000"
                if (
                    lower_path in ("/", "/sw.js")
                    or lower_path.endswith((".html", ".js", ".css", ".webmanifest"))
                ):
                    resp_headers["Cache-Control"] = "no-cache"
                elif lower_path.startswith("/icons/") and status_code in (200, 206, 304):
                    resp_headers.setdefault("Cache-Control", "public, max-age=86400")
                elif lower_path.startswith("/uploads/") and status_code in (200, 206, 304):
                    resp_headers.setdefault("Cache-Control", "private, max-age=86400")
                if lower_path.startswith("/uploads/attachments/") and lower_path.endswith(
                    _DOWNLOAD_ONLY_ATTACHMENT_EXTS
                ):
                    resp_headers.setdefault("Content-Disposition", "attachment")
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            if raw_path.startswith("/api/"):
                logger.info("%s %s -> %d (%.2fms)", method, redact_log_path(raw_path), status_code, elapsed_ms)
            request_id_ctx.reset(token)

