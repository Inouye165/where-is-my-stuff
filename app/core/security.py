from dataclasses import dataclass
import hashlib
import hmac
import re
import secrets
import time
from typing import Any, Callable, MutableMapping, Optional
from urllib.parse import urlsplit
from starlette.datastructures import Headers
from starlette.responses import Response
from app.core.config import settings
from app.core.network import _parse_host_header, is_allowed_local_host

# Auth/session callbacks registered by app.main (breaks core -> services inversion; ARCH-01).
_is_token_revoked_hook: Optional[Callable[[Optional[str]], bool]] = None
_get_active_user_role_hook: Optional[Callable[[int], Optional[str]]] = None
_unit_setup_authorize_hook: Optional[Callable[..., bool]] = None


def register_auth_hooks(
    *,
    is_token_revoked_fn: Optional[Callable[[Optional[str]], bool]] = None,
    get_active_user_role_fn: Optional[Callable[[int], Optional[str]]] = None,
    unit_setup_authorize_fn: Optional[Callable[..., bool]] = None,
) -> None:
    global _is_token_revoked_hook, _get_active_user_role_hook, _unit_setup_authorize_hook
    if is_token_revoked_fn is not None:
        _is_token_revoked_hook = is_token_revoked_fn
    if get_active_user_role_fn is not None:
        _get_active_user_role_hook = get_active_user_role_fn
    if unit_setup_authorize_fn is not None:
        _unit_setup_authorize_hook = unit_setup_authorize_fn

SESSION_COOKIE_NAME = "wims_session"
SESSION_SCOPE_FULL = "full"
SESSION_SCOPE_UNIT_SETUP = "unit_setup"
_UNSET: Any = object()
_STATE_IDENTITY_KEY = "session_identity"
_STATE_IDENTITY_RESOLVED_KEY = "session_identity_resolved"
_LOCALHOST_HOSTS = {"127.0.0.1", "::1", "localhost"}
_FALLBACK_PROCESS_SECRET = secrets.token_bytes(32)
_PROXY_FORWARD_HEADERS = (
    "x-forwarded-for",
    "x-forwarded-host",
    "x-forwarded-proto",
    "x-real-ip",
    "forwarded",
    "tailscale-user-login",
    "tailscale-user-name",
)

_CAPTURE_SESSION_PATH_RE = re.compile(
    r"^/api/v1/photos/capture-sessions/[A-Za-z0-9_\-]+(?:/(?:qr|upload))?$"
)
_UNIT_SETUP_SESSION_PATH_RE = re.compile(
    r"^/api/v1/unit-setup/sessions/(?!active(?:/|$))[A-Za-z0-9_\-]+(?:/(?:qr|connect|unit|progress))?$"
)
_LABEL_SCAN_SESSION_PATH_RE = re.compile(
    r"^/api/v1/label-scan/sessions/[A-Za-z0-9_\-]+(?:/(?:qr|upload))?$"
)
_UNIT_SETUP_TOKEN_RE = re.compile(r"^[A-Za-z0-9_\-]{8,64}$")
_UNIT_SETUP_SCOPED_PHOTO_POST_RE = re.compile(r"^/api/v1/locations/(\d+)/photos$")
_UNIT_SETUP_SCOPED_PHOTO_DELETE_RE = re.compile(r"^/api/v1/locations/(\d+)/photos/\d+$")
_UNIT_SETUP_SCOPED_LOC_PATCH_RE = re.compile(r"^/api/v1/locations/(\d+)$")
_PUBLIC_API_PATHS = {
    "/api/v1/health",
    "/api/v1/auth/status",
    "/api/v1/auth/login",
    "/api/v1/auth/logout",
    "/api/v1/auth/register",
}


@dataclass(frozen=True)
class SessionIdentity:
    scope: str
    user_id: Optional[int]
    role: str
    setup_token: Optional[str] = None


def is_accounts_mode() -> bool:
    return (settings.WIMS_AUTH_MODE or "pin").strip().lower() == "accounts"


def is_auth_enabled() -> bool:
    return is_accounts_mode() or bool((settings.WIMS_ACCESS_PIN or "").strip())


def verify_pin(candidate: Optional[str]) -> bool:
    pin = (settings.WIMS_ACCESS_PIN or "").strip()
    if not pin or not candidate:
        return False
    return secrets.compare_digest(
        candidate.strip().encode("utf-8"),
        pin.encode("utf-8"),
    )


def _signing_key() -> bytes:
    pin = (settings.WIMS_ACCESS_PIN or "").strip()
    base = (settings.WIMS_SESSION_SECRET or "").encode("utf-8") or _FALLBACK_PROCESS_SECRET
    # Mixing the active PIN into the HMAC key invalidates existing cookies immediately on PIN rotation.
    return hashlib.sha256(base + b":" + pin.encode("utf-8")).digest()


def create_session_token(
    ttl_seconds: Optional[int] = None,
    *,
    scope: str = SESSION_SCOPE_FULL,
    user_id: Optional[int] = None,
    role: str = "admin",
    setup_token: Optional[str] = None,
) -> str:
    ttl = max(60, int(ttl_seconds if ttl_seconds is not None else settings.WIMS_SESSION_TTL_SECONDS))
    exp = int(time.time()) + ttl
    nonce = secrets.token_hex(12)
    if scope == SESSION_SCOPE_UNIT_SETUP:
        clean_setup = (setup_token or "").strip()
        if not _UNIT_SETUP_TOKEN_RE.match(clean_setup):
            raise ValueError("Unit setup session token requires a valid setup_token.")
        payload = f"setup.{clean_setup}.{exp}.{nonce}"
    elif user_id is not None:
        clean_role = "admin" if role == "admin" else "member"
        payload = f"u.{int(user_id)}.{clean_role}.{exp}.{nonce}"
    else:
        payload = f"{exp}.{nonce}"
    sig = hmac.new(_signing_key(), payload.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def _verify_token_signature_and_expiry(
    token: Optional[str],
) -> Optional[tuple[str, Optional[int], str, Optional[str], int]]:
    if not token or not is_auth_enabled():
        return None
    clean = token.strip()
    if not clean.isascii():
        return None
    parts = clean.split(".")
    setup_token: Optional[str] = None
    if len(parts) == 3:
        scope = SESSION_SCOPE_FULL
        user_id: Optional[int] = None
        role = "admin"
        exp_str, nonce, sig = parts
        signed_payload = f"{exp_str}.{nonce}"
    elif len(parts) == 5 and parts[0] == "setup":
        scope = SESSION_SCOPE_UNIT_SETUP
        user_id = None
        role = "unit_setup"
        setup_token, exp_str, nonce, sig = parts[1], parts[2], parts[3], parts[4]
        if not _UNIT_SETUP_TOKEN_RE.match(setup_token):
            return None
        signed_payload = f"setup.{setup_token}.{exp_str}.{nonce}"
    elif len(parts) == 6 and parts[0] == "u" and parts[1].isdigit():
        scope = SESSION_SCOPE_FULL
        user_id = int(parts[1])
        role = "admin" if parts[2] == "admin" else "member"
        exp_str, nonce, sig = parts[3], parts[4], parts[5]
        signed_payload = f"u.{user_id}.{parts[2]}.{exp_str}.{nonce}"
    else:
        return None
    if not exp_str.isdigit() or not nonce or not sig:
        return None
    exp_val = int(exp_str)
    if exp_val <= int(time.time()):
        return None
    expected = hmac.new(_signing_key(), signed_payload.encode("ascii"), hashlib.sha256).hexdigest()
    if not secrets.compare_digest(sig, expected):
        return None
    return (scope, user_id, role, setup_token, exp_val)


def get_verified_token_expiry(token: Optional[str]) -> Optional[int]:
    parsed = _verify_token_signature_and_expiry(token)
    return parsed[4] if parsed is not None else None


def get_session_identity(token: Optional[str]) -> Optional[SessionIdentity]:
    parsed = _verify_token_signature_and_expiry(token)
    if parsed is None:
        return None
    if _is_token_revoked_hook is None or _is_token_revoked_hook(token):
        return None
    scope, user_id, role, setup_token, _exp_val = parsed
    if user_id is not None:
        if _get_active_user_role_hook is None:
            return None
        live_role = _get_active_user_role_hook(user_id)
        if live_role is None:
            return None
        role = live_role
    return SessionIdentity(scope=scope, user_id=user_id, role=role, setup_token=setup_token)


def get_session_token_scope(token: Optional[str]) -> Optional[str]:
    ident = get_session_identity(token)
    return ident.scope if ident is not None else None


def is_localhost_client(client_host: Optional[str]) -> bool:
    if not client_host:
        return False
    return client_host.strip().lower() in _LOCALHOST_HOSTS


def has_proxy_forwarding_headers(headers: Headers) -> bool:
    return any(bool((headers.get(h) or "").strip()) for h in _PROXY_FORWARD_HEADERS)


def has_pin_header_credentials(headers: Headers) -> bool:
    auth_header = (headers.get("authorization") or "").strip()
    if auth_header.lower().startswith("bearer "):
        return True
    return bool((headers.get("x-wims-token") or "").strip())


def is_effective_https(scheme: str, headers: Headers, client_host: Optional[str]) -> bool:
    if (scheme or "").strip().lower() == "https":
        return True
    if not (settings.TRUST_LOCAL_PROXY_HEADERS and is_localhost_client(client_host)):
        return False
    xfp_values = headers.getlist("x-forwarded-proto")
    raw_xfp = ",".join(xfp_values).strip()
    if raw_xfp:
        parts = [p.strip().lower() for p in raw_xfp.split(",") if p.strip()]
        if parts and parts[-1] == "https":
            return True
        if parts:
            return False
    pub_url = (settings.PUBLIC_BASE_URL or "").strip().lower()
    return pub_url.startswith("https://") and has_proxy_forwarding_headers(headers)


def _validated_ip(candidate: str) -> Optional[str]:
    import ipaddress

    cleaned = (candidate or "").strip()
    if not cleaned or "%" in cleaned:
        return None
    try:
        parsed = ipaddress.ip_address(cleaned)
        if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
            parsed = parsed.ipv4_mapped
        return str(parsed)
    except ValueError:
        return None


def resolve_client_ip(client_host: Optional[str], headers: Headers) -> str:
    raw_host = (client_host or "").strip() or "unknown"
    if settings.TRUST_LOCAL_PROXY_HEADERS and is_localhost_client(client_host):
        xff_values = headers.getlist("x-forwarded-for")
        xff = ",".join(xff_values).strip()
        if xff:
            parts = [p.strip() for p in xff.split(",") if p.strip()]
            if parts:
                valid = _validated_ip(parts[-1])
                return valid if valid is not None else raw_host
            return raw_host
        x_real_ip = (headers.get("x-real-ip") or "").strip()
        if x_real_ip:
            valid = _validated_ip(x_real_ip)
            if valid is not None:
                return valid
    return raw_host


def extract_cookie(cookie_header: str, name: str) -> Optional[str]:
    if not cookie_header:
        return None
    prefix = f"{name}="
    for part in cookie_header.split(";"):
        item = part.strip()
        if item.startswith(prefix):
            return item[len(prefix):].strip()
    return None


def extract_unit_setup_location_id(method: str, path: str) -> Optional[int]:
    upper = method.upper()
    match = None
    if upper == "POST":
        match = _UNIT_SETUP_SCOPED_PHOTO_POST_RE.match(path)
    elif upper == "DELETE":
        match = _UNIT_SETUP_SCOPED_PHOTO_DELETE_RE.match(path)
    elif upper == "PATCH":
        match = _UNIT_SETUP_SCOPED_LOC_PATCH_RE.match(path)
    if match is None:
        return None
    return int(match.group(1))


def is_allowed_for_unit_setup_scope(method: str, path: str) -> bool:
    upper = method.upper()
    if upper == "GET" and (path.startswith("/uploads/originals/") or path.startswith("/uploads/thumbnails/")):
        return True
    if upper == "POST" and _UNIT_SETUP_SCOPED_PHOTO_POST_RE.match(path):
        return True
    if upper == "DELETE" and _UNIT_SETUP_SCOPED_PHOTO_DELETE_RE.match(path):
        return True
    if upper == "PATCH" and _UNIT_SETUP_SCOPED_LOC_PATCH_RE.match(path):
        return True
    return False


def get_request_identity(headers: Headers, client_host: Optional[str]) -> Optional[SessionIdentity]:
    if not is_auth_enabled():
        return SessionIdentity(scope=SESSION_SCOPE_FULL, user_id=None, role="admin")
    if (
        settings.WIMS_AUTH_BYPASS_LOCALHOST
        and is_localhost_client(client_host)
        and not has_proxy_forwarding_headers(headers)
    ):
        return SessionIdentity(scope=SESSION_SCOPE_FULL, user_id=None, role="admin")

    if not is_accounts_mode():
        auth_header = (headers.get("authorization") or "").strip()
        if auth_header.lower().startswith("bearer ") and verify_pin(auth_header[7:]):
            return SessionIdentity(scope=SESSION_SCOPE_FULL, user_id=None, role="admin")

        x_token = headers.get("x-wims-token")
        if x_token and verify_pin(x_token):
            return SessionIdentity(scope=SESSION_SCOPE_FULL, user_id=None, role="admin")

    cookie_val = extract_cookie(headers.get("cookie") or "", SESSION_COOKIE_NAME)
    return get_session_identity(cookie_val)


def resolve_request_identity(
    scope: MutableMapping[str, Any],
    headers: Headers,
    client_host: Optional[str],
) -> Optional[SessionIdentity]:
    state = scope.setdefault("state", {})
    if state.get(_STATE_IDENTITY_RESOLVED_KEY):
        cached = state.get(_STATE_IDENTITY_KEY)
        return cached if isinstance(cached, SessionIdentity) else None
    ident = get_request_identity(headers, client_host)
    state[_STATE_IDENTITY_KEY] = ident
    state[_STATE_IDENTITY_RESOLVED_KEY] = True
    return ident


def is_request_authenticated(
    headers: Headers,
    client_host: Optional[str],
    *,
    identity: Any = _UNSET,
) -> bool:
    ident = get_request_identity(headers, client_host) if identity is _UNSET else identity
    return ident is not None and ident.scope == SESSION_SCOPE_FULL


def is_request_authorized(
    headers: Headers,
    client_host: Optional[str],
    method: str,
    path: str,
    *,
    identity: Any = _UNSET,
) -> bool:
    ident = get_request_identity(headers, client_host) if identity is _UNSET else identity
    if ident is None:
        return False
    if ident.scope == SESSION_SCOPE_FULL:
        return True
    if ident.scope == SESSION_SCOPE_UNIT_SETUP:
        if not ident.setup_token or not is_allowed_for_unit_setup_scope(method, path):
            return False
        if _unit_setup_authorize_hook is None:
            return False
        return _unit_setup_authorize_hook(
            setup_token=ident.setup_token,
            method=method,
            path=path,
            location_id=extract_unit_setup_location_id(method, path),
        )
    return False


def is_allowed_request_host(host_header: Optional[str], client_host: Optional[str]) -> bool:
    parsed = _parse_host_header(host_header)
    if parsed is None:
        return False
    hostname, _port = parsed
    clean = hostname.strip().strip("[]").rstrip(".").lower()
    if not clean:
        return False
    if client_host == "testclient" and clean == "testserver":
        return True
    allowed_extra = {h.strip().strip("[]").rstrip(".").lower() for h in settings.ALLOWED_HOSTS if h.strip()}
    if clean in allowed_extra:
        return True
    return is_allowed_local_host(clean)


def is_same_origin_mutation(headers: Headers, scheme: str, client_host: Optional[str]) -> bool:
    sec_fetch_site = (headers.get("sec-fetch-site") or "").strip().lower()
    origin = (headers.get("origin") or "").strip()
    allowed_cors = {o.rstrip("/").lower() for o in settings.CORS_ALLOWED_ORIGINS if o.strip()}

    if origin:
        if origin.lower() == "null":
            return False
        if origin.rstrip("/").lower() in allowed_cors:
            return True
        try:
            parsed_origin = urlsplit(origin)
            origin_port = parsed_origin.port
        except ValueError:
            return False
        if parsed_origin.scheme.lower() not in ("http", "https") or not parsed_origin.hostname:
            return False
        origin_host = parsed_origin.hostname.strip().strip("[]").rstrip(".").lower()

        parsed_host = _parse_host_header(headers.get("host"))
        if parsed_host is None:
            return False
        req_host_raw, req_port = parsed_host
        req_host = req_host_raw.strip().strip("[]").rstrip(".").lower()
        if origin_host != req_host:
            return False
        eff_scheme = "https" if is_effective_https(scheme, headers, client_host) else "http"
        origin_scheme = parsed_origin.scheme.lower()
        if origin_scheme != eff_scheme:
            return False
        eff_req_port = req_port if req_port is not None else (443 if eff_scheme == "https" else 80)
        eff_origin_port = origin_port if origin_port is not None else (443 if origin_scheme == "https" else 80)
        if eff_origin_port != eff_req_port:
            return False

    if sec_fetch_site == "cross-site":
        if origin and origin.rstrip("/").lower() in allowed_cors:
            return True
        return False

    has_session_cookie = bool(extract_cookie(headers.get("cookie") or "", SESSION_COOKIE_NAME))
    if has_session_cookie and not has_pin_header_credentials(headers):
        if not origin and sec_fetch_site != "same-origin":
            return False

    return True


def is_public_or_qr_scoped_path(method: str, path: str) -> bool:
    if method.upper() == "OPTIONS":
        return True
    if path in ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"):
        return False
    if not path.startswith("/api/") and not path.startswith("/uploads/"):
        return True
    if path in _PUBLIC_API_PATHS:
        return True
    if _CAPTURE_SESSION_PATH_RE.match(path):
        return True
    if _UNIT_SETUP_SESSION_PATH_RE.match(path):
        return True
    if _LABEL_SCAN_SESSION_PATH_RE.match(path):
        return True
    return False


def set_session_cookie(
    response: Response,
    *,
    is_https: bool,
    ttl_seconds: Optional[int] = None,
    scope: str = SESSION_SCOPE_FULL,
    user_id: Optional[int] = None,
    role: str = "admin",
    setup_token: Optional[str] = None,
) -> str:
    ttl = max(60, int(ttl_seconds if ttl_seconds is not None else settings.WIMS_SESSION_TTL_SECONDS))
    token = create_session_token(
        ttl_seconds=ttl,
        scope=scope,
        user_id=user_id,
        role=role,
        setup_token=setup_token,
    )
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=ttl,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )
    return token


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
