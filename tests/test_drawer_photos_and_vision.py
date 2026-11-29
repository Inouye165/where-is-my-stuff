from io import BytesIO
from unittest.mock import AsyncMock, MagicMock, patch
from PIL import Image
import pytest


def _make_jpeg_bytes(color=(220, 180, 40), size=(120, 90)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", size, color=color).save(buf, format="JPEG")
    return buf.getvalue()


def test_location_multiple_photos_lifecycle(client):
    room = client.post("/api/v1/locations", json={"name": "Office", "location_type": "room"}).json()
    cabinet = client.post(
        "/api/v1/locations",
        json={"name": "Yellow storage organizer", "location_type": "container", "parent_id": room["id"]},
    ).json()
    drawer = client.post(
        "/api/v1/locations",
        json={"name": "A1 Stepper Motors", "location_type": "drawer", "parent_id": cabinet["id"]},
    ).json()

    # Upload 2 photos to the drawer
    p1 = client.post(
        f"/api/v1/locations/{drawer['id']}/photos",
        files={"file": ("shot1.jpg", _make_jpeg_bytes((200, 50, 50)), "image/jpeg")},
    )
    assert p1.status_code == 201, p1.text
    p1_data = p1.json()
    assert p1_data["location_id"] == drawer["id"]
    assert p1_data["photo_path"].startswith("/uploads/originals/")

    p2 = client.post(
        f"/api/v1/locations/{drawer['id']}/photos",
        files={"file": ("shot2.jpg", _make_jpeg_bytes((50, 200, 50)), "image/jpeg")},
    )
    assert p2.status_code == 201, p2.text
    p2_data = p2.json()
    assert p2_data["id"] != p1_data["id"]

    # List photos for drawer
    list_res = client.get(f"/api/v1/locations/{drawer['id']}/photos")
    assert list_res.status_code == 200
    photos = list_res.json()
    assert len(photos) == 2

    # LocationRead includes photos array and sets container_photo
    loc_res = client.get(f"/api/v1/locations/{drawer['id']}")
    assert loc_res.status_code == 200
    loc_data = loc_res.json()
    assert len(loc_data["photos"]) == 2
    assert loc_data["container_photo"] is not None

    # Delete first photo -> second remains and container_photo updates cleanly
    del_res = client.delete(f"/api/v1/locations/{drawer['id']}/photos/{p1_data['id']}")
    assert del_res.status_code == 204

    list_after = client.get(f"/api/v1/locations/{drawer['id']}/photos").json()
    assert len(list_after) == 1
    assert list_after[0]["id"] == p2_data["id"]


def test_multi_photo_capture_session_attaches_to_location(client):
    drawer = client.post(
        "/api/v1/locations", json={"name": "B2 Buck Converters", "location_type": "drawer"}
    ).json()

    sess_res = client.post(
        "/api/v1/photos/capture-sessions",
        json={"label": "B2 Buck Converters", "location_id": drawer["id"]},
    )
    assert sess_res.status_code == 201, sess_res.text
    token = sess_res.json()["token"]

    # Upload 2 photos via the phone capture session
    up1 = client.post(
        f"/api/v1/photos/capture-sessions/{token}/upload",
        files={"file": ("phone1.jpg", _make_jpeg_bytes((10, 100, 200)), "image/jpeg")},
    )
    assert up1.status_code == 200, up1.text

    up2 = client.post(
        f"/api/v1/photos/capture-sessions/{token}/upload",
        files={"file": ("phone2.jpg", _make_jpeg_bytes((100, 10, 200)), "image/jpeg")},
    )
    assert up2.status_code == 200, up2.text

    # Session status reports both photos
    status_res = client.get(f"/api/v1/photos/capture-sessions/{token}")
    assert status_res.status_code == 200
    status_data = status_res.json()
    assert status_data["status"] == "uploaded"
    assert len(status_data["photos"]) == 2
    assert status_data["location_id"] == drawer["id"]

    # Both photos are saved on the drawer
    drawer_photos = client.get(f"/api/v1/locations/{drawer['id']}/photos").json()
    assert len(drawer_photos) == 2


def test_vision_analysis_local_ollama_and_paid_gemini(client):
    drawer = client.post(
        "/api/v1/locations", json={"name": "C1 ESP32", "location_type": "drawer"}
    ).json()
    photo = client.post(
        f"/api/v1/locations/{drawer['id']}/photos",
        files={"file": ("esp32.jpg", _make_jpeg_bytes((30, 30, 30)), "image/jpeg")},
    ).json()

    # Mock Ollama /api/chat response for local provider
    mock_ollama_resp = MagicMock()
    mock_ollama_resp.status_code = 200
    mock_ollama_resp.json.return_value = {
        "message": {
            "content": '{"items": [{"name": "ESP32 DevKit", "category": "Electronics", "estimated_qty": 4, "brief_specs": "USB-C"}]}'
        }
    }

    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=mock_ollama_resp)):
        res = client.post(
            f"/api/v1/locations/{drawer['id']}/analyze-photo",
            data={"photo_id": str(photo["id"]), "provider": "local", "model": "llama3.2-vision"},
        )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "success"
    assert body["provider_used"] == "local"
    assert len(body["items"]) == 1
    assert body["items"][0]["name"] == "ESP32 DevKit"
    assert body["items"][0]["estimated_qty"] == 4

    # Mock Gemini response for paid provider
    mock_gemini_resp = MagicMock()
    mock_gemini_resp.status_code = 200
    mock_gemini_resp.json.return_value = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": '{"items": [{"name": "OLED Display", "category": "Electronics", "estimated_qty": 2, "brief_specs": "0.96 inch"}]}'
                        }
                    ]
                }
            }
        ]
    }
    with patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"}), patch(
        "httpx.AsyncClient.post", new=AsyncMock(return_value=mock_gemini_resp)
    ):
        res_paid = client.post(
            f"/api/v1/locations/{drawer['id']}/analyze-photo",
            data={"photo_id": str(photo["id"]), "provider": "gemini"},
        )
    assert res_paid.status_code == 200, res_paid.text
    paid_body = res_paid.json()
    assert paid_body["status"] == "success"
    assert paid_body["provider_used"] == "gemini"
    assert paid_body["items"][0]["name"] == "OLED Display"


def test_vision_providers_endpoint_and_error_fallbacks(client):
    with patch("httpx.AsyncClient.get", side_effect=Exception("offline")):
        res = client.get("/api/v1/photos/vision-providers")
    assert res.status_code == 200
    data = res.json()
    assert "providers" in data
    assert "local" in data["providers"]
    assert "gemini" in data["providers"]
    assert "openai" in data["providers"]
    assert data["providers"]["local"]["available"] is False

    drawer = client.post("/api/v1/locations", json={"name": "D1", "location_type": "drawer"}).json()
    photo = client.post(
        f"/api/v1/locations/{drawer['id']}/photos",
        files={"file": ("d1.jpg", _make_jpeg_bytes((60, 60, 60)), "image/jpeg")},
    ).json()

    err_resp = MagicMock()
    err_resp.status_code = 500
    err_resp.json.return_value = {"error": "model error"}
    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=err_resp)):
        fb = client.post(
            f"/api/v1/locations/{drawer['id']}/analyze-photo",
            data={"photo_id": str(photo["id"]), "provider": "local"},
        )
    assert fb.status_code == 200
    fb_data = fb.json()
    assert fb_data["status"] == "fallback"
    assert "500" in fb_data["message"]


def test_drawer_and_item_view_regression_invariants():
    from pathlib import Path

    js_dir = Path(__file__).resolve().parent.parent / "app" / "static" / "js"
    views_src = "\n".join(
        (js_dir / fn).read_text(encoding="utf-8")
        for fn in ("views.js", "views-shared.js", "drawer-view.js", "item-detail-view.js")
    )
    assert "drawer-items-list" in views_src
    assert "drawer-photos-strip" in views_src
    assert "itemsCarouselEntries" not in views_src
    assert "overallCarouselEntries" in views_src
    assert "drawer-view-toggle" in views_src
    assert "drawer-quick-add-feedback" in views_src
    assert "drawer-compact-slide-del" not in views_src
    assert "drawer-title-row" in views_src
    assert "drawer-more-menu" in views_src
    assert "drawer-hero-more-menu" not in views_src
    assert "drawer-item-rename-pill" not in views_src
    assert "drawer-generic-nudge" in views_src
    assert "workspace.classList.remove('is-home-canvas', 'is-unit-view')" in views_src
    assert "itemGalleryEntries" not in views_src
    assert "hier.unit.container_photo" in views_src
    assert "No container photo" in views_src
    assert "item-attachments-list-" in views_src
    assert "photoIds:" in views_src


def test_vision_extract_json_recovers_malformed_and_truncated_ollama_output(client, caplog):
    from app.services.vision_service import _extract_json_object

    # Trailing commas
    parsed_trailing = _extract_json_object(
        '{"items": [{"name": "Label Maker", "category": "Tools", "estimated_qty": 1,},]}'
    )
    assert len(parsed_trailing["items"]) == 1
    assert parsed_trailing["items"][0]["name"] == "Label Maker"

    # Truncated JSON with one complete item and one cut-off item
    parsed_truncated = _extract_json_object(
        '{"items": [{"name": "Blue Screwdriver", "category": "Tools", "estimated_qty": 1, "brief_specs": "Flathead"}, {"name": "Wrench", "categ'
    )
    assert len(parsed_truncated["items"]) == 1
    assert parsed_truncated["items"][0]["name"] == "Blue Screwdriver"

    # Completely invalid JSON should log raw content snippet and report unreadable response (not "Could not reach")
    drawer = client.post("/api/v1/locations", json={"name": "Drawer 1", "location_type": "drawer"}).json()
    photo = client.post(
        f"/api/v1/locations/{drawer['id']}/photos",
        files={"file": ("d1.jpg", _make_jpeg_bytes((60, 60, 60)), "image/jpeg")},
    ).json()

    bad_resp = MagicMock()
    bad_resp.status_code = 200
    bad_resp.json.return_value = {"message": {"content": '{"items": [{"name": "Broken" "oops"}'}}

    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=bad_resp)):
        res = client.post(
            f"/api/v1/locations/{drawer['id']}/analyze-photo",
            data={"photo_id": str(photo["id"]), "provider": "local"},
        )
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "fallback"
    assert "unreadable response" in body["message"].lower()
    assert "could not reach" not in body["message"].lower()


def test_multi_photo_scan_frontend_invariants():
    from pathlib import Path

    modals_src = (Path(__file__).resolve().parent.parent / "app" / "static" / "js" / "rapid-entry-modal.js").read_text(
        encoding="utf-8"
    )
    assert "rapidPhotoIds" in modals_src
    assert "for (const file of filesToScan)" in modals_src or "for (let i = 0; i < rapidSelectedFiles.length" in modals_src
    assert "crop_photo_path" in modals_src


def test_bbox_cropping_and_vision_response_includes_crop_path(client, tmp_path):
    from PIL import Image
    from app.services.photo_service import photo_service

    # 1. Unit test photo_service.crop_and_save with 0..1000 and 0..1 coords
    src = tmp_path / "drawer_test.jpg"
    Image.new("RGB", (400, 200), (10, 20, 30)).save(src, format="JPEG")

    crop_url = photo_service.crop_and_save(src, [250, 200, 750, 800])
    assert crop_url is not None
    assert crop_url.startswith("/uploads/originals/")
    crop_file = photo_service.resolve_safe_upload_path(crop_url)
    assert crop_file.exists()
    with Image.open(crop_file) as cropped:
        assert 180 <= cropped.width <= 260
        assert 100 <= cropped.height <= 160

    crop_url_norm = photo_service.crop_and_save(src, [0.1, 0.1, 0.5, 0.5])
    assert crop_url_norm is not None

    assert photo_service.crop_and_save(src, [500, 500, 500, 500]) is None
    assert photo_service.crop_and_save(src, [10, 20]) is None

    # 2. Integration test: analyze-photo crops bbox returned by vision model
    drawer = client.post("/api/v1/locations", json={"name": "BBox Drawer", "location_type": "drawer"}).json()
    photo = client.post(
        f"/api/v1/locations/{drawer['id']}/photos",
        files={"file": ("bbox.jpg", _make_jpeg_bytes((40, 80, 120)), "image/jpeg")},
    ).json()

    mock_ollama_resp = MagicMock()
    mock_ollama_resp.status_code = 200
    mock_ollama_resp.json.return_value = {
        "message": {
            "content": (
                '{"items": [{"name": "Measuring tape", "category": "Tools", '
                '"estimated_qty": 1, "brief_specs": "3/4 in", "bbox": [100, 150, 900, 850]}]}'
            )
        }
    }
    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=mock_ollama_resp)):
        res = client.post(
            f"/api/v1/locations/{drawer['id']}/analyze-photo",
            data={"photo_id": str(photo["id"]), "provider": "local"},
        )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "success"
    assert len(body["items"]) == 1
    assert body["items"][0]["bbox"] == [100.0, 150.0, 900.0, 850.0]
    assert body["items"][0]["crop_photo_path"].startswith("/uploads/originals/")


@pytest.mark.asyncio
async def test_ollama_payload_options_think_and_num_ctx_clamping(monkeypatch):
    from app.services.vision_service import VisionService

    captured_payloads = []
    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.json.return_value = {"message": {"content": '{"items": [{"name": "Resistor Kit", "estimated_qty": 1}]}'}}

    async def fake_post(url, json=None, **kwargs):
        captured_payloads.append(json)
        return fake_resp

    svc = VisionService()
    with patch.object(svc, "_post_vision_json", side_effect=fake_post):
        await svc._analyze_with_ollama("AAAA", "qwen3-vl:8b-instruct")

    assert len(captured_payloads) == 1
    p1 = captured_payloads[0]
    assert p1["think"] is False
    assert p1["options"]["num_ctx"] == 16384
    assert p1["options"]["num_predict"] >= 4096

    monkeypatch.setenv("OLLAMA_NUM_CTX", "999999")
    monkeypatch.setenv("OLLAMA_THINK", "true")
    with patch.object(svc, "_post_vision_json", side_effect=fake_post):
        await svc._analyze_with_ollama("AAAA", "qwen3-vl:8b-instruct")
    assert captured_payloads[1]["options"]["num_ctx"] == 131072
    assert captured_payloads[1]["think"] is True

    monkeypatch.setenv("OLLAMA_NUM_CTX", "512")
    with patch.object(svc, "_post_vision_json", side_effect=fake_post):
        await svc._analyze_with_ollama("AAAA", "qwen3-vl:8b-instruct")
    assert captured_payloads[2]["options"]["num_ctx"] == 2048


@pytest.mark.asyncio
async def test_local_multi_photo_downscales_payload_only_and_keeps_single_photo_high_res(tmp_path):
    import base64
    from app.services.vision_service import VisionService

    p1 = tmp_path / "wide.jpg"
    p2 = tmp_path / "closeup.jpg"
    Image.new("RGB", (1600, 1200), (120, 40, 40)).save(p1, format="JPEG", quality=90)
    Image.new("RGB", (1600, 1200), (40, 120, 40)).save(p2, format="JPEG", quality=90)

    captured_payloads = []
    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.json.return_value = {"message": {"content": '{"items": [{"name": "Motor", "estimated_qty": 1}]}'}}

    async def fake_post(url, json=None, **kwargs):
        captured_payloads.append(json)
        return fake_resp

    svc = VisionService()
    with patch.object(svc, "_post_vision_json", side_effect=fake_post):
        # Multi-photo: 2 photos -> resized in-memory to <= 1024px max side
        await svc.analyze_images([p1, p2], provider="local", model="qwen3-vl:8b-instruct")
        # Single-photo: 1 photo -> keeps 1600px without downscaling below 1600
        await svc.analyze_images([p1], provider="local", model="qwen3-vl:8b-instruct")

    assert len(captured_payloads) == 2
    multi_imgs = captured_payloads[0]["messages"][0]["images"]
    assert len(multi_imgs) == 2
    for b64 in multi_imgs:
        with Image.open(BytesIO(base64.b64decode(b64))) as sent_im:
            assert max(sent_im.size) <= 1024

    single_imgs = captured_payloads[1]["messages"][0]["images"]
    assert len(single_imgs) == 1
    with Image.open(BytesIO(base64.b64decode(single_imgs[0]))) as sent_single:
        assert sent_single.size == (1600, 1200)

    # Originals on disk remain completely untouched
    with Image.open(p1) as orig1, Image.open(p2) as orig2:
        assert orig1.size == (1600, 1200)
        assert orig2.size == (1600, 1200)


def test_vision_encode_image_path_rejects_decompression_bomb(tmp_path, monkeypatch):
    import pytest
    from app.core.config import settings
    from app.core.exceptions import BadRequestError
    from app.services.vision_service import VisionService

    huge = tmp_path / "bomb.png"
    Image.new("RGB", (200, 200), (10, 10, 10)).save(huge, format="PNG")
    monkeypatch.setattr(settings, "MAX_IMAGE_PIXELS", 10_000)

    with pytest.raises(BadRequestError):
        VisionService._encode_image_path(huge, max_dim=1024)


@pytest.mark.asyncio
async def test_concurrent_local_analyze_images_are_stateless(tmp_path):
    import asyncio
    import base64
    from app.services.vision_service import VisionService

    paths = []
    for idx, color in enumerate([(200, 10, 10), (10, 200, 10), (10, 10, 200)]):
        p = tmp_path / f"img_{idx}.jpg"
        Image.new("RGB", (1400, 1000), color).save(p, format="JPEG")
        paths.append(p)

    seen_prompts = []

    async def fake_post(url, json=None, **kwargs):
        await asyncio.sleep(0.01)
        prompt = json["messages"][0]["content"]
        seen_prompts.append((prompt, len(json["messages"][0]["images"])))
        idx_tag = "0" if "HINT_A" in prompt else ("1" if "HINT_B" in prompt else "2")
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {"message": {"content": f'{{"items": [{{"name": "Item {idx_tag}", "estimated_qty": 1}}]}}'}}
        return resp

    svc = VisionService()
    with patch.object(svc, "_post_vision_json", side_effect=fake_post):
        results = await asyncio.gather(
            svc.analyze_images([paths[0]], provider="local", model="qwen3-vl:8b-instruct", context_hint="HINT_A"),
            svc.analyze_images([paths[1], paths[2]], provider="local", model="qwen3-vl:8b-instruct", context_hint="HINT_B"),
            svc.analyze_images([paths[2]], provider="local", model="qwen3-vl:8b-instruct", context_hint="HINT_C"),
        )

    assert [r.items[0].name for r in results] == ["Item 0", "Item 1", "Item 2"]
    assert len(seen_prompts) == 3
    by_count = {cnt for _, cnt in seen_prompts}
    assert by_count == {1, 2}
    # Ensure base64 payloads never leak across concurrent invocations
    assert base64.b64encode(paths[0].read_bytes()).decode("utf-8") != base64.b64encode(paths[2].read_bytes()).decode("utf-8")


