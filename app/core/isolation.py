"""Fail-closed filesystem and environment isolation safeguards (stdlib only)."""
from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Iterable, Optional, Sequence
from urllib.parse import unquote

_SAFE_UNSET_ENV_KEYS = (
    "PUBLIC_BASE_URL",
    "CORS_ALLOWED_ORIGINS",
    "ALLOWED_HOSTS",
    "WIMS_AUTH_MODE",
    "ALLOW_SELF_REGISTRATION",
    "WIMS_ACCESS_PIN",
    "WIMS_AUTH_BYPASS_LOCALHOST",
    "WIMS_SESSION_SECRET",
    "TRUST_LOCAL_PROXY_HEADERS",
    "SCANNER_ENABLED",
    "ALLOW_LOCAL_OLLAMA",
    "MAX_TOTAL_UPLOADS_MB",
    "VISION_PROVIDER",
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "OLLAMA_BASE_URL",
)

_WINDOWS_UNC_PREFIX = "\\\\?\\"
_SQLITE_SCHEME_RE = re.compile(r"^sqlite(?:\+[a-z0-9_]+)?://(.*)$", re.IGNORECASE)
_WINDOWS_DRIVE_SLASH_RE = re.compile(r"^/([A-Za-z]:[/\\].*)$")
_LOOPBACK_ADMIN_SHARE_RE = re.compile(
    r"^(?:\\\\\?\\unc\\|\\\\)(?:localhost|127\.0\.0\.1)\\([A-Za-z])\$([\\/].*)?$",
    re.IGNORECASE,
)
_FILE_URI_PREFIX_RE = re.compile(r"^file://(?:localhost)?(/.*)$", re.IGNORECASE)
_FILE_PLAIN_PREFIX_RE = re.compile(r"^file:(.*)$", re.IGNORECASE)


def is_isolated_mode_enabled() -> bool:
    raw = os.getenv("WIMS_ISOLATED_MODE", "")
    return raw.strip().lower() in ("1", "true", "yes", "on")


def should_skip_dotenv() -> bool:
    raw = os.getenv("WIMS_SKIP_DOTENV", "")
    return is_isolated_mode_enabled() or raw.strip().lower() in ("1", "true", "yes", "on")


def canonical_path(path: str | Path) -> str:
    """Resolve symlinks, Windows junctions, loopback admin shares, relative segments, and case."""
    text = str(path).strip()
    if not text:
        raise RuntimeError("Isolation check failed: path must not be empty.")
    abs_path = os.path.abspath(text)
    resolved = os.path.realpath(abs_path)
    if resolved.startswith(_WINDOWS_UNC_PREFIX) and resolved[:8].lower() != "\\\\?\\unc\\":
        resolved = resolved[len(_WINDOWS_UNC_PREFIX):]
    admin_match = _LOOPBACK_ADMIN_SHARE_RE.match(resolved)
    if admin_match:
        drive = admin_match.group(1)
        tail = (admin_match.group(2) or "\\").lstrip("\\/")
        resolved = f"{drive}:\\{tail}"
    return os.path.normcase(os.path.normpath(resolved))


def is_path_within(candidate: str | Path, root: str | Path) -> bool:
    """Return True if candidate equals root or lies beneath root (case- & link-insensitive)."""
    cand = canonical_path(candidate)
    base = canonical_path(root)
    try:
        return os.path.commonpath([cand, base]) == base
    except ValueError:
        return False


def paths_overlap(a: str | Path, b: str | Path) -> bool:
    return is_path_within(a, b) or is_path_within(b, a)


def default_forbidden_roots(repo_root: Path) -> tuple[Path, ...]:
    root = repo_root
    return (
        root / "data",
        root / "logs",
        root / ".env",
    )


def _sqlite_path_from_url(database_url: str) -> Optional[Path]:
    raw_url = database_url.strip()
    if not raw_url:
        raise RuntimeError("Isolation check failed: DATABASE_URL must not be empty.")
    # Match sqlite:// and driver-qualified sqlite+pysqlite://, sqlite+aiosqlite://, etc.
    m = _SQLITE_SCHEME_RE.match(raw_url)
    if m is None:
        if raw_url.lower().startswith("sqlite"):
            raise RuntimeError(f"Isolation check failed: unsupported SQLite URL format {raw_url!r}.")
        return None

    tail = m.group(1)
    if tail == "":
        return None
    if not tail.startswith("/"):
        raise RuntimeError(f"Isolation check failed: unsupported SQLite URL authority in {raw_url!r}.")
    # Strip the single URL path separator after sqlite://
    rest = tail[1:]
    # Remove query/fragment before checking :memory: or filesystem path
    path_part = unquote(rest.split("?", 1)[0].split("#", 1)[0])
    if path_part == "" or path_part == ":memory:":
        return None
    if path_part.startswith(":memory:"):
        raise RuntimeError(f"Isolation check failed: ambiguous :memory: SQLite URL {raw_url!r}.")

    # Handle RFC 8089 SQLite URIs: file:///C:/..., file://localhost/C:/..., file:path
    uri_match = _FILE_URI_PREFIX_RE.match(path_part)
    if uri_match:
        path_part = uri_match.group(1)
    else:
        plain_file = _FILE_PLAIN_PREFIX_RE.match(path_part)
        if plain_file:
            path_part = plain_file.group(1)
            if path_part == ":memory:":
                return None

    # Normalize /C:/path (4-slash URL or file:///C:/path) to C:/path
    drive_match = _WINDOWS_DRIVE_SLASH_RE.match(path_part)
    if drive_match:
        path_part = drive_match.group(1)

    if path_part.startswith("//"):
        raise RuntimeError(f"Isolation check failed: unsupported UNC/authority SQLite path in {raw_url!r}.")

    return Path(path_part)


def _assert_not_forbidden(label: str, path: str | Path, forbidden_roots: Sequence[Path]) -> None:
    cand_text = str(path).strip()
    if not cand_text:
        raise RuntimeError(f"Isolation check failed: {label} is missing or empty.")
    cand_canon = canonical_path(cand_text)
    for forbidden in forbidden_roots:
        forb_canon = canonical_path(forbidden)
        try:
            if os.path.commonpath([cand_canon, forb_canon]) == forb_canon:
                raise RuntimeError(
                    f"Isolation check failed: {label} ({path}) overlaps protected path ({forbidden})."
                )
            # Also reject a directory that encloses a protected root (e.g., repo root itself)
            if label != "database_url" and os.path.commonpath([cand_canon, forb_canon]) == cand_canon:
                raise RuntimeError(
                    f"Isolation check failed: {label} ({path}) contains protected path ({forbidden})."
                )
        except ValueError:
            # Different Windows drives cannot overlap
            continue


def validate_isolated_paths(
    repo_root: str | Path,
    *,
    data_dir: Optional[str | Path],
    log_dir: Optional[str | Path],
    database_url: Optional[str] = None,
    upload_dir: Optional[str | Path] = None,
    originals_dir: Optional[str | Path] = None,
    thumbnails_dir: Optional[str | Path] = None,
    attachments_dir: Optional[str | Path] = None,
    backup_dir: Optional[str | Path] = None,
    certs_dir: Optional[str | Path] = None,
    env_file: Optional[str | Path] = None,
    log_file: Optional[str | Path] = None,
    forbidden_roots: Optional[Iterable[str | Path]] = None,
) -> None:
    """Fail-closed validation ensuring isolated paths do not touch protected roots."""
    repo = Path(repo_root)
    roots = tuple(Path(p) for p in forbidden_roots) if forbidden_roots is not None else default_forbidden_roots(repo)

    if data_dir is None or not str(data_dir).strip():
        raise RuntimeError("Isolation check failed: DATA_DIR must be explicitly configured.")
    if log_dir is None or not str(log_dir).strip():
        raise RuntimeError("Isolation check failed: LOG_DIR must be explicitly configured.")

    _assert_not_forbidden("DATA_DIR", data_dir, roots)
    _assert_not_forbidden("LOG_DIR", log_dir, roots)
    if upload_dir is not None:
        _assert_not_forbidden("UPLOAD_DIR", upload_dir, roots)
    if originals_dir is not None:
        _assert_not_forbidden("ORIGINALS_DIR", originals_dir, roots)
    if thumbnails_dir is not None:
        _assert_not_forbidden("THUMBNAILS_DIR", thumbnails_dir, roots)
    if attachments_dir is not None:
        _assert_not_forbidden("ATTACHMENTS_DIR", attachments_dir, roots)
    if backup_dir is not None:
        _assert_not_forbidden("BACKUP_DIR", backup_dir, roots)
    if certs_dir is not None:
        _assert_not_forbidden("CERTS_DIR", certs_dir, roots)
    if env_file is not None:
        _assert_not_forbidden("ENV_FILE", env_file, roots)
    if log_file is not None:
        _assert_not_forbidden("LOG_FILE", log_file, roots)
    if database_url is not None:
        db_path = _sqlite_path_from_url(database_url)
        if db_path is not None:
            _assert_not_forbidden("database_url", db_path, roots)


@dataclass
class IsolatedEnvironment:
    root: Path
    data_dir: Path
    log_dir: Path
    upload_dir: Path
    originals_dir: Path
    thumbnails_dir: Path
    attachments_dir: Path
    backup_dir: Path
    certs_dir: Path
    database_url: str
    repo_root: Path
    forbidden_roots: tuple[Path, ...]
    _created_canon_root: str = field(default="", repr=False)

    def child_env(self, base_env: Optional[dict[str, str]] = None) -> dict[str, str]:
        env = dict(os.environ if base_env is None else base_env)
        for key in _SAFE_UNSET_ENV_KEYS:
            env.pop(key, None)
        env["WIMS_ISOLATED_MODE"] = "1"
        env["WIMS_SKIP_DOTENV"] = "1"
        env["DATA_DIR"] = str(self.data_dir)
        env["LOG_DIR"] = str(self.log_dir)
        env["DATABASE_URL"] = self.database_url
        env["AUTO_BACKUP_ENABLED"] = "false"
        env["HOST"] = "127.0.0.1"
        env["HTTPS_ENABLED"] = "false"
        return env

    def apply_to_environ(self) -> None:
        for key in _SAFE_UNSET_ENV_KEYS:
            os.environ.pop(key, None)
        os.environ["WIMS_ISOLATED_MODE"] = "1"
        os.environ["WIMS_SKIP_DOTENV"] = "1"
        os.environ["DATA_DIR"] = str(self.data_dir)
        os.environ["LOG_DIR"] = str(self.log_dir)
        os.environ["DATABASE_URL"] = self.database_url
        os.environ["AUTO_BACKUP_ENABLED"] = "false"

    def cleanup(self) -> None:
        """Delete the disposable root only after verifying provenance and safety."""
        canon_root = canonical_path(self.root)
        for forbidden in self.forbidden_roots:
            if paths_overlap(self.root, forbidden):
                raise RuntimeError(
                    f"Refusing to delete isolated root ({self.root}) overlapping protected path ({forbidden})."
                )
        if self._created_canon_root and canon_root != self._created_canon_root:
            raise RuntimeError(
                f"Refusing to delete mutated isolated root ({self.root}); expected {self._created_canon_root}."
            )
        root_path = Path(canon_root)
        if root_path.parent == root_path or canon_root == canonical_path(tempfile.gettempdir()):
            raise RuntimeError(f"Refusing to delete unsafe root directory ({self.root}).")
        if self.root.exists():
            shutil.rmtree(self.root, ignore_errors=True)


def prepare_isolated_environment(
    *,
    repo_root: Optional[str | Path] = None,
    base_dir: Optional[str | Path] = None,
    prefix: str = "wims_isolated_",
    database_url: Optional[str] = None,
    forbidden_roots: Optional[Iterable[str | Path]] = None,
    apply_env: bool = True,
) -> IsolatedEnvironment:
    """Create and validate a disposable environment before importing app modules."""
    repo = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parent.parent.parent
    roots = tuple(Path(p) for p in forbidden_roots) if forbidden_roots is not None else default_forbidden_roots(repo)

    effective_base = str(base_dir) if base_dir is not None else tempfile.gettempdir()
    _assert_not_forbidden("TEMP_BASE_DIR", effective_base, roots)

    root = Path(tempfile.mkdtemp(prefix=prefix, dir=str(base_dir) if base_dir is not None else None))
    created_canon = canonical_path(root)
    try:
        data_dir = root / "data"
        log_dir = root / "logs"
        upload_dir = data_dir / "uploads"
        originals_dir = upload_dir / "originals"
        thumbnails_dir = upload_dir / "thumbnails"
        attachments_dir = upload_dir / "attachments"
        backup_dir = data_dir / "backups"
        certs_dir = data_dir / "certs"
        db_url = database_url if database_url is not None else f"sqlite:///{(data_dir / 'inventory.db').as_posix()}"

        validate_isolated_paths(
            repo,
            data_dir=data_dir,
            log_dir=log_dir,
            database_url=db_url,
            upload_dir=upload_dir,
            backup_dir=backup_dir,
            certs_dir=certs_dir,
            log_file=log_dir / "wims.log",
            forbidden_roots=roots,
        )
        for d in (data_dir, log_dir, originals_dir, thumbnails_dir, attachments_dir, backup_dir, certs_dir):
            d.mkdir(parents=True, exist_ok=True)
    except Exception:
        shutil.rmtree(root, ignore_errors=True)
        raise

    env = IsolatedEnvironment(
        root=root,
        data_dir=data_dir,
        log_dir=log_dir,
        upload_dir=upload_dir,
        originals_dir=originals_dir,
        thumbnails_dir=thumbnails_dir,
        attachments_dir=attachments_dir,
        backup_dir=backup_dir,
        certs_dir=certs_dir,
        database_url=db_url,
        repo_root=repo,
        forbidden_roots=roots,
        _created_canon_root=created_canon,
    )
    if apply_env:
        env.apply_to_environ()
    return env
