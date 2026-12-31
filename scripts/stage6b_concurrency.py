"""Phase 10 Batch 6 Stage 6B — Concurrency and Consistency Testing.

Runs bounded simultaneous workloads for 1, 2, 5, and 10 simulated users against
an isolated disposable instance, plus multi-tab Playwright Chromium verification
and live backup during active traffic.

Outputs: audit/acceptance/concurrency_results.json
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import threading
import time
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Enforce strict fail-closed isolation BEFORE any app.* imports.
from app.core.isolation import prepare_isolated_environment  # noqa: E402

ISO_ENV = prepare_isolated_environment(prefix="wims_s6b_conc_")

import httpx  # noqa: E402
from scripts.acceptance_common import (  # noqa: E402
    IsolatedLiveServer,
    make_minimal_pdf_bytes,
    make_synthetic_image_bytes,
    seed_isolated_inventory,
    verify_sqlite_integrity,
)

OUT_PATH = REPO_ROOT / "audit" / "acceptance" / "concurrency_results.json"


def _login_client(base_url: str, username: str, password: str) -> httpx.Client:
    client = httpx.Client(base_url=base_url, timeout=30.0, headers={"Origin": base_url})
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    r.raise_for_status()
    return client


def _run_user_tier(
    base_url: str,
    username: str,
    password: str,
    user_count: int,
    seed_item_ids: List[int],
    loc_ids: List[int],
    shared_item_id: int,
) -> Dict[str, Any]:
    created_ids: List[int] = []
    created_lock = threading.Lock()
    errors: List[str] = []
    errors_lock = threading.Lock()
    stats = {"requests": 0, "ok": 0, "conflicts_412": 0, "not_found_404": 0, "unexpected": 0}
    stats_lock = threading.Lock()
    t0 = time.monotonic()

    def _inc(field: str, n: int = 1) -> None:
        with stats_lock:
            stats[field] += n

    def _err(msg: str) -> None:
        with errors_lock:
            if len(errors) < 25:
                errors.append(msg)

    def _worker(uid: int) -> None:
        client = _login_client(base_url, username, password)
        try:
            # 1. Concurrent searches + catalog pagination
            for q in ("ESP32-S3", "10k", "4056", "USB-C"):
                r = client.get("/api/v1/search", params={"q": q, "limit": 20})
                _inc("requests")
                if r.status_code == 200:
                    _inc("ok")
                else:
                    _inc("unexpected")
                    _err(f"tier={user_count} u={uid} search {q}: {r.status_code}")

            for off in (0, 20):
                r = client.get("/api/v1/items/page", params={"limit": 20, "offset": off})
                _inc("requests")
                if r.status_code == 200:
                    _inc("ok")
                else:
                    _inc("unexpected")
                    _err(f"tier={user_count} u={uid} page {off}: {r.status_code}")

            # 2. Concurrent item creation + Idempotency-Key retry (must NOT duplicate)
            idem_key = f"conc-t{user_count}-u{uid}-idem"
            bulk_payload = {
                "location_id": loc_ids[uid % len(loc_ids)],
                "items": [{"name": f"ConcItem T{user_count} U{uid}", "quantity": 2}],
            }
            r1 = client.post("/api/v1/items/bulk", json=bulk_payload, headers={"Idempotency-Key": idem_key})
            r2 = client.post("/api/v1/items/bulk", json=bulk_payload, headers={"Idempotency-Key": idem_key})
            _inc("requests", 2)
            if r1.status_code == 201 and r2.status_code == 201 and r1.json() == r2.json():
                _inc("ok", 2)
                with created_lock:
                    created_ids.extend([x["id"] for x in r1.json()])
            else:
                _inc("unexpected")
                _err(f"tier={user_count} u={uid} idempotency mismatch: {r1.status_code}/{r2.status_code}")

            # 3. Atomic quantity adjustment on shared record (+1 each => exact final sum)
            rq = client.post(f"/api/v1/items/{shared_item_id}/quantity", json={"delta": 1, "note": f"u{uid}"})
            _inc("requests")
            if rq.status_code == 200:
                _inc("ok")
            else:
                _inc("unexpected")
                _err(f"tier={user_count} u={uid} qty delta: {rq.status_code} {rq.text[:120]}")

            # 4. Move own newly created item between locations
            if r1.status_code == 201 and r1.json():
                own_id = r1.json()[0]["id"]
                dest_loc = loc_ids[(uid + 1) % len(loc_ids)]
                rm = client.patch(f"/api/v1/items/{own_id}", json={"location_id": dest_loc})
                _inc("requests")
                if rm.status_code == 200:
                    _inc("ok")
                else:
                    _inc("unexpected")
                    _err(f"tier={user_count} u={uid} move: {rm.status_code}")

                # 5. Simultaneous attachment upload on own item
                pdf = make_minimal_pdf_bytes(f"Spec T{user_count} U{uid}")
                ra = client.post(
                    f"/api/v1/items/{own_id}/attachments",
                    files={"file": (f"spec_t{user_count}_u{uid}.pdf", pdf, "application/pdf")},
                    data={"title": f"Spec T{user_count} U{uid}"},
                )
                _inc("requests")
                if ra.status_code in (200, 201):
                    _inc("ok")
                else:
                    _inc("unexpected")
                    _err(f"tier={user_count} u={uid} attach: {ra.status_code} {ra.text[:120]}")

                # 6. Photo upload on own item
                jpg = make_synthetic_image_bytes(seed=user_count * 100 + uid)
                rp = client.post(
                    "/api/v1/photos/upload",
                    files={"file": (f"p_{user_count}_{uid}.jpg", jpg, "image/jpeg")},
                )
                _inc("requests")
                if rp.status_code == 200:
                    _inc("ok")
                else:
                    _inc("unexpected")
                    _err(f"tier={user_count} u={uid} photo: {rp.status_code} {rp.text[:120]}")
        except Exception as exc:
            _inc("unexpected")
            _err(f"tier={user_count} u={uid} exc: {exc!r}")
        finally:
            client.close()

    with ThreadPoolExecutor(max_workers=user_count) as pool:
        futs = [pool.submit(_worker, i) for i in range(user_count)]
        for f in as_completed(futs):
            f.result()

    elapsed_s = round(time.monotonic() - t0, 3)
    return {
        "user_count": user_count,
        "elapsed_s": elapsed_s,
        "stats": stats,
        "created_ids_count": len(created_ids),
        "unique_created_ids_count": len(set(created_ids)),
        "sample_errors": errors,
        "passed": stats["unexpected"] == 0 and len(created_ids) == user_count and len(set(created_ids)) == user_count,
    }


def _test_conflict_and_delete_races(base_url: str, username: str, password: str) -> Dict[str, Any]:
    c1 = _login_client(base_url, username, password)
    c2 = _login_client(base_url, username, password)
    try:
        # 1. ETag / If-Match concurrent edit conflict (no silent lost update)
        it = c1.post("/api/v1/items", json={"name": "ConflictTarget", "quantity": 5}).json()
        g1 = c1.get(f"/api/v1/items/{it['id']}")
        g2 = c2.get(f"/api/v1/items/{it['id']}")
        etag1 = g1.headers.get("etag", "")
        etag2 = g2.headers.get("etag", "")
        p1 = c1.patch(f"/api/v1/items/{it['id']}", json={"name": "ConflictWinner"}, headers={"If-Match": etag1})
        p2 = c2.patch(f"/api/v1/items/{it['id']}", json={"name": "ConflictLoser"}, headers={"If-Match": etag2})
        etag_conflict_ok = (p1.status_code == 200 and p2.status_code == 412)

        # 2. Delete during editing -> edit returns 404
        it2 = c1.post("/api/v1/items", json={"name": "DeleteDuringEdit", "quantity": 1}).json()
        e_del = c1.get(f"/api/v1/items/{it2['id']}").headers.get("etag", "")
        d_resp = c1.delete(f"/api/v1/items/{it2['id']}")
        edit_after_del = c2.patch(f"/api/v1/items/{it2['id']}", json={"name": "Zombie"}, headers={"If-Match": e_del})
        delete_during_edit_ok = (d_resp.status_code == 204 and edit_after_del.status_code == 404)

        # 3. Restore during concurrent navigation/search
        rest_res: List[int] = []

        def _do_restore() -> None:
            with closing(_login_client(base_url, username, password)) as cr:
                rest_res.append(cr.post(f"/api/v1/items/{it2['id']}/restore").status_code)

        def _do_search_spam() -> List[int]:
            codes: List[int] = []
            with closing(_login_client(base_url, username, password)) as cs:
                for _ in range(10):
                    codes.append(cs.get("/api/v1/search", params={"q": "DeleteDuringEdit"}).status_code)
            return codes

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_rest = pool.submit(_do_restore)
            f_srch = pool.submit(_do_search_spam)
            f_rest.result()
            srch_codes = f_srch.result()
        restore_during_nav_ok = (rest_res == [200] and all(code == 200 for code in srch_codes))

        # 4. Session expiry & unauthorized cross-session isolation
        anon = httpx.Client(base_url=base_url, timeout=15.0)
        unauth_items = anon.get("/api/v1/items").status_code
        unauth_trash = anon.get("/api/v1/items/trash").status_code
        anon.close()

        # Login a second user session, verify logout invalidates it
        c_tmp = _login_client(base_url, username, password)
        before_logout = c_tmp.get("/api/v1/auth/me").status_code
        logout_resp = c_tmp.post("/api/v1/auth/logout")
        after_logout = c_tmp.get("/api/v1/auth/me").status_code
        c_tmp.close()

        session_isolation_ok = (
            unauth_items == 401
            and unauth_trash == 401
            and before_logout == 200
            and logout_resp.status_code == 200
            and after_logout == 401
        )

        # 5. Live backup during concurrent reads/writes
        bkp_codes: List[int] = []
        rw_codes: List[int] = []

        def _do_backup() -> None:
            with closing(_login_client(base_url, username, password)) as cb:
                r = cb.post("/api/v1/system/backup")
                bkp_codes.append(r.status_code)

        def _do_rw() -> None:
            with closing(_login_client(base_url, username, password)) as cw:
                for i in range(6):
                    rw_codes.append(cw.get("/api/v1/items/page", params={"limit": 10}).status_code)
                    rw_codes.append(cw.post("/api/v1/items", json={"name": f"DuringBackup-{i}"}).status_code)

        with ThreadPoolExecutor(max_workers=2) as pool:
            fb = pool.submit(_do_backup)
            frw = pool.submit(_do_rw)
            fb.result()
            frw.result()
        live_backup_ok = (bkp_codes == [201] and all(c in (200, 201) for c in rw_codes))

        return {
            "etag_conflict_412": etag_conflict_ok,
            "delete_during_edit_404": delete_during_edit_ok,
            "restore_during_nav": restore_during_nav_ok,
            "session_isolation_and_logout": session_isolation_ok,
            "live_backup_during_active_usage": live_backup_ok,
            "passed": all([
                etag_conflict_ok,
                delete_during_edit_ok,
                restore_during_nav_ok,
                session_isolation_ok,
                live_backup_ok,
            ]),
        }
    finally:
        c1.close()
        c2.close()


def _test_multitab_playwright(base_url: str, username: str, password: str) -> Dict[str, Any]:
    from playwright.sync_api import sync_playwright

    console_errors: List[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        page1 = ctx.new_page()
        page2 = ctx.new_page()
        for pg in (page1, page2):
            pg.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)

        # Login via API inside context BEFORE loading UI so both tabs share session cookie without initial 401
        lr = page1.request.post(
            f"{base_url}/api/v1/auth/login",
            data={"username": username, "password": password},
            headers={"Origin": base_url},
        )
        assert lr.status == 200, f"Playwright login failed: {lr.status}"
        page1.goto(base_url, wait_until="networkidle", timeout=30000)
        page2.goto(base_url, wait_until="networkidle", timeout=30000)

        # Create item via API from tab 1, reload tab 2 and verify live parity
        cr = page1.request.post(
            f"{base_url}/api/v1/items",
            data={"name": "MultiTab Parity Sensor", "quantity": 3},
            headers={"Origin": base_url},
        )
        assert cr.status == 201
        created_id = cr.json()["id"]
        page2.reload(wait_until="networkidle", timeout=30000)
        s_resp = page2.request.get(f"{base_url}/api/v1/search?q=MultiTab%20Parity%20Sensor")
        found = any(it["id"] == created_id for it in s_resp.json().get("items", []))
        ctx.close()
        browser.close()

    return {
        "multitab_item_visible": found,
        "console_errors": console_errors,
        "passed": found and len(console_errors) == 0,
    }


def main() -> int:
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    started_at = datetime.now(timezone.utc).isoformat()
    username = "s6b_admin"
    password = "StrongBatch6Password!2026"  # noqa: S105 - disposable test password

    oracle = seed_isolated_inventory(ISO_ENV, item_count=500, seed=2026061, photo_count=4, pdf_count=2, soft_deleted_count=3)
    server = IsolatedLiveServer(
        ISO_ENV,
        extra_env={
            "WIMS_AUTH_MODE": "accounts",
            "WIMS_AUTH_BYPASS_LOCALHOST": "false",
            "ALLOW_SELF_REGISTRATION": "true",
        },
    )
    server.start()
    try:
        # Register initial admin account
        with httpx.Client(base_url=server.base_url, timeout=20.0) as setup_c:
            reg = setup_c.post("/api/v1/auth/register", json={"username": username, "password": password})
            reg.raise_for_status()

        with closing(_login_client(server.base_url, username, password)) as admin_c:
            shared = admin_c.post("/api/v1/items", json={"name": "Shared Atomic Counter", "quantity": 0}).json()
            shared_id = int(shared["id"])

        loc_ids = sorted(oracle.location_ids)
        seed_ids = sorted(oracle.live_ids)[:20]

        tiers: List[Dict[str, Any]] = []
        expected_shared_qty = 0
        for u_count in (1, 2, 5, 10):
            res = _run_user_tier(server.base_url, username, password, u_count, seed_ids, loc_ids, shared_id)
            tiers.append(res)
            expected_shared_qty += u_count

        races = _test_conflict_and_delete_races(server.base_url, username, password)
        multitab = _test_multitab_playwright(server.base_url, username, password)

        with closing(_login_client(server.base_url, username, password)) as admin_c:
            actual_shared_qty = int(admin_c.get(f"/api/v1/items/{shared_id}").json()["quantity"])
            summary = admin_c.get("/api/v1/items/summary").json()
    finally:
        server.stop()

    integrity = verify_sqlite_integrity(ISO_ENV.data_dir / "inventory.db")
    expected_live_after = (
        oracle.expected_live_count
        + 1  # shared counter
        + expected_shared_qty  # 1+2+5+10 idempotent bulk creates
        + 2  # ConflictTarget + DeleteDuringEdit (restored)
        + 6  # live backup RW creates
        + 1  # MultiTab Parity Sensor
    )
    report = {
        "started_at": started_at,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "isolated_root": str(ISO_ENV.root),
        "tiers": tiers,
        "shared_atomic_counter": {
            "expected": expected_shared_qty,
            "actual": actual_shared_qty,
            "passed": actual_shared_qty == expected_shared_qty,
        },
        "inventory_count_parity": {
            "expected_live": expected_live_after,
            "actual_summary_live": summary["total_items"],
            "actual_sqlite_live": integrity["live_items"],
            "passed": summary["total_items"] == expected_live_after and integrity["live_items"] == expected_live_after,
        },
        "conflict_and_race_checks": races,
        "multitab_playwright": multitab,
        "sqlite_integrity": integrity,
        "all_passed": (
            all(t["passed"] for t in tiers)
            and actual_shared_qty == expected_shared_qty
            and summary["total_items"] == expected_live_after
            and races["passed"]
            and multitab["passed"]
            and integrity["integrity_ok"]
            and integrity["foreign_key_violations"] == 0
        ),
    }
    OUT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({"all_passed": report["all_passed"], "out": str(OUT_PATH)}, indent=2))
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
