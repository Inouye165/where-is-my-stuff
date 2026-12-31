"""Phase 10 Batch 3 tests for PERF-04, PERF-02, PERF-06, and PERF-07."""
from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

from app.core.config import settings


def test_perf04_selective_gzip_cache_control_and_asset_version(client):
    # /api/v1/health exposes deterministic asset_version hash
    h = client.get("/api/v1/health")
    assert h.status_code == 200
    assert isinstance(h.json().get("asset_version"), str)
    assert len(h.json()["asset_version"]) == 12

    # Static HTML/JS/CSS/SW use Cache-Control: no-cache and large text assets gzip
    for path in ("/", "/index.html", "/sw.js", "/js/app.js", "/css/app.css"):
        r = client.get(path, headers={"Accept-Encoding": "gzip"})
        assert r.status_code == 200, path
        assert r.headers.get("cache-control") == "no-cache", f"{path}: {r.headers.get('cache-control')}"
        if len(r.content) >= 1000:
            assert r.headers.get("content-encoding") == "gzip", f"{path} should be gzip-compressed"

    # Icons get long Cache-Control
    icon_resp = client.get("/icons/icon-192.png", headers={"Accept-Encoding": "gzip"})
    if icon_resp.status_code == 200:
        assert "max-age=" in (icon_resp.headers.get("cache-control") or "")
        assert icon_resp.headers.get("content-encoding") != "gzip"

    # Already-compressed uploaded JPEG/WebP media must NOT be gzip-compressed
    buf = io.BytesIO()
    Image.new("RGB", (200, 200), color=(30, 120, 210)).save(buf, format="JPEG")
    up = client.post(
        "/api/v1/photos/upload",
        files={"file": ("big.jpg", buf.getvalue(), "image/jpeg")},
    )
    assert up.status_code == 200
    orig_url = up.json()["original_path"]
    thumb_url = up.json()["thumbnail_path"]
    for media_url in (orig_url, thumb_url):
        mr = client.get(media_url, headers={"Accept-Encoding": "gzip"})
        assert mr.status_code == 200
        assert mr.headers.get("content-encoding") != "gzip", f"{media_url} should not be gzipped"
        cc = mr.headers.get("cache-control") or ""
        assert "private" in cc and "max-age=" in cc, f"{media_url}: {cc}"

    # Error responses on /uploads/ must NOT receive max-age caching
    err_media = client.get("/uploads/originals/does_not_exist_999.jpg")
    assert err_media.status_code == 404
    assert "max-age=" not in (err_media.headers.get("cache-control") or "")


def test_perf04_sw_and_app_update_banner_preserve_unsaved_input():
    static_dir = Path(__file__).resolve().parent.parent / "app" / "static"
    sw_text = (static_dir / "sw.js").read_text(encoding="utf-8")
    app_text = (static_dir / "js" / "app.js").read_text(encoding="utf-8")

    assert "wims-shell-v77" in sw_text
    assert "cache: 'no-cache'" in sw_text
    assert "SKIP_WAITING" in sw_text
    assert "updateViaCache: 'none'" in app_text
    assert "showSwUpdateBanner" in app_text
    assert "hasAnyUnsavedChanges" in app_text
    assert "userApprovedSwReload" in app_text
    assert "hadController" in app_text


def test_perf02_and_perf06_locations_tree_and_items_page_compact_mode(client):
    room = client.post("/api/v1/locations", json={"name": "PerfRoom", "location_type": "room"}).json()
    rack = client.post(
        "/api/v1/locations",
        json={"name": "PerfRack", "location_type": "container", "parent_id": room["id"]},
    ).json()
    drawer = client.post(
        "/api/v1/locations",
        json={"name": "PerfDrawer", "location_type": "drawer", "parent_id": rack["id"]},
    ).json()
    client.post("/api/v1/items", json={"name": "PerfItem", "location_id": drawer["id"], "quantity": 4})

    # Default (backward compatible) includes full breadcrumbs, UTC Z timestamps, and location_photos
    full_tree = client.get("/api/v1/locations/tree")
    assert full_tree.status_code == 200
    f_drawer = full_tree.json()[0]["children"][0]["children"][0]
    assert f_drawer["full_path"] == "PerfRoom > PerfRack > PerfDrawer"
    assert len(f_drawer["breadcrumbs"]) == 3
    assert f_drawer["created_at"].endswith("Z") or "+00:00" in f_drawer["created_at"]
    assert f_drawer["updated_at"].endswith("Z") or "+00:00" in f_drawer["updated_at"]

    full_page = client.get("/api/v1/items/page?limit=50")
    assert full_page.status_code == 200
    f_item = full_page.json()["items"][0]
    assert f_item["location_full_path"] == "PerfRoom > PerfRack > PerfDrawer"
    assert len(f_item["location_breadcrumbs"]) == 3
    assert f_item["location_photos"] is not None

    # Compact mode omits repeated breadcrumbs & empty location_photos
    compact_tree = client.get("/api/v1/locations/tree?include_breadcrumbs=false")
    assert compact_tree.status_code == 200
    c_drawer = compact_tree.json()[0]["children"][0]["children"][0]
    assert c_drawer["full_path"] == ""
    assert c_drawer["breadcrumbs"] == []
    assert len(compact_tree.content) < len(full_tree.content)

    compact_page = client.get("/api/v1/items/page?limit=50&include_breadcrumbs=false")
    assert compact_page.status_code == 200
    c_item = compact_page.json()["items"][0]
    assert c_item["location_full_path"] is None
    assert c_item["location_breadcrumbs"] == []
    assert c_item["location_photos"] is None
    assert len(compact_page.content) < len(full_page.content)


def test_perf07_item_thumbnail_exposed_with_safe_fallback(client):
    buf = io.BytesIO()
    Image.new("RGB", (320, 240), color=(90, 180, 60)).save(buf, format="JPEG")
    up = client.post(
        "/api/v1/photos/upload",
        files={"file": ("item.jpg", buf.getvalue(), "image/jpeg")},
    )
    assert up.status_code == 200
    orig = up.json()["original_path"]
    thumb = up.json()["thumbnail_path"]

    it = client.post("/api/v1/items", json={"name": "Thumb Item", "item_photo": orig})
    assert it.status_code == 201
    assert it.json()["item_photo"] == orig
    assert it.json()["item_thumbnail"] == thumb

    # Remove thumbnail from disk -> falls back cleanly to original item_photo
    thumb_file = settings.THUMBNAILS_DIR / Path(thumb).name
    thumb_file.unlink(missing_ok=True)
    fetched = client.get(f"/api/v1/items/{it.json()['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["item_thumbnail"] == orig
