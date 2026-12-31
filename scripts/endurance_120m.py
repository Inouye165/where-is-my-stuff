"""Phase 10 Batch 6B — Genuine 120-Minute Wall-Clock Endurance Test.

Runs a genuine >= 7,200-second wall-clock sustained workload against a freshly
seeded 10,000-item isolated instance with verified Uvicorn worker process telemetry
(distinguishing the Windows venv launcher stub from the actual worker PID).

Phases:
  Minutes   0-15:  P1_baseline       - Normal browsing, search hits/misses, pagination, session status.
  Minutes  15-45:  P2_mixed_rw       - Sustained mixed reads, creates, edits, moves, search hits/misses.
  Minutes  45-75:  P3_concurrent     - Concurrent users (5 workers), rapid creates/edits/moves, photos, session login/revoke.
  Minutes  75-100: P4_backup_trash   - Backups, soft-delete, trash list, restore, mixed R/W during usage.
  Minutes 100-113: P5_high_bounded   - Higher bounded activity, repeated navigation, pagination, search.
  Minutes 113-117: P6a_recovery      - Recovery to normal single-user workload.
  Minutes 117-120: P6b_idle          - Zero workload traffic to verify post-load memory/handle stabilization.

Outputs:
  audit/acceptance/endurance_120m_telemetry.jsonl
  audit/acceptance/endurance_120m_summary.json
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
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
from scripts.win_process_telemetry import (  # noqa: E402
    WorkerProcessMonitor,
    get_descendant_pids,
    get_process_metrics,
    snapshot_process_table,
)

TELEMETRY_PATH = REPO_ROOT / "audit" / "acceptance" / "endurance_120m_telemetry.jsonl"
SUMMARY_PATH = REPO_ROOT / "audit" / "acceptance" / "endurance_120m_summary.json"
SYNTHETIC_PIN = "wims-endur-synth-pin-2026"

_STOP_REQUESTED = False


def _on_signal(signum: int, frame: Any) -> None:
    global _STOP_REQUESTED
    _STOP_REQUESTED = True


def _file_mb(path: Path) -> Optional[float]:
    try:
        return round(path.stat().st_size / (1024 * 1024), 3) if path.exists() else 0.0
    except OSError:
        return None


def _dir_bytes_mb(path: Path) -> Optional[float]:
    if not path.exists():
        return 0.0
    total = 0
    try:
        for p in path.rglob("*"):
            if p.is_file():
                try:
                    total += p.stat().st_size
                except OSError:
                    return None
    except OSError:
        return None
    return round(total / (1024 * 1024), 3)


def _dir_file_count(path: Path) -> Optional[int]:
    try:
        return sum(1 for p in path.rglob("*") if p.is_file()) if path.exists() else 0
    except OSError:
        return None


def _phase_for_fraction(elapsed_s: float, duration_s: float) -> str:
    """Map elapsed time onto the canonical 6-phase schedule (scales cleanly for short smoke runs)."""
    frac = elapsed_s / max(1.0, float(duration_s))
    if duration_s >= 7000:
        m = elapsed_s / 60.0
        if m < 15.0:
            return "P1_baseline"
        if m < 45.0:
            return "P2_mixed_rw"
        if m < 75.0:
            return "P3_concurrent_users"
        if m < 100.0:
            return "P4_backup_trash_restore"
        if m < 113.0:
            return "P5_high_bounded"
        if m < 117.0:
            return "P6a_recovery"
        return "P6b_idle"
    if frac < 0.12:
        return "P1_baseline"
    if frac < 0.35:
        return "P2_mixed_rw"
    if frac < 0.60:
        return "P3_concurrent_users"
    if frac < 0.78:
        return "P4_backup_trash_restore"
    if frac < 0.88:
        return "P5_high_bounded"
    if frac < 0.94:
        return "P6a_recovery"
    return "P6b_idle"


def _pct(sorted_vals: List[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int(round(p * (len(sorted_vals) - 1)))))
    return round(sorted_vals[idx], 2)


def _linear_slope_per_hour(points: List[tuple[float, float]]) -> Optional[float]:
    """Return OLS slope in units/hour for (elapsed_min, value) pairs."""
    if len(points) < 2:
        return None
    xs = [p[0] / 60.0 for p in points]
    ys = [p[1] for p in points]
    x_mean = statistics.mean(xs)
    y_mean = statistics.mean(ys)
    denom = sum((x - x_mean) ** 2 for x in xs)
    if denom <= 0.0:
        return None
    num = sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys, strict=True))
    return round(num / denom, 3)


def _series_stats(vals: List[float]) -> Dict[str, Optional[float]]:
    if not vals:
        return {"start": None, "min": None, "max": None, "end": None, "mean": None}
    return {
        "start": round(vals[0], 3),
        "min": round(min(vals), 3),
        "max": round(max(vals), 3),
        "end": round(vals[-1], 3),
        "mean": round(statistics.mean(vals), 3),
    }


def _probe_browser_rss_and_console(base_url: str, pin: str) -> Dict[str, Any]:
    """Run an isolated Chromium check measuring browser process tree memory separately."""
    try:
        import os as _os
        from playwright.sync_api import sync_playwright

        errs: List[str] = []
        t0 = time.perf_counter()
        browser_mem: Dict[str, Any] = {"process_count": 0, "rss_sum_mb": None, "private_sum_mb": None}
        before_pids = set(get_descendant_pids(_os.getpid()))
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            page = ctx.new_page()
            page.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
            page.goto(base_url, wait_until="networkidle", timeout=25000)
            # Authenticate via synthetic PIN if overlay appears
            pin_input = page.locator("#wims-pin-input, input[type='password']").first
            if pin_input.count() > 0 and pin_input.is_visible():
                pin_input.fill(pin)
                pin_input.press("Enter")
                page.wait_for_selector("#home-search-input", timeout=15000)
            else:
                page.wait_for_selector("#home-search-input", timeout=15000)
            page.locator("#home-search-input").fill("10k")
            page.wait_for_timeout(450)
            table = snapshot_process_table()
            new_pids = [pid for pid in get_descendant_pids(_os.getpid(), table) if pid not in before_pids]
            rss_vals: List[float] = []
            priv_vals: List[float] = []
            alive_browser_procs = 0
            for pid in new_pids:
                entry = table.get(pid)
                if entry and any(tok in entry.exe_name.lower() for tok in ("chrom", "headless")):
                    m = get_process_metrics(pid, table)
                    if m.alive:
                        alive_browser_procs += 1
                        if m.rss_mb is not None:
                            rss_vals.append(m.rss_mb)
                        if m.private_mb is not None:
                            priv_vals.append(m.private_mb)
            browser_mem = {
                "process_count": alive_browser_procs,
                "rss_sum_mb": round(sum(rss_vals), 2) if rss_vals else None,
                "private_sum_mb": round(sum(priv_vals), 2) if priv_vals else None,
            }
            ctx.close()
            browser.close()
        return {
            "ok": len(errs) == 0,
            "load_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            "console_errors": errs[:5],
            "browser_mem": browser_mem,
        }
    except Exception as exc:
        return {"ok": False, "load_ms": 0.0, "console_errors": [repr(exc)[:200]], "browser_mem": None}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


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
    harness_sha256 = _sha256_file(Path(__file__))
    wall_start = datetime.now(timezone.utc)
    mono_start = time.monotonic()

    oracle = seed_isolated_inventory(
        ISO_ENV, item_count=args.items, seed=2026069, photo_count=10, pdf_count=4, soft_deleted_count=8
    )
    loc_ids = sorted(oracle.location_ids)
    state_lock = threading.Lock()
    live_ids = set(oracle.live_ids)
    created_live_pool: set[int] = set()
    trashed_ids = set(oracle.trashed_ids)
    created_count = 0
    edited_count = 0
    moved_count = 0
    search_hits = 0
    search_misses = 0
    trash_restore_cycles = 0
    backup_count = 0
    session_cycles = 0
    next_backup_frac = 0.63
    photo_upload_count = 0
    photo_fetch_count = 0
    uploaded_thumb_urls: List[str] = []

    m_lock = threading.Lock()
    sample_rng = random.Random(20260699)  # noqa: S311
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

    srv = IsolatedLiveServer(
        ISO_ENV,
        enable_test_telemetry=True,
        enable_mem_probe=False,
        extra_env={
            "WIMS_ACCESS_PIN": SYNTHETIC_PIN,
            "WIMS_AUTH_BYPASS_LOCALHOST": "false",
        },
    )
    stop_evt = threading.Event()
    pool: Optional[ThreadPoolExecutor] = None
    telemetry_rows: List[Dict[str, Any]] = []
    next_browser_check_min = 5.0
    telemetry_error: Optional[str] = None
    worker_init: Dict[str, Any] = {}
    monitor: Optional[WorkerProcessMonitor] = None
    try:
        srv.start()
        assert srv.launcher_pid is not None
        monitor = WorkerProcessMonitor(
            base_url=srv.base_url,
            launcher_pid=srv.launcher_pid,
            monitor_nonce=srv.monitor_nonce,
        )
        worker_init = monitor.verify_initial_worker()
        print(
            json.dumps(
                {
                    "event": "worker_verified",
                    "launcher_pid": worker_init["launcher_pid"],
                    "worker_pid": worker_init["worker_pid"],
                    "distinct": worker_init["worker_distinct_from_launcher"],
                    "initial_worker_rss_mb": worker_init["initial_worker_rss_mb"],
                    "initial_worker_private_mb": worker_init["initial_worker_private_mb"],
                    "initial_launcher_rss_mb": worker_init["initial_launcher_rss_mb"],
                }
            ),
            flush=True,
        )
    except Exception:
        srv.stop()
        try:
            ISO_ENV.cleanup()
        except OSError:
            pass
        raise
    hit_queries = ["ESP32-S3", "10k resistor", "220 ohm", "USB-C", "4056", "Raspberry Pi", "1N4007", "100uF", "2.2k", "M3 screw"]
    miss_queries = ["zzznonexistent999", "qwertyuiop_miss", "no_such_part_000", "phantom_module_xyz"]

    def _login_client(c: httpx.Client) -> None:
        r = c.post("/api/v1/auth/login", json={"pin": SYNTHETIC_PIN})
        if r.status_code != 200:
            raise RuntimeError(f"Synthetic PIN login failed with HTTP {r.status_code}: {r.text[:200]}")

    def _worker_loop(worker_id: int) -> None:
        nonlocal created_count, edited_count, moved_count, search_hits, search_misses
        nonlocal trash_restore_cycles, backup_count, next_backup_frac, session_cycles
        nonlocal photo_upload_count, photo_fetch_count, win_fail, total_fail

        rng = random.Random(202606 + worker_id)  # noqa: S311
        with httpx.Client(base_url=srv.base_url, timeout=30.0, headers={"Origin": srv.base_url}) as c:
            _login_client(c)
            seq = 0
            while not stop_evt.is_set() and not _STOP_REQUESTED:
                elapsed_s = time.monotonic() - mono_start
                phase = _phase_for_fraction(elapsed_s, args.duration_seconds)
                seq += 1

                # Idle stabilization phase: zero workload requests so we measure true settling.
                if phase == "P6b_idle":
                    time.sleep(0.5)
                    continue

                # Bounded household concurrency per phase.
                if phase in ("P1_baseline", "P6a_recovery") and worker_id >= 1:
                    time.sleep(0.4)
                    continue
                if phase in ("P2_mixed_rw", "P4_backup_trash_restore") and worker_id >= 3:
                    time.sleep(0.4)
                    continue

                op_roll = rng.random()
                try:
                    t0 = time.perf_counter()
                    if op_roll < 0.22:
                        q = rng.choice(hit_queries)
                        r = c.get("/api/v1/search", params={"q": q, "limit": 25})
                        _record((time.perf_counter() - t0) * 1000.0, r.status_code, (200,), f"{phase}:search_hit")
                        if r.status_code == 200:
                            with state_lock:
                                search_hits += 1
                    elif op_roll < 0.28:
                        q = rng.choice(miss_queries)
                        r = c.get("/api/v1/search", params={"q": q, "limit": 25})
                        _record((time.perf_counter() - t0) * 1000.0, r.status_code, (200,), f"{phase}:search_miss")
                        if r.status_code == 200:
                            with state_lock:
                                search_misses += 1
                    elif op_roll < 0.46:
                        off = rng.randint(0, max(0, (args.items // 25) - 1)) * 20
                        r = c.get("/api/v1/items/page", params={"limit": 20, "offset": off})
                        _record((time.perf_counter() - t0) * 1000.0, r.status_code, (200,), f"{phase}:page")
                    elif op_roll < 0.56:
                        r = c.get("/api/v1/items/summary")
                        _record((time.perf_counter() - t0) * 1000.0, r.status_code, (200,), f"{phase}:summary")
                    elif op_roll < 0.62:
                        r = c.get("/api/v1/locations")
                        _record((time.perf_counter() - t0) * 1000.0, r.status_code, (200,), f"{phase}:locations")
                    elif phase == "P1_baseline":
                        r = c.get("/api/v1/auth/status")
                        _record((time.perf_counter() - t0) * 1000.0, r.status_code, (200,), f"{phase}:auth_status")
                    elif op_roll < 0.72:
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
                    elif op_roll < 0.79:
                        with state_lock:
                            sample_id = rng.choice(tuple(created_live_pool)) if created_live_pool else None
                        if sample_id is not None:
                            r = c.patch(
                                f"/api/v1/items/{sample_id}",
                                json={"description": f"Updated in {phase} seq={seq}"},
                            )
                            _record((time.perf_counter() - t0) * 1000.0, r.status_code, (200, 404), f"{phase}:edit")
                            if r.status_code == 200:
                                with state_lock:
                                    edited_count += 1
                    elif op_roll < 0.85:
                        with state_lock:
                            sample_id = rng.choice(tuple(created_live_pool)) if created_live_pool else None
                        if sample_id is not None:
                            new_loc = rng.choice(loc_ids)
                            r = c.patch(f"/api/v1/items/{sample_id}", json={"location_id": new_loc})
                            _record((time.perf_counter() - t0) * 1000.0, r.status_code, (200, 404), f"{phase}:move")
                            if r.status_code == 200:
                                with state_lock:
                                    moved_count += 1
                    elif op_roll < 0.90:
                        with state_lock:
                            sample_id = rng.choice(tuple(live_ids)) if live_ids else None
                        if sample_id is not None:
                            r = c.post(f"/api/v1/items/{sample_id}/quantity", json={"delta": 1, "note": "endurance"})
                            _record((time.perf_counter() - t0) * 1000.0, r.status_code, (200, 404), f"{phase}:qty")
                    elif op_roll < 0.93 and photo_upload_count < 30 and worker_id == 0 and phase in ("P2_mixed_rw", "P3_concurrent_users"):
                        jpg = make_synthetic_image_bytes(seed=seq)
                        r = c.post(
                            "/api/v1/photos/upload",
                            files={"file": (f"e_{seq}.jpg", jpg, "image/jpeg")},
                        )
                        _record((time.perf_counter() - t0) * 1000.0, r.status_code, (200,), f"{phase}:photo_upload")
                        if r.status_code == 200:
                            thumb = r.json().get("thumbnail_path")
                            with state_lock:
                                photo_upload_count += 1
                                if thumb:
                                    uploaded_thumb_urls.append(thumb)
                    elif op_roll < 0.95 and uploaded_thumb_urls:
                        with state_lock:
                            t_url = rng.choice(uploaded_thumb_urls)
                        r = c.get(t_url)
                        _record((time.perf_counter() - t0) * 1000.0, r.status_code, (200,), f"{phase}:photo_fetch")
                        if r.status_code == 200:
                            with state_lock:
                                photo_fetch_count += 1
                    elif phase == "P3_concurrent_users" and worker_id == 4 and seq % 25 == 0:
                        # Periodic secondary session login, list sessions, revoke/logout.
                        with httpx.Client(base_url=srv.base_url, timeout=15.0, headers={"Origin": srv.base_url}) as sc:
                            t_sl = time.perf_counter()
                            rl = sc.post("/api/v1/auth/login", json={"pin": SYNTHETIC_PIN})
                            _record((time.perf_counter() - t_sl) * 1000.0, rl.status_code, (200,), f"{phase}:session_login")
                            if rl.status_code == 200:
                                t_sli = time.perf_counter()
                                rs = sc.get("/api/v1/auth/sessions")
                                _record((time.perf_counter() - t_sli) * 1000.0, rs.status_code, (200,), f"{phase}:session_list")
                                t_slo = time.perf_counter()
                                rlo = sc.post("/api/v1/auth/logout")
                                _record((time.perf_counter() - t_slo) * 1000.0, rlo.status_code, (200,), f"{phase}:session_logout")
                                with state_lock:
                                    session_cycles += 1
                    elif (
                        phase == "P4_backup_trash_restore"
                        and worker_id == 0
                        and (elapsed_s / max(1.0, args.duration_seconds)) >= next_backup_frac
                        and backup_count < 4
                    ):
                        with state_lock:
                            frac_now = elapsed_s / max(1.0, args.duration_seconds)
                            if frac_now >= next_backup_frac and backup_count < 4:
                                do_backup = True
                                next_backup_frac += 0.04
                            else:
                                do_backup = False
                        if do_backup:
                            r = c.post("/api/v1/system/backup")
                            _record((time.perf_counter() - t0) * 1000.0, r.status_code, (201,), f"{phase}:backup")
                            if r.status_code == 201:
                                with state_lock:
                                    backup_count += 1
                    elif phase in ("P4_backup_trash_restore", "P5_high_bounded") and worker_id == 1 and op_roll < 0.97:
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
                                t_tr = time.perf_counter()
                                rt = c.get("/api/v1/items/trash", params={"limit": 10})
                                _record((time.perf_counter() - t_tr) * 1000.0, rt.status_code, (200,), f"{phase}:trash_list")
                                t1 = time.perf_counter()
                                rr = c.post(f"/api/v1/items/{cand}/restore")
                                _record((time.perf_counter() - t1) * 1000.0, rr.status_code, (200, 404), f"{phase}:restore")
                                if rr.status_code == 200:
                                    with state_lock:
                                        trashed_ids.discard(cand)
                                        live_ids.add(cand)
                                        created_live_pool.add(cand)
                                        trash_restore_cycles += 1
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
            phase = _phase_for_fraction(elapsed_s, args.duration_seconds)

            try:
                pm = monitor.sample()
            except Exception as exc:
                telemetry_error = repr(exc)
                break

            with m_lock:
                lats = sorted(win_latencies_ms)
                w_ok, w_fail, w_unexp = win_ok, win_fail, win_unexpected
                win_latencies_ms.clear()
                win_ok = 0
                win_fail = 0
                win_unexpected = 0

            # Periodic real Chromium health & browser memory check every ~20 minutes (not during idle)
            if args.duration_seconds >= 1800 and elapsed_min >= next_browser_check_min and phase != "P6b_idle":
                browser_checks.append(
                    {"elapsed_min": round(elapsed_min, 2), **_probe_browser_rss_and_console(srv.base_url, SYNTHETIC_PIN)}
                )
                next_browser_check_min += 20.0

            row_db = ISO_ENV.data_dir / "inventory.db"
            row = {
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "elapsed_s": round(elapsed_s, 1),
                "elapsed_min": round(elapsed_min, 2),
                "phase": phase,
                "server_alive": srv.proc.poll() is None if srv.proc is not None else False,
                **pm,
                "db_mb": _file_mb(row_db),
                "wal_mb": _file_mb(Path(f"{row_db}-wal")),
                "shm_mb": _file_mb(Path(f"{row_db}-shm")),
                "temp_storage_mb": _dir_bytes_mb(ISO_ENV.root),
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

    rss_vals = [float(r["worker_rss_mb"]) for r in telemetry_rows if r.get("worker_rss_mb") is not None]
    priv_vals = [float(r["worker_private_mb"]) for r in telemetry_rows if r.get("worker_private_mb") is not None]
    handle_vals = [float(r["worker_handles"]) for r in telemetry_rows if r.get("worker_handles") is not None]
    thread_vals = [float(r["worker_threads"]) for r in telemetry_rows if r.get("worker_threads") is not None]
    cpu_vals = [float(r["worker_cpu_pct"]) for r in telemetry_rows if r.get("worker_cpu_pct") is not None]
    wal_vals = [float(r["wal_mb"]) for r in telemetry_rows if r.get("wal_mb") is not None]

    warmup_cutoff = 15.0 if args.duration_seconds >= 7000 else 0.0
    post_warmup_rss = [(float(r["elapsed_min"]), float(r["worker_rss_mb"])) for r in telemetry_rows if float(r["elapsed_min"]) >= warmup_cutoff and r.get("worker_rss_mb") is not None]
    post_warmup_priv = [(float(r["elapsed_min"]), float(r["worker_private_mb"])) for r in telemetry_rows if float(r["elapsed_min"]) >= warmup_cutoff and r.get("worker_private_mb") is not None]
    post_warmup_handles = [(float(r["elapsed_min"]), float(r["worker_handles"])) for r in telemetry_rows if float(r["elapsed_min"]) >= warmup_cutoff and r.get("worker_handles") is not None]

    phase_means: Dict[str, Dict[str, Optional[float]]] = {}
    for pname in ("P1_baseline", "P2_mixed_rw", "P3_concurrent_users", "P4_backup_trash_restore", "P5_high_bounded", "P6a_recovery", "P6b_idle"):
        prows = [r for r in telemetry_rows if r["phase"] == pname]
        if prows:
            prss = [float(r["worker_rss_mb"]) for r in prows if r.get("worker_rss_mb") is not None]
            ppriv = [float(r["worker_private_mb"]) for r in prows if r.get("worker_private_mb") is not None]
            phnd = [float(r["worker_handles"]) for r in prows if r.get("worker_handles") is not None]
            phase_means[pname] = {
                "samples": len(prows),
                "worker_rss_mb_mean": round(statistics.mean(prss), 2) if prss else None,
                "worker_private_mb_mean": round(statistics.mean(ppriv), 2) if ppriv else None,
                "worker_handles_mean": round(statistics.mean(phnd), 1) if phnd else None,
            }

    all_lat_sorted = sorted(total_latencies_sample)
    all_workers_verified = bool(telemetry_rows) and all(r.get("worker_verified") is True for r in telemetry_rows)

    summary = {
        "rc_commit_sha": rc_sha,
        "harness_sha256": harness_sha256,
        "started_at_utc": wall_start.isoformat(),
        "finished_at_utc": wall_end.isoformat(),
        "requested_duration_s": args.duration_seconds,
        "actual_elapsed_s": total_elapsed_s,
        "actual_elapsed_min": round(total_elapsed_s / 60.0, 2),
        "interrupted": _STOP_REQUESTED,
        "telemetry_error": telemetry_error,
        "worker_identity": worker_init,
        "worker_verified_all_samples": all_workers_verified,
        "worker_restart_count": monitor.worker_restart_count,
        "worker_restart_events": monitor.restart_events,
        "initial_items": args.items,
        "created_items": created_count,
        "edited_items": edited_count,
        "moved_items": moved_count,
        "search_hits": search_hits,
        "search_misses": search_misses,
        "trash_restore_cycles": trash_restore_cycles,
        "photo_uploads": photo_upload_count,
        "photo_fetches": photo_fetch_count,
        "session_cycles": session_cycles,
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
        "worker_rss_mb": {
            **_series_stats(rss_vals),
            "post_warmup_slope_mb_per_hr": _linear_slope_per_hour(post_warmup_rss),
        },
        "worker_private_mb": {
            **_series_stats(priv_vals),
            "post_warmup_slope_mb_per_hr": _linear_slope_per_hour(post_warmup_priv),
        },
        "worker_handles": {
            **_series_stats(handle_vals),
            "post_warmup_slope_per_hr": _linear_slope_per_hour(post_warmup_handles),
        },
        "worker_threads": _series_stats(thread_vals),
        "worker_cpu_pct": _series_stats(cpu_vals),
        "wal_mb": _series_stats(wal_vals),
        "phase_means": phase_means,
        "telemetry_samples": len(telemetry_rows),
        "browser_checks": browser_checks,
        "oracle_expected_live": exp_live,
        "oracle_expected_trash": exp_trash,
        "final_sqlite_integrity": final_integrity,
        "sample_errors": sample_errors[:20],
        "passed": (
            not _STOP_REQUESTED
            and telemetry_error is None
            and all_workers_verified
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
    try:
        ISO_ENV.cleanup()
    except OSError:
        pass
    print(
        json.dumps(
            {
                "passed": summary["passed"],
                "elapsed_s": total_elapsed_s,
                "ok": total_ok,
                "fail": total_fail,
                "worker_pid": worker_init["worker_pid"],
                "launcher_pid": worker_init["launcher_pid"],
                "worker_rss_mb": summary["worker_rss_mb"],
                "worker_private_mb": summary["worker_private_mb"],
                "worker_handles": summary["worker_handles"],
            },
            indent=2,
        )
    )
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
