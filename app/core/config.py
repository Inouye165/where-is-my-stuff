import os
from pathlib import Path
from typing import List, Optional
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator
from app.core.isolation import (
    is_isolated_mode_enabled,
    should_skip_dotenv,
    validate_isolated_paths,
)

BASE_DIR_DEFAULT = Path(__file__).resolve().parent.parent.parent
if not should_skip_dotenv():
    load_dotenv(BASE_DIR_DEFAULT / ".env", override=False)


def _parse_origins(raw: str) -> List[str]:
    if not raw or not raw.strip():
        return []
    return [item.strip() for item in raw.split(",") if item.strip()]


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be an integer, got {raw!r}.") from exc


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    val = raw.strip().lower()
    if val in ("1", "true", "yes", "on"):
        return True
    if val in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"Environment variable {name} must be a boolean, got {raw!r}.")


def _default_data_dir() -> Path:
    raw = os.getenv("DATA_DIR")
    return Path(raw.strip()) if (raw and raw.strip()) else (BASE_DIR_DEFAULT / "data")


def _default_log_dir() -> Path:
    raw = os.getenv("LOG_DIR")
    return Path(raw.strip()) if (raw and raw.strip()) else (BASE_DIR_DEFAULT / "logs")


DATA_DIR_DEFAULT = _default_data_dir()
LOG_DIR_DEFAULT = _default_log_dir()


class Settings(BaseModel):
    model_config = ConfigDict(validate_assignment=True, arbitrary_types_allowed=True)

    APP_NAME: str = Field(default_factory=lambda: os.getenv("APP_NAME", "WhereIsMyStuff (WIMS) Inventory"))
    APP_ENV: str = Field(default_factory=lambda: os.getenv("APP_ENV", "production"))
    BASE_DIR: Path = BASE_DIR_DEFAULT
    DATA_DIR: Path = DATA_DIR_DEFAULT
    UPLOAD_DIR: Path = DATA_DIR_DEFAULT / "uploads"
    ORIGINALS_DIR: Path = DATA_DIR_DEFAULT / "uploads" / "originals"
    THUMBNAILS_DIR: Path = DATA_DIR_DEFAULT / "uploads" / "thumbnails"
    ATTACHMENTS_DIR: Path = DATA_DIR_DEFAULT / "uploads" / "attachments"
    BACKUP_DIR: Path = DATA_DIR_DEFAULT / "backups"
    CERTS_DIR: Path = DATA_DIR_DEFAULT / "certs"
    LOG_DIR: Path = LOG_DIR_DEFAULT

    DATABASE_URL: str = Field(
        default_factory=lambda: os.getenv(
            "DATABASE_URL", f"sqlite:///{(DATA_DIR_DEFAULT / 'inventory.db').as_posix()}"
        )
    )
    HOST: str = Field(default_factory=lambda: os.getenv("HOST", "0.0.0.0"))  # noqa: S104
    PORT: int = Field(default_factory=lambda: _env_int("PORT", 8000))
    HTTPS_ENABLED: bool = Field(default_factory=lambda: _env_bool("HTTPS_ENABLED", True))
    HTTPS_PORT: int = Field(default_factory=lambda: _env_int("HTTPS_PORT", 8443))

    MAX_IMAGE_UPLOAD_SIZE_MB: int = Field(default_factory=lambda: _env_int("MAX_IMAGE_UPLOAD_SIZE_MB", 15))
    MAX_IMAGE_DIMENSION: int = Field(default_factory=lambda: _env_int("MAX_IMAGE_DIMENSION", 1600))
    MAX_LABEL_SCAN_DIMENSION: int = Field(default_factory=lambda: _env_int("MAX_LABEL_SCAN_DIMENSION", 4096))
    THUMBNAIL_MAX_DIMENSION: int = Field(default_factory=lambda: _env_int("THUMBNAIL_MAX_DIMENSION", 400))
    MAX_IMAGE_PIXELS: int = Field(default_factory=lambda: _env_int("MAX_IMAGE_PIXELS", 36000000))

    LOG_LEVEL: str = Field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO"))
    _explicit_dirs: set[str] = PrivateAttr(default_factory=set)

    BACKUP_RETENTION_COUNT: int = Field(default_factory=lambda: _env_int("BACKUP_RETENTION_COUNT", 10))
    AUTO_BACKUP_ENABLED: bool = Field(default_factory=lambda: _env_bool("AUTO_BACKUP_ENABLED", True))
    AUTO_BACKUP_INTERVAL_HOURS: int = Field(default_factory=lambda: _env_int("AUTO_BACKUP_INTERVAL_HOURS", 24))
    TRASH_RETENTION_DAYS: int = Field(default_factory=lambda: max(1, _env_int("TRASH_RETENTION_DAYS", 30)))
    TRASH_AUTO_PURGE_ENABLED: bool = Field(default_factory=lambda: _env_bool("TRASH_AUTO_PURGE_ENABLED", False))
    CORS_ALLOWED_ORIGINS: List[str] = Field(
        default_factory=lambda: _parse_origins(os.getenv("CORS_ALLOWED_ORIGINS", ""))
    )
    ALLOWED_HOSTS: List[str] = Field(
        default_factory=lambda: _parse_origins(os.getenv("ALLOWED_HOSTS", ""))
    )
    PUBLIC_BASE_URL: Optional[str] = Field(default_factory=lambda: os.getenv("PUBLIC_BASE_URL") or None)
    WIMS_AUTH_MODE: str = Field(
        default_factory=lambda: (os.getenv("WIMS_AUTH_MODE", "pin") or "pin").strip().lower()
    )
    ALLOW_SELF_REGISTRATION: bool = Field(
        default_factory=lambda: _env_bool("ALLOW_SELF_REGISTRATION", False)
    )
    WIMS_ACCESS_PIN: Optional[str] = Field(
        default_factory=lambda: (os.getenv("WIMS_ACCESS_PIN") or "").strip() or None
    )
    WIMS_AUTH_BYPASS_LOCALHOST: bool = Field(
        default_factory=lambda: _env_bool("WIMS_AUTH_BYPASS_LOCALHOST", False)
    )
    WIMS_SESSION_SECRET: Optional[str] = Field(
        default_factory=lambda: (os.getenv("WIMS_SESSION_SECRET") or "").strip() or None
    )
    WIMS_SESSION_TTL_SECONDS: int = Field(
        default_factory=lambda: _env_int("WIMS_SESSION_TTL_SECONDS", 14 * 24 * 3600)
    )
    TRUST_LOCAL_PROXY_HEADERS: bool = Field(
        default_factory=lambda: _env_bool("TRUST_LOCAL_PROXY_HEADERS", True)
    )
    SCANNER_ENABLED: bool = Field(
        default_factory=lambda: _env_bool("SCANNER_ENABLED", True)
    )
    ALLOW_LOCAL_OLLAMA: bool = Field(
        default_factory=lambda: _env_bool("ALLOW_LOCAL_OLLAMA", True)
    )
    MAX_TOTAL_UPLOADS_MB: int = Field(
        default_factory=lambda: _env_int("MAX_TOTAL_UPLOADS_MB", 0)
    )
    RATE_LIMIT_ENABLED: bool = Field(
        default_factory=lambda: _env_bool("RATE_LIMIT_ENABLED", True)
    )
    RATE_LIMIT_AUTH_PER_MIN: int = Field(default_factory=lambda: _env_int("RATE_LIMIT_AUTH_PER_MIN", 10))
    RATE_LIMIT_AUTH_SESSION_PER_MIN: int = Field(default_factory=lambda: _env_int("RATE_LIMIT_AUTH_SESSION_PER_MIN", 30))
    RATE_LIMIT_BACKUP_DOWNLOAD_PER_MIN: int = Field(default_factory=lambda: _env_int("RATE_LIMIT_BACKUP_DOWNLOAD_PER_MIN", 20))
    RATE_LIMIT_QR_PER_MIN: int = Field(default_factory=lambda: _env_int("RATE_LIMIT_QR_PER_MIN", 240))
    RATE_LIMIT_PREVIEW_PER_MIN: int = Field(default_factory=lambda: _env_int("RATE_LIMIT_PREVIEW_PER_MIN", 120))
    RATE_LIMIT_VISION_PER_MIN: int = Field(default_factory=lambda: _env_int("RATE_LIMIT_VISION_PER_MIN", 60))
    RATE_LIMIT_SYSTEM_PER_MIN: int = Field(default_factory=lambda: _env_int("RATE_LIMIT_SYSTEM_PER_MIN", 10))
    RATE_LIMIT_UPLOAD_PER_MIN: int = Field(default_factory=lambda: _env_int("RATE_LIMIT_UPLOAD_PER_MIN", 180))
    RATE_LIMIT_API_WRITE_PER_MIN: int = Field(default_factory=lambda: _env_int("RATE_LIMIT_API_WRITE_PER_MIN", 300))
    RATE_LIMIT_API_READ_PER_MIN: int = Field(default_factory=lambda: _env_int("RATE_LIMIT_API_READ_PER_MIN", 600))
    VISION_PROVIDER: str = Field(default_factory=lambda: os.getenv("VISION_PROVIDER", "local"))
    OLLAMA_BASE_URL: str = Field(default_factory=lambda: os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"))
    OLLAMA_VISION_MODEL: str = Field(default_factory=lambda: os.getenv("OLLAMA_VISION_MODEL", "qwen3-vl:8b-instruct"))
    OLLAMA_NUM_CTX: int = Field(default_factory=lambda: _env_int("OLLAMA_NUM_CTX", 16384))
    OLLAMA_THINK: bool = Field(default_factory=lambda: _env_bool("OLLAMA_THINK", False))
    OLLAMA_SINGLE_IMAGE_MAX_DIM: int = Field(default_factory=lambda: _env_int("OLLAMA_SINGLE_IMAGE_MAX_DIM", 1600))
    OLLAMA_MULTI_IMAGE_MAX_DIM: int = Field(default_factory=lambda: _env_int("OLLAMA_MULTI_IMAGE_MAX_DIM", 1024))
    GEMINI_API_KEY: Optional[str] = Field(default_factory=lambda: os.getenv("GEMINI_API_KEY") or None)
    GEMINI_VISION_MODEL: str = Field(default_factory=lambda: os.getenv("GEMINI_VISION_MODEL", "gemini-2.5-flash"))
    OPENAI_API_KEY: Optional[str] = Field(default_factory=lambda: os.getenv("OPENAI_API_KEY") or None)
    OPENAI_VISION_MODEL: str = Field(default_factory=lambda: os.getenv("OPENAI_VISION_MODEL", "gpt-4o-mini"))

    @model_validator(mode="after")
    def _sync_init_derived_dirs(self) -> "Settings":
        derived_names = {
            "UPLOAD_DIR",
            "ORIGINALS_DIR",
            "THUMBNAILS_DIR",
            "ATTACHMENTS_DIR",
            "BACKUP_DIR",
            "CERTS_DIR",
        }
        for field_name in derived_names & self.model_fields_set:
            self._explicit_dirs.add(field_name)
        if "DATA_DIR" in self.model_fields_set:
            defaults = {
                "UPLOAD_DIR": self.DATA_DIR / "uploads",
                "ORIGINALS_DIR": self.DATA_DIR / "uploads" / "originals",
                "THUMBNAILS_DIR": self.DATA_DIR / "uploads" / "thumbnails",
                "ATTACHMENTS_DIR": self.DATA_DIR / "uploads" / "attachments",
                "BACKUP_DIR": self.DATA_DIR / "backups",
                "CERTS_DIR": self.DATA_DIR / "certs",
            }
            for field_name, derived_path in defaults.items():
                if field_name not in self._explicit_dirs:
                    object.__setattr__(self, field_name, derived_path)
        return self

    def __setattr__(self, name: str, value: object) -> None:
        super().__setattr__(name, value)
        derived_names = {
            "UPLOAD_DIR",
            "ORIGINALS_DIR",
            "THUMBNAILS_DIR",
            "ATTACHMENTS_DIR",
            "BACKUP_DIR",
            "CERTS_DIR",
        }
        if name in derived_names:
            self._explicit_dirs.add(name)
        elif name == "DATA_DIR":
            data_dir = object.__getattribute__(self, "DATA_DIR")
            if isinstance(data_dir, Path):
                defaults = {
                    "UPLOAD_DIR": data_dir / "uploads",
                    "ORIGINALS_DIR": data_dir / "uploads" / "originals",
                    "THUMBNAILS_DIR": data_dir / "uploads" / "thumbnails",
                    "ATTACHMENTS_DIR": data_dir / "uploads" / "attachments",
                    "BACKUP_DIR": data_dir / "backups",
                    "CERTS_DIR": data_dir / "certs",
                }
                for field_name, derived_path in defaults.items():
                    if field_name not in self._explicit_dirs:
                        super().__setattr__(field_name, derived_path)

    @property
    def sqlite_db_path(self) -> Optional[Path]:
        if not self.DATABASE_URL.startswith("sqlite:///"):
            return None
        raw = self.DATABASE_URL[len("sqlite:///"):]
        if raw == ":memory:":
            return None
        return Path(raw)

    def init_directories(self) -> None:
        if is_isolated_mode_enabled():
            validate_isolated_paths(
                self.BASE_DIR,
                data_dir=self.DATA_DIR,
                log_dir=self.LOG_DIR,
                database_url=self.DATABASE_URL,
                upload_dir=self.UPLOAD_DIR,
                originals_dir=self.ORIGINALS_DIR,
                thumbnails_dir=self.THUMBNAILS_DIR,
                attachments_dir=self.ATTACHMENTS_DIR,
                backup_dir=self.BACKUP_DIR,
                certs_dir=self.CERTS_DIR,
            )
        for directory in (
            self.DATA_DIR,
            self.UPLOAD_DIR,
            self.ORIGINALS_DIR,
            self.THUMBNAILS_DIR,
            self.ATTACHMENTS_DIR,
            self.BACKUP_DIR,
            self.CERTS_DIR,
            self.LOG_DIR,
        ):
            directory.mkdir(parents=True, exist_ok=True)


settings = Settings()
if is_isolated_mode_enabled():
    validate_isolated_paths(
        settings.BASE_DIR,
        data_dir=os.getenv("DATA_DIR"),
        log_dir=os.getenv("LOG_DIR"),
        database_url=settings.DATABASE_URL,
        upload_dir=settings.UPLOAD_DIR,
        originals_dir=settings.ORIGINALS_DIR,
        thumbnails_dir=settings.THUMBNAILS_DIR,
        attachments_dir=settings.ATTACHMENTS_DIR,
        backup_dir=settings.BACKUP_DIR,
        certs_dir=settings.CERTS_DIR,
    )
