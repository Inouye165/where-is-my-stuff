"""Repeatable isolated performance benchmark suite for WIMS (100 / 1,000 / 10,000 items).

Never touches d:/inventory/data or production logs. Always runs in a fresh temporary directory.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import gzip
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import sys
import tempfile
import time
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _get_rss_mb() -> float | None:
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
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

            counters = _PROCESS_MEMORY_COUNTERS()
            counters.cb = ctypes.sizeof(counters)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            ok = ctypes.windll.psapi.GetProcessMemoryInfo(
                handle, ctypes.byref(counters), counters.cb
            )
            if ok:
                return round(counters.WorkingSetSize / (1024 * 1024), 2)
        else:
            import resource

            return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)
    except Exception:
        return None
    return None


def _percentile(samples: list[float], pct: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


def _summarize(samples: list[float], *, raw_bytes: int = 0, wire_bytes: int = 0, gzip_bytes: int = 0, sql_queries: int = 0) -> dict[str, Any]:
    return {
        "samples": len(samples),
        "p50_ms": round(statistics.median(samples), 2) if samples else 0.0,
        "p95_ms": _percentile(samples, 95.0),
        "min_ms": round(min(samples), 2) if samples else 0.0,
        "max_ms": round(max(samples), 2) if samples else 0.0,
        "raw_bytes": raw_bytes,
        "wire_bytes": wire_bytes,
        "gzip_bytes": gzip_bytes,
        "sql_queries": sql_queries,
    }


def _seed_synthetic_inventory(
    db_path: Path,
    upload_dir: Path,
    item_count: int,
) -> dict[str, Any]:
    from PIL import Image
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.db.migrations import run_migrations
    from app.models.audit import AuditLog
    from app.models.item import Item, ItemAttachment
    from app.models.location import Location, LocationPhoto

    originals_dir = upload_dir / "originals"
    thumbs_dir = upload_dir / "thumbnails"
    att_dir = upload_dir / "attachments"
    for d in (originals_dir, thumbs_dir, att_dir):
        d.mkdir(parents=True, exist_ok=True)

    # Create one realistic JPEG original + compact WebP thumbnail + PDF attachment
    orig_stem = "bench_sample_0001"
    orig_path = originals_dir / f"{orig_stem}.jpg"
    thumb_path = thumbs_dir / f"{orig_stem}_thumb.webp"
    img = Image.new("RGB", (1200, 900), color=(42, 98, 165))
    # Add deterministic visual variation so JPEG isn't trivially uniform
    px = img.load()
    for y in range(0, 900, 4):
        for x in range(0, 1200, 4):
            px[x, y] = ((x * 7 + y * 3) % 256, (x * 5 + y * 11) % 256, (x * 13 + y) % 256)
    img.save(orig_path, format="JPEG", quality=85)
    t_img = img.copy()
    t_img.thumbnail((400, 400))
    t_img.save(thumb_path, format="WEBP", quality=80)

    pdf_path = att_dir / "bench_manual_0001.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n")

    orig_url = f"/uploads/originals/{orig_stem}.jpg"
    thumb_url = f"/uploads/thumbnails/{orig_stem}_thumb.webp"
    pdf_url = "/uploads/attachments/bench_manual_0001.pdf"

    eng = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False})
    run_migrations(eng)

    now = datetime.now(timezone.utc)
    if item_count <= 100:
        n_rooms, units_per_room, drawers_per_unit = 2, 2, 5
    elif item_count <= 1000:
        n_rooms, units_per_room, drawers_per_unit = 4, 4, 10
    else:
        n_rooms, units_per_room, drawers_per_unit = 6, 8, 25

    leaf_ids: list[int] = []
    with Session(eng) as db:
        for r in range(n_rooms):
            room = Location(name=f"Synth Space {r + 1}", location_type="room")
            db.add(room)
            db.flush()
            for u in range(units_per_room):
                unit = Location(
                    name=f"Rack {r + 1}-{u + 1}",
                    location_type="container",
                    parent_id=room.id,
                    grid_rows=max(1, drawers_per_unit // 5),
                    grid_cols=min(5, drawers_per_unit),
                    container_photo=orig_url,
                )
                db.add(unit)
                db.flush()
                db.add(
                    LocationPhoto(
                        location_id=unit.id,
                        photo_path=orig_url,
                        thumbnail_path=thumb_url,
                        photo_type="container",
                        created_at=now,
                    )
                )
                for d in range(drawers_per_unit):
                    drw = Location(
                        name=f"Drawer {d + 1}",
                        label=f"D{d + 1}",
                        location_type="drawer",
                        parent_id=unit.id,
                        grid_row=(d // 5) + 1,
                        grid_col=(d % 5) + 1,
                        grid_row_span=1,
                        grid_col_span=1,
                        container_photo=orig_url if d % 4 == 0 else None,
                    )
                    db.add(drw)
                    db.flush()
                    if d % 4 == 0:
                        db.add(
                            LocationPhoto(
                                location_id=drw.id,
                                photo_path=orig_url,
                                thumbnail_path=thumb_url,
                                photo_type="container",
                                created_at=now,
                            )
                        )
                    leaf_ids.append(drw.id)

        categories = ["Fasteners", "Electronics", "Cables", "Tools", "Adapters"]
        batch: list[Item] = []
        for i in range(item_count):
            is_rare = i == item_count // 2
            cat = categories[i % len(categories)]
            name = f"UNIQUE_RARE_WIDGET_{i}" if is_rare else f"Synth {cat[:-1]} Part {i}"
            it = Item(
                name=name,
                description=f"Synthetic benchmark description for item {i} in {cat}",
                category=cat,
                tags=f"synth,{cat.lower()},common" if not is_rare else "rare,unique",
                quantity=(i % 20) + 1,
                unit="pcs",
                serial_or_part_number=f"PN-{i:06d}",
                item_photo=orig_url if i % 5 == 0 else None,
                location_id=leaf_ids[i % len(leaf_ids)],
                status="stored",
                last_seen_at=now,
                created_at=now,
                updated_at=now,
            )
            batch.append(it)
            if len(batch) >= 500:
                db.add_all(batch)
                db.flush()
                batch.clear()
        if batch:
            db.add_all(batch)
            db.flush()

        # Attach a PDF and audit log to item #1 for realism
        first_item = db.query(Item).order_by(Item.id.asc()).first()
        assert first_item is not None
        db.add(
            ItemAttachment(
                item_id=first_item.id,
                file_path=pdf_url,
                filename="bench_manual_0001.pdf",
                content_type="application/pdf",
                attachment_type="pdf",
                size_bytes=pdf_path.stat().st_size,
                created_at=now,
            )
        )
        db.add(
            AuditLog(
                item_id=first_item.id,
                location_id=first_item.location_id,
                action="created",
                notes="Synthetic benchmark seed",
                recorded_at=now,
            )
        )
        db.commit()
        loc_count = db.query(Location).count()
        first_id = first_item.id

    eng.dispose()
    return {
        "locations": loc_count,
        "items": item_count,
        "first_item_id": first_id,
        "sample_leaf_id": leaf_ids[0],
        "orig_url": orig_url,
        "thumb_url": thumb_url,
        "orig_disk_bytes": orig_path.stat().st_size,
        "thumb_disk_bytes": thumb_path.stat().st_size,
    }


def _benchmark_scale(item_count: int, samples: int, use_compact: bool) -> dict[str, Any]:
    tmp_root = Path(tempfile.mkdtemp(prefix=f"wims_bench_{item_count}_"))
    try:
        data_dir = tmp_root / "data"
        log_dir = tmp_root / "logs"
        upload_dir = data_dir / "uploads"
        data_dir.mkdir(parents=True, exist_ok=True)
        log_dir.mkdir(parents=True, exist_ok=True)
        db_path = data_dir / "bench.db"

        os.environ["DATA_DIR"] = str(data_dir)
        os.environ["LOG_DIR"] = str(log_dir)

        # Configure isolated settings and logging BEFORE any app migration or startup
        from fastapi.testclient import TestClient
        from sqlalchemy import create_engine, event
        from sqlalchemy.orm import sessionmaker

        from app.core import config as cfg_mod
        from app.core import database as db_mod
        from app.core import logging_config as log_mod
        import app.main as main_mod

        s = cfg_mod.settings
        s.DATA_DIR = data_dir
        s.UPLOAD_DIR = upload_dir
        s.ORIGINALS_DIR = upload_dir / "originals"
        s.THUMBNAILS_DIR = upload_dir / "thumbnails"
        s.ATTACHMENTS_DIR = upload_dir / "attachments"
        s.BACKUP_DIR = data_dir / "backups"
        s.CERTS_DIR = data_dir / "certs"
        s.LOG_DIR = log_dir
        s.DATABASE_URL = f"sqlite:///{db_path.as_posix()}"
        s.AUTO_BACKUP_ENABLED = False
        s.RATE_LIMIT_ENABLED = False
        s.WIMS_ACCESS_PIN = None
        s.ALLOWED_HOSTS = ["testserver"]
        log_mod.configure_logging()

        seed_info = _seed_synthetic_inventory(db_path, upload_dir, item_count)

        eng = create_engine(s.DATABASE_URL, connect_args={"check_same_thread": False})
        sql_counter = {"count": 0}

        @event.listens_for(eng, "before_cursor_execute")
        def _count_sql(conn, cursor, statement, parameters, context, executemany):
            sql_counter["count"] += 1

        local_session = sessionmaker(autocommit=False, autoflush=False, bind=eng)
        db_mod.engine = eng
        db_mod.SessionLocal = local_session
        main_mod.engine = eng

        t0 = time.perf_counter()
        app_cold = main_mod.create_app()
        with TestClient(app_cold) as client:
            client.get("/api/v1/health")
        cold_startup_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        t1 = time.perf_counter()
        app_warm = main_mod.create_app()
        with TestClient(app_warm) as client:
            client.get("/api/v1/health")
            warm_startup_ms = round((time.perf_counter() - t1) * 1000.0, 2)

            rss_idle_mb = _get_rss_mb()

            def _measure_get(path: str, n: int = samples) -> dict[str, Any]:
                times: list[float] = []
                raw_b = 0
                wire_b = 0
                gz_b = 0
                q_cnt = 0
                # Warmup
                client.get(path, headers={"Accept-Encoding": "gzip"})
                for idx in range(n):
                    sql_counter["count"] = 0
                    ts = time.perf_counter()
                    resp = client.get(path, headers={"Accept-Encoding": "gzip"})
                    elapsed = (time.perf_counter() - ts) * 1000.0
                    assert resp.status_code == 200, f"{path} -> {resp.status_code}"
                    times.append(elapsed)
                    if idx == 0:
                        raw_b = len(resp.content)
                        wire_b = int(resp.headers.get("content-length") or len(resp.content))
                        gz_b = len(gzip.compress(resp.content, compresslevel=6)) if "image/" not in resp.headers.get("content-type", "") else raw_b
                        q_cnt = sql_counter["count"]
                return _summarize(times, raw_bytes=raw_b, wire_bytes=wire_b, gzip_bytes=gz_b, sql_queries=q_cnt)

            tree_qs = "/api/v1/locations/tree?include_breadcrumbs=false" if use_compact else "/api/v1/locations/tree"
            page_qs = "/api/v1/items/page?limit=200&include_breadcrumbs=false" if use_compact else "/api/v1/items/page?limit=200"

            tree_res = _measure_get(tree_qs)
            page_res = _measure_get(page_qs)
            search_common = _measure_get("/api/v1/search?q=Part")
            search_rare = _measure_get("/api/v1/search?q=UNIQUE_RARE_WIDGET")
            search_miss = _measure_get("/api/v1/search?q=NO_SUCH_ITEM_ZZZ")
            orig_photo = _measure_get(seed_info["orig_url"])
            thumb_photo = _measure_get(seed_info["thumb_url"])

            # Measure initial inventory load (tree + all item pages)
            init_times: list[float] = []
            init_raw_bytes = 0
            init_requests = 0
            init_sql = 0
            for idx in range(min(5, samples)):
                sql_counter["count"] = 0
                raw_sum = 0
                reqs = 0
                ts = time.perf_counter()
                r_tree = client.get(tree_qs, headers={"Accept-Encoding": "gzip"})
                raw_sum += len(r_tree.content)
                reqs += 1
                cursor = None
                while True:
                    qs = f"{page_qs}&cursor={cursor}" if cursor else page_qs
                    r_pg = client.get(qs, headers={"Accept-Encoding": "gzip"})
                    raw_sum += len(r_pg.content)
                    reqs += 1
                    data = r_pg.json()
                    if not data.get("has_more") or not data.get("next_cursor"):
                        break
                    cursor = data["next_cursor"]
                init_times.append((time.perf_counter() - ts) * 1000.0)
                if idx == 0:
                    init_raw_bytes = raw_sum
                    init_requests = reqs
                    init_sql = sql_counter["count"]

            # Measure item create & edit
            create_times: list[float] = []
            edit_times: list[float] = []
            created_ids: list[int] = []
            for i in range(samples):
                sql_counter["count"] = 0
                ts = time.perf_counter()
                cr = client.post(
                    "/api/v1/items",
                    json={"name": f"Bench Create {i}", "location_id": seed_info["sample_leaf_id"], "quantity": 1},
                )
                create_times.append((time.perf_counter() - ts) * 1000.0)
                assert cr.status_code == 201
                cid = cr.json()["id"]
                created_ids.append(cid)
                ts2 = time.perf_counter()
                ed = client.patch(f"/api/v1/items/{cid}", json={"quantity": 2, "status_note": f"edited-{i}"})
                edit_times.append((time.perf_counter() - ts2) * 1000.0)
                assert ed.status_code == 200
            for cid in created_ids:
                client.delete(f"/api/v1/items/{cid}")

            rss_after_mb = _get_rss_mb()

        eng.dispose()
        return {
            "scale_items": item_count,
            "locations": seed_info["locations"],
            "compact_mode": use_compact,
            "cold_startup_ms": cold_startup_ms,
            "warm_startup_ms": warm_startup_ms,
            "rss_idle_mb": rss_idle_mb,
            "rss_after_mb": rss_after_mb,
            "initial_load": {
                **_summarize(init_times, raw_bytes=init_raw_bytes, sql_queries=init_sql),
                "http_requests": init_requests,
            },
            "locations_tree": tree_res,
            "items_page_200": page_res,
            "search_common": search_common,
            "search_rare": search_rare,
            "search_miss": search_miss,
            "item_create": _summarize(create_times),
            "item_edit": _summarize(edit_times),
            "original_photo": orig_photo,
            "thumbnail_photo": thumb_photo,
        }
    finally:
        # Cleanly close rotating file handlers before removing temp dir
        import logging
        from logging.handlers import RotatingFileHandler

        for name in ("wims", "wims.security"):
            lg = logging.getLogger(name)
            for h in list(lg.handlers):
                if isinstance(h, RotatingFileHandler):
                    lg.removeHandler(h)
                    h.close()
        shutil.rmtree(tmp_root, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Isolated WIMS benchmark suite")
    parser.add_argument("--output", required=True, help="Output JSON path")
    parser.add_argument("--scales", default="100,1000,10000", help="Comma-separated item counts")
    parser.add_argument("--samples", type=int, default=15, help="Sample count per workload")
    parser.add_argument("--compact", action="store_true", help="Benchmark include_breadcrumbs=false mode")
    args = parser.parse_args()

    scales = [int(x.strip()) for x in args.scales.split(",") if x.strip()]
    results = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "environment": {
            "os": platform.platform(),
            "python": sys.version.split()[0],
            "cpu_count": os.cpu_count(),
            "machine": platform.machine(),
            "processor": platform.processor(),
        },
        "compact_mode": args.compact,
        "scales": {},
    }
    with tempfile.TemporaryDirectory(prefix="wims_bench_env_") as boot_tmp:
        boot_path = Path(boot_tmp)
        (boot_path / "data").mkdir(parents=True, exist_ok=True)
        (boot_path / "logs").mkdir(parents=True, exist_ok=True)
        os.environ["DATA_DIR"] = str(boot_path / "data")
        os.environ["LOG_DIR"] = str(boot_path / "logs")
        for n in scales:
            print(f"Benchmarking {n} items (samples={args.samples}, compact={args.compact})...", flush=True)
            results["scales"][str(n)] = _benchmark_scale(n, args.samples, args.compact)

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote benchmark report to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
