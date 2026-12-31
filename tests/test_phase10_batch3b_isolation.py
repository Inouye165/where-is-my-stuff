"""Permanent fail-closed production isolation regression tests (Batch 3B Priority 1).

All tests use disposable sentinel production-like directories in tmp_path.
Never touches or attempts writes to real d:/inventory/data, logs, or .env.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

import pytest

from app.core.isolation import (
    canonical_path,
    is_path_within,
    prepare_isolated_environment,
    validate_isolated_paths,
)

ROOT = Path(__file__).resolve().parent.parent


def _make_sentinel_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "sentinel_repo"
    (repo / "data" / "uploads" / "originals").mkdir(parents=True)
    (repo / "data" / "backups").mkdir(parents=True)
    (repo / "data" / "certs").mkdir(parents=True)
    (repo / "logs").mkdir(parents=True)
    (repo / "data" / "inventory.db").write_bytes(b"SENTINEL_DB")
    (repo / "data" / "inventory.db-wal").write_bytes(b"SENTINEL_WAL")
    (repo / "data" / "inventory.db-shm").write_bytes(b"SENTINEL_SHM")
    (repo / "logs" / "wims.log").write_bytes(b"SENTINEL_LOG\n")
    (repo / ".env").write_bytes(b"WIMS_ACCESS_PIN=sentinel_secret_value\n")
    return repo


def _snapshot(repo: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(repo)): p.read_bytes()
        for p in sorted(repo.rglob("*"))
        if p.is_file()
    }


def _create_link_or_junction(link_path: Path, target_path: Path) -> bool:
    """Create a directory symlink, falling back to a Windows NTFS junction."""
    try:
        link_path.symlink_to(target_path, target_is_directory=True)
        return True
    except OSError:
        if sys.platform == "win32":
            proc = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link_path), str(target_path)],
                capture_output=True,
                text=True,
                timeout=10,
            )
            return proc.returncode == 0
        return False


def test_validate_isolated_paths_accepts_disposable_dirs(tmp_path):
    repo = _make_sentinel_repo(tmp_path)
    safe = tmp_path / "disposable"
    validate_isolated_paths(
        repo,
        data_dir=safe / "data",
        log_dir=safe / "logs",
        database_url=f"sqlite:///{(safe / 'data' / 'test.db').as_posix()}",
        upload_dir=safe / "data" / "uploads",
        backup_dir=safe / "data" / "backups",
        certs_dir=safe / "data" / "certs",
    )


@pytest.mark.parametrize(
    "bad_kwargs",
    [
        {"data_dir": None, "log_dir": "ok_logs"},
        {"data_dir": "", "log_dir": "ok_logs"},
        {"data_dir": "ok_data", "log_dir": None},
        {"data_dir": "   ", "log_dir": "ok_logs"},
    ],
)
def test_validate_isolated_paths_rejects_missing_or_empty(tmp_path, bad_kwargs):
    repo = _make_sentinel_repo(tmp_path)
    snap = _snapshot(repo)
    kwargs = dict(bad_kwargs)
    if kwargs["data_dir"] == "ok_data":
        kwargs["data_dir"] = tmp_path / "ok_data"
    if kwargs["log_dir"] == "ok_logs":
        kwargs["log_dir"] = tmp_path / "ok_logs"
    with pytest.raises(RuntimeError, match="Isolation check failed"):
        validate_isolated_paths(repo, **kwargs)
    assert _snapshot(repo) == snap


def test_validate_isolated_paths_rejects_direct_subpath_and_enclosing_overlap(tmp_path):
    repo = _make_sentinel_repo(tmp_path)
    snap = _snapshot(repo)
    safe = tmp_path / "safe"

    # Direct DATA_DIR overlap
    with pytest.raises(RuntimeError, match="DATA_DIR"):
        validate_isolated_paths(repo, data_dir=repo / "data", log_dir=safe / "logs")
    # Subpath inside logs/
    with pytest.raises(RuntimeError, match="LOG_DIR"):
        validate_isolated_paths(repo, data_dir=safe / "data", log_dir=repo / "logs" / "nested")
    # Enclosing repo root
    with pytest.raises(RuntimeError, match="DATA_DIR"):
        validate_isolated_paths(repo, data_dir=repo, log_dir=safe / "logs")
    # SQLite DATABASE_URL pointing into sentinel data/
    with pytest.raises(RuntimeError, match="database_url"):
        validate_isolated_paths(
            repo,
            data_dir=safe / "data",
            log_dir=safe / "logs",
            database_url=f"sqlite:///{(repo / 'data' / 'inventory.db').as_posix()}",
        )
    # SQLite URL targeting sentinel WAL/SHM, driver-qualified, file:///, 4-slash, :memory:/..., loopback share
    bad_urls = [
        f"sqlite:///{(repo / 'data' / 'inventory.db-wal').as_posix()}",
        f"sqlite+pysqlite:///{(repo / 'data' / 'inventory.db').as_posix()}",
        f"sqlite:///file:///{(repo / 'data' / 'inventory.db').as_posix()}?uri=true",
        f"sqlite:///file://localhost/{(repo / 'data' / 'inventory.db').as_posix()}?uri=true",
        f"sqlite:////{(repo / 'data' / 'inventory.db').as_posix()}",
        f"sqlite:///:memory:/{(repo / 'data' / 'inventory.db').as_posix()}",
    ]
    for bad_url in bad_urls:
        with pytest.raises(RuntimeError, match="Isolation check failed"):
            validate_isolated_paths(
                repo,
                data_dir=safe / "data",
                log_dir=safe / "logs",
                database_url=bad_url,
            )
    # Windows \\?\unc\ case preservation and loopback admin share check
    if sys.platform == "win32":
        assert canonical_path(r"\\?\unc\server\share\dir").startswith(r"\\?\unc\\") or canonical_path(
            r"\\?\unc\server\share\dir"
        ).startswith(r"\\?\unc")
        drv = repo.drive.rstrip(":")
        if drv:
            loopback_unc = f"\\\\localhost\\{drv}$\\{repo.as_posix().split(':', 1)[1].lstrip('/')}/data/inventory.db"
            with pytest.raises(RuntimeError, match="DATA_DIR"):
                validate_isolated_paths(repo, data_dir=loopback_unc, log_dir=safe / "logs")
    # File symlink inside safe_logs pointing at protected wims.log must fail closed
    safe_logs = safe / "logs_file_link"
    safe_logs.mkdir(parents=True, exist_ok=True)
    log_link = safe_logs / "wims.log"
    try:
        log_link.symlink_to(repo / "logs" / "wims.log")
    except OSError:
        pass
    else:
        with pytest.raises(RuntimeError, match="LOG_FILE"):
            validate_isolated_paths(repo, data_dir=safe / "data", log_dir=safe_logs, log_file=log_link)
    # Upload/backup/certs overlap
    with pytest.raises(RuntimeError, match="UPLOAD_DIR"):
        validate_isolated_paths(
            repo,
            data_dir=safe / "data",
            log_dir=safe / "logs",
            upload_dir=repo / "data" / "uploads",
        )
    with pytest.raises(RuntimeError, match="BACKUP_DIR"):
        validate_isolated_paths(
            repo,
            data_dir=safe / "data",
            log_dir=safe / "logs",
            backup_dir=repo / "data" / "backups",
        )
    with pytest.raises(RuntimeError, match="CERTS_DIR"):
        validate_isolated_paths(
            repo,
            data_dir=safe / "data",
            log_dir=safe / "logs",
            certs_dir=repo / "data" / "certs",
        )
    assert _snapshot(repo) == snap


@pytest.mark.skipif(sys.platform != "win32", reason="Windows case-insensitive filesystem check")
def test_validate_isolated_paths_rejects_windows_case_mismatch(tmp_path):
    repo = _make_sentinel_repo(tmp_path)
    upper_data = Path(str(repo / "data").upper())
    upper_logs = Path(str(repo / "logs").upper())
    safe = tmp_path / "safe"
    assert is_path_within(upper_data, repo / "data")
    with pytest.raises(RuntimeError, match="DATA_DIR"):
        validate_isolated_paths(repo, data_dir=upper_data, log_dir=safe / "logs")
    with pytest.raises(RuntimeError, match="LOG_DIR"):
        validate_isolated_paths(repo, data_dir=safe / "data", log_dir=upper_logs)


def test_validate_isolated_paths_rejects_symlink_or_junction_escape(tmp_path):
    repo = _make_sentinel_repo(tmp_path)
    safe = tmp_path / "safe"
    safe.mkdir()
    escape_link = safe / "escape_logs"
    if not _create_link_or_junction(escape_link, repo / "logs"):
        pytest.skip("OS refused symlink and junction creation")
    assert canonical_path(escape_link) == canonical_path(repo / "logs")
    with pytest.raises(RuntimeError, match="LOG_DIR"):
        validate_isolated_paths(repo, data_dir=safe / "data", log_dir=escape_link)


def test_prepare_isolated_environment_child_env_and_safe_cleanup(tmp_path):
    repo = _make_sentinel_repo(tmp_path)
    base_dir = tmp_path / "disposable_base"
    base_dir.mkdir()
    env = prepare_isolated_environment(
        repo_root=repo,
        base_dir=base_dir,
        prefix="wims_iso_test_",
        apply_env=False,
    )
    try:
        assert env.data_dir.is_dir() and env.log_dir.is_dir()
        child = env.child_env({"WIMS_ACCESS_PIN": "leaked", "GEMINI_API_KEY": "leaked", "PATH": os.environ.get("PATH", "")})
        assert child["WIMS_ISOLATED_MODE"] == "1"
        assert child["WIMS_SKIP_DOTENV"] == "1"
        assert child["DATA_DIR"] == str(env.data_dir)
        assert child["LOG_DIR"] == str(env.log_dir)
        assert child["AUTO_BACKUP_ENABLED"] == "false"
        assert "WIMS_ACCESS_PIN" not in child
        assert "GEMINI_API_KEY" not in child

        # Refuse cleanup if root overlaps a forbidden root
        unsafe_env = prepare_isolated_environment(
            repo_root=repo,
            base_dir=base_dir,
            prefix="wims_iso_refuse_",
            apply_env=False,
        )
        unsafe_env.root = repo / "data"
        with pytest.raises(RuntimeError, match="Refusing to delete"):
            unsafe_env.cleanup()
        assert (repo / "data" / "inventory.db").read_bytes() == b"SENTINEL_DB"
    finally:
        env.cleanup()
    assert not env.root.exists()


def test_subprocess_config_and_logging_fail_closed_before_writes(tmp_path):
    repo = _make_sentinel_repo(tmp_path)
    snap = _snapshot(repo)
    safe = tmp_path / "safe"
    safe.mkdir()

    # 1. Missing LOG_DIR in isolated mode fails before importing/creating files
    proc_missing = subprocess.run(
        [sys.executable, "-c", "import app.core.config"],
        cwd=str(ROOT),
        env={
            "PATH": os.environ.get("PATH", ""),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
            "PYTHONPATH": str(ROOT),
            "WIMS_ISOLATED_MODE": "1",
            "DATA_DIR": str(safe / "data"),
        },
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc_missing.returncode != 0
    assert "LOG_DIR" in proc_missing.stderr

    # 2. Overlapping DATA_DIR against real repo forbidden root fails before writes
    proc_overlap = subprocess.run(
        [sys.executable, "-c", "import app.core.logging_config"],
        cwd=str(ROOT),
        env={
            "PATH": os.environ.get("PATH", ""),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
            "PYTHONPATH": str(ROOT),
            "WIMS_ISOLATED_MODE": "1",
            "DATA_DIR": str(ROOT / "data"),
            "LOG_DIR": str(safe / "logs"),
        },
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc_overlap.returncode != 0
    assert "Isolation check failed" in proc_overlap.stderr

    # 3. Isolated mode skips .env completely even when WIMS_ACCESS_PIN is unset
    proc_env = subprocess.run(
        [
            sys.executable,
            "-c",
            "from app.core.config import settings; assert settings.WIMS_ACCESS_PIN is None; "
            "from app.core.logging_config import logger; logger.info('isolated_child_probe')",
        ],
        cwd=str(ROOT),
        env={
            "PATH": os.environ.get("PATH", ""),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
            "PYTHONPATH": str(ROOT),
            "WIMS_ISOLATED_MODE": "1",
            "WIMS_SKIP_DOTENV": "1",
            "DATA_DIR": str(safe / "data"),
            "LOG_DIR": str(safe / "logs"),
            "DATABASE_URL": f"sqlite:///{(safe / 'data' / 'child.db').as_posix()}",
        },
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc_env.returncode == 0, f"stderr={proc_env.stderr}\nstdout={proc_env.stdout}"
    assert "isolated_child_probe" in (safe / "logs" / "wims.log").read_text(encoding="utf-8")
    assert _snapshot(repo) == snap
