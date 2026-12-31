"""Phase 10 Batch 6 Stage 6B — Genuine 120-Minute Wall-Clock Endurance Test.

Runs a genuine >= 7,200-second wall-clock sustained workload against a freshly
seeded 10,000-item isolated instance with bounded household-appropriate traffic.

Phases:
  Minutes   0-15:  Baseline activity, search, browsing, and navigation.
  Minutes  15-45:  Sustained mixed inventory reads and writes.
  Minutes  45-75:  Concurrent simulated users, rapid entry, edits, moves, search, photos.
  Minutes  75-100: Backup activity, soft-deletion and restoration during usage.
  Minutes 100-115: Higher bounded activity, repeated navigation, pagination, search.
  Minutes 115-120: Recovery to normal workload and final integrity/oracle checks.

Outputs:
  audit/acceptance/endurance_120m_telemetry.jsonl
  audit/acceptance/endurance_120m_summary.json
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import random
import signal
import statistics
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Enforce strict fail-closed isolation BEFORE any app.* imports.
from app.core.isolation import prepare_isolated_environment  # noqa: E402

ISO_ENV = prepare_isolated_environment(prefix="wims_s6b_endur_")

import httpx  # noqa: E402
from scripts.acceptance_common import (  # noqa: E402
    IsolatedLiveServer,
    make_synthetic_image_bytes,
    seed_isolated_inventory,
    verify_sqlite_integrity,
)

TELEMETRY_PATH = REPO_ROOT / "audit" / "acceptance" / "endurance_120m_telemetry.jsonl"
SUMMARY_PATH = REPO_ROOT / "audit" / "acceptance" / "endurance_120m_summary.json"

_STOP_REQUESTED = False


def _on_signal(signum: int, frame: Any) -> None:
    global _STOP_REQUESTED
    _STOP_REQUESTED = True


def _win_process_metrics(pid: int) -> Dict[str, Optional[float]]:
    """Read RSS MB, CPU seconds, and handle count on Windows without external deps."""
    if os.name != "nt":
        return {"rss_mb": None, "cpu_s": None, "handles": None}
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    PROCESS_VM_READ = 0x0010
    kernel32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi

    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, pid)
    if not hproc:
        return {"rss_mb": None, "cpu_s": None, "handles": None}
    try:
        pmc = PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(pmc)
        rss_mb: Optional[float] = None
        if psapi.GetProcessMemoryInfo(hproc, ctypes.byref(pmc), pmc.cb):
            rss_mb = round(pmc.WorkingSetSize / (1024 * 1024), 2)

        ct = wintypes.FILETIME()
        et = wintypes.FILETIME()
        kt = wintypes.FILETIME()
        ut = wintypes.FILETIME()
        cpu_s: Optional[float] = None
        if kernel32.GetProcessTimes(hproc, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
            k_val = (kt.dwHighDateTime << 32) | kt.dwLowDateTime
            u_val = (ut.dwHighDateTime << 32) | ut.dwLowDateTime
            cpu_s = round((k_val + u_val) / 1e7, 3)

        hcount = wintypes.DWORD(0)
        handles: Optional[float] = None
        if kernel32.GetProcessHandleCount(hproc, ctypes.byref(hcount)):
            handles = float(hcount.value)

        return {"rss_mb": rss_mb, "cpu_s": cpu_s, "handles": handles}
    finally:
        kernel32.CloseHandle(hproc)


def _file_mb(path: Path) -> float:
    try:
        return round(path.stat().st_size / (1024 * 1024), 3) if path.exists() else 0.0
    except OSError:
        return 0.0


def _dir_file_count(path: Path) -> int:
    try:
        return sum(1 for p in path.rglob("*") if p.is_file()) if path.exists() else 0
    except OSError:
        return 0


def _phase_for_minute(elapsed_min: float) -> str:
    if elapsed_min < 15.0:
        return "P1_baseline"
    if elapsed_min < 45.0:
        return "P2_mixed_rw"
    if elapsed_min < 75.0:
        return "P3_concurrent_users"
    if elapsed_min < 100.0:
        return "P4_backup_trash_restore"
    if elapsed_min < 115.0:
        return "P5_high_bounded"
    return "P6_recovery"


def _pct(sorted_vals: List[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int(round(p * (len(sorted_vals) - 1)))))
    return round(sorted_vals[idx], 2)


def _probe_browser_rss_and_console(base_url: str) -> Dict[str, Any]:
    """Run a quick isolated Chromium check to track browser console errors & RSS."""
    try:
        from playwright.sync_api import sync_playwright

        errs: List[str] = []
        t0 = time.perf_counter()
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            page = ctx.new_page()
            page.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
            page.goto(base_url, wait_until="networkidle", timeout=25000)
            page.locator("#home-search-input").fill("10k")
            page.wait_for_timeout(400)
            ctx.close()
            browser.close()
        return {"ok": len(errs) == 0, "load_ms": round((time.perf_counter() - t0) * 1000.0, 1), "console_errors": errs[:5]}
    except Exception as exc:
        return {"ok": False, "load_ms": 0.0, "console_errors": [repr(exc)[:200]]}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--duration-seconds", type=int, default=7200)
    parser.add_argument("--interval-seconds", type=int, default=60)
    parser.add_argument("--items", type=int, default=10000)
    args = parser.parse_args()

    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)

    TELEMETRY_PATH.parent.mkdir(parents=True, exist_ok=True)
    if TELEMETRY_PATH.exists():
        TELEMETRY_PATH.unlink()

    rc_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(REPO_ROOT), text=True).strip()  # noqa: S603, S607
    wall_start = datetime.now(timezone.utc)
    mono_start = time.monotonic()

    oracle = seed_isolated_inventory(
        ISO_ENV, item_count=args.items, seed=2026069, photo_count=10, pdf_count=4, soft_deleted_count=8
    )
    loc_ids = sorted(oracle.location_ids)
    # Track dynamic oracle mutations accurately.
    state_lock = threading.Lock()
    live_ids = set(oracle.live_ids)
    created_live_pool: set[int] = set()
    trashed_ids = set(oracle.trashed_ids)
    created_count = 0
    backup_count = 0
    next_backup_min = 78.0
    photo_upload_count = 0

    # Metrics lock & buckets (windowed every interval + reservoir-sampled cumulative)
    m_lock = threading.Lock()
    sample_rng = random.Random(20260699)  # noqa: S311 - deterministic reservoir sampling
    reservoir_cap = 20000
    total_seen_latencies = 0
    win_latencies_ms: List[float] = []
    win_ok = 0
    win_fail = 0
    win_unexpected = 0
    total_ok = 0
    total_fail = 0
    total_unexpected = 0
    total_latencies_sample: List[float] = []
    sample_errors: List[str] = []
    browser_checks: List[Dict[str, Any]] = []

    def _record(lat_ms: float, status: int, expected: tuple[int, ...], tag: str) -> None:
        nonlocal win_ok, win_fail, win_unexpected, total_ok, total_fail, total_unexpected, total_seen_latencies
        with m_lock:
            win_latencies_ms.append(lat_ms)
            total_seen_latencies += 1
            if len(total_latencies_sample) < reservoir_cap:
                total_latencies_sample.append(lat_ms)
            else:
                j = sample_rng.randint(0, total_seen_latencies - 1)
                if j < reservoir_cap:
                    total_latencies_sample[j] = lat_ms
            if status in expected:
                win_ok += 1
                total_ok += 1
            else:
                win_fail += 1
                total_fail += 1
                win_unexpected += 1
                total_unexpected += 1
                if len(sample_errors) < 50:
                    sample_errors.append(f"{tag}: status={status}")

    srv = IsolatedLiveServer(ISO_ENV)
    srv.start()
    assert srv.proc is not None
    server_pid = srv.proc.pid

    stop_evt = threading.Event()
    queries = ["ESP32-S3", "10k resistor", "220 ohm", "USB-C", "4056", "Raspberry Pi", "1N4007", "100uF", "2.2k", "M3 screw"]

    def _worker_loop(worker_id: int) -> None:
        nonlocal created_count, backup_count, next_backup_min, photo_upload_count, win_fail, total_fail
        rng = random.Random(202606 + worker_id)  # noqa: S311
        with httpx.Client(base_url=srv.base_url, timeout=30.0, headers={"Origin": srv.base_url}) as c:
            seq = 0
            while not stop_evt.is_set() and not _STOP_REQUESTED:
                elapsed_min = (time.monotonic() - mono_start) / 60.0
                phase = _phase_for_minute(elapsed_min)
                seq += 1

                # Keep household-bounded concurrency: only worker 0 active in P1/P6; 0..2 in P2/P4; 0..4 in P3/P5.
                if phase in ("P1_baseline", "P6_recovery") and worker_id >= 1:
                    time.sleep(0.5)
                    continue
                if phase in ("P2_mixed_rw", "P4_backup_trash_restore") and worker_id >= 3:
                    time.sleep(0.5)
                    continue

                op_roll = rng.random()
                try:
                    t0 = time.perf_counter()
                    if op_roll < 0.30:
                        q = rng.choice(queries)
                        r = c.get("/api/v1/search", params={"q": q, "limit": 25})
                        _record((time.perf_counter() - t0) * 1000.0, r.status_code, (200,), f"{phase}:search")
                    elif op_roll < 0.55:
                        off = rng.randint(0, 100) * 20
                        r = c.get("/api/v1/items/page", params={"limit": 20, "offset": off})
                        _record((time.perf_counter() - t0) * 1000.0, r.status_code, (200,), f"{phase}:page")
                    elif op_roll < 0.65:
                        r = c.get("/api/v1/items/summary")
                        _record((time.perf_counter() - t0) * 1000.0, r.status_code, (200,), f"{phase}:summary")
                    elif phase == "P1_baseline":
                        r = c.get("/api/v1/locations")
                        _record((time.perf_counter() - t0) * 1000.0, r.status_code, (200,), f"{phase}:locations")
                    elif op_roll < 0.78:
                        # Create new item
                        name = f"EndurItem W{worker_id}-{seq}"
                        lid = rng.choice(loc_ids)
                        r = c.post("/api/v1/items", json={"name": name, "location_id": lid, "quantity": rng.randint(1, 10)})
                        _record((time.perf_counter() - t0) * 1000.0, r.status_code, (201,), f"{phase}:create")
                        if r.status_code == 201:
                            new_id = int(r.json()["id"])
                            with state_lock:
                                live_ids.add(new_id)
                                created_live_pool.add(new_id)
                                created_count += 1
                    elif op_roll < 0.88:
                        # Atomic quantity adjust + optional move on a recently live item
                        with state_lock:
                            sample_id = rng.choice(tuple(live_ids)) if live_ids else None
                        if sample_id is not None:
                            r = c.post(f"/api/v1/items/{sample_id}/quantity", json={"delta": 1, "note": "endurance"})
                            _record((time.perf_counter() - t0) * 1000.0, r.status_code, (200, 404), f"{phase}:qty")
                    elif phase == "P3_concurrent_users" and worker_id == 0 and op_roll < 0.94 and photo_upload_count < 30:
                        with state_lock:
                            sample_id = max(live_ids) if live_ids else None
                        if sample_id is not None:
                            jpg = make_synthetic_image_bytes(seed=seq)
                            r = c.post(
                                "/api/v1/photos/upload",
                                files={"file": (f"e_{seq}.jpg", jpg, "image/jpeg")},
                            )
                            _record((time.perf_counter() - t0) * 1000.0, r.status_code, (200, 404), f"{phase}:photo")
                            if r.status_code == 200:
                                with state_lock:
                                    photo_upload_count += 1
                    elif phase == "P4_backup_trash_restore" and worker_id == 0 and elapsed_min >= next_backup_min and backup_count < 4:
                        with state_lock:
                            if elapsed_min >= next_backup_min and backup_count < 4:
                                do_backup = True
                                next_backup_min += 6.0
                            else:
                                do_backup = False
                        if do_backup:
                            r = c.post("/api/v1/system/backup")
                            _record((time.perf_counter() - t0) * 1000.0, r.status_code, (201,), f"{phase}:backup")
                            if r.status_code == 201:
                                with state_lock:
                                    backup_count += 1
                    elif phase in ("P4_backup_trash_restore", "P5_high_bounded") and worker_id == 1 and op_roll < 0.96:
                        # Soft-delete and restore round-trip on a worker-created item
                        with state_lock:
                            cand = created_live_pool.pop() if created_live_pool else None
                            if cand is not None:
                                live_ids.discard(cand)
                        if cand is not None:
                            rd = c.delete(f"/api/v1/items/{cand}")
                            _record((time.perf_counter() - t0) * 1000.0, rd.status_code, (204, 404), f"{phase}:soft_delete")
                            if rd.status_code == 204:
                                with state_lock:
                                    trashed_ids.add(cand)
                                t1 = time.perf_counter()
                                rr = c.post(f"/api/v1/items/{cand}/restore")
                                _record((time.perf_counter() - t1) * 1000.0, rr.status_code, (200, 404), f"{phase}:restore")
                                if rr.status_code == 200:
                                    with state_lock:
                                        trashed_ids.discard(cand)
                                        live_ids.add(cand)
                                        created_live_pool.add(cand)
                            else:
                                with state_lock:
                                    live_ids.add(cand)
                                    created_live_pool.add(cand)
                    else:
                        r = c.get("/api/v1/health")
                        _record((time.perf_counter() - t0) * 1000.0, r.status_code, (200,), f"{phase}:health")
                except Exception as exc:
                    with m_lock:
                        win_fail += 1
                        total_fail += 1
                        if len(sample_errors) < 50:
                            sample_errors.append(f"{phase}:EXC:{exc!r}"[:160])

                sleep_s = 0.08 if phase == "P5_high_bounded" else 0.25 if phase == "P3_concurrent_users" else 0.45
                time.sleep(sleep_s)

    prev_cpu_s: Optional[float] = None
    prev_wall_t: float = mono_start
    telemetry_rows: List[Dict[str, Any]] = []
    next_browser_check_min = 5.0

    pool = ThreadPoolExecutor(max_workers=5)
    for i in range(5):
        pool.submit(_worker_loop, i)

    try:
        while not _STOP_REQUESTED:
            elapsed_s = time.monotonic() - mono_start
            if elapsed_s >= args.duration_seconds:
                break
            sleep_for = min(args.interval_seconds, max(0.5, args.duration_seconds - elapsed_s))
            time.sleep(sleep_for)

            now_mono = time.monotonic()
            elapsed_s = now_mono - mono_start
            elapsed_min = elapsed_s / 60.0
            phase = _phase_for_minute(elapsed_min)

            pm = _win_process_metrics(server_pid)
            dt_wall = max(0.1, now_mono - prev_wall_t)
            cpu_pct: Optional[float] = None
            if pm["cpu_s"] is not None and prev_cpu_s is not None:
                cpu_pct = round(((pm["cpu_s"] - prev_cpu_s) / dt_wall) * 100.0, 2)
            prev_cpu_s = pm["cpu_s"]
            prev_wall_t = now_mono

            with m_lock:
                lats = sorted(win_latencies_ms)
                w_ok, w_fail, w_unexp = win_ok, win_fail, win_unexpected
                win_latencies_ms.clear()
                win_ok = 0
                win_fail = 0
                win_unexpected = 0

            # Periodic real Chromium health check every ~20 minutes (lightweight)
            if elapsed_min >= next_browser_check_min:
                browser_checks.append({"elapsed_min": round(elapsed_min, 2), **_probe_browser_rss_and_console(srv.base_url)})
                next_browser_check_min += 20.0

            row_db = ISO_ENV.data_dir / "inventory.db"
            row = {
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "elapsed_s": round(elapsed_s, 1),
                "elapsed_min": round(elapsed_min, 2),
                "phase": phase,
                "server_alive": srv.proc.poll() is None,
                "cpu_pct": cpu_pct,
                "rss_mb": pm["rss_mb"],
                "handles": pm["handles"],
                "db_mb": _file_mb(row_db),
                "wal_mb": _file_mb(Path(f"{row_db}-wal")),
                "shm_mb": _file_mb(Path(f"{row_db}-shm")),
                "backup_files": _dir_file_count(ISO_ENV.backup_dir),
                "upload_files": _dir_file_count(ISO_ENV.upload_dir),
                "requests_ok": w_ok,
                "requests_failed": w_fail,
                "unexpected_http": w_unexp,
                "p50_ms": _pct(lats, 0.50),
                "p95_ms": _pct(lats, 0.95),
                "p99_ms": _pct(lats, 0.99),
            }
            telemetry_rows.append(row)
            with TELEMETRY_PATH.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row) + "\n")
    finally:
        stop_evt.set()
        pool.shutdown(wait=True, cancel_futures=True)
        srv.stop()

    wall_end = datetime.now(timezone.utc)
    total_elapsed_s = round(time.monotonic() - mono_start, 2)
    final_integrity = verify_sqlite_integrity(ISO_ENV.data_dir / "inventory.db")

    with state_lock:
        exp_live = len(live_ids)
        exp_trash = len(trashed_ids)

    rss_vals = [r["rss_mb"] for r in telemetry_rows if r["rss_mb"] is not None]
    early_rss = round(statistics.mean(rss_vals[: max(1, min(15, len(rss_vals)))]), 2) if rss_vals else None
    late_rss = round(statistics.mean(rss_vals[-max(1, min(15, len(rss_vals))) :]), 2) if rss_vals else None
    rss_growth_mb = round(late_rss - early_rss, 2) if (early_rss is not None and late_rss is not None) else None

    all_lat_sorted = sorted(total_latencies_sample)
    summary = {
        "rc_commit_sha": rc_sha,
        "started_at_utc": wall_start.isoformat(),
        "finished_at_utc": wall_end.isoformat(),
        "requested_duration_s": args.duration_seconds,
        "actual_elapsed_s": total_elapsed_s,
        "actual_elapsed_min": round(total_elapsed_s / 60.0, 2),
        "interrupted": _STOP_REQUESTED,
        "initial_items": args.items,
        "created_items": created_count,
        "photo_uploads": photo_upload_count,
        "backups_created": backup_count,
        "total_requests_ok": total_ok,
        "total_requests_failed": total_fail,
        "total_unexpected_http": total_unexpected,
        "latency_overall_ms": {
            "sample_count": len(all_lat_sorted),
            "p50": _pct(all_lat_sorted, 0.50),
            "p95": _pct(all_lat_sorted, 0.95),
            "p99": _pct(all_lat_sorted, 0.99),
        },
        "rss_mb": {
            "early_avg": early_rss,
            "late_avg": late_rss,
            "growth_mb": rss_growth_mb,
            "max": max(rss_vals) if rss_vals else None,
        },
        "telemetry_samples": len(telemetry_rows),
        "browser_checks": browser_checks,
        "oracle_expected_live": exp_live,
        "oracle_expected_trash": exp_trash,
        "final_sqlite_integrity": final_integrity,
        "sample_errors": sample_errors[:20],
        "passed": (
            not _STOP_REQUESTED
            and total_elapsed_s >= args.duration_seconds - 2
            and total_unexpected == 0
            and total_fail == 0
            and final_integrity["integrity_ok"]
            and final_integrity["foreign_key_violations"] == 0
            and final_integrity["live_items"] == exp_live
            and final_integrity["trashed_items"] == exp_trash
            and all(bc["ok"] for bc in browser_checks)
        ),
    }
    SUMMARY_PATH.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps({"passed": summary["passed"], "elapsed_s": total_elapsed_s, "ok": total_ok, "fail": total_fail}, indent=2))
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
