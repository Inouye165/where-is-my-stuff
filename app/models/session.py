from datetime import datetime
from typing import Optional
from sqlalchemy import Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base, UTCDateTimeType, utc_now


class UserRecord(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="member")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTimeType(), default=utc_now, nullable=False)


class AuthSessionRecord(Base):
    __tablename__ = "auth_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    scope: Mapped[str] = mapped_column(String(32), nullable=False, default="full")
    client_ip: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTimeType(), default=utc_now, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTimeType(), nullable=False, index=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTimeType(), nullable=True, index=True)


class CaptureSessionRecord(Base):
    __tablename__ = "capture_sessions"

    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    location_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("locations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    photos_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[datetime] = mapped_column(UTCDateTimeType(), default=utc_now, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTimeType(), nullable=False, index=True)


class UnitSetupSessionRecord(Base):
    __tablename__ = "unit_setup_sessions"

    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    room_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("locations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    room_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="waiting_for_phone")
    unit_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("locations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    unit_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    current_drawer_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unit_creating: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTimeType(), default=utc_now, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTimeType(), nullable=False, index=True)


class LabelScanSessionRecord(Base):
    __tablename__ = "label_scan_sessions"

    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    container_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("locations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    container_name: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="waiting_for_photo")
    overview_photo_path: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    active_zone_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    closeup_photos_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    results_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[datetime] = mapped_column(UTCDateTimeType(), default=utc_now, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTimeType(), nullable=False, index=True)


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"

    endpoint: Mapped[str] = mapped_column(String(80), primary_key=True)
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    response_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTimeType(), default=utc_now, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTimeType(), nullable=False, index=True)
