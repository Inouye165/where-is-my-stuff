import hashlib
import hmac
import re
import secrets
import time
from typing import Optional
from starlette.datastructures import Headers
from starlette.responses import Response
from app.core.config import settings

SESSION_COOKIE_NAME = "wims_session"
SESSION_SCOPE_FULL = "full"
SESSION_SCOPE_UNIT_SETUP = "unit_setup"
_LOCALHOST_HOSTS = {"127.0.0.1", "::1", "localhost"}
_FALLBACK_PROCESS_SECRET = secrets.token_bytes(32)
_PROXY_FORWARD_HEADERS = (
    "x-forwarded-for",
    "x-forwarded-host",
    "x-forwarded-proto",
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
_UNIT_SETUP_SCOPED_PHOTO_POST_RE = re.compile(r"^/api/v1/locations/\d+/photos$")
_UNIT_SETUP_SCOPED_PHOTO_DELETE_RE = re.compile(r"^/api/v1/locations/\d+/photos/\d+$")
_UNIT_SETUP_SCOPED_LOC_PATCH_RE = re.compile(r"^/api/v1/locations/\d+$")
_PUBLIC_API_PATHS = {
    "/api/v1/health",
    "/api/v1/auth/status",
    "/api/v1/auth/login",
    "/api/v1/auth/logout",
}


def is_auth_enabled() -> bool:
    return bool((settings.WIMS_ACCESS_PIN or "").strip())


def verify_pin(candidate: Optional[str]) -> bool:
    pin = (settings.WIMS_ACCESS_PIN or "").strip()
    if not pin or not candidate:
        return False
    return secrets.compare_digest(candidate.strip(), pin)


def _signing_key() -> bytes:
    pin = (settings.WIMS_ACCESS_PIN or "").strip()
    base = (settings.WIMS_SESSION_SECRET or "").encode("utf-8") or _FALLBACK_PROCESS_SECRET
    # Mixing the active PIN into the HMAC key invalidates existing cookies immediately on PIN rotation.
    return hashlib.sha256(base + b":" + pin.encode("utf-8")).digest()


def create_session_token(
    ttl_seconds: Optional[int] = None,
    *,
    scope: str = SESSION_SCOPE_FULL,
) -> str:
    ttl = max(60, int(ttl_seconds if ttl_seconds is not None else settings.WIMS_SESSION_TTL_SECONDS))
    exp = int(time.time()) + ttl
    nonce = secrets.token_hex(12)
    payload = f"setup.{exp}.{nonce}" if scope == SESSION_SCOPE_UNIT_SETUP else f"{exp}.{nonce}"
    sig = hmac.new(_signing_key(), payload.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def get_session_token_scope(token: Optional[str]) -> Optional[str]:
    if not token or not is_auth_enabled():
        return None
    parts = token.strip().split(".")
    if len(parts) == 3:
        scope = SESSION_SCOPE_FULL
        exp_str, nonce, sig = parts
        signed_payload = f"{exp_str}.{nonce}"
    elif len(parts) == 4 and parts[0] == "setup":
        scope = SESSION_SCOPE_UNIT_SETUP
        exp_str, nonce, sig = parts[1], parts[2], parts[3]
        signed_payload = f"setup.{exp_str}.{nonce}"
    else:
        return None
    if not exp_str.isdigit() or not nonce or not sig:
        return None
    if int(exp_str) <= int(time.time()):
        return None
    expected = hmac.new(_signing_key(), signed_payload.encode("ascii"), hashlib.sha256).hexdigest()
    if not secrets.compare_digest(sig, expected):
        return None
    return scope


def verify_session_token(token: Optional[str]) -> bool:
    return get_session_token_scope(token) == SESSION_SCOPE_FULL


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
    forwarded_proto = (headers.get("x-forwarded-proto") or "").split(",", 1)[0].strip().lower()
    if forwarded_proto == "https":
        return True
    pub_url = (settings.PUBLIC_BASE_URL or "").strip().lower()
    return pub_url.startswith("https://") and has_proxy_forwarding_headers(headers)


def resolve_client_ip(client_host: Optional[str], headers: Headers) -> str:
    raw_host = (client_host or "").strip() or "unknown"
    if settings.TRUST_LOCAL_PROXY_HEADERS and is_localhost_client(client_host):
        xff = (headers.get("x-forwarded-for") or "").strip()
        if xff:
            parts = [p.strip() for p in xff.split(",") if p.strip()]
            if parts:
                return parts[-1]
        x_real_ip = (headers.get("x-real-ip") or "").strip()
        if x_real_ip:
            return x_real_ip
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


def is_allowed_for_unit_setup_scope(method: str, path: str) -> bool:
    upper = method.upper()
    if upper == "GET" and path.startswith("/uploads/"):
        return True
    if upper == "POST" and _UNIT_SETUP_SCOPED_PHOTO_POST_RE.match(path):
        return True
    if upper == "DELETE" and _UNIT_SETUP_SCOPED_PHOTO_DELETE_RE.match(path):
        return True
    if upper == "PATCH" and _UNIT_SETUP_SCOPED_LOC_PATCH_RE.match(path):
        return True
    return False


def is_request_authenticated(headers: Headers, client_host: Optional[str]) -> bool:
    if not is_auth_enabled():
        return True
    if (
        settings.WIMS_AUTH_BYPASS_LOCALHOST
        and is_localhost_client(client_host)
        and not has_proxy_forwarding_headers(headers)
    ):
        return True

    auth_header = (headers.get("authorization") or "").strip()
    if auth_header.lower().startswith("bearer "):
        if verify_pin(auth_header[7:]):
            return True

    x_token = headers.get("x-wims-token")
    if x_token and verify_pin(x_token):
        return True

    cookie_val = extract_cookie(headers.get("cookie") or "", SESSION_COOKIE_NAME)
    return verify_session_token(cookie_val)


def is_request_authorized(headers: Headers, client_host: Optional[str], method: str, path: str) -> bool:
    if is_request_authenticated(headers, client_host):
        return True
    cookie_val = extract_cookie(headers.get("cookie") or "", SESSION_COOKIE_NAME)
    if get_session_token_scope(cookie_val) == SESSION_SCOPE_UNIT_SETUP:
        return is_allowed_for_unit_setup_scope(method, path)
    return False


def is_public_or_qr_scoped_path(method: str, path: str) -> bool:
    if method.upper() == "OPTIONS":
        return True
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
) -> None:
    ttl = max(60, int(ttl_seconds if ttl_seconds is not None else settings.WIMS_SESSION_TTL_SECONDS))
    token = create_session_token(ttl_seconds=ttl, scope=scope)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=ttl,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
