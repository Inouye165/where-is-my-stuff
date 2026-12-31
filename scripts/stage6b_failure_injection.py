"""Phase 10 Batch 6 Stage 6B — Failure Injection and Recovery Testing.

Tests 17 fault modes in separate disposable directories without touching
production data/, logs/, .env, or filling the real disk.

Outputs: audit/acceptance/failure_injection_results.json
"""
from __future__ import annotations

from datetime import datetime, timezone
import errno
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from typing import Any, Callable, Dict, List
from unittest.mock import patch
import zipfile

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Enforce strict fail-closed isolation BEFORE any app.* imports.
from app.core.isolation import prepare_isolated_environment  # noqa: E402

ISO_ENV = prepare_isolated_environment(prefix="wims_s6b_fi_")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.core.database import Base  # noqa: E402
from app.core.exceptions import BadRequestError  # noqa: E402
from app.db.backup import BackupService  # noqa: E402
from app.db.migrations import rebuild_search_index, run_migrations  # noqa: E402
from app.models.item import Item  # noqa: E402
from app.models.location import Location  # noqa: E402
from app.services.inventory_service import inventory_service  # noqa: E402
from scripts.acceptance_common import (  # noqa: E402
    IsolatedLiveServer,
    make_synthetic_image_bytes,
    new_isolated_env,
    seed_isolated_inventory,
    verify_sqlite_integrity,
)

OUT_PATH = REPO_ROOT / "audit" / "acceptance" / "failure_injection_results.json"


def _make_file_db(db_path: Path) -> tuple[Any, sessionmaker]:
    eng = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=eng)
    run_migrations(eng)
    return eng, sessionmaker(bind=eng, autocommit=False, autoflush=False)


def _fault_results(name: str, fn: Callable[[], Dict[str, Any]]) -> Dict[str, Any]:
    t0 = time.monotonic()
    try:
        detail = fn()
        ok = bool(detail.get("passed", False))
        return {"name": name, "passed": ok, "elapsed_s": round(time.monotonic() - t0, 3), **detail}
    except Exception as exc:
        return {"name": name, "passed": False, "elapsed_s": round(time.monotonic() - t0, 3), "error": repr(exc)}


def _f01_terminate_during_write_and_restart() -> Dict[str, Any]:
    env = new_isolated_env("wims_fi_term_")
    oracle = seed_isolated_inventory(env, item_count=60, seed=101, photo_count=1, pdf_count=0, soft_deleted_count=1)
    # Spawn a subprocess that writes in a tight loop and is forcibly terminated mid-flight.
    child_code = (
        "import sqlite3, sys, time; "
        "c = sqlite3.connect(sys.argv[1]); "
        "c.execute('PRAGMA journal_mode=WAL'); "
        "c.execute('BEGIN IMMEDIATE'); "
        "c.execute(\"INSERT INTO items (name, status, quantity, created_at, updated_at, last_seen_at) "
        "VALUES ('UNCOMMITTED_GHOST', 'stored', 1, datetime('now'), datetime('now'), datetime('now'))\"); "
        "print('READY', flush=True); "
        "time.sleep(30)"
    )
    p = subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", child_code, str((env.data_dir / "inventory.db"))],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    line = p.stdout.readline().strip() if p.stdout else ""
    p.kill()
    p.wait(timeout=5)
    integ = verify_sqlite_integrity((env.data_dir / "inventory.db"))
    conn = sqlite3.connect(str((env.data_dir / "inventory.db")))
    ghosts = conn.execute("SELECT COUNT(*) FROM items WHERE name='UNCOMMITTED_GHOST'").fetchone()[0]
    conn.close()
    return {
        "passed": line == "READY" and integ["integrity_ok"] and ghosts == 0 and integ["live_items"] == oracle.expected_live_count,
        "child_ready": line == "READY",
        "uncommitted_ghosts": ghosts,
        "integrity": integ,
    }


def _f02_interrupted_photo_upload() -> Dict[str, Any]:
    from app.main import app

    with TestClient(app) as client:
        it = client.post("/api/v1/items", json={"name": "UploadTest"}).json()
        bad_bytes = b"not-a-valid-image-truncated"
        r_bad = client.post(
            "/api/v1/photos/upload",
            files={"file": ("broken.jpg", bad_bytes, "image/jpeg")},
        )
        after = client.get(f"/api/v1/items/{it['id']}").json()
        return {
            "passed": r_bad.status_code in (400, 415, 422) and after.get("item_photo") is None,
            "status_code": r_bad.status_code,
            "photo_remained_null": after.get("item_photo") is None,
        }


def _f03_interrupted_move_rollback() -> Dict[str, Any]:
    env = new_isolated_env("wims_fi_move_")
    eng, LS = _make_file_db((env.data_dir / "inventory.db"))
    try:
        with LS() as s:
            l1 = Location(name="Origin", location_type="room")
            l2 = Location(name="Dest", location_type="room")
            s.add_all([l1, l2])
            s.flush()
            it = Item(name="Scope", location_id=l1.id)
            s.add(it)
            s.commit()
            item_id, origin_id, dest_id = it.id, l1.id, l2.id
        from app.schemas.item import ItemUpdate

        with LS() as s:
            inventory_service.update(s, item_id, ItemUpdate(location_id=dest_id))
            s.rollback()
        with LS() as s:
            cur = s.get(Item, item_id)
            passed = cur is not None and cur.location_id == origin_id
        return {"passed": passed, "origin_preserved": passed}
    finally:
        eng.dispose()


def _f04_interrupted_delete_and_restore_rollback() -> Dict[str, Any]:
    env = new_isolated_env("wims_fi_del_")
    eng, LS = _make_file_db((env.data_dir / "inventory.db"))
    try:
        with LS() as s:
            it = Item(name="Calipers")
            s.add(it)
            s.commit()
            iid = it.id
        with LS() as s:
            inventory_service.delete(s, iid, permanent=False)
            s.rollback()
        with LS() as s:
            del_rolled_back = s.get(Item, iid).deleted_at is None
            inventory_service.delete(s, iid, permanent=False)
            s.commit()
        with LS() as s:
            inventory_service.restore_item_with_meta(s, iid)
            s.rollback()
        with LS() as s:
            rest_rolled_back = s.get(Item, iid).deleted_at is not None
        return {"passed": del_rolled_back and rest_rolled_back, "del_rolled_back": del_rolled_back, "rest_rolled_back": rest_rolled_back}
    finally:
        eng.dispose()


def _f05_app_restart_durability() -> Dict[str, Any]:
    env = new_isolated_env("wims_fi_restart_")
    seed_isolated_inventory(env, item_count=40, seed=505, photo_count=1, pdf_count=0, soft_deleted_count=1)
    srv = IsolatedLiveServer(env)
    srv.start()
    try:
        import httpx

        with httpx.Client(base_url=srv.base_url, timeout=15.0, headers={"Origin": srv.base_url}) as c:
            created = c.post("/api/v1/items", json={"name": "SurvivesRestartItem", "quantity": 7}).json()
            cid = created["id"]
    finally:
        srv.stop()
    srv2 = IsolatedLiveServer(env)
    srv2.start()
    try:
        import httpx

        with httpx.Client(base_url=srv2.base_url, timeout=15.0, headers={"Origin": srv2.base_url}) as c:
            got = c.get(f"/api/v1/items/{cid}")
            passed = got.status_code == 200 and got.json()["name"] == "SurvivesRestartItem" and got.json()["quantity"] == 7
            return {"passed": passed, "status": got.status_code}
    finally:
        srv2.stop()


def _f06_f14_f15_f16_browser_faults() -> Dict[str, Any]:
    from playwright.sync_api import sync_playwright

    env = new_isolated_env("wims_fi_browser_")
    seed_isolated_inventory(env, item_count=20, seed=606, photo_count=0, pdf_count=0, soft_deleted_count=0)
    srv = IsolatedLiveServer(
        env,
        extra_env={
            "WIMS_AUTH_MODE": "accounts",
            "WIMS_AUTH_BYPASS_LOCALHOST": "false",
            "ALLOW_SELF_REGISTRATION": "true",
        },
    )
    srv.start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            page = ctx.new_page()
            reg = page.request.post(
                f"{srv.base_url}/api/v1/auth/register",
                data={"username": "fi_user", "password": "StrongFiPassword!1"},
                headers={"Origin": srv.base_url},
            )
            assert reg.status == 201
            page.request.post(
                f"{srv.base_url}/api/v1/auth/login",
                data={"username": "fi_user", "password": "StrongFiPassword!1"},
                headers={"Origin": srv.base_url},
            )
            page.goto(srv.base_url, wait_until="networkidle", timeout=30000)

            # 1. Temporary network failure & recovery (offline -> online)
            ctx.set_offline(True)
            offline_failed = False
            try:
                page.evaluate("async () => { const r = await fetch('/api/v1/items/summary'); return r.status; }")
            except Exception:
                offline_failed = True
            ctx.set_offline(False)
            recovered_status = page.evaluate("async () => { const r = await fetch('/api/v1/items/summary'); return r.status; }")

            # 2. Stale browser cache recovery (seed obsolete wims-shell-v75 cache, verify SW/reload remains usable)
            page.evaluate(
                "async () => { const c = await caches.open('wims-shell-v75'); "
                "await c.put('/stale-probe', new Response('stale')); }"
            )
            page.reload(wait_until="networkidle", timeout=30000)
            page.wait_for_timeout(400)
            stale_cache_recovered = page.locator("#app-workspace").is_visible()

            # 3. Failed service-worker update (503 on /sw.js does not crash app)
            page.route("**/sw.js", lambda route: route.fulfill(status=503, body="unavailable"))
            page.reload(wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(400)
            app_visible = page.locator("#app-workspace").is_visible()
            page.unroute("**/sw.js")

            # 4. Expired authentication (clear cookies -> 401 + login gate shown)
            ctx.clear_cookies()
            exp_status = page.evaluate("async () => { const r = await fetch('/api/v1/items/summary'); return r.status; }")
            page.reload(wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(400)
            login_visible = page.locator("#auth-gate, #auth-overlay, #login-form, input[type='password']").first.is_visible()

            ctx.close()
            browser.close()
            passed = (
                offline_failed
                and recovered_status == 200
                and stale_cache_recovered
                and app_visible
                and exp_status == 401
                and login_visible
            )
            return {
                "passed": passed,
                "network_offline_detected": offline_failed,
                "network_recovered_status": recovered_status,
                "stale_cache_recovered": stale_cache_recovered,
                "sw_503_app_usable": app_visible,
                "expired_auth_status": exp_status,
                "expired_auth_prompts_login": login_visible,
            }
    finally:
        srv.stop()


def _f07_interrupted_backup_and_last_good() -> Dict[str, Any]:
    env = new_isolated_env("wims_fi_bkp_")
    seed_isolated_inventory(env, item_count=15, seed=707, photo_count=1, pdf_count=0, soft_deleted_count=0)
    svc = BackupService()
    good = svc.create_full_backup_archive(source_db_path=(env.data_dir / "inventory.db"), upload_dir=env.upload_dir, backup_dir=env.backup_dir)
    good_zip = env.backup_dir / good["filename"]
    interrupted = False
    with patch("app.db.backup.zipfile.ZipFile.testzip", return_value="inventory.db"):
        try:
            svc.create_full_backup_archive(source_db_path=(env.data_dir / "inventory.db"), upload_dir=env.upload_dir, backup_dir=env.backup_dir)
        except BadRequestError:
            interrupted = True
    good_still_valid = svc.restore_backup(good_zip, env.root / "verify", verify_only=True)["verified"]
    return {"passed": interrupted and good_still_valid, "interrupted_rejected": interrupted, "last_good_preserved": good_still_valid}


def _f08_corrupt_backup_archive() -> Dict[str, Any]:
    env = new_isolated_env("wims_fi_corrupt_")
    seed_isolated_inventory(env, item_count=10, seed=808, photo_count=1, pdf_count=0, soft_deleted_count=0)
    svc = BackupService()
    good = svc.create_full_backup_archive(source_db_path=(env.data_dir / "inventory.db"), upload_dir=env.upload_dir, backup_dir=env.backup_dir)
    good_zip = env.backup_dir / good["filename"]
    corrupt = env.backup_dir / "corrupt.zip"
    corrupt.write_bytes(good_zip.read_bytes()[:-40])
    rejected = False
    try:
        svc.restore_backup(corrupt, env.root / "restore_bad", verify_only=True)
    except (BadRequestError, zipfile.BadZipFile):
        rejected = True
    return {"passed": rejected, "corrupt_rejected": rejected}


def _f09_unavailable_backup_destination() -> Dict[str, Any]:
    env = new_isolated_env("wims_fi_unavail_")
    seed_isolated_inventory(env, item_count=10, seed=909, photo_count=0, pdf_count=0, soft_deleted_count=0)
    blocker = env.root / "file_blocker"
    blocker.write_text("not a dir", encoding="utf-8")
    svc = BackupService()
    failed_loudly = False
    try:
        svc.create_full_backup_archive(source_db_path=(env.data_dir / "inventory.db"), upload_dir=env.upload_dir, backup_dir=blocker)
    except OSError:
        failed_loudly = True
    return {"passed": failed_loudly and svc.get_runtime_status()["consecutive_failures"] >= 1, "failed_loudly": failed_loudly}


def _f10_simulated_enospc() -> Dict[str, Any]:
    from app.main import app

    with TestClient(app) as client:
        jpg = make_synthetic_image_bytes(1010)
        client.post("/api/v1/items", json={"name": "EnospcItem"}).json()
        with patch("app.services.photo_service.Image.Image.save", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            r = client.post(
                "/api/v1/photos/upload",
                files={"file": ("big.jpg", jpg, "image/jpeg")},
            )
        return {"passed": r.status_code in (500, 507), "status_code": r.status_code}


def _f11_readonly_storage() -> Dict[str, Any]:
    env = new_isolated_env("wims_fi_ro_")
    seed_isolated_inventory(env, item_count=5, seed=1111, photo_count=0, pdf_count=0, soft_deleted_count=0)
    svc = BackupService()
    with patch("app.db.backup.os.replace", side_effect=PermissionError(errno.EACCES, "Read-only storage")):
        failed = False
        try:
            svc.create_hot_backup(source_db_path=(env.data_dir / "inventory.db"), backup_dir=env.backup_dir)
        except PermissionError:
            failed = True
    integ = verify_sqlite_integrity((env.data_dir / "inventory.db"))
    return {"passed": failed and integ["integrity_ok"], "rejected_readonly": failed, "source_db_ok": integ["integrity_ok"]}


def _f12_db_transaction_rollback() -> Dict[str, Any]:
    env = new_isolated_env("wims_fi_tx_")
    eng, LS = _make_file_db((env.data_dir / "inventory.db"))
    try:
        with LS() as s:
            s.add(Item(name="ShouldRollback", quantity=1))
            s.flush()
            s.rollback()
        with LS() as s:
            count = s.query(Item).count()
        return {"passed": count == 0, "rows_after_rollback": count}
    finally:
        eng.dispose()


def _f13_corrupt_search_index_and_rebuild() -> Dict[str, Any]:
    env = new_isolated_env("wims_fi_fts_")
    eng, LS = _make_file_db((env.data_dir / "inventory.db"))
    try:
        with LS() as s:
            s.add(Item(name="RebuiltSearchWidget", serial_or_part_number="RSW-4056", status="stored", quantity=1))
            s.commit()
        with eng.begin() as conn:
            conn.execute(text("INSERT INTO items_fts(items_fts) VALUES('delete-all')"))
            conn.execute(text("DELETE FROM items_fts_trigram"))
            before = conn.execute(
                text("SELECT COUNT(*) FROM items_fts WHERE items_fts MATCH 'RebuiltSearchWidget'")
            ).fetchone()[0]
        info = rebuild_search_index(eng)
        with eng.connect() as conn:
            after_fts = conn.execute(
                text("SELECT COUNT(*) FROM items_fts WHERE items_fts MATCH 'RebuiltSearchWidget'")
            ).fetchone()[0]
            after_tri = conn.execute(
                text("SELECT COUNT(*) FROM items_fts_trigram WHERE items_fts_trigram MATCH '4056'")
            ).fetchone()[0]
        return {
            "passed": before == 0 and after_fts == 1 and after_tri == 1,
            "engine": info.get("engine"),
            "before_fts": before,
            "after_fts": after_fts,
            "after_trigram": after_tri,
        }
    finally:
        eng.dispose()


def _f14_interrupted_migration_rollback() -> Dict[str, Any]:
    env = new_isolated_env("wims_fi_mig_")
    eng = create_engine(f"sqlite:///{(env.data_dir / 'inventory.db').as_posix()}", connect_args={"check_same_thread": False})
    try:
        Base.metadata.create_all(bind=eng)
        run_migrations(eng)
        with eng.begin() as conn:
            conn.execute(text("DELETE FROM schema_migrations WHERE version = 17"))
        import app.db.migrations as mig_mod

        patched_migrations = [
            (ver, name, (lambda _conn: (_ for _ in ()).throw(RuntimeError("simulated mid-migration crash"))) if ver == 17 else fn)
            for ver, name, fn in mig_mod.MIGRATIONS
        ]
        # Simulate failing migration 17 and verify schema_migrations stays at <= 16
        with patch.object(mig_mod, "MIGRATIONS", patched_migrations):
            crashed = False
            try:
                run_migrations(eng)
            except RuntimeError:
                crashed = True
        with eng.connect() as conn:
            max_ver = conn.execute(text("SELECT COALESCE(MAX(version), 0) FROM schema_migrations")).fetchone()[0]
        # Re-run cleanly to confirm recovery works
        run_migrations(eng)
        with eng.connect() as conn:
            recovered_ver = conn.execute(text("SELECT COALESCE(MAX(version), 0) FROM schema_migrations")).fetchone()[0]
        return {
            "passed": crashed and max_ver < 17 and recovered_ver == 17,
            "crashed_as_expected": crashed,
            "version_after_failure": max_ver,
            "version_after_recovery": recovered_ver,
        }
    finally:
        eng.dispose()


def main() -> int:
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    started_at = datetime.now(timezone.utc).isoformat()
    results: List[Dict[str, Any]] = [
        _fault_results("terminate_during_write_and_recovery", _f01_terminate_during_write_and_restart),
        _fault_results("interrupted_photo_upload", _f02_interrupted_photo_upload),
        _fault_results("interrupted_move_rollback", _f03_interrupted_move_rollback),
        _fault_results("interrupted_delete_and_restore_rollback", _f04_interrupted_delete_and_restore_rollback),
        _fault_results("app_restart_durability", _f05_app_restart_durability),
        _fault_results("browser_offline_sw503_and_expired_auth", _f06_f14_f15_f16_browser_faults),
        _fault_results("interrupted_backup_preserves_last_good", _f07_interrupted_backup_and_last_good),
        _fault_results("corrupt_backup_archive_rejected", _f08_corrupt_backup_archive),
        _fault_results("unavailable_backup_destination", _f09_unavailable_backup_destination),
        _fault_results("simulated_enospc_safe_failure", _f10_simulated_enospc),
        _fault_results("readonly_storage_safe_failure", _f11_readonly_storage),
        _fault_results("db_transaction_rollback", _f12_db_transaction_rollback),
        _fault_results("corrupt_fts5_and_trigram_rebuild_recovery", _f13_corrupt_search_index_and_rebuild),
        _fault_results("interrupted_migration_rollback_and_recovery", _f14_interrupted_migration_rollback),
    ]
    all_passed = all(r["passed"] for r in results)
    report = {
        "started_at": started_at,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "total_scenarios": len(results),
        "passed_scenarios": sum(1 for r in results if r["passed"]),
        "all_passed": all_passed,
        "scenarios": results,
    }
    OUT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({"all_passed": all_passed, "passed": report["passed_scenarios"], "total": len(results)}, indent=2))
    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
