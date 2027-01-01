import io

from PIL import Image
import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from starlette.datastructures import Headers

from app.core.config import settings
from app.core.security import is_same_origin_mutation
from app.models.item import Item
from app.services.capture_session_service import capture_session_service
from app.services.image_lookup_service import import_images_for_location
from app.services.photo_service import photo_service


def _jpeg_bytes(color=(30, 120, 200), size=(64, 64)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color=color).save(buf, format="JPEG")
    return buf.getvalue()


def _upload_photo(client, color=(30, 120, 200), filename="photo.jpg") -> dict:
    resp = client.post(
        "/api/v1/photos/upload",
        files={"file": (filename, _jpeg_bytes(color=color), "image/jpeg")},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_p0_1_room_delete_preserves_loose_box_with_photo_and_items(client):
    room = client.post("/api/v1/locations", json={"name": "Test Room", "location_type": "room"}).json()
    up = _upload_photo(client, color=(180, 70, 50), filename="box.jpg")
    photo_url = up["original_path"]
    photo_disk = photo_service.resolve_safe_upload_path(photo_url)
    assert photo_disk.exists()

    box = client.post(
        "/api/v1/locations",
        json={
            "name": "Loose Box",
            "location_type": "box",
            "parent_id": room["id"],
            "container_photo": photo_url,
        },
    ).json()
    item = client.post(
        "/api/v1/items",
        json={"name": "Multimeter", "location_id": box["id"]},
    ).json()

    del_resp = client.delete(f"/api/v1/locations/{room['id']}")
    assert del_resp.status_code == 204

    box_after = client.get(f"/api/v1/locations/{box['id']}")
    assert box_after.status_code == 200
    assert box_after.json()["parent_id"] is None
    assert box_after.json()["container_photo"] == photo_url
    assert photo_disk.exists()
    assert client.get(f"/api/v1/items/{item['id']}").json()["location_id"] == box["id"]


def test_p0_2_grid_merge_preserves_photos_and_description_and_rejects_kept_overlap(client):
    container = client.post(
        "/api/v1/locations",
        json={"name": "Organizer", "location_type": "container", "grid_rows": 2, "grid_cols": 2},
    ).json()
    slot_a = client.post(
        "/api/v1/locations",
        json={
            "name": "A1",
            "description": "Top left",
            "location_type": "drawer",
            "parent_id": container["id"],
            "grid_row": 1,
            "grid_col": 1,
        },
    ).json()
    slot_b = client.post(
        "/api/v1/locations",
        json={
            "name": "B1",
            "description": "M3 nuts",
            "location_type": "drawer",
            "parent_id": container["id"],
            "grid_row": 1,
            "grid_col": 2,
        },
    ).json()

    b_photo = client.post(
        f"/api/v1/locations/{slot_b['id']}/photos",
        files={"file": ("b_nuts.jpg", _jpeg_bytes((20, 160, 80)), "image/jpeg")},
    )
    assert b_photo.status_code == 201
    b_photo_url = b_photo.json()["photo_path"]
    b_photo_disk = photo_service.resolve_safe_upload_path(b_photo_url)
    assert b_photo_disk.exists()

    item_b = client.post(
        "/api/v1/items",
        json={"name": "M3 Lock Nut", "location_id": slot_b["id"]},
    ).json()

    # Reject overlapping kept_ids and merge_from_ids
    bad_merge = client.put(
        f"/api/v1/locations/{container['id']}/grid",
        json={
            "grid_rows": 2,
            "grid_cols": 2,
            "slots": [
                {
                    "id": slot_a["id"],
                    "name": "A1",
                    "location_type": "drawer",
                    "grid_row": 1,
                    "grid_col": 1,
                    "merge_from_ids": [slot_b["id"]],
                },
                {
                    "id": slot_b["id"],
                    "name": "B1",
                    "location_type": "drawer",
                    "grid_row": 1,
                    "grid_col": 2,
                },
            ],
        },
    )
    assert bad_merge.status_code == 400

    # Valid merge of B into A preserves items, gallery photos, disk file, and description
    ok_merge = client.put(
        f"/api/v1/locations/{container['id']}/grid",
        json={
            "grid_rows": 2,
            "grid_cols": 2,
            "slots": [
                {
                    "id": slot_a["id"],
                    "name": "A1-B1",
                    "location_type": "drawer",
                    "grid_row": 1,
                    "grid_col": 1,
                    "grid_col_span": 2,
                    "merge_from_ids": [slot_b["id"]],
                }
            ],
        },
    )
    assert ok_merge.status_code == 200, ok_merge.text

    assert client.get(f"/api/v1/items/{item_b['id']}").json()["location_id"] == slot_a["id"]
    a_photos = client.get(f"/api/v1/locations/{slot_a['id']}/photos").json()
    assert any(p["photo_path"] == b_photo_url for p in a_photos)
    assert b_photo_disk.exists()
    a_after = client.get(f"/api/v1/locations/{slot_a['id']}").json()
    assert "Top left" in (a_after["description"] or "")
    assert "M3 nuts" in (a_after["description"] or "")


@pytest.mark.asyncio
async def test_p0_3_batch_image_lookup_preserves_shared_file_and_cleans_on_commit_error(
    client, db_session, monkeypatch
):
    from app.services.inventory_service import inventory_service

    loc = client.post("/api/v1/locations", json={"name": "Parts Drawer", "location_type": "drawer"}).json()
    item1 = client.post("/api/v1/items", json={"name": "Widget 1", "location_id": loc["id"]}).json()
    item2 = client.post("/api/v1/items", json={"name": "Widget 2", "location_id": loc["id"]}).json()

    saved_shared = _upload_photo(client, color=(90, 40, 200), filename="shared.jpg")["original_path"]
    shared_disk = photo_service.resolve_safe_upload_path(saved_shared)
    assert shared_disk.exists()

    async def fake_batch_shared(candidates):
        # Simulate item1 being deleted concurrently before _apply_photos runs
        assert client.delete(f"/api/v1/items/{item1['id']}").status_code == 204
        return {item1["id"]: saved_shared, item2["id"]: saved_shared}

    bind = db_session.get_bind()
    res = await import_images_for_location(bind, loc["id"], batch_lookup_fn=fake_batch_shared)
    assert res.updated_count == 1
    assert shared_disk.exists()
    with Session(bind=bind) as check_db:
        refreshed_item2 = check_db.get(Item, item2["id"])
        assert refreshed_item2 is not None
        assert refreshed_item2.item_photo == saved_shared

    # Unexpected failure in _apply_photos must clean up unreferenced downloaded files
    leaked_url = _upload_photo(client, color=(10, 200, 120), filename="leak.jpg")["original_path"]
    leaked_disk = photo_service.resolve_safe_upload_path(leaked_url)
    assert leaked_disk.exists()

    async def fake_batch_fail(candidates):
        return {item2["id"]: leaked_url}

    def boom_update(*args, **kwargs):
        raise RuntimeError("simulated commit failure")

    monkeypatch.setattr(inventory_service, "update", boom_update)
    with pytest.raises(RuntimeError, match="simulated commit failure"):
        await import_images_for_location(bind, loc["id"], force=True, batch_lookup_fn=fake_batch_fail)
    assert not leaked_disk.exists()


def test_p0_4_csrf_same_origin_enforces_scheme_and_default_ports(monkeypatch):
    monkeypatch.setattr(settings, "TRUST_LOCAL_PROXY_HEADERS", True)
    monkeypatch.setattr(settings, "CORS_ALLOWED_ORIGINS", [])

    # Reject scheme/port mismatches on default HTTPS port
    assert (
        is_same_origin_mutation(
            Headers({"host": "mybox.ts.net", "origin": "http://mybox.ts.net"}),
            "https",
            "100.64.0.1",
        )
        is False
    )
    assert (
        is_same_origin_mutation(
            Headers({"host": "mybox.ts.net", "origin": "http://mybox.ts.net:3000"}),
            "https",
            "100.64.0.1",
        )
        is False
    )
    assert (
        is_same_origin_mutation(
            Headers({"host": "mybox.ts.net:443", "origin": "http://mybox.ts.net"}),
            "https",
            "100.64.0.1",
        )
        is False
    )
    assert (
        is_same_origin_mutation(
            Headers({"host": "mybox.ts.net", "origin": "https://mybox.ts.net:8443"}),
            "https",
            "100.64.0.1",
        )
        is False
    )
    # Reject proxied HTTPS (via loopback proxy) when origin is http
    assert (
        is_same_origin_mutation(
            Headers({"host": "mybox.ts.net", "origin": "http://mybox.ts.net", "x-forwarded-proto": "https"}),
            "http",
            "127.0.0.1",
        )
        is False
    )
    assert (
        is_same_origin_mutation(
            Headers({"host": "mybox.ts.net", "origin": "http://mybox.ts.net:3000", "x-forwarded-proto": "https"}),
            "http",
            "127.0.0.1",
        )
        is False
    )

    # Valid same-origin HTTPS requests pass
    assert (
        is_same_origin_mutation(
            Headers({"host": "mybox.ts.net", "origin": "https://mybox.ts.net"}),
            "https",
            "100.64.0.1",
        )
        is True
    )
    assert (
        is_same_origin_mutation(
            Headers({"host": "mybox.ts.net", "origin": "https://mybox.ts.net:443"}),
            "https",
            "100.64.0.1",
        )
        is True
    )
    assert (
        is_same_origin_mutation(
            Headers({"host": "mybox.ts.net", "origin": "https://mybox.ts.net", "x-forwarded-proto": "https"}),
            "http",
            "127.0.0.1",
        )
        is True
    )


def test_p0_5_capture_session_upload_rolls_back_atomically_on_mark_uploaded_error(client, monkeypatch):
    from app.models.session import CaptureSessionRecord

    loc = client.post("/api/v1/locations", json={"name": "Capture Drawer", "location_type": "drawer"}).json()
    sess = client.post("/api/v1/photos/capture-sessions", json={"location_id": loc["id"]}).json()
    token = sess["token"]

    orig_before = set(settings.ORIGINALS_DIR.iterdir())
    thumb_before = set(settings.THUMBNAILS_DIR.iterdir())

    def fail_mark_uploaded(db, tok, *args, **kwargs):
        # Trigger a real ORM flush failure (NOT NULL violation) so session enters PendingRollbackError.
        rec = db.get(CaptureSessionRecord, tok)
        assert rec is not None
        rec.status = None  # type: ignore[assignment]
        db.flush()

    monkeypatch.setattr(capture_session_service, "mark_uploaded", fail_mark_uploaded)
    resp = client.post(
        f"/api/v1/photos/capture-sessions/{token}/upload",
        files={"file": ("shot.jpg", _jpeg_bytes((120, 60, 180)), "image/jpeg")},
    )
    assert resp.status_code >= 400
    assert client.get(f"/api/v1/locations/{loc['id']}/photos").json() == []
    assert set(settings.ORIGINALS_DIR.iterdir()) == orig_before
    assert set(settings.THUMBNAILS_DIR.iterdir()) == thumb_before


def test_p0_6_rotate_main_item_photo_syncs_item_and_after_commit_permission_error_returns_200(client, monkeypatch):
    loc = client.post("/api/v1/locations", json={"name": "Bench", "location_type": "drawer"}).json()
    up = _upload_photo(client, color=(200, 100, 40), filename="main.jpg")
    orig_url = up["original_path"]
    orig_disk = photo_service.resolve_safe_upload_path(orig_url)
    assert orig_disk.exists()

    item = client.post(
        "/api/v1/items",
        json={"name": "Scope", "location_id": loc["id"], "item_photo": orig_url},
    ).json()
    att = client.post(
        f"/api/v1/items/{item['id']}/attachments/from-photo",
        json={"photo_path": orig_url, "thumbnail_path": up["thumbnail_path"], "set_as_main": True},
    )
    assert att.status_code == 201, att.text
    att_id = att.json()["id"]

    rot = client.post(
        f"/api/v1/items/{item['id']}/attachments/{att_id}/rotate",
        json={"rotation_deg": 90},
    )
    assert rot.status_code == 200, rot.text
    new_url = rot.json()["file_path"]
    assert new_url != orig_url
    assert photo_service.resolve_safe_upload_path(new_url).exists()
    assert client.get(f"/api/v1/items/{item['id']}").json()["item_photo"] == new_url
    assert not orig_disk.exists()

    # Simulated Windows PermissionError during after_commit cleanup must still return 200
    def locked_cleanup(*args, **kwargs):
        raise PermissionError("WinError 32: file is being used by another process")

    monkeypatch.setattr(photo_service, "cleanup_unreferenced_photo", locked_cleanup)
    rot2 = client.post(
        f"/api/v1/items/{item['id']}/attachments/{att_id}/rotate",
        json={"rotation_deg": 90},
    )
    assert rot2.status_code == 200, rot2.text
    new_url_2 = rot2.json()["file_path"]
    assert new_url_2 != new_url
    assert client.get(f"/api/v1/items/{item['id']}").json()["item_photo"] == new_url_2


def test_p0_7_convert_item_to_box_preserves_extra_photos_and_blocks_pdf_loss(client):
    loc = client.post("/api/v1/locations", json={"name": "Shelf", "location_type": "container"}).json()
    cover_up = _upload_photo(client, color=(40, 140, 220), filename="cover.jpg")
    extra_up = _upload_photo(client, color=(220, 140, 40), filename="extra.jpg")
    cover_url = cover_up["original_path"]
    extra_url = extra_up["original_path"]
    cover_disk = photo_service.resolve_safe_upload_path(cover_url)
    extra_disk = photo_service.resolve_safe_upload_path(extra_url)

    item = client.post(
        "/api/v1/items",
        json={"name": "Kit Box", "location_id": loc["id"], "item_photo": cover_url},
    ).json()
    extra_att = client.post(
        f"/api/v1/items/{item['id']}/attachments/from-photo",
        json={"photo_path": extra_url, "thumbnail_path": extra_up["thumbnail_path"]},
    )
    assert extra_att.status_code == 201
    pdf_att = client.post(
        f"/api/v1/items/{item['id']}/attachments",
        files={"file": ("manual.pdf", b"%PDF-1.4\n%manual\n", "application/pdf")},
    )
    assert pdf_att.status_code == 201
    pdf_disk = photo_service.resolve_safe_upload_path(pdf_att.json()["file_path"])
    assert pdf_disk.exists()

    # Non-image attachment blocks destructive conversion when keep_item_inside=False
    blocked = client.post(
        f"/api/v1/items/{item['id']}/convert-to-box",
        json={"box_name": "Kit Box", "keep_item_inside": False},
    )
    assert blocked.status_code == 400
    assert client.get(f"/api/v1/items/{item['id']}").status_code == 200
    assert pdf_disk.exists()

    # Removing PDF allows conversion; cover + extra image attachment migrate onto the box
    assert (
        client.delete(f"/api/v1/items/{item['id']}/attachments/{pdf_att.json()['id']}").status_code
        == 204
    )
    conv = client.post(
        f"/api/v1/items/{item['id']}/convert-to-box",
        json={"box_name": "Kit Box", "keep_item_inside": False},
    )
    assert conv.status_code == 201, conv.text
    box = conv.json()
    box_photo_paths = {p["photo_path"] for p in box["photos"]}
    assert cover_url in box_photo_paths
    assert extra_url in box_photo_paths
    assert cover_disk.exists()
    assert extra_disk.exists()
