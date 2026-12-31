"""Phase 10 Batch 5: Catalog FTS5 integration, >2k search completeness, soft-delete/restore, DI-08 & DOC-06."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import text

from app.models.item import Item
from app.models.location import Location


def test_batch5_catalog_page_uses_fts5_and_matches_substrings(client, db_session):
    room = client.post("/api/v1/locations", json={"name": "Bench Room", "location_type": "room"}).json()
    client.post(
        "/api/v1/items",
        json={"name": "ESP32-S3 DevKitC", "serial_or_part_number": "ESP32-S3", "location_id": room["id"]},
    )
    client.post(
        "/api/v1/items",
        json={"name": "TP4056 LiPo charger", "serial_or_part_number": "TP4056-C", "location_id": room["id"]},
    )
    client.post("/api/v1/items", json={"name": "Plain screwdriver", "location_id": room["id"]})

    # Exact/prefix FTS5 hit via /api/v1/items/page?q=
    res = client.get("/api/v1/items/page", params={"q": "ESP32-S3", "limit": 50})
    assert res.status_code == 200
    body = res.json()
    assert body["total"] == 1
    assert body["items"][0]["name"] == "ESP32-S3 DevKitC"

    # Mixed query: "charger" matches FTS5 while "4056" is mid-token (must NOT drop TP4056!)
    mixed = client.get("/api/v1/items/page", params={"q": "charger 4056", "limit": 50})
    assert mixed.status_code == 200
    assert mixed.json()["total"] == 1
    assert mixed.json()["items"][0]["name"] == "TP4056 LiPo charger"

    # Internal substring fallback still works via /api/v1/items/page?q=
    sub = client.get("/api/v1/items/page", params={"q": "4056", "limit": 50})
    assert sub.status_code == 200
    assert sub.json()["total"] == 1
    assert sub.json()["items"][0]["name"] == "TP4056 LiPo charger"

    # Location match via /api/v1/items/page?q=
    loc_hit = client.get("/api/v1/items/page", params={"q": "Bench Room", "limit": 50})
    assert loc_hit.status_code == 200
    assert loc_hit.json()["total"] == 3


def test_batch5_search_completeness_beyond_2000_candidates(client, db_session):
    room = Location(name="Big Warehouse", location_type="room")
    db_session.add(room)
    db_session.flush()

    old_ts = datetime(2020, 1, 1, tzinfo=timezone.utc)
    exact = Item(
        name="Widget Master Calibration Kit",
        description="Precision reference standard",
        category="Calibration",
        location_id=room.id,
        last_seen_at=old_ts,
        created_at=old_ts,
        updated_at=old_ts,
    )
    db_session.add(exact)
    db_session.flush()

    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    noise = [
        Item(
            name=f"Widget Bin Noise {i}",
            description=f"Generic noise item {i}",
            category="Misc",
            location_id=room.id,
            last_seen_at=now,
            created_at=now,
            updated_at=now,
        )
        for i in range(2200)
    ]
    db_session.add_all(noise)
    db_session.commit()

    # Exact multi-term match MUST rank #1 and never be dropped despite 2,200 newer "Widget" rows
    resp = client.get("/api/v1/search", params={"q": "Widget Master Calibration", "limit": 20})
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) > 0
    assert items[0]["name"] == "Widget Master Calibration Kit"


def test_batch5_soft_delete_trash_restore_and_permanent_delete(client, db_session):
    room = client.post("/api/v1/locations", json={"name": "Trash Room", "location_type": "room"}).json()
    item = client.post(
        "/api/v1/items",
        json={"name": "Recoverable Multimeter", "location_id": room["id"], "category": "Tools", "quantity": 1},
    ).json()
    iid = item["id"]

    # Confirm initial counts & search visibility
    assert client.get("/api/v1/items/summary").json()["total_items"] == 1
    assert any(it["id"] == iid for it in client.get("/api/v1/search?q=Recoverable").json()["items"])

    # Default DELETE moves to Trash (soft-delete)
    assert client.delete(f"/api/v1/items/{iid}").status_code == 204
    assert client.get(f"/api/v1/items/{iid}").status_code == 404
    assert client.get("/api/v1/items/summary").json()["total_items"] == 0
    assert not any(it["id"] == iid for it in client.get("/api/v1/search?q=Recoverable").json()["items"])
    assert client.get("/api/v1/items/page").json()["total"] == 0

    # Trash endpoint lists the item with deleted_at
    trash = client.get("/api/v1/items/trash").json()
    assert trash["total"] == 1
    assert trash["items"][0]["id"] == iid
    assert trash["items"][0]["deleted_at"] is not None

    # Location tree counts exclude trashed items
    tree = client.get("/api/v1/locations/tree").json()
    troom = next(n for n in tree if n["id"] == room["id"])
    assert troom["item_count"] == 0
    assert troom["total_item_count"] == 0

    # FTS5 integrity check stays clean across soft-delete
    db_session.execute(text("INSERT INTO items_fts(items_fts) VALUES('integrity-check')"))

    # Restore item -> visible and searchable again!
    rest = client.post(f"/api/v1/items/{iid}/restore")
    assert rest.status_code == 200
    assert rest.json()["id"] == iid
    assert client.get(f"/api/v1/items/{iid}").status_code == 200
    assert client.get("/api/v1/items/summary").json()["total_items"] == 1
    assert any(it["id"] == iid for it in client.get("/api/v1/search?q=Recoverable").json()["items"])
    assert client.get("/api/v1/items/trash").json()["total"] == 0

    # group_items_into_box must ignore soft-deleted item IDs
    assert client.delete(f"/api/v1/items/{iid}").status_code == 204
    grp = client.post(
        "/api/v1/items/group-into-box",
        json={"parent_location_id": room["id"], "item_ids": [iid], "box_name": "Nope Box"},
    )
    assert grp.status_code == 400
    assert client.post(f"/api/v1/items/{iid}/restore").status_code == 200

    # Restore when parent location was deleted gracefully clears location_id
    assert client.delete(f"/api/v1/items/{iid}").status_code == 204
    assert client.delete(f"/api/v1/locations/{room['id']}").status_code == 204
    rest2 = client.post(f"/api/v1/items/{iid}/restore")
    assert rest2.status_code == 200
    assert rest2.json()["location_id"] is None

    # Permanent delete removes row completely
    assert client.delete(f"/api/v1/items/{iid}?permanent=true").status_code == 204
    assert client.get("/api/v1/items/trash").json()["total"] == 0
    assert client.post(f"/api/v1/items/{iid}/restore").status_code == 404


def test_batch5_health_di08_and_openapi_doc06(client):
    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json()["grid_unique_index_present"] is True

    spec = client.get("/openapi.json").json()
    assert "/api/v1/items/trash" in spec["paths"]
    assert "/api/v1/items/{item_id}/restore" in spec["paths"]
    assert "ErrorResponse" in spec["components"]["schemas"]
    assert "securitySchemes" in spec["components"]
    del_op = spec["paths"]["/api/v1/items/{item_id}"]["delete"]
    assert "404" in del_op["responses"]
    assert "401" in del_op["responses"]
    # DOC-06: 100% of API operations must have a summary
    for path_key, path_item in spec["paths"].items():
        for method_key, op in path_item.items():
            if method_key.lower() in {"get", "post", "put", "patch", "delete"}:
                assert op.get("summary"), f"Missing OpenAPI summary on {method_key.upper()} {path_key}"
    # Binary responses explicitly declare format: binary
    qr_schema = spec["paths"]["/api/v1/locations/{location_id}/qr"]["get"]["responses"]["200"]
    assert qr_schema["content"]["image/png"]["schema"]["format"] == "binary"
