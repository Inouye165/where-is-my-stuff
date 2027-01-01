from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.orm import Session
from starlette.datastructures import Headers
from app.core.config import settings
from app.core.database import get_db
from app.core.exceptions import AppError
from app.core.logging_config import log_security_event
from app.core.security import (
    SESSION_COOKIE_NAME,
    SESSION_SCOPE_FULL,
    clear_session_cookie,
    extract_cookie,
    get_verified_token_expiry,
    has_proxy_forwarding_headers,
    is_accounts_mode,
    is_auth_enabled,
    is_effective_https,
    is_localhost_client,
    resolve_client_ip,
    resolve_request_identity,
    set_session_cookie,
    verify_pin,
)
from app.schemas.auth import (
    AuthLoginRequest,
    AuthRegisterRequest,
    AuthSessionListResponse,
    AuthSessionSummary,
    AuthStatusResponse,
    AuthUserResponse,
    SessionRevokeAllResponse,
    SessionRevokeResponse,
)
from app.services.auth_session_service import auth_session_service

router = APIRouter(prefix="/auth", tags=["Auth"])


@router.get("/status", response_model=AuthStatusResponse)
def get_auth_status(request: Request) -> AuthStatusResponse:
    client_host = request.client.host if request.client else None
    ident = resolve_request_identity(request.scope, Headers(scope=request.scope), client_host)
    authenticated = ident is not None and ident.scope == SESSION_SCOPE_FULL
    return AuthStatusResponse(
        auth_enabled=is_auth_enabled(),
        authenticated=authenticated,
        localhost_bypass=settings.WIMS_AUTH_BYPASS_LOCALHOST,
        auth_mode="accounts" if is_accounts_mode() else "pin",
        role=ident.role if authenticated and ident is not None else None,
    )


@router.post("/login", response_model=AuthStatusResponse)
def login_with_pin(
    payload: AuthLoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db, scope="function"),
) -> AuthStatusResponse:
    headers = Headers(scope=request.scope)
    client_host = request.client.host if request.client else None
    effective_ip = resolve_client_ip(client_host, headers)
    user_agent = headers.get("user-agent")
    is_https = is_effective_https(request.url.scheme, headers, client_host)

    if not is_auth_enabled():
        return AuthStatusResponse(
            auth_enabled=False,
            authenticated=True,
            localhost_bypass=settings.WIMS_AUTH_BYPASS_LOCALHOST,
            auth_mode="pin",
            role="admin",
        )

    if is_accounts_mode():
        user = auth_session_service.authenticate_user(
            db,
            username=payload.username or "",
            password=payload.password or "",
        )
        if user is None:
            log_security_event("auth_login_failed", mode="accounts", client_ip=effective_ip)
            raise AppError(
                "Invalid username or password.",
                status_code=status.HTTP_401_UNAUTHORIZED,
                error_code="invalid_credentials",
            )
        ttl = max(60, int(settings.WIMS_SESSION_TTL_SECONDS))
        token = set_session_cookie(
            response,
            is_https=is_https,
            ttl_seconds=ttl,
            user_id=user.id,
            role=user.role,
        )
        auth_session_service.record_session(
            db,
            token=token,
            scope=SESSION_SCOPE_FULL,
            ttl_seconds=ttl,
            client_ip=effective_ip,
            user_agent=user_agent,
            user_id=user.id,
        )
        log_security_event("auth_login_success", mode="accounts", user_id=user.id, role=user.role, client_ip=effective_ip)
        return AuthStatusResponse(
            auth_enabled=True,
            authenticated=True,
            localhost_bypass=settings.WIMS_AUTH_BYPASS_LOCALHOST,
            auth_mode="accounts",
            role=user.role,
        )

    if not verify_pin(payload.pin):
        log_security_event("auth_login_failed", mode="pin", client_ip=effective_ip)
        raise AppError(
            "Invalid access PIN.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_code="invalid_credentials",
        )

    ttl = max(60, int(settings.WIMS_SESSION_TTL_SECONDS))
    token = set_session_cookie(response, is_https=is_https, ttl_seconds=ttl)
    auth_session_service.record_session(
        db,
        token=token,
        scope=SESSION_SCOPE_FULL,
        ttl_seconds=ttl,
        client_ip=effective_ip,
        user_agent=user_agent,
    )
    log_security_event("auth_login_success", mode="pin", client_ip=effective_ip)
    return AuthStatusResponse(
        auth_enabled=True,
        authenticated=True,
        localhost_bypass=settings.WIMS_AUTH_BYPASS_LOCALHOST,
        auth_mode="pin",
        role="admin",
    )


@router.post("/register", response_model=AuthUserResponse, status_code=status.HTTP_201_CREATED)
def register_account(
    payload: AuthRegisterRequest,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
) -> AuthUserResponse:
    headers = Headers(scope=request.scope)
    client_host = request.client.host if request.client else None
    effective_ip = resolve_client_ip(client_host, headers)

    caller = resolve_request_identity(request.scope, headers, client_host)
    caller_is_admin = caller is not None and caller.scope == SESSION_SCOPE_FULL and caller.role == "admin"
    desired_role = payload.role if (caller_is_admin and payload.role in ("admin", "member")) else None
    try:
        user = auth_session_service.register_user_locked(
            db,
            username=payload.username,
            password=payload.password,
            desired_role=desired_role,
            accounts_mode=is_accounts_mode(),
            allow_self_registration=settings.ALLOW_SELF_REGISTRATION,
            caller_is_admin=caller_is_admin,
            auth_enabled=is_auth_enabled(),
        )
    except AppError as exc:
        if exc.error_code == "registration_disabled":
            log_security_event("auth_register_denied", client_ip=effective_ip)
        raise
    log_security_event("auth_user_registered", user_id=user.id, role=user.role, client_ip=effective_ip)
    return AuthUserResponse(
        id=user.id,
        username=user.username,
        role=user.role,
        auth_mode="accounts" if is_accounts_mode() else "pin",
    )


@router.get("/me", response_model=AuthUserResponse)
def get_current_user_info(request: Request, db: Session = Depends(get_db, scope="function")) -> AuthUserResponse:
    headers = Headers(scope=request.scope)
    client_host = request.client.host if request.client else None
    ident = resolve_request_identity(request.scope, headers, client_host)
    if ident is None or ident.scope != SESSION_SCOPE_FULL:
        raise AppError("Authentication required.", status_code=status.HTTP_401_UNAUTHORIZED, error_code="unauthorized")
    if ident.user_id is not None:
        user = auth_session_service.get_user_by_id(db, ident.user_id)
        if user is None or not user.is_active:
            raise AppError("Authentication required.", status_code=status.HTTP_401_UNAUTHORIZED, error_code="unauthorized")
        return AuthUserResponse(
            id=user.id,
            username=user.username,
            role=user.role,
            auth_mode="accounts" if is_accounts_mode() else "pin",
        )
    return AuthUserResponse(
        id=None,
        username="owner",
        role=ident.role,
        auth_mode="accounts" if is_accounts_mode() else "pin",
    )


@router.get("/sessions", response_model=AuthSessionListResponse)
def list_active_auth_sessions(request: Request, db: Session = Depends(get_db, scope="function")) -> AuthSessionListResponse:
    headers = Headers(scope=request.scope)
    client_host = request.client.host if request.client else None
    ident = resolve_request_identity(request.scope, headers, client_host)
    if ident is None or ident.scope != SESSION_SCOPE_FULL:
        raise AppError("Authentication required.", status_code=status.HTTP_401_UNAUTHORIZED, error_code="unauthorized")
    cookie_val = extract_cookie(headers.get("cookie") or "", SESSION_COOKIE_NAME)
    user_filter = None if ident.role == "admin" else ident.user_id
    rows = auth_session_service.list_active_sessions(db, current_token=cookie_val, user_id=user_filter)
    return AuthSessionListResponse(sessions=[AuthSessionSummary(**r) for r in rows])


@router.delete("/sessions/{session_id}", response_model=SessionRevokeResponse)
def revoke_auth_session(
    session_id: int,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
) -> SessionRevokeResponse:
    headers = Headers(scope=request.scope)
    client_host = request.client.host if request.client else None
    ident = resolve_request_identity(request.scope, headers, client_host)
    if ident is None or ident.scope != SESSION_SCOPE_FULL:
        raise AppError("Authentication required.", status_code=status.HTTP_401_UNAUTHORIZED, error_code="unauthorized")
    auth_session_service.revoke_session_by_id(
        db,
        session_id,
        user_id=ident.user_id,
        is_admin=(ident.role == "admin"),
    )
    log_security_event(
        "auth_session_revoked",
        session_id=session_id,
        actor_user_id=ident.user_id,
        client_ip=resolve_client_ip(client_host, headers),
    )
    return SessionRevokeResponse(status="revoked")


@router.post("/sessions/revoke-all", response_model=SessionRevokeAllResponse)
def revoke_all_auth_sessions(
    request: Request,
    response: Response,
    db: Session = Depends(get_db, scope="function"),
) -> SessionRevokeAllResponse:
    headers = Headers(scope=request.scope)
    client_host = request.client.host if request.client else None
    ident = resolve_request_identity(request.scope, headers, client_host)
    if ident is None or ident.scope != SESSION_SCOPE_FULL:
        raise AppError("Authentication required.", status_code=status.HTTP_401_UNAUTHORIZED, error_code="unauthorized")
    user_filter = None if ident.role == "admin" else ident.user_id
    count = auth_session_service.revoke_all_sessions(db, user_id=user_filter)
    clear_session_cookie(response)
    log_security_event(
        "auth_sessions_revoked_all",
        count=count,
        actor_user_id=ident.user_id,
        client_ip=resolve_client_ip(client_host, headers),
    )
    return SessionRevokeAllResponse(revoked_count=count)


@router.post("/logout", response_model=AuthStatusResponse)
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db, scope="function"),
) -> AuthStatusResponse:
    headers = Headers(scope=request.scope)
    cookie_val = extract_cookie(headers.get("cookie") or "", SESSION_COOKIE_NAME)
    if cookie_val:
        verified_exp = get_verified_token_expiry(cookie_val)
        auth_session_service.revoke_session_by_token(
            db,
            cookie_val,
            allow_unrecorded_exp=float(verified_exp) if verified_exp is not None else None,
        )
    clear_session_cookie(response)
    client_host = request.client.host if request.client else None
    log_security_event("auth_logout", client_ip=resolve_client_ip(client_host, headers))
    authenticated = not is_auth_enabled() or (
        settings.WIMS_AUTH_BYPASS_LOCALHOST
        and is_localhost_client(client_host)
        and not has_proxy_forwarding_headers(headers)
    )
    return AuthStatusResponse(
        auth_enabled=is_auth_enabled(),
        authenticated=authenticated,
        localhost_bypass=settings.WIMS_AUTH_BYPASS_LOCALHOST,
        auth_mode="accounts" if is_accounts_mode() else "pin",
    )
