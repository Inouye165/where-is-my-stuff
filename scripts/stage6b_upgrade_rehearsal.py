"""Phase 10 Batch 6 Stage 6B — Upgrade, Migration, and PR Stack Integration Rehearsal.

Rehearses:
1. Git PR stack ancestry verification (does NOT touch main or push).
2. Upgrading synthetic legacy populated SQLite databases (v12/v13/v14/v15/v16 -> v17)
   while preserving every item, location, photo reference, and verifying
   pre_migration_*.db creation.
3. Temporary isolated git worktree sanity check of the combined Batch 6 tree
   (cleaned up immediately after verification).

Outputs: audit/acceptance/upgrade_rehearsal_results.json
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Enforce strict fail-closed isolation BEFORE any app.* imports.
from app.core.isolation import prepare_isolated_environment  # noqa: E402

ISO_ENV = prepare_isolated_environment(prefix="wims_s6b_upg_")

from sqlalchemy import create_engine, text  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.database import Base  # noqa: E402
from app.db.migrations import run_migrations  # noqa: E402
from scripts.acceptance_common import new_isolated_env, verify_sqlite_integrity  # noqa: E402

OUT_PATH = REPO_ROOT / "audit" / "acceptance" / "upgrade_rehearsal_results.json"


def _git(*args: str, cwd: Path = REPO_ROOT) -> str:
    proc = subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return proc.stdout.strip()


def _test_legacy_db_upgrade(from_version: int) -> Dict[str, Any]:
    env = new_isolated_env(prefix=f"wims_upg_v{from_version}_")
    prev_backup_dir = settings.BACKUP_DIR
    settings.BACKUP_DIR = env.backup_dir
    try:
        db_p = env.data_dir / "inventory.db"
        eng = create_engine(f"sqlite:///{db_p.as_posix()}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(bind=eng)
        run_migrations(eng)

        # Populate representative rows, then rewind schema_migrations to simulate legacy version.
        with eng.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO locations (name, location_type, created_at, updated_at) "
                    "VALUES ('Legacy Bench', 'room', datetime('now'), datetime('now'))"
                )
            )
            loc_id = conn.execute(text("SELECT id FROM locations WHERE name='Legacy Bench'")).fetchone()[0]
            conn.execute(
                text(
                    "INSERT INTO items (name, location_id, quantity, status, item_photo, created_at, updated_at, last_seen_at) "
                    "VALUES ('Legacy Oscilloscope', :lid, 1, 'stored', '/uploads/originals/legacy.jpg', "
                    "datetime('now'), datetime('now'), datetime('now'))"
                ),
                {"lid": loc_id},
            )
            if from_version <= 15:
                conn.execute(text("UPDATE items SET deleted_at = NULL"))
            conn.execute(text("DELETE FROM schema_migrations WHERE version > :v"), {"v": from_version})
            if from_version < 17:
                # Drop trigram virtual table to simulate pre-v17 DB.
                conn.execute(text("DROP TABLE IF EXISTS items_fts_trigram"))
        eng.dispose()

        # Re-open and upgrade through run_migrations()
        eng2 = create_engine(f"sqlite:///{db_p.as_posix()}", connect_args={"check_same_thread": False})
        run_migrations(eng2)
        with eng2.connect() as conn:
            new_ver = int(conn.execute(text("SELECT MAX(version) FROM schema_migrations")).fetchone()[0])
            row = conn.execute(
                text("SELECT name, item_photo, deleted_from_path FROM items WHERE name='Legacy Oscilloscope'")
            ).fetchone()
            tri_exists = conn.execute(
                text("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='items_fts_trigram'")
            ).fetchone()[0]
        eng2.dispose()

        integ = verify_sqlite_integrity(db_p)
        pre_mig_backups = list(env.backup_dir.glob("pre_migration_*.db"))
        # Verify pre-migration backup itself is readable SQLite
        pre_mig_ok = False
        rollback_verified: bool | None = None
        if pre_mig_backups:
            c = sqlite3.connect(f"file:{pre_mig_backups[0].as_posix()}?mode=ro", uri=True)
            pre_mig_ok = c.execute("PRAGMA integrity_check;").fetchone()[0] == "ok"
            c.close()
            if from_version == 16 and pre_mig_ok:
                from app.db.backup import BackupService

                rb_env = new_isolated_env(prefix="wims_upg_rb16_")
                rb_db = rb_env.data_dir / "inventory.db"
                BackupService().restore_backup(
                    pre_mig_backups[0], rb_env.data_dir, target_db_path=rb_db
                )
                rc = sqlite3.connect(f"file:{rb_db.as_posix()}?mode=ro", uri=True)
                rb_ver = int(rc.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0])
                rb_item = rc.execute("SELECT name FROM items WHERE name='Legacy Oscilloscope'").fetchone()
                rc.close()
                rollback_verified = (rb_ver == 16 and rb_item is not None)

        passed = (
            new_ver == 17
            and row is not None
            and row[0] == "Legacy Oscilloscope"
            and row[1] == "/uploads/originals/legacy.jpg"
            and int(tri_exists) == 1
            and integ["integrity_ok"]
            and integ["foreign_key_violations"] == 0
            and pre_mig_ok
            and (rollback_verified is None or rollback_verified is True)
        )
        return {
            "from_version": from_version,
            "to_version": new_ver,
            "item_and_photo_preserved": bool(row and row[1] == "/uploads/originals/legacy.jpg"),
            "trigram_created": int(tri_exists) == 1,
            "pre_migration_backup_created": len(pre_mig_backups) >= 1,
            "pre_migration_backup_valid": pre_mig_ok,
            "rollback_verified": rollback_verified,
            "integrity": integ,
            "passed": passed,
        }
    finally:
        settings.BACKUP_DIR = prev_backup_dir


def _verify_pr_stack_and_worktree() -> Dict[str, Any]:
    main_sha = _git("rev-parse", "main")
    batch5_sha = _git("rev-parse", "fix/phase10-batch5-hardening-search-recovery")
    head_sha = _git("rev-parse", "HEAD")
    head_branch = _git("rev-parse", "--abbrev-ref", "HEAD")

    def _is_ancestor(anc: str, desc: str) -> bool:
        r = subprocess.run(["git", "merge-base", "--is-ancestor", anc, desc], cwd=str(REPO_ROOT))  # noqa: S603, S607
        return r.returncode == 0

    main_anc_b5 = _is_ancestor(main_sha, batch5_sha)
    b5_anc_head = _is_ancestor(batch5_sha, head_sha)

    # Create a detached temporary worktree at HEAD to simulate clean checkout integrity.
    wt_root = Path(tempfile.mkdtemp(prefix="wims_s6b_wt_"))
    wt_path = wt_root / "repo"
    wt_ok = False
    wt_err = ""
    try:
        _git("worktree", "add", "--detach", str(wt_path), head_sha)
        # Verify core files exist and Python syntax compiles cleanly in detached worktree
        chk = subprocess.run(  # noqa: S603
            [sys.executable, "-m", "py_compile", str(wt_path / "app" / "main.py"), str(wt_path / "restore_backup.py")],
            capture_output=True,
            text=True,
            timeout=30,
        )
        wt_ok = chk.returncode == 0
        if not wt_ok:
            wt_err = chk.stderr[:300]
    finally:
        try:
            _git("worktree", "remove", "--force", str(wt_path))
        except Exception as exc:
            print(f"worktree cleanup warning: {exc}", file=sys.stderr)
        shutil.rmtree(wt_root, ignore_errors=True)

    return {
        "main_sha": main_sha,
        "batch5_sha": batch5_sha,
        "head_branch": head_branch,
        "head_sha": head_sha,
        "main_is_ancestor_of_batch5": main_anc_b5,
        "batch5_is_ancestor_of_head": b5_anc_head,
        "temp_worktree_compile_ok": wt_ok,
        "temp_worktree_error": wt_err,
        "passed": main_anc_b5 and b5_anc_head and wt_ok,
    }


def main() -> int:
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    started_at = datetime.now(timezone.utc).isoformat()
    stack = _verify_pr_stack_and_worktree()
    upgrades: List[Dict[str, Any]] = [_test_legacy_db_upgrade(v) for v in (12, 13, 14, 15, 16)]
    all_passed = stack["passed"] and all(u["passed"] for u in upgrades)
    report = {
        "started_at": started_at,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "pr_stack_and_worktree": stack,
        "legacy_upgrades": upgrades,
        "all_passed": all_passed,
    }
    OUT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({"all_passed": all_passed, "out": str(OUT_PATH)}, indent=2))
    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
