from pathlib import Path
import shutil
import subprocess
import pytest
from sqlalchemy import create_engine, inspect

from app.db.migrations import get_current_schema_version, run_migrations


def test_room_loose_box_placement_lifecycle_and_search(client):
    room = client.post("/api/v1/locations", json={"name": "Bedroom", "location_type": "room"}).json()
    dresser = client.post(
        "/api/v1/locations",
        json={"name": "Dresser", "location_type": "container", "parent_id": room["id"]},
    ).json()

    box_resp = client.post(
        "/api/v1/locations",
        json={
            "name": "Winter Clothes Box",
            "location_type": "box",
            "parent_id": room["id"],
            "placement": "  On floor beside dresser and wall  ",
        },
    )
    assert box_resp.status_code == 201, box_resp.text
    box_data = box_resp.json()
    assert box_data["placement"] == "On floor beside dresser and wall"
    assert box_data["breadcrumbs"][-1]["placement"] == "On floor beside dresser and wall"

    tree = client.get("/api/v1/locations/tree").json()
    room_tree = next(n for n in tree if n["id"] == room["id"])
    box_tree = next(c for c in room_tree["children"] if c["id"] == box_data["id"])
    assert box_tree["placement"] == "On floor beside dresser and wall"
    assert any(c["id"] == dresser["id"] for c in room_tree["children"])

    item = client.post(
        "/api/v1/items",
        json={"name": "Wool Sweater", "quantity": 2, "location_id": box_data["id"]},
    ).json()

    by_dresser = client.get("/api/v1/search", params={"q": "dresser"}).json()
    assert by_dresser["total"] == 1
    assert by_dresser["items"][0]["id"] == item["id"]
    assert by_dresser["items"][0]["location_breadcrumbs"][-1]["placement"] == "On floor beside dresser and wall"

    by_floor = client.get("/api/v1/search", params={"q": "floor"}).json()
    assert by_floor["total"] == 1
    assert by_floor["items"][0]["id"] == item["id"]

    updated = client.patch(
        f"/api/v1/locations/{box_data['id']}",
        json={"placement": "Under the desk"},
    )
    assert updated.status_code == 200
    assert updated.json()["placement"] == "Under the desk"

    cleared = client.patch(f"/api/v1/locations/{box_data['id']}", json={"placement": "   "})
    assert cleared.status_code == 200
    assert cleared.json()["placement"] is None


def test_loose_item_placement_in_room_lifecycle_and_search(client):
    room = client.post("/api/v1/locations", json={"name": "Office", "location_type": "room"}).json()

    item_resp = client.post(
        "/api/v1/items",
        json={
            "name": "Label Maker",
            "location_id": room["id"],
            "placement": "  On the desk  ",
        },
    )
    assert item_resp.status_code == 201, item_resp.text
    item_data = item_resp.json()
    assert item_data["placement"] == "On the desk"

    detail = client.get(f"/api/v1/items/{item_data['id']}").json()
    assert detail["placement"] == "On the desk"

    by_desk = client.get("/api/v1/search", params={"q": "desk"}).json()
    assert by_desk["total"] == 1
    assert by_desk["items"][0]["id"] == item_data["id"]
    assert by_desk["items"][0]["placement"] == "On the desk"

    patched = client.patch(
        f"/api/v1/items/{item_data['id']}",
        json={"placement": "Under the desk"},
    )
    assert patched.status_code == 200
    assert patched.json()["placement"] == "Under the desk"

    cleared = client.patch(f"/api/v1/items/{item_data['id']}", json={"placement": "   "})
    assert cleared.status_code == 200
    assert cleared.json()["placement"] is None


def test_bulk_scan_into_loose_box_and_convert_item_with_placement(client):
    room = client.post("/api/v1/locations", json={"name": "Guest Room", "location_type": "room"}).json()

    bulk_resp = client.post(
        "/api/v1/items/bulk",
        json={
            "location_id": room["id"],
            "save_mode": "box",
            "assortment_name": "Shipping Box",
            "assortment_placement": "Between dresser and daybed",
            "assortment_context_photo": "/uploads/originals/test_spot.jpg",
            "items": [
                {"name": "HDMI Cable", "quantity": 2},
                {"name": "Power Strip", "quantity": 1},
            ],
        },
    )
    assert bulk_resp.status_code == 201, bulk_resp.text
    created_items = bulk_resp.json()
    assert len(created_items) == 2
    box_id = created_items[0]["location_id"]
    assert box_id != room["id"]

    box_loc = client.get(f"/api/v1/locations/{box_id}").json()
    assert box_loc["location_type"] == "box"
    assert box_loc["parent_id"] == room["id"]
    assert box_loc["placement"] == "Between dresser and daybed"
    assert box_loc["context_photo"] == "/uploads/originals/test_spot.jpg"
    assert any(p["photo_path"] == "/uploads/originals/test_spot.jpg" and p["photo_type"] == "context" for p in box_loc["photos"])

    by_daybed = client.get("/api/v1/search", params={"q": "daybed"}).json()
    assert by_daybed["total"] == 2

    loose_item = client.post(
        "/api/v1/items",
        json={
            "name": "Mystery Tote",
            "location_id": room["id"],
            "placement": "On the floor",
        },
    ).json()

    conv_keep = client.post(
        f"/api/v1/items/{loose_item['id']}/convert-to-box",
        json={"box_name": "Craft Box", "keep_item_inside": False},
    )
    assert conv_keep.status_code == 201, conv_keep.text
    assert conv_keep.json()["placement"] == "On the floor"

    loose_item2 = client.post(
        "/api/v1/items",
        json={
            "name": "Spare Box",
            "location_id": room["id"],
            "placement": "On the floor",
        },
    ).json()
    conv_override = client.post(
        f"/api/v1/items/{loose_item2['id']}/convert-to-box",
        json={
            "box_name": "Desk Box",
            "box_placement": "  On the desk  ",
            "keep_item_inside": True,
        },
    )
    assert conv_override.status_code == 201, conv_override.text
    assert conv_override.json()["placement"] == "On the desk"


def test_migration_011_placement_columns_idempotent(tmp_path):
    db_file = tmp_path / "mig_placement.db"
    engine = create_engine(f"sqlite:///{db_file}", future=True)
    try:
        v1 = run_migrations(engine)
        assert v1 >= 11
        assert get_current_schema_version(engine) == v1

        inspector = inspect(engine)
        loc_cols = {c["name"] for c in inspector.get_columns("locations")}
        item_cols = {c["name"] for c in inspector.get_columns("items")}
        assert "placement" in loc_cols
        assert "placement" in item_cols

        v2 = run_migrations(engine)
        assert v2 == v1
    finally:
        engine.dispose()


def test_frontend_room_placement_and_loose_boxes_behavioral():
    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not installed")

    static_dir = Path(__file__).resolve().parent.parent / "app" / "static"
    js_dir = (static_dir / "js").as_posix()

    script = f"""
    globalThis.URL.createObjectURL = () => 'blob:test';
    globalThis.URL.revokeObjectURL = () => {{}};
    globalThis.BroadcastChannel = undefined;
    globalThis.localStorage = {{ getItem: () => null, setItem() {{}} }};
    globalThis.requestAnimationFrame = (fn) => fn && fn();

    function makeEl(id, extra = {{}}) {{
      const classes = new Set();
      const el = {{
        id,
        value: '',
        checked: false,
        textContent: '',
        innerHTML: '',
        disabled: false,
        open: false,
        dataset: {{}},
        style: {{}},
        parentElement: null,
        children: [],
        options: [],
        scrollTop: 0,
        classList: {{
          add: (...c) => c.forEach(x => classes.add(x)),
          remove: (...c) => c.forEach(x => classes.delete(x)),
          contains: (c) => classes.has(c),
          toggle: (c, f) => {{
            const on = f === undefined ? !classes.has(c) : Boolean(f);
            if (on) classes.add(c); else classes.delete(c);
            return on;
          }},
        }},
        scrollIntoView() {{}},
        appendChild(child) {{
          if (child) child.parentElement = el;
          el.children.push(child);
          return child;
        }},
        remove() {{}},
        focus() {{}},
        select() {{}},
        click() {{}},
        ...extra,
      }};
      return el;
    }}

    const storagePrimarySlot = makeEl('storage-primary-photo-slot');
    const storageSpotSlot = makeEl('storage-spot-photo-slot');
    const storageSpotField = makeEl('storage-spot-photo-field', {{ parentElement: storageSpotSlot }});

    const elements = {{
      'app-workspace': makeEl('app-workspace'),
      'toast-shelf': makeEl('toast-shelf'),
      'mobile-find-results': makeEl('mobile-find-results'),
      'add-storage-modal': makeEl('add-storage-modal'),
      'edit-storage-id': makeEl('edit-storage-id'),
      'storage-name': makeEl('storage-name'),
      'storage-label': makeEl('storage-label'),
      'storage-placement': makeEl('storage-placement'),
      'storage-placement-field': makeEl('storage-placement-field'),
      'storage-placement-label': makeEl('storage-placement-label'),
      'storage-desc': makeEl('storage-desc'),
      'auto-drawers-toggle': makeEl('auto-drawers-toggle'),
      'auto-drawers-inputs': makeEl('auto-drawers-inputs'),
      'auto-prefix': makeEl('auto-prefix', {{ value: 'Drawer' }}),
      'auto-start': makeEl('auto-start', {{ value: '1' }}),
      'auto-end': makeEl('auto-end', {{ value: '10' }}),
      'auto-drawers-preview-text': makeEl('auto-drawers-preview-text'),
      'use-grid-toggle': makeEl('use-grid-toggle'),
      'use-grid-inputs': makeEl('use-grid-inputs'),
      'storage-bin-photo': makeEl('storage-bin-photo'),
      'storage-spot-photo': makeEl('storage-spot-photo'),
      'storage-bin-photo-label': makeEl('storage-bin-photo-label'),
      'storage-spot-photo-label': makeEl('storage-spot-photo-label'),
      'storage-bin-photo-title': makeEl('storage-bin-photo-title'),
      'storage-bin-photo-field': makeEl('storage-bin-photo-field'),
      'storage-spot-photo-title': makeEl('storage-spot-photo-title'),
      'storage-primary-photo-slot': storagePrimarySlot,
      'storage-spot-photo-slot': storageSpotSlot,
      'storage-spot-photo-field': storageSpotField,
      'storage-delete-btn': makeEl('storage-delete-btn'),
      'storage-inline-room-field': makeEl('storage-inline-room-field'),
      'storage-more-details': makeEl('storage-more-details'),
      'storage-type-segmented': makeEl('storage-type-segmented'),
      'seg-room': makeEl('seg-room'),
      'seg-unit': makeEl('seg-unit'),
      'seg-box': makeEl('seg-box'),
      'seg-drawer': makeEl('seg-drawer'),
      'storage-modal-title': makeEl('storage-modal-title'),
      'room-emoji-field': makeEl('room-emoji-field'),
      'room-emoji-input': makeEl('room-emoji-input'),
      'storage-parent-field': makeEl('storage-parent-field'),
      'storage-parent-label': makeEl('storage-parent-label'),
      'storage-parent-select': makeEl('storage-parent-select'),
      'storage-parent-pill-bar': makeEl('storage-parent-pill-bar'),
      'storage-parent-pill-name': makeEl('storage-parent-pill-name'),
      'storage-name-label': makeEl('storage-name-label'),
      'storage-label-field': makeEl('storage-label-field'),
      'multi-drawer-box': makeEl('multi-drawer-box'),
    }};

    globalThis.document = {{
      readyState: 'complete',
      documentElement: {{ setAttribute() {{}}, getAttribute: () => 'dark' }},
      activeElement: null,
      fullscreenElement: null,
      getElementById: (id) => elements[id] || null,
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener() {{}},
      createElement: (tag) => makeEl(tag),
    }};
    globalThis.window = {{
      innerWidth: 1280,
      location: {{ host: 'localhost:8000', hash: '#/', origin: 'http://localhost:8000' }},
      history: {{ pushState() {{}} }},
      addEventListener() {{}},
      matchMedia: () => ({{ matches: false, addEventListener() {{}} }}),
      confirm: () => true,
    }};
    Object.defineProperty(globalThis, 'navigator', {{
      value: {{ userAgent: 'Mozilla/5.0 Windows NT 10.0', maxTouchPoints: 0 }},
      configurable: true,
    }});
    globalThis.window.navigator = globalThis.navigator;

    const stateMod = await import('file://{js_dir}/state.js');
    const views = await import('file://{js_dir}/views.js');
    const modals = await import('file://{js_dir}/modals.js');
    const mobileViews = await import('file://{js_dir}/mobile-views.js');

    const nestedBox = {{
      id: 30,
      name: 'Inner Pouch',
      location_type: 'box',
      parent_id: 20,
      full_path: 'Bedroom > Cable Box > Inner Pouch',
      children: [],
      photos: [],
    }};
    const looseBox = {{
      id: 20,
      name: 'Cable Box',
      location_type: 'box',
      placement: 'On floor beside dresser and wall',
      context_photo: '/uploads/originals/spot_20.jpg',
      parent_id: 1,
      full_path: 'Bedroom > Cable Box',
      children: [nestedBox],
      photos: [],
    }};
    const dresser = {{
      id: 10,
      name: 'Dresser',
      location_type: 'container',
      parent_id: 1,
      full_path: 'Bedroom > Dresser',
      children: [],
      photos: [],
    }};
    const room = {{
      id: 1,
      name: 'Bedroom',
      location_type: 'room',
      parent_id: null,
      full_path: 'Bedroom',
      children: [dresser, looseBox],
      photos: [],
    }};

    const looseItem = {{
      id: 101,
      name: 'Desk Lamp',
      location_id: 1,
      placement: 'On the desk',
    }};
    const boxItem = {{
      id: 102,
      name: 'USB-C Hub',
      location_id: 20,
      placement: null,
    }};

    stateMod.state.locations = [room];
    stateMod.state.items = [looseItem, boxItem];
    stateMod.indexLocations();

    // 1. renderRoomView keeps looseBox (even with nested child) in "Loose boxes" below "Storage containers"
    views.renderRoomView(1);
    const roomHtml = elements['app-workspace'].innerHTML;
    if (!roomHtml.includes('+ Add box') || !roomHtml.includes('Scan box')) {{
      throw new Error('Expected renderRoomView to expose + Add box and Scan box actions');
    }}
    const containersIdx = roomHtml.indexOf('<h2 class="home-section-title">Storage containers</h2>');
    const looseBoxesIdx = roomHtml.indexOf('<h2 class="home-section-title">Loose boxes</h2>');
    if (containersIdx === -1 || looseBoxesIdx === -1 || looseBoxesIdx < containersIdx) {{
      throw new Error('Expected renderRoomView to render Loose boxes section below Storage containers');
    }}
    const containersSection = roomHtml.slice(containersIdx, looseBoxesIdx);
    if (containersSection.includes('Cable Box')) {{
      throw new Error('Expected Cable Box (location_type=box) to stay out of furniture Storage containers');
    }}
    if (containersSection.includes('0 drawers')) {{
      throw new Error('Expected 0-drawer container card to hide "0 drawers"');
    }}
    if (!containersSection.includes('Move to Loose boxes')) {{
      throw new Error('Expected 0-drawer container card to offer Move to Loose boxes');
    }}
    if (!roomHtml.includes('On floor beside dresser and wall')) {{
      throw new Error('Expected looseBox placement to render in room view');
    }}
    if (!roomHtml.includes('On the desk')) {{
      throw new Error('Expected looseItem placement to render in room view');
    }}

    // 1b. Room with only furniture containers still renders the Loose boxes section below Storage containers
    const roomNoBoxes = {{ ...room, id: 2, children: [dresser] }};
    stateMod.state.locations = [roomNoBoxes];
    stateMod.indexLocations();
    views.renderRoomView(2);
    const roomNoBoxesHtml = elements['app-workspace'].innerHTML;
    if (!roomNoBoxesHtml.includes('Loose boxes') || !roomNoBoxesHtml.includes('loose-boxes-empty-bar')) {{
      throw new Error('Expected Loose boxes section to render below Storage containers even when empty');
    }}
    stateMod.state.locations = [room];
    stateMod.indexLocations();

    // 1c. 0-drawer container offers "Move to Loose boxes" in container view
    views.renderStorageUnitView(10);
    const unitHtml = elements['app-workspace'].innerHTML;
    if (!unitHtml.includes('Move to Loose boxes')) {{
      throw new Error('Expected 0-drawer container to offer Move to Loose boxes');
    }}

    // 1d. Adding a loose box puts "Photo of where it sits (Optional)" upfront
    modals.openAddStorageModal(1, 'box', {{ lockType: true }});
    if (elements['storage-spot-photo-field'].parentElement?.id !== 'storage-primary-photo-slot') {{
      throw new Error('Expected box spot photo field to be upfront in storage-primary-photo-slot');
    }}
    if (!elements['storage-spot-photo-title'].textContent.includes('where it sits')) {{
      throw new Error('Expected box spot photo title to mention where it sits');
    }}

    // 2. renderDrawerCard shows placement pill & spot photo indicator
    const cardHtml = views.renderDrawerCard(looseBox);
    if (!cardHtml.includes('On floor beside dresser and wall')) {{
      throw new Error('Expected renderDrawerCard to display placement');
    }}
    if (!cardHtml.includes('Where it sits') || !cardHtml.includes('/uploads/originals/spot_20.jpg')) {{
      throw new Error('Expected renderDrawerCard to show spot photo thumbnail');
    }}

    // 2b. renderDrawerView shows Where it sits spot photo on box view
    views.renderDrawerView(20);
    const drawerHtml = elements['app-workspace'].innerHTML;
    if (!drawerHtml.includes('Where it sits') || !drawerHtml.includes('/uploads/originals/spot_20.jpg')) {{
      throw new Error('Expected renderDrawerView to display box spot photo');
    }}

    // 3. renderItemCard shows placement for loose item and item inside loose box
    const looseCard = views.renderItemCard(looseItem);
    const boxCard = views.renderItemCard(boxItem);
    if (!looseCard.includes('On the desk')) {{
      throw new Error('Expected renderItemCard to show loose item placement');
    }}
    if (!boxCard.includes('On floor beside dresser and wall')) {{
      throw new Error('Expected renderItemCard to show parent box placement');
    }}

    // 4. renderMobileFindView shows placement pill on search results
    globalThis.window.innerWidth = 390;
    mobileViews.touchCaptureState.findQuery = 'desk';
    mobileViews.touchCaptureState.findResults = [looseItem, boxItem];
    mobileViews.renderMobileFindView();
    const mobileHtml = elements['mobile-find-results'].innerHTML;
    if (!mobileHtml.includes('On the desk') || !mobileHtml.includes('On floor beside dresser and wall')) {{
      throw new Error(`Expected mobile search results to show placement pills, got: ${{mobileHtml}}`);
    }}

    process.exit(0);
    """
    proc = subprocess.run([node_exe, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=20)
    assert proc.returncode == 0, f"Frontend room placement behavioral test failed:\n{proc.stderr}"
