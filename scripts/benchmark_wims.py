"""Repeatable isolated performance benchmark suite for WIMS (100 / 1,000 / 10,000 items).

Uses app.core.isolation.prepare_isolated_environment() BEFORE importing any app module
that initializes config, database, or logging. Measures exact wire bytes (via ASGI
wrapper), decoded payload bytes, SQL query count/time per workload, and Windows/POSIX RSS.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import random
import statistics
import sys
import time
from typing import Any, Callable, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core.isolation import prepare_isolated_environment  # noqa: E402


def get_process_rss_mb() -> Optional[float]:
    """Return current process resident set size in MiB, or None if unavailable."""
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

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetCurrentProcess.argtypes = []
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE

            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            psapi.GetProcessMemoryInfo.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(_PROCESS_MEMORY_COUNTERS),
                wintypes.DWORD,
            ]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL

            counters = _PROCESS_MEMORY_COUNTERS()
            counters.cb = ctypes.sizeof(counters)
            handle = kernel32.GetCurrentProcess()
            ok = psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
            if ok:
                return round(counters.WorkingSetSize / (1024.0 * 1024.0), 2)
            return None
        import resource

        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # macOS reports bytes, Linux reports KiB
        divisor = (1024.0 * 1024.0) if sys.platform == "darwin" else 1024.0
        return round(rss / divisor, 2)
    except Exception:
        return None


class _WireByteCounterMiddleware:
    """ASGI wrapper recording exact transmitted HTTP response body bytes (post-gzip)."""

    def __init__(self, app: Any, counter: dict[str, int]) -> None:
        self.app = app
        self.counter = counter

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def _send_wrapper(message: Any) -> None:
            if message["type"] == "http.response.body":
                body = message.get("body") or b""
                self.counter["wire_bytes"] += len(body)
            await send(message)

        await self.app(scope, receive, _send_wrapper)


def _percentile(samples: list[float], pct: float) -> Optional[float]:
    if not samples:
        return None
    ordered = sorted(samples)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


def _summarize(
    samples: list[float],
    *,
    raw_bytes: Optional[int] = None,
    wire_bytes: Optional[int] = None,
    sql_queries: Optional[int] = None,
    sql_ms: Optional[float] = None,
    http_requests: Optional[int] = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "samples": len(samples),
        "p50_ms": round(statistics.median(samples), 2) if samples else None,
        "p95_ms": _percentile(samples, 95.0) if len(samples) >= 20 else None,
        "min_ms": round(min(samples), 2) if samples else None,
        "max_ms": round(max(samples), 2) if samples else None,
        "raw_bytes": raw_bytes,
        "wire_bytes": wire_bytes,
        "sql_queries": sql_queries,
        "sql_ms": round(sql_ms, 2) if sql_ms is not None else None,
    }
    if http_requests is not None:
        out["http_requests"] = http_requests
    return out


def _seed_synthetic_inventory(
    db_path: Path,
    upload_dir: Path,
    item_count: int,
    seed: int = 42,
) -> dict[str, Any]:
    from PIL import Image
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.db.migrations import run_migrations
    from app.models.audit import AuditLog
    from app.models.item import Item, ItemAttachment
    from app.models.location import Location, LocationPhoto

    rng = random.Random(seed)  # noqa: S311 — deterministic synthetic dataset RNG
    originals_dir = upload_dir / "originals"
    thumbs_dir = upload_dir / "thumbnails"
    att_dir = upload_dir / "attachments"
    for d in (originals_dir, thumbs_dir, att_dir):
        d.mkdir(parents=True, exist_ok=True)

    # Create 3 distinct deterministic synthetic photos + thumbnails + 1 PDF attachment
    photo_pairs: list[tuple[str, str]] = []
    for idx, base_color in enumerate(((42, 98, 165), (165, 78, 42), (48, 148, 96)), start=1):
        stem = f"bench_sample_{idx:04d}"
        orig_path = originals_dir / f"{stem}.jpg"
        thumb_path = thumbs_dir / f"{stem}_thumb.webp"
        img = Image.new("RGB", (1200, 900), color=base_color)
        px = img.load()
        assert px is not None
        for y in range(0, 900, 6):
            for x in range(0, 1200, 6):
                px[x, y] = (
                    (x * 7 + y * 3 + idx * 31) % 256,
                    (x * 5 + y * 11 + idx * 17) % 256,
                    (x * 13 + y + idx * 23) % 256,
                )
        img.save(orig_path, format="JPEG", quality=85)
        t_img = img.copy()
        t_img.thumbnail((400, 400))
        t_img.save(thumb_path, format="WEBP", quality=80)
        photo_pairs.append((f"/uploads/originals/{stem}.jpg", f"/uploads/thumbnails/{stem}_thumb.webp"))

    pdf_path = att_dir / "bench_manual_0001.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n")
    pdf_url = "/uploads/attachments/bench_manual_0001.pdf"

    eng = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False})
    run_migrations(eng)

    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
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
                orig_u, thumb_u = photo_pairs[(r + u) % len(photo_pairs)]
                unit = Location(
                    name=f"Rack {r + 1}-{u + 1}",
                    location_type="container",
                    parent_id=room.id,
                    grid_rows=max(1, drawers_per_unit // 5),
                    grid_cols=min(5, drawers_per_unit),
                    container_photo=orig_u,
                )
                db.add(unit)
                db.flush()
                db.add(
                    LocationPhoto(
                        location_id=unit.id,
                        photo_path=orig_u,
                        thumbnail_path=thumb_u,
                        photo_type="container",
                        created_at=now,
                    )
                )
                for d in range(drawers_per_unit):
                    orig_d, thumb_d = photo_pairs[d % len(photo_pairs)]
                    drw = Location(
                        name=f"Drawer {d + 1}",
                        label=f"D{d + 1}",
                        location_type="drawer",
                        parent_id=unit.id,
                        grid_row=(d // 5) + 1,
                        grid_col=(d % 5) + 1,
                        grid_row_span=1,
                        grid_col_span=1,
                        container_photo=orig_d if d % 4 == 0 else None,
                    )
                    db.add(drw)
                    db.flush()
                    if d % 4 == 0:
                        db.add(
                            LocationPhoto(
                                location_id=drw.id,
                                photo_path=orig_d,
                                thumbnail_path=thumb_d,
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
            orig_i, _ = photo_pairs[i % len(photo_pairs)]
            if is_rare:
                name = f"UNIQUE_RARE_WIDGET_{i}"
                part_no = f"PN-{i:06d}"
            elif i == 1:
                name = "ESP32-S3 DevKitC-1"
                part_no = "ESP32-S3-WROOM"
            elif i == 2:
                name = "TP4056 LiPo charger module"
                part_no = "TP4056-C"
            else:
                name = f"Synth {cat[:-1]} Part {i}"
                part_no = f"PN-{i:06d}"
            it = Item(
                name=name,
                description=f"Synthetic benchmark description for item {i} in {cat}",
                category=cat,
                tags=f"synth,{cat.lower()},common" if not is_rare else "rare,unique",
                quantity=rng.randint(1, 20),
                unit="pcs",
                serial_or_part_number=part_no,
                item_photo=orig_i if i % 5 == 0 else None,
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

    eng.dispose()
    return {
        "locations": loc_count,
        "items": item_count,
        "leaf_ids": leaf_ids,
        "orig_url": photo_pairs[0][0],
        "thumb_url": photo_pairs[0][1],
    }


def _benchmark_scale(
    item_count: int,
    samples: int,
    warmup: int,
    use_compact: bool,
    *,
    init_samples: Optional[int] = None,
    seed: int = 42,
) -> dict[str, Any]:
    iso = prepare_isolated_environment(prefix=f"wims_bench_{item_count}_")
    try:
        from fastapi.testclient import TestClient
        from sqlalchemy import create_engine, event
        from sqlalchemy.orm import sessionmaker

        from app.core import config as cfg_mod
        from app.core import database as db_mod
        from app.core import logging_config as log_mod
        import app.main as main_mod

        s = cfg_mod.settings
        s.DATA_DIR = iso.data_dir
        s.UPLOAD_DIR = iso.upload_dir
        s.ORIGINALS_DIR = iso.originals_dir
        s.THUMBNAILS_DIR = iso.thumbnails_dir
        s.ATTACHMENTS_DIR = iso.attachments_dir
        s.BACKUP_DIR = iso.backup_dir
        s.CERTS_DIR = iso.certs_dir
        s.LOG_DIR = iso.log_dir
        s.DATABASE_URL = iso.database_url
        s.AUTO_BACKUP_ENABLED = False
        s.RATE_LIMIT_ENABLED = False
        s.WIMS_ACCESS_PIN = None
        s.ALLOWED_HOSTS = ["testserver"]
        log_mod.configure_logging()

        db_path = iso.data_dir / "inventory.db"
        seed_info = _seed_synthetic_inventory(db_path, iso.upload_dir, item_count, seed=seed)

        eng = create_engine(s.DATABASE_URL, connect_args={"check_same_thread": False})
        sql_stats = {"count": 0, "ms": 0.0}
        wire_counter = {"wire_bytes": 0}

        @event.listens_for(eng, "before_cursor_execute")
        def _before_sql(conn, cursor, statement, parameters, context, executemany):
            sql_stats["count"] += 1
            if context is not None:
                context._wims_sql_t0 = time.perf_counter()

        @event.listens_for(eng, "after_cursor_execute")
        def _after_sql(conn, cursor, statement, parameters, context, executemany):
            t_start = getattr(context, "_wims_sql_t0", None) if context is not None else None
            if t_start is not None:
                sql_stats["ms"] += (time.perf_counter() - t_start) * 1000.0

        local_session = sessionmaker(autocommit=False, autoflush=False, bind=eng)
        db_mod.engine = eng
        db_mod.SessionLocal = local_session
        main_mod.engine = eng

        t0 = time.perf_counter()
        raw_cold_app = main_mod.create_app()
        cold_app = _WireByteCounterMiddleware(raw_cold_app, wire_counter)
        with TestClient(cold_app) as c0:
            r0 = c0.get("/api/v1/health")
            assert r0.status_code == 200
        cold_startup_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        t1 = time.perf_counter()
        raw_warm_app = main_mod.create_app()
        warm_app = _WireByteCounterMiddleware(raw_warm_app, wire_counter)
        with TestClient(warm_app) as client:
            r1 = client.get("/api/v1/health")
            assert r1.status_code == 200
            warm_startup_ms = round((time.perf_counter() - t1) * 1000.0, 2)
            rss_idle_mb = get_process_rss_mb()

            gzip_headers = {"Accept-Encoding": "gzip"}
            ib_qs = "include_breadcrumbs=false" if use_compact else "include_breadcrumbs=true"

            def _measure(fn: Callable[[], tuple[int, int]], *, n: int, w: int) -> dict[str, Any]:
                for _ in range(w):
                    fn()
                times: list[float] = []
                raw_vals: list[int] = []
                wire_vals: list[int] = []
                sql_counts: list[int] = []
                sql_ms_vals: list[float] = []
                req_vals: list[int] = []
                for _ in range(n):
                    sql_stats["count"] = 0
                    sql_stats["ms"] = 0.0
                    wire_counter["wire_bytes"] = 0
                    ts = time.perf_counter()
                    raw_b, reqs = fn()
                    times.append((time.perf_counter() - ts) * 1000.0)
                    raw_vals.append(raw_b)
                    wire_vals.append(wire_counter["wire_bytes"])
                    sql_counts.append(sql_stats["count"])
                    sql_ms_vals.append(sql_stats["ms"])
                    req_vals.append(reqs)
                med_reqs = int(statistics.median(req_vals)) if req_vals else 0
                return _summarize(
                    times,
                    raw_bytes=int(statistics.median(raw_vals)) if raw_vals else None,
                    wire_bytes=int(statistics.median(wire_vals)) if wire_vals else None,
                    sql_queries=int(statistics.median(sql_counts)) if sql_counts else None,
                    sql_ms=statistics.median(sql_ms_vals) if sql_ms_vals else None,
                    http_requests=med_reqs if med_reqs != 1 else None,
                )

            def _initial_load() -> tuple[int, int]:
                total_raw = 0
                reqs = 0
                tr = client.get(f"/api/v1/locations/tree?{ib_qs}", headers=gzip_headers)
                assert tr.status_code == 200
                total_raw += len(tr.content)
                reqs += 1
                cursor: Optional[str] = None
                for _ in range(200):
                    url = f"/api/v1/items/page?limit=200&{ib_qs}"
                    if cursor:
                        url += f"&cursor={cursor}"
                    pg = client.get(url, headers=gzip_headers)
                    assert pg.status_code == 200
                    total_raw += len(pg.content)
                    reqs += 1
                    data = pg.json()
                    if not data.get("has_more") or not data.get("next_cursor"):
                        break
                    cursor = data["next_cursor"]
                return total_raw, reqs

            def _get_json(url: str) -> Callable[[], tuple[int, int]]:
                def _call() -> tuple[int, int]:
                    resp = client.get(url, headers=gzip_headers)
                    assert resp.status_code == 200
                    return len(resp.content), 1

                return _call

            def _scoped_initial_load() -> tuple[int, int]:
                total_raw = 0
                tr = client.get(f"/api/v1/locations/tree?{ib_qs}", headers=gzip_headers)
                assert tr.status_code == 200
                total_raw += len(tr.content)
                sm = client.get("/api/v1/items/summary", headers=gzip_headers)
                assert sm.status_code == 200
                total_raw += len(sm.content)
                return total_raw, 2

            def _deep_catalog_page() -> tuple[int, int]:
                # Fetch page 1, jump 3 pages deep via cursor
                cursor: Optional[str] = None
                total_raw = 0
                reqs = 0
                for _ in range(4):
                    url = "/api/v1/items/page?limit=50&sort=name_asc&include_breadcrumbs=false&include_total=false"
                    if cursor:
                        url += f"&cursor={cursor}"
                    pg = client.get(url, headers=gzip_headers)
                    assert pg.status_code == 200
                    total_raw += len(pg.content)
                    reqs += 1
                    data = pg.json()
                    cursor = data.get("next_cursor")
                    if not cursor:
                        break
                return total_raw, reqs

            n_init = init_samples if init_samples is not None else (5 if item_count >= 10000 else min(15, samples))
            init_res = _measure(_initial_load, n=n_init, w=1)
            scoped_init_res = _measure(_scoped_initial_load, n=samples, w=warmup)
            tree_res = _measure(_get_json(f"/api/v1/locations/tree?{ib_qs}"), n=samples, w=warmup)
            summary_res = _measure(_get_json("/api/v1/items/summary"), n=samples, w=warmup)
            page_res = _measure(_get_json(f"/api/v1/items/page?limit=200&{ib_qs}"), n=samples, w=warmup)
            catalog_50_res = _measure(_get_json("/api/v1/items/page?limit=50&sort=name_asc&include_breadcrumbs=false"), n=samples, w=warmup)
            deep_page_res = _measure(_deep_catalog_page, n=min(20, samples), w=2)
            search_common = _measure(_get_json("/api/v1/search?q=Part"), n=samples, w=warmup)
            search_rare = _measure(_get_json("/api/v1/search?q=UNIQUE_RARE_WIDGET"), n=samples, w=warmup)
            search_miss = _measure(_get_json("/api/v1/search?q=ZZZ_NO_MATCH_999"), n=samples, w=warmup)
            search_component = _measure(_get_json("/api/v1/search?q=ESP32-S3"), n=samples, w=warmup)
            search_partial = _measure(_get_json("/api/v1/search?q=4056"), n=samples, w=warmup)
            search_barcode = _measure(_get_json("/api/v1/search?q=PN-000005"), n=samples, w=warmup)
            catalog_search_common = _measure(_get_json("/api/v1/items/page?limit=50&sort=name_asc&include_breadcrumbs=false&q=Part"), n=samples, w=warmup)
            catalog_search_rare = _measure(_get_json("/api/v1/items/page?limit=50&sort=name_asc&include_breadcrumbs=false&q=UNIQUE_RARE_WIDGET"), n=samples, w=warmup)
            catalog_search_miss = _measure(_get_json("/api/v1/items/page?limit=50&sort=name_asc&include_breadcrumbs=false&q=ZZZ_NO_MATCH_999"), n=samples, w=warmup)
            catalog_search_partial = _measure(_get_json("/api/v1/items/page?limit=50&sort=name_asc&include_breadcrumbs=false&q=4056"), n=samples, w=warmup)
            catalog_search_mixed = _measure(_get_json("/api/v1/items/page?limit=50&sort=name_asc&include_breadcrumbs=false&q=Part%204056"), n=samples, w=warmup)
            orig_photo = _measure(_get_json(seed_info["orig_url"]), n=samples, w=warmup)
            thumb_photo = _measure(_get_json(seed_info["thumb_url"]), n=samples, w=warmup)

            # Write workloads (create, edit, move) with accurate SQL + wire counting
            leaf_a = seed_info["leaf_ids"][0]
            leaf_b = seed_info["leaf_ids"][-1]
            create_times: list[float] = []
            edit_times: list[float] = []
            move_times: list[float] = []
            create_sql: list[int] = []
            edit_sql: list[int] = []
            move_sql: list[int] = []
            create_sql_ms: list[float] = []
            edit_sql_ms: list[float] = []
            move_sql_ms: list[float] = []
            create_wire = 0
            edit_wire = 0
            move_wire = 0
            create_raw = 0
            edit_raw = 0
            move_raw = 0
            created_ids: list[int] = []

            for i in range(samples):
                sql_stats["count"] = 0
                sql_stats["ms"] = 0.0
                wire_counter["wire_bytes"] = 0
                tc = time.perf_counter()
                cr = client.post(
                    "/api/v1/items",
                    json={"name": f"BenchTemp {i}", "location_id": leaf_a, "quantity": 1},
                    headers=gzip_headers,
                )
                create_times.append((time.perf_counter() - tc) * 1000.0)
                assert cr.status_code == 201
                create_sql.append(sql_stats["count"])
                create_sql_ms.append(sql_stats["ms"])
                create_raw = len(cr.content)
                create_wire = wire_counter["wire_bytes"]
                cid = cr.json()["id"]
                created_ids.append(cid)

                sql_stats["count"] = 0
                sql_stats["ms"] = 0.0
                wire_counter["wire_bytes"] = 0
                te = time.perf_counter()
                ed = client.patch(
                    f"/api/v1/items/{cid}",
                    json={"quantity": 2, "status_note": f"edited-{i}"},
                    headers=gzip_headers,
                )
                edit_times.append((time.perf_counter() - te) * 1000.0)
                assert ed.status_code == 200
                edit_sql.append(sql_stats["count"])
                edit_sql_ms.append(sql_stats["ms"])
                edit_raw = len(ed.content)
                edit_wire = wire_counter["wire_bytes"]

                sql_stats["count"] = 0
                sql_stats["ms"] = 0.0
                wire_counter["wire_bytes"] = 0
                tm = time.perf_counter()
                mv = client.patch(
                    f"/api/v1/items/{cid}",
                    json={"location_id": leaf_b},
                    headers=gzip_headers,
                )
                move_times.append((time.perf_counter() - tm) * 1000.0)
                assert mv.status_code == 200
                move_sql.append(sql_stats["count"])
                move_sql_ms.append(sql_stats["ms"])
                move_raw = len(mv.content)
                move_wire = wire_counter["wire_bytes"]

            for cid in created_ids:
                client.delete(f"/api/v1/items/{cid}")

            rss_after_mb = get_process_rss_mb()

        eng.dispose()
        return {
            "scale_items": item_count,
            "locations": seed_info["locations"],
            "compact_mode": use_compact,
            "cold_startup_ms": cold_startup_ms,
            "warm_startup_ms": warm_startup_ms,
            "rss_idle_mb": rss_idle_mb,
            "rss_after_mb": rss_after_mb,
            "initial_load": init_res,
            "scoped_initial_load": scoped_init_res,
            "locations_tree": tree_res,
            "items_summary": summary_res,
            "items_page_200": page_res,
            "catalog_page_50": catalog_50_res,
            "deep_catalog_page_4x50": deep_page_res,
            "search_common": search_common,
            "search_rare": search_rare,
            "search_miss": search_miss,
            "search_component": search_component,
            "search_partial": search_partial,
            "search_barcode": search_barcode,
            "catalog_search_common": catalog_search_common,
            "catalog_search_rare": catalog_search_rare,
            "catalog_search_miss": catalog_search_miss,
            "catalog_search_partial": catalog_search_partial,
            "catalog_search_mixed": catalog_search_mixed,
            "item_create": _summarize(
                create_times,
                raw_bytes=create_raw,
                wire_bytes=create_wire,
                sql_queries=int(statistics.median(create_sql)) if create_sql else None,
                sql_ms=statistics.median(create_sql_ms) if create_sql_ms else None,
            ),
            "item_edit": _summarize(
                edit_times,
                raw_bytes=edit_raw,
                wire_bytes=edit_wire,
                sql_queries=int(statistics.median(edit_sql)) if edit_sql else None,
                sql_ms=statistics.median(edit_sql_ms) if edit_sql_ms else None,
            ),
            "item_move": _summarize(
                move_times,
                raw_bytes=move_raw,
                wire_bytes=move_wire,
                sql_queries=int(statistics.median(move_sql)) if move_sql else None,
                sql_ms=statistics.median(move_sql_ms) if move_sql_ms else None,
            ),
            "original_photo": orig_photo,
            "thumbnail_photo": thumb_photo,
        }
    finally:
        import logging
        from logging.handlers import RotatingFileHandler

        for name in ("wims", "wims.security"):
            lg = logging.getLogger(name)
            for h in list(lg.handlers):
                if isinstance(h, RotatingFileHandler):
                    lg.removeHandler(h)
                    h.close()
        iso.cleanup()


def main() -> int:
    parser = argparse.ArgumentParser(description="Isolated WIMS benchmark suite")
    parser.add_argument("--output", required=True, help="Output JSON path")
    parser.add_argument("--scales", default="100,1000,10000", help="Comma-separated item counts")
    parser.add_argument("--samples", type=int, default=50, help="Measured repetitions for steady-state ops")
    parser.add_argument("--warmup", type=int, default=5, help="Warm-up repetitions before measuring")
    parser.add_argument("--init-samples", type=int, default=None, help="Override repetitions for initial_load")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed")
    parser.add_argument("--compact", action="store_true", help="Benchmark include_breadcrumbs=false mode")
    args = parser.parse_args()

    scales = [int(x.strip()) for x in args.scales.split(",") if x.strip()]
    results = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "methodology": {
            "seed": args.seed,
            "steady_state_samples": args.samples,
            "warmup_samples": args.warmup,
            "initial_load_samples_10k": args.init_samples or 5,
            "wire_bytes_source": "ASGI http.response.body post-gzip counter",
            "rss_source": "Win32 GetProcessMemoryInfo" if sys.platform == "win32" else "resource.getrusage",
            "sql_ms_scope": "cursor execute() only; excludes fetchall/ORM/commit",
            "frontend_uses_compact_mode": True,
        },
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
    for n in scales:
        print(
            f"Benchmarking {n} items (samples={args.samples}, warmup={args.warmup}, compact={args.compact})...",
            flush=True,
        )
        results["scales"][str(n)] = _benchmark_scale(
            n,
            args.samples,
            args.warmup,
            args.compact,
            init_samples=args.init_samples,
            seed=args.seed,
        )

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote benchmark report to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
