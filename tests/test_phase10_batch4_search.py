"""Phase 10 Batch 4 PERF-03: SQLite FTS5 hybrid search, compatibility, triggers & recovery."""
from __future__ import annotations

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.db.backup import BackupService
from app.db.migrations import LATEST_SCHEMA_VERSION, rebuild_search_index, run_migrations
from app.models.item import Item
from app.models.location import Location


def _seed_components(client):
    room = client.post("/api/v1/locations", json={"name": "Electronics Bench", "location_type": "room"}).json()
    box = client.post(
        "/api/v1/locations",
        json={"name": "Drawer A1", "location_type": "drawer", "parent_id": room["id"]},
    ).json()
    entries = [
        {"name": "ESP32-S3 DevKitC-1", "serial_or_part_number": "ESP32-S3-WROOM", "category": "Microcontrollers", "tags": "wifi,ble,mcu"},
        {"name": "10k resistor pack", "category": "Resistors", "tags": "1/4W,10k,ohm"},
        {"name": "220 ohm LED resistor", "category": "Resistors", "tags": "220ohm,dip"},
        {"name": "M3 screw assortment", "category": "Fasteners", "tags": "metric,hex,ss"},
        {"name": "USB-C braided cable", "category": "Cables", "tags": "pd,100w,usb-c"},
        {"name": "Raspberry Pi 5 8GB", "category": "Computers", "tags": "sbc,rpi5"},
        {"name": "1N4007 rectifier diode", "category": "Diodes", "tags": "1000v,1a"},
        {"name": "2.2k pull-up resistor", "category": "Resistors", "tags": "2.2k,0805"},
        {"name": "100uF electrolytic capacitor", "category": "Capacitors", "tags": "25v,cap"},
        {"name": "TP4056 LiPo charger module", "serial_or_part_number": "TP4056-C", "category": "Power", "tags": "li-ion,usb-c"},
        {"name": "日本語ドライバーセット", "category": "Tools", "tags": "unicode,ドライバー"},
    ]
    created = []
    for e in entries:
        r = client.post("/api/v1/items", json={**e, "location_id": box["id"], "quantity": 1})
        assert r.status_code == 201
        created.append(r.json())
    return room, box, created


def test_perf03_representative_inventory_and_substring_searches(client):
    _seed_components(client)
    cases = [
        ("ESP32-S3", "ESP32-S3 DevKitC-1"),
        ("10k resistor", "10k resistor pack"),
        ("220 ohm", "220 ohm LED resistor"),
        ("M3 screw", "M3 screw assortment"),
        ("USB-C", "USB-C braided cable"),
        ("Raspberry Pi", "Raspberry Pi 5 8GB"),
        ("1N4007", "1N4007 rectifier diode"),
        ("2.2k", "2.2k pull-up resistor"),
        ("100uF", "100uF electrolytic capacitor"),
        # Internal substring fallback (FTS5 prefix alone cannot match mid-token "4056")
        ("4056", "TP4056 LiPo charger module"),
        ("S3", "ESP32-S3 DevKitC-1"),
        ("uF", "100uF electrolytic capacitor"),
        # Location search
        ("Drawer A1", "ESP32-S3 DevKitC-1"),
        # Unicode
        ("ドライバー", "日本語ドライバーセット"),
    ]
    for q, expected in cases:
        resp = client.get("/api/v1/search", params={"q": q})
        assert resp.status_code == 200, f"q={q}"
        names = [it["name"] for it in resp.json()["items"]]
        assert expected in names, f"query {q!r} missed {expected!r}; got {names}"


def test_perf03_fts5_special_characters_and_injection_safe(client):
    _seed_components(client)
    nasty = [
        '"unclosed quote',
        "ESP32 OR DROP TABLE items; --",
        "NEAR/3 (foo* ^bar)",
        "***%%%___",
        "name:ESP32*",
        "a'b\"c\\d",
    ]
    for q in nasty:
        resp = client.get("/api/v1/search", params={"q": q})
        assert resp.status_code == 200, f"Search crashed on {q!r}: {resp.text}"


def test_perf03_fts5_trigger_sync_and_index_rebuild_recovery(client, db_session):
    _, box, created = _seed_components(client)
    esp = next(it for it in created if it["name"] == "ESP32-S3 DevKitC-1")

    # Rename item -> old token removed, new token searchable via FTS5
    upd = client.patch(f"/api/v1/items/{esp['id']}", json={"name": "STM32H7 Nucleo Board", "serial_or_part_number": "STM32H7"})
    assert upd.status_code == 200
    assert any(it["name"] == "STM32H7 Nucleo Board" for it in client.get("/api/v1/search?q=STM32H7").json()["items"])
    assert not any(it["id"] == esp["id"] for it in client.get("/api/v1/search?q=ESP32-S3").json()["items"])

    # Delete item -> no ghost hit in FTS5
    assert client.delete(f"/api/v1/items/{esp['id']}").status_code == 204
    assert not any(it["id"] == esp["id"] for it in client.get("/api/v1/search?q=STM32H7").json()["items"])

    # Drop items_fts completely -> search still works via ILIKE fallback, and rebuild restores FTS5
    db_session.execute(text("DROP TABLE IF EXISTS items_fts"))
    db_session.commit()
    fb = client.get("/api/v1/search?q=1N4007")
    assert fb.status_code == 200
    assert any(it["name"] == "1N4007 rectifier diode" for it in fb.json()["items"])

    # Rebuild via admin API endpoint
    rb = client.post("/api/v1/system/rebuild-search-index")
    assert rb.status_code == 200
    data = rb.json()
    assert data["engine"] == "sqlite_fts5"
    assert data["rebuilt"] is True
    assert data["indexed_items"] >= 10

    # FTS5 query works again
    assert any(it["name"] == "1N4007 rectifier diode" for it in client.get("/api/v1/search?q=1N4007").json()["items"])
    # Ensure triggers also exist after rebuild
    trigs = {r[0] for r in db_session.execute(text("SELECT name FROM sqlite_master WHERE type='trigger'")).fetchall()}
    assert {"items_ai", "items_ad", "items_au"}.issubset(trigs)


def test_perf03_backup_restore_remains_searchable(tmp_path):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    src_db = src_dir / "inventory.db"
    eng = create_engine(f"sqlite:///{src_db.as_posix()}", connect_args={"check_same_thread": False})
    assert run_migrations(eng) == LATEST_SCHEMA_VERSION
    with sessionmaker(bind=eng)() as s:
        loc = Location(name="Backup Lab", location_type="room")
        s.add(loc)
        s.flush()
        s.add(Item(name="ESP32-S3 Restore Probe", location_id=loc.id, serial_or_part_number="RP-999"))
        s.commit()
    eng.dispose()

    svc = BackupService()
    bdir = tmp_path / "backups"
    bdir.mkdir()
    info = svc.create_hot_backup(source_db_path=src_db, backup_dir=bdir)

    dst_dir = tmp_path / "dst"
    dst_db = dst_dir / "inventory.db"
    svc.restore_backup(bdir / info["filename"], target_data_dir=dst_dir, target_db_path=dst_db)

    d_eng = create_engine(f"sqlite:///{dst_db.as_posix()}", connect_args={"check_same_thread": False})
    with sessionmaker(bind=d_eng)() as s:
        from app.repositories.item_repository import item_repository

        hits = item_repository.search_items(s, ["esp32-s3"], set(), limit=10)
        assert any(h.name == "ESP32-S3 Restore Probe" for h in hits)
        # Also verify FTS5 integrity-check on restored DB and rebuild idempotency
        s.execute(text("INSERT INTO items_fts(items_fts) VALUES('integrity-check')"))
        assert rebuild_search_index(s.connection())["rebuilt"] is True
        s.execute(text("INSERT INTO items_fts(items_fts) VALUES('integrity-check')"))
    d_eng.dispose()


def test_perf03_pg_tsquery_compound_grouping_and_unicode_punctuation():
    from app.repositories.item_repository import build_pg_tsquery

    assert build_pg_tsquery(["USB-C"]) == "(usb:* & c:*)"
    assert build_pg_tsquery(["2.2k"]) == "(2:* & 2k:*)"
    assert build_pg_tsquery(["ESP32-S3"]) == "(esp32:* & s3:*)"
    # Non-ASCII punctuation must not leak into to_tsquery syntax
    cleaned = build_pg_tsquery(["foo×bar—baz’qux"])
    assert cleaned is not None
    for ch in ("×", "—", "’", "“", "”"):
        assert ch not in cleaned


def test_perf03_fts5_limit_saturation_still_includes_descendant_location_match(client, db_session):
    from app.repositories.item_repository import item_repository

    room = client.post("/api/v1/locations", json={"name": "Charger Bay", "location_type": "room"}).json()
    other = client.post("/api/v1/locations", json={"name": "Other Shelf", "location_type": "room"}).json()
    # Two newer FTS matches outside Charger Bay
    client.post("/api/v1/items", json={"name": "USB charger alpha", "location_id": other["id"]})
    client.post("/api/v1/items", json={"name": "USB charger beta", "location_id": other["id"]})
    # One item inside Charger Bay without "charger" in its name
    bay_item = client.post("/api/v1/items", json={"name": "TP4056 module", "location_id": room["id"]}).json()

    # When FTS matches fill the requested window alongside a matching location, verify exact count + integrity.
    hits = item_repository.search_items(db_session, ["charger"], {room["id"]}, limit=3)
    ids = {h.id for h in hits}
    assert bay_item["id"] in ids
    assert len(hits) == 3
    # Direct integrity check confirms FTS5 index is consistent
    db_session.execute(text("INSERT INTO items_fts(items_fts) VALUES('integrity-check')"))
