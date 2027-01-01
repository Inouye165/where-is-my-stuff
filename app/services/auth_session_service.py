from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets
import sys
import threading
import time
from typing import Optional
from sqlalchemy import delete, func, inspect, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.database import acquire_write_lock
from app.core.exceptions import AppError, BadRequestError, ConflictError, NotFoundError
from app.models.session import AuthSessionRecord, UserRecord

_REVOCATION_LOCK = threading.Lock()
_REGISTER_LOCK = threading.Lock()
_REVOKED_TOKEN_EXPIRIES: dict[str, float] = {}
_REVOCATION_CACHE_OVERFLOW = False
_BOUND_ENGINE: Optional[Engine] = None
_MAX_REVOKED_CACHE = 20_000


def get_auth_engine() -> Optional[Engine]:
    main_mod = sys.modules.get("app.main")
    eng = getattr(main_mod, "engine", None) if main_mod is not None else None
    if isinstance(eng, Engine):
        return eng
    return _BOUND_ENGINE


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _db_ts(db: Session, dt: datetime) -> datetime:
    utc_dt = _as_utc(dt)
    if db.get_bind().dialect.name == "sqlite":
        return utc_dt.replace(tzinfo=None)
    return utc_dt


def token_hash(token: str) -> str:
    return hashlib.sha256(token.strip().encode("utf-8")).hexdigest()


def hash_password(password: str) -> str:
    if len(password) < 8:
        raise BadRequestError("Password must be at least 8 characters long.")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored_hash.split("$", 2)
        if scheme != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def is_token_revoked(token: Optional[str]) -> bool:
    if not token:
        return False
    digest = token_hash(token)
    now_ts = time.time()
    with _REVOCATION_LOCK:
        exp = _REVOKED_TOKEN_EXPIRIES.get(digest)
        if exp is not None:
            if exp > now_ts:
                return True
            _REVOKED_TOKEN_EXPIRIES.pop(digest, None)
        overflow = _REVOCATION_CACHE_OVERFLOW
    if overflow:
        eng = get_auth_engine()
        if eng is not None:
            with Session(bind=eng) as db:
                hit = db.execute(
                    select(AuthSessionRecord.id)
                    .where(
                        AuthSessionRecord.token_hash == digest,
                        AuthSessionRecord.revoked_at.is_not(None),
                    )
                    .limit(1)
                ).scalar_one_or_none()
                if hit is not None:
                    return True
    return False


def mark_token_hash_revoked(digest: str, expires_at: Optional[float] = None) -> None:
    global _REVOCATION_CACHE_OVERFLOW
    if not digest:
        return
    now_ts = time.time()
    exp_ts = (
        float(expires_at)
        if expires_at is not None
        else (now_ts + max(60, int(settings.WIMS_SESSION_TTL_SECONDS)))
    )
    if exp_ts <= now_ts:
        return
    with _REVOCATION_LOCK:
        existing = _REVOKED_TOKEN_EXPIRIES.get(digest)
        if existing is not None:
            _REVOKED_TOKEN_EXPIRIES[digest] = max(existing, exp_ts)
            return
        if len(_REVOKED_TOKEN_EXPIRIES) >= _MAX_REVOKED_CACHE:
            expired_keys = [k for k, v in _REVOKED_TOKEN_EXPIRIES.items() if v <= now_ts]
            for k in expired_keys:
                del _REVOKED_TOKEN_EXPIRIES[k]
        if len(_REVOKED_TOKEN_EXPIRIES) >= _MAX_REVOKED_CACHE:
            _REVOCATION_CACHE_OVERFLOW = True
            return
        _REVOKED_TOKEN_EXPIRIES[digest] = exp_ts


def reset_revocation_cache() -> None:
    global _REVOCATION_CACHE_OVERFLOW
    with _REVOCATION_LOCK:
        _REVOKED_TOKEN_EXPIRIES.clear()
        _REVOCATION_CACHE_OVERFLOW = False


def load_revocations_from_engine(engine: Engine) -> None:
    global _BOUND_ENGINE, _REVOCATION_CACHE_OVERFLOW
    _BOUND_ENGINE = engine
    with engine.connect() as conn:
        if "auth_sessions" not in inspect(conn).get_table_names():
            return
        now = datetime.now(timezone.utc)
        now_cmp = now.replace(tzinfo=None) if engine.dialect.name == "sqlite" else now
        rows = conn.execute(
            select(AuthSessionRecord.token_hash, AuthSessionRecord.expires_at).where(
                AuthSessionRecord.revoked_at.is_not(None),
                AuthSessionRecord.expires_at > now_cmp,
            )
        ).all()
        with _REVOCATION_LOCK:
            _REVOKED_TOKEN_EXPIRIES.clear()
            _REVOCATION_CACHE_OVERFLOW = False
            for th, exp in rows:
                if len(_REVOKED_TOKEN_EXPIRIES) >= _MAX_REVOKED_CACHE:
                    _REVOCATION_CACHE_OVERFLOW = True
                    break
                _REVOKED_TOKEN_EXPIRIES[str(th)] = _as_utc(exp).timestamp()


def get_active_user_role(user_id: int) -> Optional[str]:
    eng = get_auth_engine()
    if eng is None:
        return None
    with Session(bind=eng) as db:
        row = db.execute(
            select(UserRecord.role, UserRecord.is_active).where(UserRecord.id == user_id)
        ).one_or_none()
        if row is None:
            return None
        role, is_active = row
        if not is_active:
            return None
        return "admin" if role == "admin" else "member"


class AuthSessionService:
    def create_user(
        self,
        db: Session,
        *,
        username: str,
        password: str,
        role: Optional[str] = None,
    ) -> UserRecord:
        clean_user = (username or "").strip().lower()
        if len(clean_user) < 2 or len(clean_user) > 80:
            raise BadRequestError("Username must be between 2 and 80 characters.")
        existing = db.execute(select(UserRecord).where(UserRecord.username == clean_user)).scalar_one_or_none()
        if existing is not None:
            raise ConflictError("Username is already registered.")
        total_users = int(db.execute(select(func.count(UserRecord.id))).scalar() or 0)
        resolved_role = role if role in ("admin", "member") else ("admin" if total_users == 0 else "member")
        user = UserRecord(
            username=clean_user,
            password_hash=hash_password(password),
            role=resolved_role,
            is_active=True,
            created_at=_db_ts(db, datetime.now(timezone.utc)),
        )
        db.add(user)
        db.flush()
        db.refresh(user)
        return user

    def register_user_locked(
        self,
        db: Session,
        *,
        username: str,
        password: str,
        desired_role: Optional[str],
        accounts_mode: bool,
        allow_self_registration: bool,
        caller_is_admin: bool,
        auth_enabled: bool,
    ) -> UserRecord:
        with _REGISTER_LOCK:
            acquire_write_lock(db, "auth_register")
            db.expire_all()
            total_users = self.count_users(db)
            if accounts_mode and total_users > 0 and not allow_self_registration and not caller_is_admin:
                raise AppError(
                    "Self-registration is disabled.",
                    status_code=403,
                    error_code="registration_disabled",
                )
            if not accounts_mode and auth_enabled and not caller_is_admin:
                raise AppError(
                    "Administrator authentication required.",
                    status_code=401,
                    error_code="unauthorized",
                )
            user = self.create_user(
                db,
                username=username,
                password=password,
                role=desired_role,
            )
            db.flush()
            db.refresh(user)
            return user

    def authenticate_user(self, db: Session, username: str, password: str) -> Optional[UserRecord]:
        clean_user = (username or "").strip().lower()
        if not clean_user or not password:
            return None
        user = db.execute(select(UserRecord).where(UserRecord.username == clean_user)).scalar_one_or_none()
        if user is None or not user.is_active:
            return None
        if not verify_password(password, user.password_hash):
            return None
        return user

    def count_users(self, db: Session) -> int:
        return int(db.execute(select(func.count(UserRecord.id))).scalar() or 0)

    def get_user_by_id(self, db: Session, user_id: int) -> Optional[UserRecord]:
        return db.get(UserRecord, user_id)

    def record_session(
        self,
        db: Session,
        *,
        token: str,
        scope: str,
        ttl_seconds: int,
        client_ip: Optional[str] = None,
        user_agent: Optional[str] = None,
        user_id: Optional[int] = None,
    ) -> AuthSessionRecord:
        now = datetime.now(timezone.utc)
        # Opportunistically prune stale expired sessions
        cutoff = now - timedelta(days=7)
        db.execute(delete(AuthSessionRecord).where(AuthSessionRecord.expires_at < _db_ts(db, cutoff)))

        rec = AuthSessionRecord(
            token_hash=token_hash(token),
            user_id=user_id,
            scope=scope,
            client_ip=(client_ip or "")[:64] or None,
            user_agent=(user_agent or "")[:255] or None,
            created_at=_db_ts(db, now),
            expires_at=_db_ts(db, now + timedelta(seconds=max(60, int(ttl_seconds)))),
            revoked_at=None,
        )
        db.add(rec)
        db.flush()
        db.refresh(rec)
        return rec

    def list_active_sessions(
        self,
        db: Session,
        *,
        current_token: Optional[str] = None,
        user_id: Optional[int] = None,
    ) -> list[dict]:
        now = datetime.now(timezone.utc)
        stmt = (
            select(AuthSessionRecord)
            .where(
                AuthSessionRecord.revoked_at.is_(None),
                AuthSessionRecord.expires_at > _db_ts(db, now),
            )
            .order_by(AuthSessionRecord.created_at.desc(), AuthSessionRecord.id.desc())
        )
        if user_id is not None:
            stmt = stmt.where(AuthSessionRecord.user_id == user_id)
        rows = db.execute(stmt).scalars().all()
        cur_hash = token_hash(current_token) if current_token else None
        return [
            {
                "id": r.id,
                "scope": r.scope,
                "user_id": r.user_id,
                "client_ip": r.client_ip,
                "user_agent": r.user_agent,
                "created_at": _as_utc(r.created_at).isoformat(),
                "expires_at": _as_utc(r.expires_at).isoformat(),
                "current": bool(cur_hash and hmac.compare_digest(r.token_hash, cur_hash)),
            }
            for r in rows
        ]

    def revoke_session_by_token(
        self,
        db: Session,
        token: Optional[str],
        *,
        allow_unrecorded_exp: Optional[float] = None,
    ) -> bool:
        if not token:
            return False
        th = token_hash(token)
        rec = db.execute(select(AuthSessionRecord).where(AuthSessionRecord.token_hash == th)).scalar_one_or_none()
        if rec is not None:
            exp_ts = _as_utc(rec.expires_at).timestamp()
            was_active = rec.revoked_at is None
            if was_active:
                rec.revoked_at = _db_ts(db, datetime.now(timezone.utc))
                db.flush()
            mark_token_hash_revoked(th, expires_at=exp_ts)
            return was_active
        if allow_unrecorded_exp is not None and allow_unrecorded_exp > time.time():
            mark_token_hash_revoked(th, expires_at=allow_unrecorded_exp)
            return True
        return False

    def revoke_session_by_id(
        self,
        db: Session,
        session_id: int,
        *,
        user_id: Optional[int] = None,
        is_admin: bool = True,
    ) -> None:
        rec = db.get(AuthSessionRecord, session_id)
        if rec is None:
            raise NotFoundError("Session not found.")
        if not is_admin and rec.user_id != user_id:
            raise AppError("Not authorized to revoke another user's session.", status_code=403, error_code="forbidden")
        mark_token_hash_revoked(rec.token_hash, expires_at=_as_utc(rec.expires_at).timestamp())
        if rec.revoked_at is None:
            rec.revoked_at = _db_ts(db, datetime.now(timezone.utc))
            db.flush()

    def revoke_all_sessions(self, db: Session, *, user_id: Optional[int] = None) -> int:
        now_ts = _db_ts(db, datetime.now(timezone.utc))
        stmt = select(AuthSessionRecord).where(AuthSessionRecord.revoked_at.is_(None))
        if user_id is not None:
            stmt = stmt.where(AuthSessionRecord.user_id == user_id)
        rows = db.execute(stmt).scalars().all()
        for r in rows:
            mark_token_hash_revoked(r.token_hash, expires_at=_as_utc(r.expires_at).timestamp())
            r.revoked_at = now_ts
        db.flush()
        return len(rows)


auth_session_service = AuthSessionService()
