from typing import List, Optional
from pydantic import BaseModel, Field


class AuthLoginRequest(BaseModel):
    pin: Optional[str] = Field(default=None, min_length=1, max_length=128)
    username: Optional[str] = Field(default=None, min_length=2, max_length=80)
    password: Optional[str] = Field(default=None, min_length=1, max_length=256)


class AuthRegisterRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=80)
    password: str = Field(..., min_length=8, max_length=256)
    role: Optional[str] = Field(default=None)


class AuthUserResponse(BaseModel):
    id: Optional[int] = None
    username: str
    role: str
    auth_mode: str


class AuthStatusResponse(BaseModel):
    auth_enabled: bool
    authenticated: bool
    localhost_bypass: bool = False
    auth_mode: str = "pin"
    role: Optional[str] = None


class AuthSessionSummary(BaseModel):
    id: int
    scope: str
    user_id: Optional[int] = None
    client_ip: Optional[str] = None
    user_agent: Optional[str] = None
    created_at: str
    expires_at: str
    current: bool = False


class AuthSessionListResponse(BaseModel):
    sessions: List[AuthSessionSummary]


class SessionRevokeResponse(BaseModel):
    status: str = "revoked"


class SessionRevokeAllResponse(BaseModel):
    revoked_count: int
