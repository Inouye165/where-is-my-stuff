"""Validate benchmark_wims.py counters against known workloads (Batch 3B Stage 3)."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent


def test_benchmark_counters_are_accurate_and_never_fake_zeros(tmp_path):
    out_json = tmp_path / "bench_check.json"
    proc = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "benchmark_wims.py"),
            "--scales",
            "100",
            "--samples",
            "5",
            "--warmup",
            "2",
            "--init-samples",
            "2",
            "--output",
            str(out_json),
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    data = json.loads(out_json.read_text(encoding="utf-8"))
    s100 = data["scales"]["100"]

    # Process RSS must be a positive float (never silently 0 or broken ctypes None on Windows)
    assert isinstance(s100["rss_idle_mb"], float) and s100["rss_idle_mb"] > 10.0
    assert isinstance(s100["rss_after_mb"], float) and s100["rss_after_mb"] > 10.0

    # Compressed JSON responses must have 0 < wire_bytes < raw_bytes
    for key in ("initial_load", "locations_tree", "items_page_200", "search_common"):
        metric = s100[key]
        assert metric["raw_bytes"] > 0, key
        assert 0 < metric["wire_bytes"] < metric["raw_bytes"], f"{key}: {metric}"
        assert metric["sql_queries"] > 0, f"{key} should record SQL queries"
        assert metric["sql_ms"] is not None and metric["sql_ms"] >= 0.0

    # Pre-compressed media must NOT be re-compressed by gzip
    assert s100["original_photo"]["wire_bytes"] == s100["original_photo"]["raw_bytes"]
    assert s100["thumbnail_photo"]["wire_bytes"] == s100["thumbnail_photo"]["raw_bytes"]
    assert s100["thumbnail_photo"]["raw_bytes"] < s100["original_photo"]["raw_bytes"]

    # Write workloads must record positive SQL query counts and response bytes
    for key in ("item_create", "item_edit", "item_move"):
        metric = s100[key]
        assert metric["samples"] == 5
        assert metric["sql_queries"] > 0, f"{key} missing SQL count"
        assert metric["wire_bytes"] > 0, f"{key} missing wire bytes"
