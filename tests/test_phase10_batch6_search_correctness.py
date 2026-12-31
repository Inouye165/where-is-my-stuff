"""Phase 10 Batch 6 deterministic search correctness oracle tests (PERF-03)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Set

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.item import Item
from app.models.location import Location


REQUIRED_COMPONENTS = [
    ("ESP32-S3 DevKit", "ESP32-S3-WROOM-1", "Microcontrollers", "wifi,ble,mcu", "Dual core MCU board"),
    ("10k resistor", "RC0805-10K", "Resistors", "smd,1/4w,pullup", "10k ohm precision resistor pack"),
    ("220 ohm resistor", "CFR25-220R", "Resistors", "led,through-hole", "220 ohm carbon film"),
    ("M3 screw assortment", "DIN912-M3", "Fasteners", "hex,stainless,metric", "M3x6 to M3x20 socket cap"),
    ("USB-C cable braided", "USBC-PD-100W", "Cables", "charging,data,pd", "2 meter USB-C power cable"),
    ("Raspberry Pi 5", "RPI5-8GB", "SBC", "linux,arm,gpio", "Single board computer 8GB RAM"),
    ("1N4007 diode", "1N4007-DO41", "Diodes", "rectifier,1000v,1a", "General purpose rectifier diode"),
    ("2.2k pullup resistor", "MFR-2K2", "Resistors", "i2c,metal-film", "2.2k ohm 1% resistor"),
    ("100uF capacitor", "EEU-FR1E101", "Capacitors", "electrolytic,25v", "100uF low ESR electrolytic"),
    ("LiPo Charger Module", "TP4056-USB", "Power", "battery,charging", "5V 1A lithium charger board"),
]


def _oracle_matches(item_tuple: tuple[str, str, str, str, str], loc_name: str, query: str) -> bool:
    q = query.strip().lower()
    haystack = " ".join(item_tuple + (loc_name,)).lower()
    return q in haystack


def test_perf03_deterministic_oracle_beyond_2000_noise(client: TestClient, db_session: Session):
    now = datetime.now(timezone.utc)
    parent = Location(name="Electronics Zone", location_type="room", created_at=now, updated_at=now)
    child = Location(name="Parts Tower", location_type="container", parent=parent, created_at=now, updated_at=now)
    leaf = Location(name="Drawer Alpha", location_type="drawer", parent=child, created_at=now, updated_at=now)
    db_session.add_all([parent, child, leaf])
    db_session.flush()

    oracle_rows: list[tuple[int, tuple[str, str, str, str, str], str]] = []
    # Insert required components OLDER than 2,200 noise rows so candidate-limit truncation would hide them.
    for idx, (name, part, cat, tags, desc) in enumerate(REQUIRED_COMPONENTS):
        ts = now - timedelta(days=30, seconds=idx)
        it = Item(
            name=name,
            serial_or_part_number=part,
            category=cat,
            tags=tags,
            description=desc,
            location_id=leaf.id,
            status="stored",
            quantity=5,
            last_seen_at=ts,
            created_at=ts,
            updated_at=ts,
        )
        db_session.add(it)
        db_session.flush()
        oracle_rows.append((it.id, (name, part, cat, tags, desc), "Electronics Zone Parts Tower Drawer Alpha"))

    # Add 2,200 newer "Widget" noise items so saturated mixed queries stress both FTS5 and trigram paths.
    noise_batch = []
    for i in range(2200):
        ts = now - timedelta(seconds=i)
        noise_batch.append(
            Item(
                name=f"Widget Generic #{i:04d}",
                serial_or_part_number=f"WGT-{i:04d}",
                category="Misc",
                tags="generic,bulk",
                description="Filler inventory record for saturation testing",
                location_id=None,
                status="stored",
                quantity=1,
                last_seen_at=ts,
                created_at=ts,
                updated_at=ts,
            )
        )
    db_session.add_all(noise_batch)
    db_session.flush()
    db_session.commit()

    # Exact, partial, mid-token, and component queries must match oracle in BOTH Global and Catalog search.
    queries = [
        "ESP32-S3",
        "10k resistor",
        "220 ohm",
        "M3 screw",
        "USB-C",
        "Raspberry Pi",
        "1N4007",
        "2.2k",
        "100uF",
        "4056",       # mid-token inside TP4056-USB
        "FR1E",       # mid-token inside EEU-FR1E101
        "RC0805",     # prefix/part number
        "DIN912",     # exact part prefix
    ]
    for q in queries:
        expected_ids: Set[int] = {
            item_id for item_id, tup, loc_txt in oracle_rows if _oracle_matches(tup, loc_txt, q)
        }
        assert expected_ids, f"Oracle should match at least one item for {q!r}"

        g_res = client.get("/api/v1/search", params={"q": q, "limit": 50}).json()
        g_ids = {it["id"] for it in g_res["items"]}
        assert expected_ids.issubset(g_ids), f"Global search missed {expected_ids - g_ids} for {q!r}"

        c_res = client.get("/api/v1/items/page", params={"q": q, "limit": 100}).json()
        c_ids = {it["id"] for it in c_res["items"]}
        assert expected_ids.issubset(c_ids), f"Catalog search missed {expected_ids - c_ids} for {q!r}"

    # Mixed saturated query: "Widget 4056" -> "Widget" saturates 2,200 rows, but "TP4056-USB" must NOT disappear!
    charger_id = next(item_id for item_id, tup, _ in oracle_rows if "TP4056" in tup[1])
    mixed_g = client.get("/api/v1/search", params={"q": "Widget 4056", "limit": 200}).json()
    assert charger_id in {it["id"] for it in mixed_g["items"]}
    mixed_c = client.get("/api/v1/items/page", params={"q": "Widget 4056", "limit": 200}).json()
    assert mixed_c["total"] == 2201, f"Expected 2200 Widgets + TP4056-USB, got total={mixed_c['total']}"
    mixed_c_oldest = client.get(
        "/api/v1/items/page", params={"q": "Widget 4056", "sort": "last_seen_asc", "limit": 50}
    ).json()
    assert charger_id in {it["id"] for it in mixed_c_oldest["items"]}

    # Location descendant search returns items inside Drawer Alpha even under 2,200 noise rows
    loc_g = client.get("/api/v1/search", params={"q": "Electronics Zone", "limit": 50}).json()
    assert charger_id in {it["id"] for it in loc_g["items"]}

    # Deleted exclusion & restored inclusion in BOTH FTS5 and trigram mid-token search
    assert client.delete(f"/api/v1/items/{charger_id}").status_code == 204
    assert charger_id not in {it["id"] for it in client.get("/api/v1/search", params={"q": "4056"}).json()["items"]}
    assert charger_id not in {it["id"] for it in client.get("/api/v1/items/page", params={"q": "4056"}).json()["items"]}

    assert client.post(f"/api/v1/items/{charger_id}/restore").status_code == 200
    assert charger_id in {it["id"] for it in client.get("/api/v1/search", params={"q": "4056"}).json()["items"]}
    assert charger_id in {it["id"] for it in client.get("/api/v1/items/page", params={"q": "4056"}).json()["items"]}


def test_perf03_reviewer_b_midtoken_shorttoken_and_location_saturation(client: TestClient, db_session: Session):
    now = datetime.now(timezone.utc)
    # 1. Exact/prefix + mid-token collision items
    usb_c = Item(name="USB-C Cable", serial_or_part_number="USBC-1", status="stored", quantity=1, last_seen_at=now, created_at=now, updated_at=now)
    charger = Item(name="LiPo Charger", serial_or_part_number="TP4056-USB", status="stored", quantity=1, last_seen_at=now - timedelta(days=2), created_at=now, updated_at=now)
    header_4056 = Item(name="4056 header", serial_or_part_number="HDR-1", status="stored", quantity=1, last_seen_at=now, created_at=now, updated_at=now)
    trimpot_2k = Item(name="2k trimpot", serial_or_part_number="TRM-1", status="stored", quantity=1, last_seen_at=now, created_at=now, updated_at=now)
    pullup_2k2 = Item(name="Pullup resistor", serial_or_part_number="R2K2-SMD", status="stored", quantity=1, last_seen_at=now - timedelta(days=2), created_at=now, updated_at=now)

    # 2. Location saturation: >400 items inside "Power Closet" vs 1 item inside "Power Supply Bench"
    loc_closet = Location(name="Power Closet", location_type="room", created_at=now, updated_at=now)
    loc_bench = Location(name="Power Supply Bench", location_type="room", created_at=now, updated_at=now)
    db_session.add_all([usb_c, charger, header_4056, trimpot_2k, pullup_2k2, loc_closet, loc_bench])
    db_session.flush()

    bench_item = Item(
        name="Bench PSU",
        serial_or_part_number="KORAD-KA3005",
        location_id=loc_bench.id,
        status="stored",
        quantity=1,
        last_seen_at=now - timedelta(days=10),
        created_at=now - timedelta(days=10),
        updated_at=now - timedelta(days=10),
    )
    closet_items = [
        Item(
            name=f"Cord {i:03d}",
            location_id=loc_closet.id,
            status="stored",
            quantity=1,
            last_seen_at=now - timedelta(seconds=i),
            created_at=now - timedelta(seconds=i),
            updated_at=now - timedelta(seconds=i),
        )
        for i in range(420)
    ]
    db_session.add_all([bench_item, *closet_items])
    db_session.commit()

    # "usb" must return BOTH prefix hit USB-C Cable AND mid-token hit TP4056-USB
    usb_g = {it["id"] for it in client.get("/api/v1/search", params={"q": "usb", "limit": 50}).json()["items"]}
    assert {usb_c.id, charger.id}.issubset(usb_g)
    usb_c_pg = {it["id"] for it in client.get("/api/v1/items/page", params={"q": "usb", "limit": 50}).json()["items"]}
    assert {usb_c.id, charger.id}.issubset(usb_c_pg)

    # "4056" with prefix hit "4056 header" must still include mid-token TP4056-USB
    ids_4056 = {it["id"] for it in client.get("/api/v1/search", params={"q": "4056", "limit": 50}).json()["items"]}
    assert {header_4056.id, charger.id}.issubset(ids_4056)

    # "<3-char" token "2k" with prefix hit "2k trimpot" must still include mid-token R2K2-SMD
    ids_2k = {it["id"] for it in client.get("/api/v1/search", params={"q": "2k", "limit": 50}).json()["items"]}
    assert {trimpot_2k.id, pullup_2k2.id}.issubset(ids_2k)
    ids_2k_pg = {it["id"] for it in client.get("/api/v1/items/page", params={"q": "2k", "limit": 50}).json()["items"]}
    assert {trimpot_2k.id, pullup_2k2.id}.issubset(ids_2k_pg)

    # Location saturation: "Power" must still return "Power Supply Bench" item even with 420 "Power Closet" items
    power_g = {it["id"] for it in client.get("/api/v1/search", params={"q": "Power", "limit": 200}).json()["items"]}
    assert bench_item.id in power_g
