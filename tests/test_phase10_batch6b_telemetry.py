"""Regression tests for Windows/POSIX worker PID verification & endurance telemetry."""
from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.request import Request, urlopen

from fastapi.testclient import TestClient
import pytest

from app.core.isolation import prepare_isolated_environment
from scripts.acceptance_common import IsolatedLiveServer
from scripts.win_process_telemetry import (
    TelemetryVerificationError,
    WorkerProcessMonitor,
    get_process_metrics,
    snapshot_process_table,
)


def _post_alloc(base_url: str, nonce: str, mb: int) -> dict:
    req = Request(
        f"{base_url}/__test_worker_alloc",
        data=json.dumps({"mb": mb}).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Test-Monitor-Nonce": nonce},
        method="POST",
    )
    with urlopen(req, timeout=15.0) as resp:  # noqa: S310 - loopback test probe
        assert resp.status == 200
        return json.loads(resp.read().decode("utf-8"))


def test_production_app_does_not_expose_test_telemetry_endpoints(client: TestClient):
    r1 = client.get("/__test_worker_identity")
    r2 = client.post("/__test_worker_alloc", json={"mb": 1})
    assert r1.status_code == 404
    assert r2.status_code in (404, 405)  # StaticFiles mount returns 405 for unregistered POST routes
    paths = client.app.openapi()["paths"]
    assert "/__test_worker_identity" not in paths
    assert "/__test_worker_alloc" not in paths


def test_telemetry_identifies_actual_uvicorn_worker_not_launcher():
    iso = prepare_isolated_environment(prefix="wims_tel_id_")
    srv = IsolatedLiveServer(iso, enable_test_telemetry=True, enable_mem_probe=False)
    try:
        srv.start()
        assert srv.launcher_pid is not None
        mon = WorkerProcessMonitor(
            base_url=srv.base_url,
            launcher_pid=srv.launcher_pid,
            monitor_nonce=srv.monitor_nonce,
        )
        info = mon.verify_initial_worker()
        if os.name == "nt":
            # Windows venv launcher (.venv\Scripts\python.exe) must be distinguished from real worker.
            if info["launcher_exe"] and "\\scripts\\python" in info["launcher_exe"].lower():
                assert info["worker_pid"] != info["launcher_pid"]
                assert info["worker_distinct_from_launcher"] is True
                assert info["initial_worker_rss_mb"] > 20.0
                assert info["initial_worker_rss_mb"] > info["initial_launcher_rss_mb"] * 3.0

        sample = mon.sample()
        assert sample["worker_verified"] is True
        assert sample["worker_pid"] == info["worker_pid"]
        assert sample["worker_rss_mb"] is not None and sample["worker_rss_mb"] > 20.0
        assert sample["worker_private_mb"] is not None and sample["worker_private_mb"] > 20.0
        assert sample["worker_handles"] is not None and sample["worker_handles"] > 0
        assert sample["worker_threads"] is not None and sample["worker_threads"] > 0
        assert sample["worker_restarts"] == 0

        # Confirm startup identity file matches live worker
        ident_file = Path(iso.log_dir) / "worker_identity.json"
        assert ident_file.exists()
        file_ident = json.loads(ident_file.read_text(encoding="utf-8"))
        assert file_ident["pid"] == info["worker_pid"]
        assert file_ident["worker_instance_id"] == info["worker_instance_id"]

        # Without nonce, even the test wrapper hides the endpoint as 404.
        req = Request(f"{srv.base_url}/__test_worker_identity", method="GET")
        with pytest.raises(Exception):
            urlopen(req, timeout=5.0)  # noqa: S310
    finally:
        srv.stop()
        iso.cleanup()


def test_telemetry_detects_controlled_memory_allocation_and_launcher_fails():
    iso = prepare_isolated_environment(prefix="wims_tel_mem_")
    srv = IsolatedLiveServer(iso, enable_test_telemetry=True, enable_mem_probe=True)
    try:
        srv.start()
        assert srv.launcher_pid is not None
        mon = WorkerProcessMonitor(
            base_url=srv.base_url,
            launcher_pid=srv.launcher_pid,
            monitor_nonce=srv.monitor_nonce,
        )
        info = mon.verify_initial_worker()
        base = mon.sample()
        base_worker_rss = base["worker_rss_mb"]
        base_worker_priv = base["worker_private_mb"]
        base_launcher_rss = base["launcher_rss_mb"]

        alloc = _post_alloc(srv.base_url, srv.monitor_nonce, 48)
        assert alloc["pid"] == info["worker_pid"]
        assert alloc["allocated_mb"] == 48

        peak = mon.sample()
        worker_rss_delta = peak["worker_rss_mb"] - base_worker_rss
        worker_priv_delta = peak["worker_private_mb"] - base_worker_priv
        launcher_rss_delta = (
            (peak["launcher_rss_mb"] - base_launcher_rss)
            if peak["launcher_rss_mb"] is not None and base_launcher_rss is not None
            else None
        )

        # True worker MUST clearly reflect the 48 MB committed allocation
        assert worker_rss_delta >= 30.0, f"Worker RSS delta too low: {worker_rss_delta} MB"
        assert worker_priv_delta >= 30.0, f"Worker private delta too low: {worker_priv_delta} MB"

        # Demonstrate measuring the launcher stub on Windows venv would FAIL validation
        if os.name == "nt" and info["worker_distinct_from_launcher"] and launcher_rss_delta is not None:
            assert launcher_rss_delta < 5.0, (
                f"Launcher unexpectedly grew by {launcher_rss_delta} MB; expected stub to stay flat"
            )

        rel = _post_alloc(srv.base_url, srv.monitor_nonce, 0)
        assert rel["allocated_mb"] == 0

        after = mon.sample()
        assert after["worker_private_mb"] < peak["worker_private_mb"] - 20.0
    finally:
        srv.stop()
        iso.cleanup()


def test_telemetry_fails_clearly_on_dead_or_unverified_worker():
    iso = prepare_isolated_environment(prefix="wims_tel_dead_")
    srv = IsolatedLiveServer(iso, enable_test_telemetry=True, enable_mem_probe=False)
    try:
        srv.start()
        assert srv.launcher_pid is not None
        mon = WorkerProcessMonitor(
            base_url=srv.base_url,
            launcher_pid=srv.launcher_pid,
            monitor_nonce=srv.monitor_nonce,
        )
        info = mon.verify_initial_worker()
        srv.stop()

        with pytest.raises(TelemetryVerificationError):
            mon.sample()

        table = snapshot_process_table()
        dead_m = get_process_metrics(info["worker_pid"], table)
        assert dead_m.alive is False
        assert dead_m.rss_mb is None  # Never substitute 0 for missing/dead metrics.
    finally:
        srv.stop()
        iso.cleanup()
