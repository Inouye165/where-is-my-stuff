"""Phase 10 Batch 6 Stage 6B — Complete Disaster Recovery Drill.

Executes the full 11-step DR drill into a brand-new clean disposable destination
and validates the restored application through real Playwright Chromium workflows.

Outputs: audit/acceptance/disaster_recovery_results.json
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Enforce strict fail-closed isolation BEFORE any app.* imports.
from app.core.isolation import prepare_isolated_environment  # noqa: E402

SRC_ENV = prepare_isolated_environment(prefix="wims_s6b_dr_src_")

import httpx  # noqa: E402
from scripts.acceptance_common import (  # noqa: E402
    IsolatedLiveServer,
    new_isolated_env,
    seed_isolated_inventory,
    sha256_file,
    verify_sqlite_integrity,
)

OUT_PATH = REPO_ROOT / "audit" / "acceptance" / "disaster_recovery_results.json"


def _snapshot_uploads(upload_dir: Path) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not upload_dir.exists():
        return out
    for p in sorted(upload_dir.rglob("*")):
        if p.is_file():
            out[p.relative_to(upload_dir).as_posix()] = sha256_file(p)
    return out


def _snapshot_db_rows(db_path: Path) -> Dict[str, Any]:
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=10.0)
    try:
        items = conn.execute(
            "SELECT id, name, location_id, quantity, serial_or_part_number, deleted_at, deleted_from_path "
            "FROM items ORDER BY id"
        ).fetchall()
        locs = conn.execute("SELECT id, name, parent_id, location_type FROM locations ORDER BY id").fetchall()
        atts = conn.execute("SELECT id, item_id, file_path, title FROM item_attachments ORDER BY id").fetchall()
        return {"items": items, "locations": locs, "attachments": atts}
    finally:
        conn.close()


def main() -> int:
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    started_at = datetime.now(timezone.utc).isoformat()

    # Step 1: Populate source inventory & record checksums
    oracle = seed_isolated_inventory(
        SRC_ENV, item_count=300, seed=2026062, photo_count=10, pdf_count=4, soft_deleted_count=6
    )
    src_db_path = SRC_ENV.data_dir / "inventory.db"
    src_db_snapshot = _snapshot_db_rows(src_db_path)
    src_upload_hashes = _snapshot_uploads(SRC_ENV.upload_dir)

    # Step 2: Boot source server & generate real application backup via HTTP API
    src_server = IsolatedLiveServer(SRC_ENV)
    src_server.start()
    try:
        with httpx.Client(base_url=src_server.base_url, timeout=60.0, headers={"Origin": src_server.base_url}) as c:
            b_resp = c.post("/api/v1/system/backup")
            b_resp.raise_for_status()
            bkp_meta = b_resp.json()
            archive_path = SRC_ENV.backup_dir / bkp_meta["filename"]
    finally:
        src_server.stop()

    # Step 3: Verify backup archive via restore_backup.py --verify-only
    verify_proc = subprocess.run(  # noqa: S603
        [sys.executable, str(REPO_ROOT / "restore_backup.py"), str(archive_path), "--verify-only"],
        env=SRC_ENV.child_env(),
        capture_output=True,
        text=True,
        timeout=60,
    )
    verify_ok = verify_proc.returncode == 0

    # Step 4: Restore into completely clean disposable destination
    dst_env = new_isolated_env(prefix="wims_s6b_dr_dst_")
    restore_proc = subprocess.run(  # noqa: S603
        [
            sys.executable,
            str(REPO_ROOT / "restore_backup.py"),
            str(archive_path),
            "--data-dir",
            str(dst_env.data_dir),
            "--db-path",
            str(dst_env.data_dir / "inventory.db"),
            "--yes",
            "--force",
        ],
        env=dst_env.child_env(),
        capture_output=True,
        text=True,
        timeout=60,
    )
    restore_ok = restore_proc.returncode == 0

    # Step 5–11: Start restored app, rebuild search index, verify parity, Playwright workflows, post-recovery writes
    dst_db_path = dst_env.data_dir / "inventory.db"
    dst_db_snapshot = _snapshot_db_rows(dst_db_path)
    dst_upload_hashes = _snapshot_uploads(dst_env.upload_dir)
    db_parity = src_db_snapshot == dst_db_snapshot
    uploads_parity = src_upload_hashes == dst_upload_hashes
    integrity = verify_sqlite_integrity(dst_db_path)

    dst_server = IsolatedLiveServer(dst_env)
    dst_server.start()
    console_errors: List[str] = []
    try:
        with httpx.Client(base_url=dst_server.base_url, timeout=30.0, headers={"Origin": dst_server.base_url}) as c:
            rebuild = c.post("/api/v1/system/rebuild-search-index")
            rebuild.raise_for_status()
            rebuild_json = rebuild.json()

            summary_before = c.get("/api/v1/items/summary").json()
            trash_before = c.get("/api/v1/items/trash").json()
            search_ok = any("ESP32-S3" in it["name"] for it in c.get("/api/v1/search", params={"q": "ESP32-S3"}).json()["items"])

            # Restore one trashed item via API and verify
            trashed_id = trash_before["items"][0]["id"]
            r_rest = c.post(f"/api/v1/items/{trashed_id}/restore")
            r_rest.raise_for_status()

            # Create and edit additional inventory after recovery
            new_it = c.post("/api/v1/items", json={"name": "Post-DR Recovery Probe", "quantity": 2}).json()
            e_it = c.patch(f"/api/v1/items/{new_it['id']}", json={"quantity": 5, "description": "DR verified"}).json()
            post_write_ok = (e_it["quantity"] == 5 and e_it["description"] == "DR verified")

        # Real Playwright Chromium browser verification on restored app
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            page = ctx.new_page()
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.goto(dst_server.base_url, wait_until="networkidle", timeout=30000)
            page.locator("#rail-nav-trash").click()
            page.wait_for_selector("#trash-modal.open", timeout=10000)
            page.wait_for_timeout(250)
            trash_modal_ok = page.locator("#trash-modal").is_visible()
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)
            ctx.close()
            browser.close()
    finally:
        dst_server.stop()

    post_integrity = verify_sqlite_integrity(dst_db_path)
    all_passed = all([
        verify_ok,
        restore_ok,
        db_parity,
        uploads_parity,
        integrity["integrity_ok"],
        integrity["foreign_key_violations"] == 0,
        search_ok,
        summary_before["total_items"] == oracle.expected_live_count,
        trash_before["total"] == oracle.expected_trash_count,
        post_write_ok,
        trash_modal_ok,
        len(console_errors) == 0,
        post_integrity["integrity_ok"],
        post_integrity["foreign_key_violations"] == 0,
    ])
    report = {
        "started_at": started_at,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "backup_filename": bkp_meta["filename"],
        "backup_size_bytes": bkp_meta["size_bytes"],
        "verify_only_ok": verify_ok,
        "restore_ok": restore_ok,
        "db_row_parity": db_parity,
        "upload_files_checked": len(src_upload_hashes),
        "uploads_sha256_parity": uploads_parity,
        "rebuild_search_index": rebuild_json,
        "search_esp32_ok": search_ok,
        "summary_before_post_dr": summary_before,
        "trash_total_before_restore": trash_before["total"],
        "post_recovery_create_and_edit_ok": post_write_ok,
        "browser_trash_modal_ok": trash_modal_ok,
        "browser_console_errors": console_errors,
        "integrity_after_restore": integrity,
        "integrity_after_post_writes": post_integrity,
        "all_passed": all_passed,
    }
    OUT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({"all_passed": all_passed, "files": len(src_upload_hashes), "out": str(OUT_PATH)}, indent=2))
    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
