from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets
import threading
from typing import Optional
from sqlalchemy import delete, func, inspect, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from app.core.exceptions import AppError, BadRequestError, ConflictError, NotFoundError
from app.models.session import AuthSessionRecord, UserRecord

_REVOCATION_LOCK = threading.Lock()
_REVOKED_TOKEN_HASHES: set[str] = set()
_MAX_REVOKED_CACHE = 20_000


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
    with _REVOCATION_LOCK:
        return digest in _REVOKED_TOKEN_HASHES


def mark_token_hash_revoked(digest: str) -> None:
    if not digest:
        return
    with _REVOCATION_LOCK:
        if len(_REVOKED_TOKEN_HASHES) >= _MAX_REVOKED_CACHE:
            _REVOKED_TOKEN_HASHES.clear()
        _REVOKED_TOKEN_HASHES.add(digest)


def reset_revocation_cache() -> None:
    with _REVOCATION_LOCK:
        _REVOKED_TOKEN_HASHES.clear()


def load_revocations_from_engine(engine: Engine) -> None:
    with engine.connect() as conn:
        if "auth_sessions" not in inspect(conn).get_table_names():
            return
        now = datetime.now(timezone.utc)
        now_cmp = now.replace(tzinfo=None) if engine.dialect.name == "sqlite" else now
        rows = conn.execute(
            select(AuthSessionRecord.token_hash).where(
                AuthSessionRecord.revoked_at.is_not(None),
                AuthSessionRecord.expires_at > now_cmp,
            )
        ).scalars().all()
        with _REVOCATION_LOCK:
            _REVOKED_TOKEN_HASHES.clear()
            for th in rows:
                _REVOKED_TOKEN_HASHES.add(str(th))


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

    def revoke_session_by_token(self, db: Session, token: Optional[str]) -> bool:
        if not token:
            return False
        th = token_hash(token)
        mark_token_hash_revoked(th)
        rec = db.execute(select(AuthSessionRecord).where(AuthSessionRecord.token_hash == th)).scalar_one_or_none()
        if rec is None or rec.revoked_at is not None:
            return False
        rec.revoked_at = _db_ts(db, datetime.now(timezone.utc))
        db.flush()
        return True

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
        mark_token_hash_revoked(rec.token_hash)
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
            mark_token_hash_revoked(r.token_hash)
            r.revoked_at = now_ts
        db.flush()
        return len(rows)


auth_session_service = AuthSessionService()
