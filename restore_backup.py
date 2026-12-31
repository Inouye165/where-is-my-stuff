"""Verify and restore WIMS backup archives (.zip full backup or .db hot snapshot)."""
import argparse
import json
from pathlib import Path
import socket
import sys
from app.core.config import settings
from app.db.backup import backup_service


def _is_port_listening(port: int) -> bool:
    for host in ("127.0.0.1", "::1"):
        family = socket.AF_INET6 if ":" in host else socket.AF_INET
        try:
            with socket.socket(family, socket.SOCK_STREAM) as sock:
                sock.settimeout(0.4)
                if sock.connect_ex((host, port)) == 0:
                    return True
        except OSError:
            continue
    return False


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify and restore a WIMS backup archive (.zip or .db)."
    )
    parser.add_argument("archive", type=Path, help="Path to inventory_full_backup_*.zip or inventory_backup_*.db")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=settings.DATA_DIR,
        help="Target data directory containing uploads/ (default: configured DATA_DIR).",
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=None,
        help="Override target SQLite database path (default: <data-dir>/inventory.db).",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Verify archive checksums and SQLite integrity without modifying target files.",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip interactive confirmation prompt.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Proceed even if WIMS appears to be listening on the configured port.",
    )
    args = parser.parse_args()

    archive_path = args.archive.resolve()
    if not archive_path.exists():
        print(f"Error: backup archive not found: {archive_path}", file=sys.stderr)
        return 2

    if not args.verify_only and not args.force and _is_port_listening(settings.PORT):
        print(
            f"Error: something is listening on port {settings.PORT}. "
            "Stop WIMS before restoring (or pass --force to override).",
            file=sys.stderr,
        )
        return 2

    if not args.verify_only and not args.yes:
        target_db = args.db_path or (args.data_dir / "inventory.db")
        print(f"About to restore '{archive_path.name}' into:")
        print(f"  DB:      {target_db}")
        if archive_path.suffix.lower() == ".zip":
            print(f"  Uploads: {args.data_dir / 'uploads'}")
        reply = input("Type 'RESTORE' to continue: ").strip()
        if reply != "RESTORE":
            print("Aborted.", file=sys.stderr)
            return 1

    if not args.verify_only:
        from app.core.isolation import is_isolated_mode_enabled, validate_isolated_paths

        if is_isolated_mode_enabled():
            target_db_check = (args.db_path or (args.data_dir / "inventory.db")).resolve()
            validate_isolated_paths(
                settings.BASE_DIR,
                data_dir=args.data_dir,
                log_dir=settings.LOG_DIR,
                database_url=f"sqlite:///{target_db_check.as_posix()}",
            )

    result = backup_service.restore_backup(
        archive_path=archive_path,
        target_data_dir=args.data_dir,
        target_db_path=args.db_path,
        verify_only=args.verify_only,
    )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
