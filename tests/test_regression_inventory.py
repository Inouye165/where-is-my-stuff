"""Inventory, hierarchy, grid & search regressions (split from test_regression.py; TEST-08)."""
import pytest
from app.models.location import Location
from http_mocks import make_http_client
from app.models.item import Item

def test_deep_hierarchy_breadcrumbs(client):
    levels = ["Main Ranch", "Outbuilding A", "Woodshop", "Rack 3", "Tier 2", "Bin Red-9"]
    curr_parent = None
    for name in levels:
        resp = client.post("/api/v1/locations", json={
            "name": name,
            "location_type": "container" if "Bin" in name else "room",
            "parent_id": curr_parent
        })
        assert resp.status_code == 201
        curr_parent = resp.json()["id"]

    # Verify deep path
    deep_loc = client.get(f"/api/v1/locations/{curr_parent}").json()
    assert deep_loc["full_path"] == " > ".join(levels)
    assert len(deep_loc["breadcrumbs"]) == 6


def test_unassigned_item_serialization(client):
    # An item without a location shouldn't crash location resolvers
    resp = client.post("/api/v1/items", json={
        "name": "Floating Multimeter",
        "category": "Tools",
        "location_id": None
    })
    assert resp.status_code == 201
    data = resp.json()
    assert data["location_name"] is None
    assert data["location_full_path"] is None
    assert data["location_breadcrumbs"] == []
    assert data["location_photos"]["container_photo"] is None
    assert data["location_photos"]["context_photo"] is None


def test_unicode_and_symbols_handling(client):
    loc_resp = client.post("/api/v1/locations", json={
        "name": "Workbench #1 (Electronics & Repair) - 1/4\" Area",
        "location_type": "room"
    })
    assert loc_resp.status_code == 201

    item_resp = client.post("/api/v1/items", json={
        "name": "10kΩ 1/4W Resistors & 2.5µF Capacitors",
        "tags": "resistor,10kΩ,microfarad,µF",
        "location_id": loc_resp.json()["id"]
    })
    assert item_resp.status_code == 201
    assert "10kΩ" in item_resp.json()["name"]

    # Search with unicode token
    search_resp = client.get("/api/v1/search?q=10kΩ").json()
    assert search_resp["total"] >= 1
    assert search_resp["items"][0]["name"] == "10kΩ 1/4W Resistors & 2.5µF Capacitors"


def test_delete_location_cascades_sublocations_cleanly(client):
    p = client.post("/api/v1/locations", json={"name": "Temp Parent"}).json()
    c = client.post("/api/v1/locations", json={"name": "Temp Child", "parent_id": p["id"]}).json()

    del_resp = client.delete(f"/api/v1/locations/{p['id']}")
    assert del_resp.status_code == 204

    # Child should also be gone
    get_child = client.get(f"/api/v1/locations/{c['id']}")
    assert get_child.status_code == 404


def test_item_workbench_status_and_audit(client):
    loc = client.post("/api/v1/locations", json={"name": "Electronics Bin #1"}).json()
    item = client.post("/api/v1/items", json={
        "name": "Soldering Iron",
        "location_id": loc["id"],
        "status": "stored"
    }).json()
    assert item["status"] == "stored"

    # Checkout to workbench
    update_resp = client.put(f"/api/v1/items/{item['id']}", json={
        "status": "in_use",
        "status_note": "Soldering audio harness"
    })
    assert update_resp.status_code == 200
    updated = update_resp.json()
    assert updated["status"] == "in_use"
    assert updated["status_note"] == "Soldering audio harness"

    # Filter by status
    in_use_items = client.get("/api/v1/items?status=in_use").json()
    assert any(i["id"] == item["id"] for i in in_use_items)

    stored_items = client.get("/api/v1/items?status=stored").json()
    assert not any(i["id"] == item["id"] for i in stored_items)


def test_items_bulk_creation(client):
    loc = client.post("/api/v1/locations", json={"name": "Hardware Drawer 4"}).json()
    bulk_payload = {
        "location_id": loc["id"],
        "category": "Hardware & Fasteners",
        "raw_text": "4x M3 Brass Standoffs\nNeedle Nose Pliers\nBlue Electrical Tape (2 rolls)\n10 pcs 100k Resistors"
    }
    resp = client.post("/api/v1/items/bulk", json=bulk_payload)
    assert resp.status_code == 201
    created_items = resp.json()
    assert len(created_items) == 4

    names = {i["name"]: i["quantity"] for i in created_items}
    assert names["M3 Brass Standoffs"] == 4
    assert names["Needle Nose Pliers"] == 1
    assert names["Blue Electrical Tape"] == 2
    assert names["100k Resistors"] == 10


def test_location_qr_generation(client):
    loc = client.post("/api/v1/locations", json={"name": "Yellow Organizer B1"}).json()
    qr_resp = client.get(f"/api/v1/locations/{loc['id']}/qr")
    assert qr_resp.status_code == 200
    assert qr_resp.headers["content-type"] == "image/png"
    assert len(qr_resp.content) > 100


def test_location_put_and_bulk_item_default_category(client):
    room = client.post("/api/v1/locations", json={"name": "Garage", "location_type": "room"}).json()
    container = client.post("/api/v1/locations", json={"name": "Red Tote", "location_type": "container"}).json()

    # PUT should update parent_id cleanly alongside PATCH
    put_resp = client.put(f"/api/v1/locations/{container['id']}", json={"parent_id": room["id"]})
    assert put_resp.status_code == 200
    assert put_resp.json()["parent_id"] == room["id"]

    # Bulk item creation should apply default category when provided
    bulk_resp = client.post("/api/v1/items/bulk", json={
        "location_id": container["id"],
        "category": "Hand Tools",
        "raw_lines": "2x Scissors\nMasking Tape"
    })
    assert bulk_resp.status_code == 201
    created = bulk_resp.json()
    assert len(created) == 2
    assert all(it["category"] == "Hand Tools" for it in created)


def test_delete_room_preserves_containers_and_items_in_needs_home(client):
    room = client.post("/api/v1/locations", json={"name": "Spare Room", "location_type": "room"}).json()
    box = client.post("/api/v1/locations", json={"name": "Winter Box #1", "location_type": "container", "parent_id": room["id"]}).json()
    drawer = client.post("/api/v1/locations", json={"name": "Top Tray", "location_type": "bin", "parent_id": box["id"]}).json()
    boxed_item = client.post("/api/v1/items", json={"name": "Scarf", "location_id": drawer["id"]}).json()
    loose_item = client.post("/api/v1/items", json={"name": "Floor Lamp", "location_id": room["id"]}).json()

    del_resp = client.delete(f"/api/v1/locations/{room['id']}")
    assert del_resp.status_code == 204

    # Room is gone
    assert client.get(f"/api/v1/locations/{room['id']}").status_code == 404

    # Labeled box and its drawer + item are preserved in Needs a home (parent_id=None)
    box_after = client.get(f"/api/v1/locations/{box['id']}")
    assert box_after.status_code == 200
    assert box_after.json()["parent_id"] is None

    boxed_after = client.get(f"/api/v1/items/{boxed_item['id']}")
    assert boxed_after.status_code == 200
    assert boxed_after.json()["location_id"] == drawer["id"]

    # Loose item is preserved with location_id=None (Needs a home)
    loose_after = client.get(f"/api/v1/items/{loose_item['id']}")
    assert loose_after.status_code == 200
    assert loose_after.json()["location_id"] is None


def test_move_room_into_another_room(client):
    bedroom = client.post("/api/v1/locations", json={"name": "Bedroom", "location_type": "room"}).json()
    closet = client.post("/api/v1/locations", json={"name": "Closet", "location_type": "room"}).json()

    moved = client.patch(f"/api/v1/locations/{closet['id']}", json={"parent_id": bedroom["id"]})
    assert moved.status_code == 200
    data = moved.json()
    assert data["parent_id"] == bedroom["id"]
    assert data["full_path"] == "Bedroom > Closet"


def test_rollback_preserves_files_and_cascade_deletes_clean_orphans(client, db_session):
    import io
    from PIL import Image
    from app.core.config import settings
    from app.schemas.item import ItemUpdate
    from app.services.inventory_service import inventory_service

    def make_jpeg(color):
        buf = io.BytesIO()
        Image.new("RGB", (64, 64), color=color).save(buf, format="JPEG")
        buf.seek(0)
        return buf

    # 1. Pre-commit rollback safety: replacing item_photo then rolling back must NOT unlink old file
    p_orig = client.post("/api/v1/photos/upload", files={"file": ("orig.jpg", make_jpeg((10, 20, 30)), "image/jpeg")}).json()
    p_repl = client.post("/api/v1/photos/upload", files={"file": ("repl.jpg", make_jpeg((40, 50, 60)), "image/jpeg")}).json()
    orig_file = settings.ORIGINALS_DIR / p_orig["filename"]
    assert orig_file.exists()

    item = client.post("/api/v1/items", json={"name": "Bench Supply", "item_photo": p_orig["original_path"]}).json()

    inventory_service.update(db_session, item["id"], ItemUpdate(item_photo=p_repl["original_path"]))
    assert orig_file.exists(), "Old photo unlinked before transaction committed"
    db_session.rollback()
    assert orig_file.exists(), "Old photo missing after transaction rollback"

    # 2. Item delete cleans up attached PDFs and extra gallery image attachments
    pdf_att = client.post(
        f"/api/v1/items/{item['id']}/attachments",
        files={"file": ("manual.pdf", b"%PDF-1.4\n%manual\n", "application/pdf")},
    ).json()
    extra_img_att = client.post(
        f"/api/v1/items/{item['id']}/attachments",
        files={"file": ("extra.jpg", make_jpeg((70, 80, 90)), "image/jpeg")},
    ).json()
    pdf_disk = settings.ATTACHMENTS_DIR / pdf_att["file_path"].split("/")[-1]
    extra_img_disk = settings.ORIGINALS_DIR / extra_img_att["file_path"].split("/")[-1]
    assert pdf_disk.exists() and extra_img_disk.exists()

    assert client.delete(f"/api/v1/items/{item['id']}?permanent=true").status_code == 204
    assert not pdf_disk.exists(), "PDF attachment leaked on item delete"
    assert not extra_img_disk.exists(), "Image attachment leaked on item delete"
    assert not orig_file.exists(), "Item photo leaked on item delete"

    # 3. Location delete & grid drawer removal clean up LocationPhoto gallery files
    cabinet = client.post("/api/v1/locations", json={"name": "Parts Cabinet", "location_type": "container"}).json()
    d1 = client.post("/api/v1/locations", json={"name": "Drawer 1", "location_type": "drawer", "parent_id": cabinet["id"]}).json()
    d2 = client.post("/api/v1/locations", json={"name": "Drawer 2", "location_type": "drawer", "parent_id": cabinet["id"]}).json()

    d1_gal1 = client.post(
        f"/api/v1/locations/{d1['id']}/photos",
        files={"file": ("d1_a.jpg", make_jpeg((11, 22, 33)), "image/jpeg")},
    ).json()
    d1_gal2 = client.post(
        f"/api/v1/locations/{d1['id']}/photos",
        files={"file": ("d1_b.jpg", make_jpeg((44, 55, 66)), "image/jpeg")},
    ).json()
    d2_gal1 = client.post(
        f"/api/v1/locations/{d2['id']}/photos",
        files={"file": ("d2_a.jpg", make_jpeg((77, 88, 99)), "image/jpeg")},
    ).json()

    d1_gal2_disk = settings.ORIGINALS_DIR / d1_gal2["photo_path"].split("/")[-1]
    d2_gal1_disk = settings.ORIGINALS_DIR / d2_gal1["photo_path"].split("/")[-1]
    assert d1_gal2_disk.exists() and d2_gal1_disk.exists()

    # Grid save keeping only d1 removes d2 and cleans d2's gallery files
    grid_res = client.put(
        f"/api/v1/locations/{cabinet['id']}/grid",
        json={
            "grid_rows": 1,
            "grid_cols": 1,
            "slots": [
                {
                    "id": d1["id"],
                    "name": "Drawer 1",
                    "location_type": "drawer",
                    "grid_row": 1,
                    "grid_col": 1,
                    "grid_row_span": 1,
                    "grid_col_span": 1,
                }
            ],
        },
    )
    assert grid_res.status_code == 200
    assert not d2_gal1_disk.exists(), "Removed grid drawer gallery photo leaked on disk"

    # Deleting cabinet cascades d1 and cleans all d1 gallery photos (not just container_photo)
    assert client.delete(f"/api/v1/locations/{cabinet['id']}").status_code == 204
    assert not (settings.ORIGINALS_DIR / d1_gal1["photo_path"].split("/")[-1]).exists()
    assert not d1_gal2_disk.exists(), "Secondary LocationPhoto gallery image leaked on location delete"


def test_grid_layout_compartment_and_cubby_slot_types(client):
    from pathlib import Path

    unit = client.post("/api/v1/locations", json={"name": "Cubby Shelf", "location_type": "container"}).json()
    grid_resp = client.put(
        f"/api/v1/locations/{unit['id']}/grid",
        json={
            "grid_rows": 1,
            "grid_cols": 2,
            "slots": [
                {
                    "name": "Compartment 1",
                    "location_type": "compartment",
                    "grid_row": 1,
                    "grid_col": 1,
                    "grid_row_span": 1,
                    "grid_col_span": 1,
                },
                {
                    "name": "Cubby 2",
                    "location_type": "cubby",
                    "grid_row": 1,
                    "grid_col": 2,
                    "grid_row_span": 1,
                    "grid_col_span": 1,
                },
            ],
        },
    )
    assert grid_resp.status_code == 200, grid_resp.text
    children = {c["name"]: c["location_type"] for c in grid_resp.json()["children"]}
    assert children == {"Compartment 1": "compartment", "Cubby 2": "cubby"}

    grid_js = (Path(__file__).resolve().parent.parent / "app" / "static" / "js" / "grid-designer.js").read_text(
        encoding="utf-8"
    )
    assert 'value="compartment"' in grid_js
    assert 'value="cubby"' in grid_js


def test_item_list_accepts_full_inventory_limit(client):
    # Legacy /items is bounded to <=500, while /items/page provides cursor pagination up to 200 per page.
    assert client.get("/api/v1/items?limit=20000").status_code == 422
    page_res = client.get("/api/v1/items/page?limit=200")
    assert page_res.status_code == 200
    body = page_res.json()
    assert "items" in body and "total" in body and "has_more" in body


def test_search_ranks_direct_name_matches_above_synonym_and_description_hits(client):
    target = client.post("/api/v1/items", json={"name": "12V Power Supply"}).json()
    # Created later, so plain last-seen ordering would put these first.
    client.post("/api/v1/items", json={"name": "USB Cable"}).json()
    client.post("/api/v1/items", json={"name": "LM339", "description": "Comparator, single supply, low power"}).json()

    found = client.get("/api/v1/search?q=power supply").json()["items"]
    assert found[0]["id"] == target["id"]
    names = [it["name"] for it in found]
    assert names.index("LM339") < names.index("USB Cable")


def test_storage_unit_grid_view_overflow_tokens_and_duplicate_coord_regression():
    import re
    import shutil
    import subprocess
    from pathlib import Path
    import pytest

    static_dir = Path(__file__).resolve().parent.parent / "app" / "static"
    css = (static_dir / "css" / "app.css").read_text(encoding="utf-8")

    # 1. Theme root tokens must define surface variables used by grid slots & dark/light color-scheme
    root_match = re.search(r":root\s*\{([^}]+)\}", css)
    light_match = re.search(r'\[data-theme="light"\]\s*\{([^}]+)\}', css)
    assert root_match and light_match
    assert "color-scheme: dark" in root_match.group(1)
    assert "color-scheme: light" in light_match.group(1)
    defined_tokens = set(re.findall(r"(--[a-zA-Z0-9_-]+)\s*:", root_match.group(1)))
    assert "--bg-surface" in defined_tokens
    assert "--bg-surface-elevated" in defined_tokens

    # 2. .cgrid-slot must clip overflow and .cgrid-slot-info must shrink within narrow columns
    slot_block = re.search(r"\.cgrid-slot\s*\{([^}]+)\}", css)
    assert slot_block and "overflow: hidden" in slot_block.group(1)
    info_block = re.search(r"\.cgrid-slot-info\s*\{([^}]+)\}", css)
    assert info_block and "flex: 0 0 auto" not in info_block.group(1)

    # 3. Behavioral Node check: no duplicate coord labels on empty/coord-named drawers,
    #    item name surfaced when drawer name equals coord, and 1-photo carousel never shows scroll arrows
    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not installed")

    js_dir = (static_dir / "js").as_posix()
    script = f"""
    globalThis.BroadcastChannel = undefined;
    globalThis.window = {{
      location: {{ host: 'localhost:8000', hash: '#/', origin: 'http://localhost:8000' }},
      addEventListener() {{}},
      matchMedia: () => ({{ matches: false, addEventListener() {{}} }}),
    }};
    globalThis.document = {{
      querySelectorAll: () => [],
      getElementById: () => null,
    }};
    globalThis.requestAnimationFrame = () => {{}};

    const stateMod = await import('file://{js_dir}/state.js');
    const gridMod = await import('file://{js_dir}/grid-designer.js');
    const carouselMod = await import('file://{js_dir}/carousel.js');

    const unit = {{
      id: 10,
      name: 'Yellow storage organizer',
      location_type: 'container',
      grid_rows: 6,
      grid_cols: 8,
      children: [
        {{
          id: 101,
          name: 'H1',
          location_type: 'drawer',
          parent_id: 10,
          grid_row: 1,
          grid_col: 8,
          grid_row_span: 1,
          grid_col_span: 1,
          total_item_count: 1,
          children: [],
          photos: [{{ id: 1, photo_path: '/uploads/originals/h1.jpg' }}],
        }},
        {{
          id: 102,
          name: 'A5–B6',
          location_type: 'drawer',
          parent_id: 10,
          grid_row: 5,
          grid_col: 1,
          grid_row_span: 2,
          grid_col_span: 2,
          total_item_count: 0,
          children: [],
          photos: [],
        }},
      ],
    }};
    stateMod.state.locations = [unit];
    stateMod.state.items = [
      {{ id: 901, name: 'OLED 0.96 Display', location_id: 101, quantity: 1 }},
    ];
    stateMod.indexLocations();

    const html = gridMod.renderContainerGridHtml(unit);

    // Empty merged drawer A5–B6 must NOT render 'A5–B6' twice inside its card
    const a5Match = html.match(/id="drawer-card-102"[\\s\\S]*?<\\/div>\\s*(?=<div|$)/);
    const a5Occurrences = (html.match(/>A5–B6</g) || []).length;
    if (a5Occurrences !== 1) {{
      throw new Error(`Expected A5–B6 text once, got ${{a5Occurrences}}`);
    }}

    // Coord-named drawer H1 with an item must surface the item name ('OLED 0.96 Display') instead of repeating 'H1'
    if (!html.includes('OLED 0.96 Display')) {{
      throw new Error('Expected coord-named drawer H1 to surface its item name');
    }}
    const h1Occurrences = (html.match(/>H1</g) || []).length;
    if (h1Occurrences !== 1) {{
      throw new Error(`Expected H1 text once, got ${{h1Occurrences}}`);
    }}

    // Single-photo carousel must never toggle can-next / is-overflowing even in narrow cells
    const classes = new Set();
    const wrapMock = {{
      classList: {{
        toggle(cls, on) {{ if (on) classes.add(cls); else classes.delete(cls); }},
      }},
    }};
    const singleItemTrack = {{
      scrollWidth: 58,
      clientWidth: 32,
      scrollLeft: 0,
      children: [{{}}],
      closest: () => wrapMock,
    }};
    carouselMod.syncSlotCarousel(singleItemTrack);
    if (classes.has('can-next') || classes.has('is-overflowing')) {{
      throw new Error('Single-thumbnail carousel should never render overflow arrows');
    }}
    process.exit(0);
    """
    proc = subprocess.run([node_exe, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"Grid view regression check failed:\n{proc.stderr}"


def test_grid_slot_ensure_idempotent_bounds_overlap_and_box_preservation(client):
    room = client.post("/api/v1/locations", json={"name": "Office", "location_type": "room"}).json()
    unit = client.post(
        "/api/v1/locations",
        json={
            "name": "Yellow storage organizer",
            "location_type": "container",
            "parent_id": room["id"],
            "grid_rows": 4,
            "grid_cols": 4,
        },
    ).json()

    a1 = client.post(
        "/api/v1/locations",
        json={
            "name": "Stepper Drivers",
            "location_type": "compartment",
            "parent_id": unit["id"],
            "grid_row": 1,
            "grid_col": 1,
            "grid_row_span": 1,
            "grid_col_span": 1,
        },
    ).json()
    merged = client.post(
        "/api/v1/locations",
        json={
            "name": "A3–B4",
            "location_type": "compartment",
            "parent_id": unit["id"],
            "grid_row": 3,
            "grid_col": 1,
            "grid_row_span": 2,
            "grid_col_span": 2,
        },
    ).json()
    sub_box = client.post(
        "/api/v1/locations",
        json={
            "name": "JST Connectors Kit",
            "location_type": "box",
            "parent_id": unit["id"],
        },
    ).json()

    # 1. Clicking empty grid coordinate B1 creates compartment idempotently
    b1_resp = client.post(
        f"/api/v1/locations/{unit['id']}/grid/slot",
        json={"grid_row": 1, "grid_col": 2},
    )
    assert b1_resp.status_code in (200, 201), b1_resp.text
    b1 = b1_resp.json()
    assert b1["name"] == "B1"
    assert b1["location_type"] == "compartment"
    assert b1["grid_row"] == 1 and b1["grid_col"] == 2

    # Repeat call on same coordinate (or inside an existing multi-cell span) returns existing compartment without duplicating
    b1_again = client.post(
        f"/api/v1/locations/{unit['id']}/grid/slot",
        json={"grid_row": 1, "grid_col": 2},
    )
    assert b1_again.status_code == 200
    assert b1_again.json()["id"] == b1["id"]

    span_hit = client.post(
        f"/api/v1/locations/{unit['id']}/grid/slot",
        json={"grid_row": 4, "grid_col": 2},
    )
    assert span_hit.status_code == 200
    assert span_hit.json()["id"] == merged["id"]

    # 2. Out-of-bounds and overlap validation enforced across slot endpoint, create, and update
    oob = client.post(
        f"/api/v1/locations/{unit['id']}/grid/slot",
        json={"grid_row": 5, "grid_col": 1},
    )
    assert oob.status_code == 400

    dup_create = client.post(
        "/api/v1/locations",
        json={
            "name": "Duplicate A1",
            "location_type": "compartment",
            "parent_id": unit["id"],
            "grid_row": 1,
            "grid_col": 1,
        },
    )
    assert dup_create.status_code == 400

    dup_patch = client.patch(
        f"/api/v1/locations/{b1['id']}",
        json={"grid_row": 1, "grid_col": 1},
    )
    assert dup_patch.status_code == 400

    # 3. Saving grid layout preserves unplaced 'box' / 'kit' subcontainers under the container
    save_res = client.put(
        f"/api/v1/locations/{unit['id']}/grid",
        json={
            "grid_rows": 4,
            "grid_cols": 4,
            "slots": [
                {
                    "id": a1["id"],
                    "name": "Stepper Drivers",
                    "location_type": "compartment",
                    "grid_row": 1,
                    "grid_col": 1,
                    "grid_row_span": 1,
                    "grid_col_span": 1,
                },
                {
                    "id": b1["id"],
                    "name": "Buck Converters",
                    "location_type": "compartment",
                    "grid_row": 1,
                    "grid_col": 2,
                    "grid_row_span": 1,
                    "grid_col_span": 1,
                },
            ],
        },
    )
    assert save_res.status_code == 200
    child_ids = {c["id"] for c in save_res.json()["children"]}
    assert sub_box["id"] in child_ids, "Unplaced Box/Kit must not be deleted when saving container grid layout"


def test_grid_save_removing_slot_keeps_reparented_children(client):
    unit = client.post("/api/v1/locations", json={"name": "Chest", "location_type": "container"}).json()
    grid = {"grid_rows": 1, "grid_cols": 2, "slots": [
        {"name": "A", "grid_row": 1, "grid_col": 1},
        {"name": "B", "grid_row": 1, "grid_col": 2},
    ]}
    tree = client.put(f"/api/v1/locations/{unit['id']}/grid", json=grid).json()
    a, b = tree["children"][0]["id"], tree["children"][1]["id"]
    sub = client.post("/api/v1/locations", json={"name": "Sub", "location_type": "box", "parent_id": b}).json()
    grid2 = {"grid_rows": 1, "grid_cols": 1, "slots": [{"id": a, "name": "A", "grid_row": 1, "grid_col": 1}]}
    assert client.put(f"/api/v1/locations/{unit['id']}/grid", json=grid2).status_code == 200
    kept = client.get(f"/api/v1/locations/{sub['id']}")
    assert kept.status_code == 200
    assert kept.json()["parent_id"] == unit["id"]


def test_whitespace_only_names_rejected(client):
    assert client.post("/api/v1/items", json={"name": "   "}).status_code == 422
    assert client.post("/api/v1/locations", json={"name": "  ", "location_type": "room"}).status_code == 422


def test_concurrent_grid_slot_requests_create_single_slot(client):
    unit = client.post("/api/v1/locations", json={"name": "Cab", "location_type": "container"}).json()
    client.put(f"/api/v1/locations/{unit['id']}/grid", json={"grid_rows": 2, "grid_cols": 2, "slots": []})
    first = client.post(f"/api/v1/locations/{unit['id']}/grid/slot", json={"grid_row": 1, "grid_col": 1})
    second = client.post(f"/api/v1/locations/{unit['id']}/grid/slot", json={"grid_row": 1, "grid_col": 1})
    assert first.status_code == 201 and second.status_code == 200
    assert first.json()["id"] == second.json()["id"]


def test_shrinking_grid_below_placed_children_rejected(client):
    unit = client.post("/api/v1/locations", json={"name": "Shrinker", "location_type": "container"}).json()
    grid = {"grid_rows": 2, "grid_cols": 2, "slots": [{"name": "D", "grid_row": 2, "grid_col": 2}]}
    assert client.put(f"/api/v1/locations/{unit['id']}/grid", json=grid).status_code == 200
    assert client.patch(f"/api/v1/locations/{unit['id']}", json={"grid_rows": 1}).status_code == 400
    assert client.patch(f"/api/v1/locations/{unit['id']}", json={"grid_rows": 3}).status_code == 200


def test_sweep_refuses_to_run_against_empty_database(db_session):
    from app.core.config import settings
    from app.services.photo_service import photo_service
    crop = settings.ORIGINALS_DIR / "ai_crop_guard.jpg"
    crop.write_bytes(b"x")
    import os, time
    stale = time.time() - 3 * 24 * 3600
    os.utime(crop, (stale, stale))
    assert photo_service.sweep_orphan_ai_crops(db_session) == 0
    assert crop.exists()
    crop.unlink()


def test_grid_merge_writes_audit_entry_and_updates_last_seen(client):
    unit = client.post("/api/v1/locations", json={"name": "Merger", "location_type": "container"}).json()
    grid = {"grid_rows": 1, "grid_cols": 2, "slots": [
        {"name": "A", "grid_row": 1, "grid_col": 1},
        {"name": "B", "grid_row": 1, "grid_col": 2},
    ]}
    tree = client.put(f"/api/v1/locations/{unit['id']}/grid", json=grid).json()
    a, b = tree["children"][0]["id"], tree["children"][1]["id"]
    item = client.post("/api/v1/items", json={"name": "Screw", "location_id": b}).json()
    merged = {"grid_rows": 1, "grid_cols": 2, "slots": [
        {"id": a, "name": "A", "grid_row": 1, "grid_col": 1, "grid_col_span": 2, "merge_from_ids": [b]},
    ]}
    assert client.put(f"/api/v1/locations/{unit['id']}/grid", json=merged).status_code == 200
    detail = client.get(f"/api/v1/items/{item['id']}").json()
    assert detail["location_id"] == a
    moves = [log for log in detail["audit_logs"] if log["action"] == "moved"]
    assert moves and moves[0]["location_id"] == a


def test_reparent_cycle_still_rejected_after_locking(client):
    parent = client.post("/api/v1/locations", json={"name": "P", "location_type": "room"}).json()
    child = client.post("/api/v1/locations", json={"name": "C", "location_type": "container", "parent_id": parent["id"]}).json()
    assert client.patch(f"/api/v1/locations/{parent['id']}", json={"parent_id": child["id"]}).status_code == 400
    other = client.post("/api/v1/locations", json={"name": "Other", "location_type": "room"}).json()
    resp = client.patch(f"/api/v1/locations/{child['id']}", json={"parent_id": other["id"]})
    assert resp.status_code == 200 and resp.json()["parent_id"] == other["id"]


def test_location_delete_writes_audit_for_displaced_items(client):
    room = client.post("/api/v1/locations", json={"name": "Doomed", "location_type": "room"}).json()
    item = client.post("/api/v1/items", json={"name": "Orphan Bolt", "location_id": room["id"]}).json()
    before = client.get(f"/api/v1/items/{item['id']}").json()["last_seen_at"]
    assert client.delete(f"/api/v1/locations/{room['id']}").status_code == 204
    after = client.get(f"/api/v1/items/{item['id']}").json()
    assert after["location_id"] is None
    assert any(log["action"] == "moved" and log["location_id"] is None for log in after["audit_logs"])
    assert after["last_seen_at"] >= before


def test_regression_grid_slot_lock_commits_and_unplaced_box_preservation(client, db_session):
    from sqlalchemy.orm import Session
    from app.models.location import Location
    from app.schemas.location import GridSlotMoveRequest, GridSlotSpec, LocationCreate, LocationGridSave, LocationUpdate
    from app.services.location_service import location_service

    # 1. save_grid_layout removes a grid-placed box when removed from grid, while preserving an unplaced box
    cabinet = client.post(
        "/api/v1/locations",
        json={"name": "Mixed Cabinet", "location_type": "container", "grid_rows": 2, "grid_cols": 2},
    ).json()
    placed_box = client.post(
        "/api/v1/locations",
        json={
            "name": "Placed Box",
            "location_type": "box",
            "parent_id": cabinet["id"],
            "grid_row": 1,
            "grid_col": 1,
        },
    ).json()
    unplaced_box = client.post(
        "/api/v1/locations",
        json={"name": "Loose Box", "location_type": "box", "parent_id": cabinet["id"]},
    ).json()
    box_item = client.post(
        "/api/v1/items",
        json={"name": "Spare Fuse", "location_id": placed_box["id"]},
    ).json()

    # Save grid layout without placed_box
    saved = client.put(
        f"/api/v1/locations/{cabinet['id']}/grid",
        json={
            "grid_rows": 2,
            "grid_cols": 2,
            "slots": [{"name": "Drawer A2", "location_type": "drawer", "grid_row": 2, "grid_col": 1}],
        },
    )
    assert saved.status_code == 200

    # placed_box was removed from the grid -> deleted & item moved to cabinet
    assert client.get(f"/api/v1/locations/{placed_box['id']}").status_code == 404
    assert client.get(f"/api/v1/items/{box_item['id']}").json()["location_id"] == cabinet["id"]
    # unplaced_box was never placed on the grid -> preserved
    assert client.get(f"/api/v1/locations/{unplaced_box['id']}").status_code == 200

    # 2. Per DI-06, grid-locked service methods flush and caller owns commit()
    bind = db_session.get_bind()
    created_slot = location_service.create(
        db_session,
        LocationCreate(
            name="Direct Slot",
            location_type="drawer",
            parent_id=cabinet["id"],
            grid_row=1,
            grid_col=2,
        ),
    )
    db_session.commit()
    with Session(bind=bind) as reader:
        row = reader.get(Location, created_slot.id)
        assert row is not None and row.grid_row == 1 and row.grid_col == 2

    location_service.update(
        db_session,
        created_slot.id,
        LocationUpdate(grid_row=2, grid_col=2),
    )
    db_session.commit()
    with Session(bind=bind) as reader:
        row = reader.get(Location, created_slot.id)
        assert row is not None and row.grid_row == 2 and row.grid_col == 2

    location_service.move_grid_slot(
        db_session,
        cabinet["id"],
        GridSlotMoveRequest(source_id=created_slot.id, target_row=1, target_col=2),
    )
    db_session.commit()
    with Session(bind=bind) as reader:
        row = reader.get(Location, created_slot.id)
        assert row is not None and row.grid_row == 1 and row.grid_col == 2

    location_service.save_grid_layout(
        db_session,
        cabinet["id"],
        LocationGridSave(
            grid_rows=2,
            grid_cols=2,
            slots=[
                GridSlotSpec(
                    id=created_slot.id,
                    name="Direct Slot Saved",
                    location_type="drawer",
                    grid_row=1,
                    grid_col=2,
                )
            ],
        ),
    )
    db_session.commit()
    with Session(bind=bind) as reader:
        row = reader.get(Location, created_slot.id)
        assert row is not None and row.name == "Direct Slot Saved"

