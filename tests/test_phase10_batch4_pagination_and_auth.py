"""Phase 10 Batch 4 PERF-05/08/09: summary, subtree/search pagination, query plans & auth."""
from __future__ import annotations

from sqlalchemy import text

from app.core.config import settings
from app.core.rate_limit import rate_limiter


def test_perf05_summary_endpoint_and_paginated_filters(client):
    # Empty inventory
    empty_sum = client.get("/api/v1/items/summary").json()
    assert empty_sum == {"total_items": 0, "trashed_items": 0, "categories": []}
    empty_pg = client.get("/api/v1/items/page?limit=5").json()
    assert empty_pg["items"] == [] and empty_pg["total"] == 0 and empty_pg["has_more"] is False

    # Seed nested tree: Room -> Unit -> Drawer + sibling Box
    room = client.post("/api/v1/locations", json={"name": "Lab", "location_type": "room"}).json()
    unit = client.post("/api/v1/locations", json={"name": "Rack", "location_type": "container", "parent_id": room["id"]}).json()
    drw = client.post("/api/v1/locations", json={"name": "D1", "location_type": "drawer", "parent_id": unit["id"]}).json()
    other = client.post("/api/v1/locations", json={"name": "Closet", "location_type": "room"}).json()

    # Create duplicate names, mixed case, Unicode across boundary pages (limit=2)
    items_data = [
        {"name": "Alpha", "category": "Tools", "location_id": drw["id"], "quantity": 1},
        {"name": "alpha", "category": "Tools", "location_id": drw["id"], "quantity": 2},
        {"name": "Beta", "category": "Cables", "location_id": drw["id"], "quantity": 3},
        {"name": "Gamma", "category": "Tools", "location_id": unit["id"], "quantity": 4},
        {"name": "δelta", "category": "Cables", "location_id": other["id"], "quantity": 5},
    ]
    for row in items_data:
        assert client.post("/api/v1/items", json=row).status_code == 201

    # Summary returns exact totals in 1 GROUP BY endpoint
    summary = client.get("/api/v1/items/summary").json()
    assert summary["total_items"] == 5
    cats = {c["name"]: c["count"] for c in summary["categories"]}
    assert cats == {"Cables": 2, "Tools": 3}

    # Subtree pagination: include_descendants=true on room returns 4 items (not Closet item)
    sub_pg = client.get(f"/api/v1/items/page?location_id={room['id']}&include_descendants=true&limit=10").json()
    assert sub_pg["total"] == 4
    assert all(it["name"] != "δelta" for it in sub_pg["items"])

    # Walk exact cursor pages with sort=name_asc and duplicate/mixed-case names — zero dupes, zero drops
    seen_ids = []
    cursor = None
    for page_num in range(10):
        params = {"sort": "name_asc", "limit": 2, "include_total": "true" if page_num == 0 else "false"}
        if cursor:
            params["cursor"] = cursor
        pg = client.get("/api/v1/items/page", params=params).json()
        if page_num == 0:
            assert pg["total"] == 5
        else:
            assert pg["total"] is None
        seen_ids.extend(it["id"] for it in pg["items"])
        if not pg["has_more"]:
            break
        cursor = pg["next_cursor"]
    assert len(seen_ids) == 5 and len(set(seen_ids)) == 5

    # Server-side q= filter works with cursor pagination
    q_pg = client.get("/api/v1/items/page", params={"q": "alpha", "limit": 10}).json()
    assert q_pg["total"] == 2
    assert {it["name"].lower() for it in q_pg["items"]} == {"alpha"}


def test_perf08_explain_query_plan_uses_v15_indexes(client, db_session):
    rows = db_session.execute(
        text("EXPLAIN QUERY PLAN SELECT id, name FROM items ORDER BY lower(name) ASC, id ASC LIMIT 50")
    ).fetchall()
    plan = " ".join(str(r) for r in rows).upper()
    assert "IX_ITEMS_LOWER_NAME_ID" in plan, f"Expected ix_items_lower_name_id, got: {plan}"

    qty_rows = db_session.execute(
        text("EXPLAIN QUERY PLAN SELECT id FROM items ORDER BY coalesce(quantity, 0) DESC, id DESC LIMIT 50")
    ).fetchall()
    qty_plan = " ".join(str(r) for r in qty_rows).upper()
    assert "IX_ITEMS_QTY_ID" in qty_plan, f"Expected ix_items_qty_id, got: {qty_plan}"

    fts_rows = db_session.execute(
        text("EXPLAIN QUERY PLAN SELECT rowid FROM items_fts WHERE items_fts MATCH 'esp32*' LIMIT 50")
    ).fetchall()
    fts_plan = " ".join(str(r) for r in fts_rows).upper()
    assert "VIRTUAL TABLE INDEX" in fts_plan, f"Expected FTS5 virtual table index scan, got: {fts_plan}"


def test_perf09_middleware_resolves_identity_once_per_request(client, monkeypatch):
    monkeypatch.setattr(settings, "WIMS_ACCESS_PIN", "strong-test-pin-12345")
    monkeypatch.setattr(settings, "WIMS_AUTH_BYPASS_LOCALHOST", False)
    rate_limiter.reset()

    import app.core.middleware as mw

    calls = {"n": 0}
    orig = mw.resolve_request_identity

    def _counting(*args, **kwargs):
        calls["n"] += 1
        return orig(*args, **kwargs)

    monkeypatch.setattr(mw, "resolve_request_identity", _counting)

    # Admin /api/v1/system/* with Bearer header previously resolved identity up to 3 times; now exactly 1!
    resp = client.get(
        "/api/v1/system/backups",
        headers={"Authorization": "Bearer strong-test-pin-12345"},
    )
    assert resp.status_code == 200
    assert calls["n"] == 1, f"Expected single resolve_request_identity call, got {calls['n']}"
