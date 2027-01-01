"""Media, uploads, attachments, OCR & AI vision regressions (split from test_regression.py; TEST-08)."""
import pytest
from app.models.location import Location
from http_mocks import make_http_client
from app.models.item import Item

def test_location_photo_analysis_fallback(client):
    loc = client.post("/api/v1/locations", json={"name": "Component Drawer"}).json()
    resp = client.post(f"/api/v1/locations/{loc['id']}/analyze-photo", json={"photo_url": "/api/v1/photos/test.jpg"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] in ("fallback", "success")
    assert "instructions" in data


def test_photo_service_dimension_capping_and_orientation(client):
    import io
    from PIL import Image

    # Create large image 2400x1800 with RGBA mode
    img = Image.new("RGBA", (2400, 1800), color=(255, 128, 0, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)

    files = {"file": ("huge_phone_capture.png", buf, "image/png")}
    resp = client.post("/api/v1/photos/upload", files=files)
    assert resp.status_code == 200
    data = resp.json()

    # Verify saved image dimensions are capped at 1600
    from app.core.config import settings
    saved_path = settings.ORIGINALS_DIR / data["filename"]
    assert saved_path.exists()

    with Image.open(saved_path) as saved_img:
        assert max(saved_img.width, saved_img.height) <= 1600


def test_item_attachment_image_preserved_when_item_photo_replaced(client):
    import io
    from PIL import Image
    from app.core.config import settings

    def make_jpeg(color):
        buf = io.BytesIO()
        Image.new("RGB", (80, 80), color=color).save(buf, format="JPEG")
        buf.seek(0)
        return buf

    item = client.post("/api/v1/items", json={"name": "Oscilloscope Probe"}).json()

    # Uploading an image attachment auto-populates item_photo with att.file_path
    att_res = client.post(
        f"/api/v1/items/{item['id']}/attachments",
        files={"file": ("probe_chart.jpg", make_jpeg((20, 80, 160)), "image/jpeg")},
        data={"title": "Compensation Chart"},
    )
    assert att_res.status_code == 201
    att = att_res.json()
    att_filename = att["file_path"].split("/")[-1]
    att_disk_path = settings.ORIGINALS_DIR / att_filename
    assert att_disk_path.exists()

    # Replace item_photo with a different uploaded image
    new_photo = client.post(
        "/api/v1/photos/upload",
        files={"file": ("probe_main.jpg", make_jpeg((180, 60, 40)), "image/jpeg")},
    ).json()
    upd = client.patch(f"/api/v1/items/{item['id']}", json={"item_photo": new_photo["original_path"]})
    assert upd.status_code == 200

    # Attachment still references att_disk_path, so it MUST NOT be deleted from disk
    assert att_disk_path.exists(), "Attachment image file was deleted while ItemAttachment still referenced it"


def test_capture_session_snapshot_isolation_and_expired_upload_cleanup(client, db_session, monkeypatch):
    import io
    from datetime import datetime, timedelta, timezone
    from PIL import Image
    from app.core.config import settings
    from app.models.session import CaptureSessionRecord
    from app.services.capture_session_service import capture_session_service

    sess_data = client.post("/api/v1/photos/capture-sessions", json={"label": "Test Bin"}).json()
    token = sess_data["token"]

    # Snapshot returned by get_session must not expose internal mutable photos list
    snap = capture_session_service.get_session(db_session, token)
    snap.photos.append({"filename": "mutated.jpg"})
    assert capture_session_service.get_session(db_session, token).photos == []

    # If session expires while photo_service.process_and_save is running, 410 must not leave orphan files
    before_originals = set(settings.ORIGINALS_DIR.glob("*"))
    before_thumbs = set(settings.THUMBNAILS_DIR.glob("*"))

    orig_process = capture_session_service.mark_uploaded

    def expire_then_mark(db, tok: str, photo_result: dict):
        rec = db.get(CaptureSessionRecord, tok)
        rec.expires_at = (datetime.now(timezone.utc) - timedelta(seconds=5)).replace(tzinfo=None)
        db.flush()
        return orig_process(db, tok, photo_result)

    monkeypatch.setattr(capture_session_service, "mark_uploaded", expire_then_mark)

    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color=(120, 30, 60)).save(buf, format="JPEG")
    buf.seek(0)
    res = client.post(
        f"/api/v1/photos/capture-sessions/{token}/upload",
        files={"file": ("late_phone.jpg", buf, "image/jpeg")},
    )
    assert res.status_code == 410
    assert set(settings.ORIGINALS_DIR.glob("*")) == before_originals
    assert set(settings.THUMBNAILS_DIR.glob("*")) == before_thumbs


def test_sync_photo_routes_use_threadpool():
    import inspect
    from app.api import photos

    assert not inspect.iscoroutinefunction(photos.upload_photo)
    assert not inspect.iscoroutinefunction(photos.get_capture_session_qr)
    assert not inspect.iscoroutinefunction(photos.upload_capture_session_photo)


def test_no_duplicate_containers_router_and_location_photo_sync(client):
    import io
    from PIL import Image
    from app.core.config import settings

    # Duplicate /api/v1/containers/locations mount must be gone
    dup_res = client.get("/api/v1/containers/locations")
    assert dup_res.status_code == 404

    def make_jpeg(color):
        buf = io.BytesIO()
        Image.new("RGB", (64, 64), color=color).save(buf, format="JPEG")
        buf.seek(0)
        return buf

    unit = client.post("/api/v1/locations", json={"name": "Sync Unit", "location_type": "container"}).json()
    p1 = client.post(
        f"/api/v1/locations/{unit['id']}/photos",
        files={"file": ("unit1.jpg", make_jpeg((30, 90, 150)), "image/jpeg")},
    ).json()
    p1_disk = settings.ORIGINALS_DIR / p1["photo_path"].split("/")[-1]
    assert p1_disk.exists()

    # Clearing container_photo via PATCH (unitViewerRemovePhoto) also clears container LocationPhoto rows & files
    clear_res = client.patch(
        f"/api/v1/locations/{unit['id']}",
        json={"container_photo": None, "context_photo": None},
    )
    assert clear_res.status_code == 200
    assert clear_res.json()["photos"] == []
    assert not p1_disk.exists()

    # Setting container_photo via PATCH (Quick Photo / Crop Editor) syncs a LocationPhoto row
    up2 = client.post(
        "/api/v1/photos/upload",
        files={"file": ("unit2.jpg", make_jpeg((150, 90, 30)), "image/jpeg")},
    ).json()
    set_res = client.patch(
        f"/api/v1/locations/{unit['id']}",
        json={"container_photo": up2["original_path"]},
    )
    assert set_res.status_code == 200
    assert any(p["photo_path"] == up2["original_path"] for p in set_res.json()["photos"])


def test_photo_search_delegates_to_vision_service_and_snapshot_skips_unused_queries(client, db_session):
    import io
    from unittest.mock import AsyncMock, patch
    from PIL import Image
    from sqlalchemy import event
    from app.services.inventory_service import inventory_service
    from app.services.vision_service import vision_service
    from app.repositories.item_repository import item_repository

    loc = client.post("/api/v1/locations", json={"name": "Bench", "location_type": "room"}).json()
    client.post("/api/v1/items", json={"name": "Digital Caliper", "location_id": loc["id"]})

    # 1. Photo search uses vision_service.extract_search_query
    buf = io.BytesIO()
    Image.new("RGB", (48, 48), color=(80, 80, 80)).save(buf, format="JPEG")
    buf.seek(0)
    with patch.object(
        vision_service,
        "extract_search_query",
        new=AsyncMock(return_value=("Digital Caliper", True)),
    ) as mock_extract:
        res = client.post("/api/v1/search/photo", files={"file": ("snap.jpg", buf, "image/jpeg")})
    assert res.status_code == 200
    assert mock_extract.await_count == 1
    assert res.json()["query"] == "Digital Caliper"
    assert len(res.json()["items"]) == 1

    # 2. Item list serialization does not query location_photos unnecessarily
    statements = []

    def capture_sql(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.lower())

    items = item_repository.list_recent(db_session, limit=10)
    event.listen(db_session.get_bind(), "before_cursor_execute", capture_sql)
    try:
        inventory_service.serialize_many(db_session, items)
    finally:
        event.remove(db_session.get_bind(), "before_cursor_execute", capture_sql)

    assert not any("location_photos" in s for s in statements), f"Unexpected location_photos query: {statements}"


def test_uploads_static_serving_and_connection_refused_error_handling(client):
    import io
    import shutil
    import subprocess
    from pathlib import Path
    from PIL import Image

    # 1. End-to-end capture session creation, QR serving, photo upload, and HTTP GET /uploads/...
    loc = client.post("/api/v1/locations", json={"name": "Bench Drawer", "location_type": "bin"}).json()
    sess_res = client.post(
        "/api/v1/photos/capture-sessions",
        json={"label": "Bench Drawer", "location_id": loc["id"]},
    )
    assert sess_res.status_code == 201
    sess = sess_res.json()

    qr_res = client.get(sess["qr_url"])
    assert qr_res.status_code == 200
    assert qr_res.headers["content-type"].startswith("image/png")
    assert len(qr_res.content) > 100

    buf = io.BytesIO()
    Image.new("RGB", (80, 60), color=(40, 120, 200)).save(buf, format="JPEG")
    buf.seek(0)
    up_res = client.post(
        f"/api/v1/photos/capture-sessions/{sess['token']}/upload",
        files={"file": ("phone_snap.jpg", buf, "image/jpeg")},
    )
    assert up_res.status_code == 200
    up_data = up_res.json()

    orig_get = client.get(up_data["original_path"])
    assert orig_get.status_code == 200
    assert orig_get.headers["content-type"].startswith("image/jpeg")
    assert len(orig_get.content) > 100

    thumb_get = client.get(up_data["thumbnail_path"])
    assert thumb_get.status_code == 200
    assert thumb_get.headers["content-type"].startswith("image/webp")
    assert len(thumb_get.content) > 50

    # 2. Frontend apiFetch translates TypeError('Failed to fetch') (ERR_CONNECTION_REFUSED) into actionable message
    node_exe = shutil.which("node")
    assert node_exe is not None, "node is required for frontend module regression test"
    js_dir = (Path(__file__).resolve().parent.parent / "app" / "static" / "js").as_posix()
    script = f"""
    const els = {{
      'phone-photo-modal': {{ classList: {{ add() {{}}, remove() {{}} }} }},
      'phone-photo-status': {{ textContent: '', className: '' }},
      'phone-photo-retry-btn': {{ style: {{ display: 'none' }} }},
    }};
    globalThis.BroadcastChannel = undefined;
    globalThis.window = {{ location: {{ host: 'localhost:8000' }}, addEventListener() {{}} }};
    globalThis.document = {{
      getElementById: (id) => els[id] || null,
      querySelectorAll: () => [],
      addEventListener() {{}},
    }};
    globalThis.fetch = async () => {{ throw new TypeError('Failed to fetch'); }};
    const {{ openPhonePhotoModal }} = await import('file://{js_dir}/phone-capture.js');
    await openPhonePhotoModal({{ inputId: 'item-photo-input', label: 'Take a photo' }});
    const statusText = els['phone-photo-status'].textContent;
    if (!statusText || statusText === 'Failed to fetch' || !statusText.includes('localhost:8000')) {{
      throw new Error('Expected actionable server unreachable message in modal, got: ' + statusText);
    }}
    if (els['phone-photo-retry-btn'].style.display !== 'inline-flex') {{
      throw new Error('Expected retry button to become visible on connection failure');
    }}
    """
    proc = subprocess.run([node_exe, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"Frontend connection-refused test failed:\n{proc.stderr}"


async def test_analyze_drawer_photo_releases_sqlite_write_lock_during_vision_call(tmp_path):
    import io
    from unittest.mock import patch
    from fastapi import UploadFile
    from PIL import Image
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker
    from app.db.migrations import run_migrations
    from app.models.item import Item
    from app.models.location import Location, LocationPhoto
    from app.schemas.item import VisionAnalysisResponse
    from app.services.location_service import location_service
    from app.services.vision_service import vision_service

    db_file = tmp_path / "concurrency_lock_test.db"
    file_engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 0.15},
    )

    @event.listens_for(file_engine, "connect")
    def _set_pragmas(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=150")
        cur.close()

    run_migrations(file_engine)
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=file_engine)

    try:
        with SessionFactory() as setup_db:
            drawer = Location(name="Drawer Lock Test", location_type="drawer")
            setup_db.add(drawer)
            setup_db.commit()
            drawer_id = drawer.id

        concurrent_write_succeeded = False
        photo_committed_before_llm = False

        async def slow_analyze_with_concurrent_writer(image_path, provider=None, model=None):
            nonlocal concurrent_write_succeeded, photo_committed_before_llm
            assert image_path is not None and image_path.exists()
            with SessionFactory() as writer_db:
                persisted_photos = (
                    writer_db.query(LocationPhoto)
                    .filter(LocationPhoto.location_id == drawer_id)
                    .all()
                )
                photo_committed_before_llm = len(persisted_photos) == 1
                writer_db.add(Item(name="Concurrent Item During Vision Scan", location_id=drawer_id))
                writer_db.commit()
                concurrent_write_succeeded = True
            return VisionAnalysisResponse(
                status="success",
                provider_used="local",
                model_used="test",
                items=[],
                message="ok",
                instructions="",
            )

        buf = io.BytesIO()
        Image.new("RGB", (64, 64), color=(30, 60, 90)).save(buf, format="JPEG")
        buf.seek(0)
        upload = UploadFile(filename="scan_lock.jpg", file=buf)

        with SessionFactory() as req_db, patch.object(
            vision_service, "analyze_image", side_effect=slow_analyze_with_concurrent_writer
        ):
            res = await location_service.analyze_drawer_photo(
                db=req_db,
                location_id=drawer_id,
                file=upload,
                provider="local",
            )
            req_db.commit()

        assert res.status == "success"
        assert photo_committed_before_llm is True
        assert concurrent_write_succeeded is True
    finally:
        file_engine.dispose()


def test_capture_session_upload_service_layer_and_db_commit_atomicity(client, db_session, monkeypatch):
    import inspect
    import io
    from PIL import Image
    from app.api import photos as photos_router
    from app.core.config import settings
    from app.services.capture_session_service import capture_session_service
    from app.services.location_service import location_service

    # Router should not reach directly into repositories
    router_src = inspect.getsource(photos_router)
    assert "location_repository" not in router_src

    drawer = client.post("/api/v1/locations", json={"name": "Atomicity Bin", "location_type": "bin"}).json()
    sess = client.post(
        "/api/v1/photos/capture-sessions",
        json={"label": "Atomicity Bin", "location_id": drawer["id"]},
    ).json()
    token = sess["token"]

    before_originals = set(settings.ORIGINALS_DIR.glob("*"))
    before_thumbs = set(settings.THUMBNAILS_DIR.glob("*"))

    def failing_attach(*args, **kwargs):
        raise RuntimeError("Simulated DB failure while attaching capture photo")

    monkeypatch.setattr(location_service, "attach_photo", failing_attach)

    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color=(200, 40, 40)).save(buf, format="JPEG")
    buf.seek(0)

    try:
        resp = client.post(
            f"/api/v1/photos/capture-sessions/{token}/upload",
            files={"file": ("fail.jpg", buf, "image/jpeg")},
        )
        assert resp.status_code >= 500
    except RuntimeError:
        pass

    # Session must NOT expose an uncommitted/rolled-back photo, and files must be cleaned up
    snap = capture_session_service.get_session(db_session, token)
    assert snap.status == "pending"
    assert snap.photos == []
    assert set(settings.ORIGINALS_DIR.glob("*")) == before_originals
    assert set(settings.THUMBNAILS_DIR.glob("*")) == before_thumbs


def test_attachment_image_reports_actual_size_bytes(client):
    import io
    from PIL import Image
    from app.core.config import settings

    item = client.post("/api/v1/items", json={"name": "Logic Analyzer"}).json()
    buf = io.BytesIO()
    Image.new("RGB", (120, 90), color=(40, 90, 140)).save(buf, format="PNG")
    buf.seek(0)

    att_resp = client.post(
        f"/api/v1/items/{item['id']}/attachments",
        files={"file": ("wiring.png", buf, "image/png")},
    )
    assert att_resp.status_code == 201
    att_data = att_resp.json()
    disk_file = settings.ORIGINALS_DIR / att_data["file_path"].split("/")[-1]
    assert disk_file.exists()
    assert att_data["size_bytes"] == disk_file.stat().st_size
    assert att_data["size_bytes"] > 0


def test_svg_attachment_is_served_with_sandbox_csp(client):
    item = client.post("/api/v1/items", json={"name": "Pinout Board"}).json()
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(document.cookie)</script></svg>'
    svg_att = client.post(
        f"/api/v1/items/{item['id']}/attachments",
        files={"file": ("chart.svg", svg, "image/svg+xml")},
    ).json()
    pdf_att = client.post(
        f"/api/v1/items/{item['id']}/attachments",
        files={"file": ("sheet.pdf", b"%PDF-1.4\n%test\n", "application/pdf")},
    ).json()

    svg_res = client.get(svg_att["file_path"])
    assert svg_res.status_code == 200
    assert "sandbox" in svg_res.headers.get("content-security-policy", "")

    # Chrome refuses to render PDFs in sandboxed documents, so PDFs must stay viewable.
    pdf_res = client.get(pdf_att["file_path"])
    assert pdf_res.status_code == 200
    assert "sandbox" not in pdf_res.headers.get("content-security-policy", "")


def test_ai_crop_filenames_are_detectable_as_crops(tmp_path):
    from PIL import Image as PILImage
    from app.services.image_lookup_service import is_crop_or_missing_photo
    from app.services.photo_service import photo_service

    src = tmp_path / "drawer.jpg"
    PILImage.new("RGB", (400, 300), color=(200, 50, 50)).save(src, format="JPEG")
    crop_url = photo_service.crop_and_save(src, [100, 100, 600, 700], coord_mode="norm_1000")

    assert crop_url is not None
    assert is_crop_or_missing_photo(crop_url)
    # Thumbnail lookup and cleanup derive the thumb from the original's stem.
    assert photo_service.delete_upload_url(crop_url)


async def test_downloaded_image_processing_runs_off_event_loop(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock, MagicMock
    from app.services import image_lookup_service

    ran_on_loop: list[bool] = []

    def fake_process_and_save(upload):
        try:
            asyncio.get_running_loop()
            ran_on_loop.append(True)
        except RuntimeError:
            ran_on_loop.append(False)
        return {"original_path": "/uploads/originals/x.png", "thumbnail_path": None, "filename": "x.png"}

    monkeypatch.setattr(image_lookup_service.photo_service, "process_and_save", fake_process_and_save)

    img_resp = MagicMock(status_code=200, headers={"content-type": "image/png"}, content=b"\x89PNG fake")

    async def fake_get(url, **kwargs):
        return img_resp

    http_client = make_http_client(fake_get)

    saved = await image_lookup_service.download_and_save_image(http_client, "https://upload.wikimedia.org/a.png")
    assert saved == "/uploads/originals/x.png"
    assert ran_on_loop == [False]


async def test_undecodable_downloaded_image_is_skipped_not_raised():
    from unittest.mock import AsyncMock, MagicMock
    from app.services import image_lookup_service

    img_resp = MagicMock(status_code=200, headers={"content-type": "image/png"}, content=b"not an image")

    async def fake_get(url, **kwargs):
        return img_resp

    http_client = make_http_client(fake_get)

    assert await image_lookup_service.download_and_save_image(http_client, "https://upload.wikimedia.org/a.png") is None


async def test_image_download_does_not_follow_redirect_to_private_host(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock
    from app.services import image_lookup_service

    def fail_process(upload):
        raise AssertionError("private redirect target must not be fetched/saved")

    monkeypatch.setattr(image_lookup_service.photo_service, "process_and_save", fail_process)

    redirect = MagicMock(status_code=302, headers={"location": "https://192.168.1.10/admin.png"}, content=b"")
    redirect.is_redirect = True
    seen_kwargs: list[dict] = []

    async def fake_get(url, **kwargs):
        seen_kwargs.append(kwargs)
        return redirect

    http_client = make_http_client(fake_get)

    assert await image_lookup_service.download_and_save_image(http_client, "https://upload.wikimedia.org/a.png") is None
    assert seen_kwargs
    for kwargs in seen_kwargs:
        assert kwargs.get("follow_redirects") is False


async def test_gemini_api_key_is_sent_in_header_not_url(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock, patch
    from app.services.vision_service import vision_service

    resp = MagicMock(status_code=500)
    client = MagicMock()
    client.post = AsyncMock(return_value=resp)
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=client)
    cm.__aexit__ = AsyncMock(return_value=None)

    with patch("app.services.vision_service.httpx.AsyncClient", return_value=cm):
        await vision_service._analyze_with_gemini("aGVsbG8=", "gemini-test", "SECRET-KEY")

    url = client.post.await_args.args[0]
    headers = client.post.await_args.kwargs.get("headers") or {}
    assert "SECRET-KEY" not in url
    assert headers.get("x-goog-api-key") == "SECRET-KEY"


def test_location_photo_type_is_validated(client):
    import io
    from PIL import Image

    loc = client.post("/api/v1/locations", json={"name": "Bin", "location_type": "bin"}).json()
    res = client.post(
        f"/api/v1/locations/{loc['id']}/photos/attach",
        json={"photo_path": "/uploads/originals/abc.jpg", "photo_type": "bogus"},
    )
    assert res.status_code == 422

    buf = io.BytesIO()
    Image.new("RGB", (40, 40)).save(buf, format="PNG")
    res = client.post(
        f"/api/v1/locations/{loc['id']}/photos",
        files={"file": ("p.png", buf.getvalue(), "image/png")},
        data={"photo_type": "bogus"},
    )
    assert res.status_code == 422


def test_rapid_scan_scrim_protection_and_collapsed_photo_overflow_badge():
    import shutil
    import subprocess
    from pathlib import Path
    import pytest

    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not installed")

    js_dir = (Path(__file__).resolve().parent.parent / "app" / "static" / "js").as_posix()
    script = f"""
    globalThis.localStorage = {{ getItem: () => null, setItem() {{}} }};
    globalThis.BroadcastChannel = undefined;
    globalThis.URL.createObjectURL = () => 'blob:mock';
    globalThis.URL.revokeObjectURL = () => {{}};

    function makeEl(id) {{
      const classes = new Set();
      const attrs = {{}};
      return {{
        id,
        value: '',
        textContent: '',
        innerHTML: '',
        style: {{ display: '' }},
        dataset: {{}},
        disabled: false,
        open: false,
        classList: {{
          add(...c) {{ c.forEach(x => classes.add(x)); }},
          remove(...c) {{ c.forEach(x => classes.delete(x)); }},
          toggle(c, force) {{
            if (force === undefined) {{
              if (classes.has(c)) {{ classes.delete(c); return false; }}
              classes.add(c); return true;
            }}
            if (force) classes.add(c); else classes.delete(c);
            return Boolean(force);
          }},
          contains(c) {{ return classes.has(c); }},
        }},
        setAttribute(k, v) {{ attrs[k] = String(v); }},
        getAttribute(k) {{ return attrs[k] || null; }},
        removeAttribute(k) {{ delete attrs[k]; }},
        appendChild() {{}},
        addEventListener() {{}},
        querySelector() {{ return null; }},
        scrollIntoView() {{}},
        focus() {{}},
      }};
    }}

    const rapidModal = makeEl('drawer-rapid-entry-modal');
    const unsavedModal = makeEl('unsaved-confirm-modal');
    const workspace = makeEl('app-workspace');
    const elements = {{
      'drawer-rapid-entry-modal': rapidModal,
      'unsaved-confirm-modal': unsavedModal,
      'unsaved-confirm-msg': makeEl('unsaved-confirm-msg'),
      'app-workspace': workspace,
      'toast-shelf': makeEl('toast-shelf'),
      'rapid-location-select': makeEl('rapid-location-select'),
      'rapid-location-pill-bar': makeEl('rapid-location-pill-bar'),
      'rapid-location-pill-name': makeEl('rapid-location-pill-name'),
      'rapid-location-field': makeEl('rapid-location-field'),
      'rapid-stage-capture': makeEl('rapid-stage-capture'),
      'rapid-stage-llm': makeEl('rapid-stage-llm'),
      'rapid-stage-review': makeEl('rapid-stage-review'),
      'rapid-photo-strip': makeEl('rapid-photo-strip'),
      'rapid-photo-filename': makeEl('rapid-photo-filename'),
      'rapid-photo-preview-wrap': makeEl('rapid-photo-preview-wrap'),
      'rapid-photo-preview': makeEl('rapid-photo-preview'),
      'rapid-scanning-banner': makeEl('rapid-scanning-banner'),
      'rapid-scanning-text': makeEl('rapid-scanning-text'),
      'rapid-ai-results': makeEl('rapid-ai-results'),
      'rapid-submit-btn': makeEl('rapid-submit-btn'),
      'rapid-ai-scan-btn': makeEl('rapid-ai-scan-btn'),
      'rapid-vision-provider': makeEl('rapid-vision-provider'),
      'rapid-vision-model': makeEl('rapid-vision-model'),
      'rapid-vision-status': makeEl('rapid-vision-status'),
      'rapid-expected-count': makeEl('rapid-expected-count'),
      'rapid-assortment-name': makeEl('rapid-assortment-name'),
      'rapid-category-input': makeEl('rapid-category-input'),
      'rapid-items-text': makeEl('rapid-items-text'),
      'rapid-add-part-input': makeEl('rapid-add-part-input'),
      'rapid-save-mode-box': makeEl('rapid-save-mode-box'),
      'rapid-save-mode-hint': makeEl('rapid-save-mode-hint'),
      'rapid-assortment-fields': makeEl('rapid-assortment-fields'),
      'rapid-assortment-name-label': makeEl('rapid-assortment-name-label'),
      'rapid-mode-separate': makeEl('rapid-mode-separate'),
      'rapid-mode-box': makeEl('rapid-mode-box'),
      'rapid-mode-assortment': makeEl('rapid-mode-assortment'),
      'rapid-advanced-details': makeEl('rapid-advanced-details'),
      'rapid-llm-json-input': makeEl('rapid-llm-json-input'),
      'rapid-llm-prompt-preview': makeEl('rapid-llm-prompt-preview'),
      'rapid-photo-input': makeEl('rapid-photo-input'),
      'rapid-modal-title': makeEl('rapid-modal-title'),
      'rapid-modal-subtitle': makeEl('rapid-modal-subtitle'),
      'rapid-existing-photos-btn': makeEl('rapid-existing-photos-btn'),
    }};
    elements['rapid-vision-provider'].value = 'local';

    globalThis.window = {{
      location: {{ host: 'localhost:8000', origin: 'http://localhost:8000', hash: '' }},
      addEventListener() {{}},
      matchMedia: () => ({{ matches: false, addEventListener() {{}} }}),
    }};
    globalThis.document = {{
      readyState: 'complete',
      activeElement: null,
      getElementById: (id) => elements[id] || null,
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener() {{}},
      createElement: (tag) => makeEl(tag),
    }};

    let resolveScan;
    globalThis.fetch = async (url) => {{
      const u = String(url);
      if (u.includes('/vision-providers')) {{
        return {{ ok: true, status: 200, json: async () => ({{ active_provider: 'local', providers: {{ local: {{ configured: true, available: true, model: 'qwen3-vl:8b' }} }} }}) }};
      }}
      if (u.includes('/analyze-photo')) {{
        return await new Promise((res) => {{ resolveScan = res; }});
      }}
      return {{ ok: true, status: 200, json: async () => ({{}}) }};
    }};

    const stateMod = await import('file://{js_dir}/state.js');
    const domMod = await import('file://{js_dir}/dom.js');
    const guardMod = await import('file://{js_dir}/unsaved-guard.js');
    const modalsMod = await import('file://{js_dir}/modals.js');
    const viewsMod = await import('file://{js_dir}/views.js');

    const photos = [1, 2, 3, 4, 5, 6].map((id) => ({{
      id,
      photo_path: `/uploads/originals/p${{id}}.jpg`,
      thumbnail_path: `/uploads/thumbnails/p${{id}}_thumb.webp`,
      photo_type: 'container',
    }}));
    stateMod.state.locationMap.set(62, {{
      id: 62,
      name: 'A9',
      location_type: 'drawer',
      grid_row: 1,
      grid_col: 9,
      photos,
      children: [],
    }});
    stateMod.state.items = [];

    // 1. Collapsed bin photos bar with 6 photos should show a +3 overflow badge
    viewsMod.renderDrawerView(62);
    if (!workspace.innerHTML.includes('drawer-photos-preview-more') || !workspace.innerHTML.includes('+3')) {{
      throw new Error('Expected collapsed bin photos preview to show +3 overflow badge when 6 photos exist');
    }}

    // 2. Backdrop click while scanning must NOT close the rapid modal
    await modalsMod.openRapidEntryModal(62, {{ photoIds: [1], autoScan: false }});
    const scanPromise = modalsMod.runRapidAiScan();
    await new Promise(r => setTimeout(r, 20));
    if (rapidModal.dataset.scanning !== 'true') {{
      throw new Error(`Expected rapidModal.dataset.scanning === "true" during scan, got ${{rapidModal.dataset.scanning}}`);
    }}
    domMod.closeOnScrim({{ target: rapidModal }}, 'drawer-rapid-entry-modal');
    if (!rapidModal.classList.contains('open')) {{
      throw new Error('Expected backdrop click during active AI scan to keep rapid modal open');
    }}

    // 3. After AI scan detects items, modal must be marked dirty so backdrop click prompts instead of closing silently
    resolveScan({{
      ok: true,
      status: 200,
      json: async () => ({{
        status: 'success',
        message: 'Found 1 item',
        items: [{{ name: 'AMS1117 3.3V Regulator', estimated_qty: 5 }}],
      }}),
    }});
    await scanPromise;
    if (rapidModal.dataset.scanning !== 'false') {{
      throw new Error(`Expected rapidModal.dataset.scanning === "false" after scan, got ${{rapidModal.dataset.scanning}}`);
    }}
    if (rapidModal.dataset.dirty !== 'true') {{
      throw new Error(`Expected rapidModal.dataset.dirty === "true" after AI detected items, got ${{rapidModal.dataset.dirty}}`);
    }}
    domMod.closeOnScrim({{ target: rapidModal }}, 'drawer-rapid-entry-modal');
    await new Promise(r => setTimeout(r, 10));
    if (!rapidModal.classList.contains('open') || !unsavedModal.classList.contains('open')) {{
      throw new Error('Expected backdrop click after AI results to trigger unsaved confirmation modal instead of discarding items');
    }}
    guardMod.resolveUnsavedPrompt('cancel');
    await new Promise(r => setTimeout(r, 10));
    process.exit(0);
    """
    proc = subprocess.run([node_exe, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"Rapid scan scrim & overflow test failed:\n{proc.stderr}"


def test_rapid_entry_preserves_ai_crops_and_item_replace_offers_bin_photos(client):
    import shutil
    import subprocess
    from pathlib import Path
    from unittest.mock import patch
    import pytest

    # 1. Backend: include_crops=false preserves ai_crop photos while filling missing photos
    loc = client.post("/api/v1/locations", json={"name": "A9", "location_type": "drawer"}).json()
    crop_item = client.post(
        "/api/v1/items",
        json={
            "name": "Drok Boost Converter",
            "location_id": loc["id"],
            "quantity": 1,
            "item_photo": "/uploads/originals/ai_crop_real.jpg",
        },
    ).json()

    with patch("app.api.locations.find_and_import_images_batch") as mock_batch:
        resp = client.post(f"/api/v1/locations/{loc['id']}/find-item-images?include_crops=false")
        assert resp.status_code == 200, resp.text
        assert resp.json()["checked_count"] == 0
        mock_batch.assert_not_called()

    unchanged = client.get(f"/api/v1/items/{crop_item['id']}").json()
    assert unchanged["item_photo"] == "/uploads/originals/ai_crop_real.jpg"

    # 2. Frontend: submitRapidEntry does not overwrite ai_crop photos & Replace offers bin's 6 uploaded photos
    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not installed")

    js_dir = (Path(__file__).resolve().parent.parent / "app" / "static" / "js").as_posix()
    script = f"""
    globalThis.localStorage = {{ getItem: () => null, setItem() {{}} }};
    globalThis.BroadcastChannel = undefined;
    globalThis.URL.createObjectURL = () => 'blob:mock';
    globalThis.URL.revokeObjectURL = () => {{}};

    function makeEl(id) {{
      const classes = new Set();
      const attrs = {{}};
      const listeners = {{}};
      return {{
        id,
        value: '',
        textContent: '',
        innerHTML: '',
        style: {{ display: '' }},
        dataset: {{}},
        disabled: false,
        open: false,
        files: [],
        classList: {{
          add(...c) {{ c.forEach(x => classes.add(x)); }},
          remove(...c) {{ c.forEach(x => classes.delete(x)); }},
          toggle(c, force) {{
            if (force === undefined) {{
              if (classes.has(c)) {{ classes.delete(c); return false; }}
              classes.add(c); return true;
            }}
            if (force) classes.add(c); else classes.delete(c);
            return Boolean(force);
          }},
          contains(c) {{ return classes.has(c); }},
        }},
        setAttribute(k, v) {{ attrs[k] = String(v); }},
        getAttribute(k) {{ return attrs[k] || null; }},
        removeAttribute(k) {{ delete attrs[k]; }},
        appendChild() {{}},
        remove() {{}},
        addEventListener(ev, fn) {{ (listeners[ev] ||= []).push(fn); }},
        async trigger(ev, eventObj) {{
          for (const fn of (listeners[ev] || [])) await fn(eventObj);
        }},
        querySelector() {{ return null; }},
        scrollIntoView() {{}},
        focus() {{}},
      }};
    }}

    const existingGrid = makeEl('quick-photo-existing-grid');
    const existingWrap = makeEl('quick-photo-existing-wrap');
    const elements = {{
      'drawer-rapid-entry-modal': makeEl('drawer-rapid-entry-modal'),
      'unsaved-confirm-modal': makeEl('unsaved-confirm-modal'),
      'unsaved-confirm-msg': makeEl('unsaved-confirm-msg'),
      'toast-shelf': makeEl('toast-shelf'),
      'rapid-location-select': makeEl('rapid-location-select'),
      'rapid-location-pill-bar': makeEl('rapid-location-pill-bar'),
      'rapid-location-pill-name': makeEl('rapid-location-pill-name'),
      'rapid-location-field': makeEl('rapid-location-field'),
      'rapid-stage-capture': makeEl('rapid-stage-capture'),
      'rapid-stage-llm': makeEl('rapid-stage-llm'),
      'rapid-stage-review': makeEl('rapid-stage-review'),
      'rapid-photo-strip': makeEl('rapid-photo-strip'),
      'rapid-photo-filename': makeEl('rapid-photo-filename'),
      'rapid-photo-preview-wrap': makeEl('rapid-photo-preview-wrap'),
      'rapid-photo-preview': makeEl('rapid-photo-preview'),
      'rapid-scanning-banner': makeEl('rapid-scanning-banner'),
      'rapid-scanning-text': makeEl('rapid-scanning-text'),
      'rapid-ai-results': makeEl('rapid-ai-results'),
      'rapid-submit-btn': makeEl('rapid-submit-btn'),
      'rapid-ai-scan-btn': makeEl('rapid-ai-scan-btn'),
      'rapid-vision-provider': makeEl('rapid-vision-provider'),
      'rapid-vision-model': makeEl('rapid-vision-model'),
      'rapid-vision-status': makeEl('rapid-vision-status'),
      'rapid-expected-count': makeEl('rapid-expected-count'),
      'rapid-assortment-name': makeEl('rapid-assortment-name'),
      'rapid-category-input': makeEl('rapid-category-input'),
      'rapid-items-text': makeEl('rapid-items-text'),
      'rapid-add-part-input': makeEl('rapid-add-part-input'),
      'rapid-save-mode-box': makeEl('rapid-save-mode-box'),
      'rapid-save-mode-hint': makeEl('rapid-save-mode-hint'),
      'rapid-assortment-fields': makeEl('rapid-assortment-fields'),
      'rapid-assortment-name-label': makeEl('rapid-assortment-name-label'),
      'rapid-mode-separate': makeEl('rapid-mode-separate'),
      'rapid-mode-box': makeEl('rapid-mode-box'),
      'rapid-mode-assortment': makeEl('rapid-mode-assortment'),
      'rapid-advanced-details': makeEl('rapid-advanced-details'),
      'rapid-llm-json-input': makeEl('rapid-llm-json-input'),
      'rapid-llm-prompt-preview': makeEl('rapid-llm-prompt-preview'),
      'rapid-photo-input': makeEl('rapid-photo-input'),
      'rapid-modal-title': makeEl('rapid-modal-title'),
      'rapid-modal-subtitle': makeEl('rapid-modal-subtitle'),
      'rapid-existing-photos-btn': makeEl('rapid-existing-photos-btn'),
      'quick-photo-modal': makeEl('quick-photo-modal'),
      'quick-photo-title': makeEl('quick-photo-title'),
      'quick-photo-input': makeEl('quick-photo-input'),
      'quick-photo-input-label': makeEl('quick-photo-input-label'),
      'quick-photo-preview': makeEl('quick-photo-preview'),
      'quick-photo-icon': makeEl('quick-photo-icon'),
      'quick-photo-dropzone': makeEl('quick-photo-dropzone'),
      'quick-photo-existing-wrap': existingWrap,
      'quick-photo-existing-grid': existingGrid,
    }};
    elements['rapid-vision-provider'].value = 'local';

    globalThis.window = {{
      location: {{ host: 'localhost:8000', origin: 'http://localhost:8000', hash: '' }},
      addEventListener() {{}},
      matchMedia: () => ({{ matches: false, addEventListener() {{}} }}),
    }};
    globalThis.document = {{
      readyState: 'complete',
      activeElement: null,
      getElementById: (id) => elements[id] || null,
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener() {{}},
      createElement: (tag) => makeEl(tag),
    }};

    const photos = [1, 2, 3, 4, 5, 6].map((id) => ({{
      id,
      photo_path: `/uploads/originals/bin_p${{id}}.jpg`,
      thumbnail_path: `/uploads/thumbnails/bin_p${{id}}_thumb.webp`,
      photo_type: 'container',
    }}));
    const bin62 = {{
      id: 62,
      name: 'A9',
      location_type: 'drawer',
      photos,
      children: [],
    }};
    const item137 = {{ id: 137, name: 'Drok Boost Converter', location_id: 62, item_photo: '/uploads/originals/satellite.jpg' }};

    const apiCalls = [];
    globalThis.fetch = async (url, opts = {{}}) => {{
      const u = String(url);
      const m = (opts.method || 'GET').toUpperCase();
      apiCalls.push({{ u, m, body: opts.body || null }});
      if (u.includes('/vision-providers')) {{
        return {{ ok: true, status: 200, json: async () => ({{ active_provider: 'local', providers: {{ local: {{ configured: true, available: true }} }} }}) }};
      }}
      if (u.includes('/analyze-photo')) {{
        return {{
          ok: true,
          status: 200,
          json: async () => ({{
            status: 'success',
            message: 'Found 1 item',
            items: [{{ name: 'Drok Boost Converter', estimated_qty: 1, crop_photo_path: '/uploads/originals/ai_crop_real.jpg' }}],
          }}),
        }};
      }}
      if (u.endsWith('/api/v1/items/bulk')) {{
        return {{
          ok: true,
          status: 201,
          json: async () => ([{{ id: 137, name: 'Drok Boost Converter', location_id: 62, item_photo: '/uploads/originals/ai_crop_real.jpg' }}]),
        }};
      }}
      if (u.includes('/api/v1/locations/tree')) {{
        return {{ ok: true, status: 200, json: async () => ([bin62]) }};
      }}
      if (u.includes('/api/v1/items/page')) {{
        return {{ ok: true, status: 200, json: async () => ({{ items: [item137], total: 1, limit: 200, next_cursor: null, has_more: false }}) }};
      }}
      if (u.includes('/api/v1/items?')) {{
        return {{ ok: true, status: 200, json: async () => ([item137]) }};
      }}
      return {{ ok: true, status: 200, json: async () => ({{}}) }};
    }};

    const stateMod = await import('file://{js_dir}/state.js');
    const modalsMod = await import('file://{js_dir}/modals.js');

    stateMod.state.locationMap.set(62, bin62);
    stateMod.state.items = [item137];

    // a) Rapid scan save with an ai_crop photo must NOT fire find-item-images
    await modalsMod.openRapidEntryModal(62, {{ photoIds: [1], autoScan: true }});
    await modalsMod.submitRapidEntry();
    const findImageCalls = apiCalls.filter(c => c.u.includes('/find-item-images'));
    if (findImageCalls.length > 0) {{
      throw new Error(`Expected submitRapidEntry NOT to call /find-item-images when item already has ai_crop photo, got ${{JSON.stringify(findImageCalls)}}`);
    }}

    // b) Replace item photo modal for item 137 in bin 62 must list all 6 uploaded bin photos
    modalsMod.openQuickPhotoModal({{ kind: 'item', id: 137, title: 'Replace item photo' }});
    if (existingWrap.style.display !== 'block') {{
      throw new Error(`Expected #quick-photo-existing-wrap to be visible for item with bin photos, got display=${{existingWrap.style.display}}`);
    }}
    for (let i = 1; i <= 6; i++) {{
      if (!existingGrid.innerHTML.includes(`/uploads/originals/bin_p${{i}}.jpg`)) {{
        throw new Error(`Expected #quick-photo-existing-grid to include bin photo ${{i}}, got ${{existingGrid.innerHTML}}`);
      }}
    }}
    process.exit(0);
    """
    proc = subprocess.run([node_exe, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"Crop preservation & item replace test failed:\n{proc.stderr}"


def test_item_view_shows_saved_photos_and_converts_selected_to_single_pdf(client):
    import io
    import shutil
    import subprocess
    from pathlib import Path
    from PIL import Image as PILImage
    import pytest

    loc = client.post("/api/v1/locations", json={"name": "A9", "location_type": "drawer"}).json()
    uploaded_paths = []
    for idx, color in enumerate([(220, 40, 40), (40, 180, 60), (40, 80, 220)], start=1):
        buf = io.BytesIO()
        PILImage.new("RGB", (2200, 1600), color=color).save(buf, format="JPEG", quality=92)
        buf.seek(0)
        up = client.post(
            f"/api/v1/locations/{loc['id']}/photos",
            files={"file": (f"doc_page_{idx}.jpg", buf, "image/jpeg")},
        )
        assert up.status_code == 201, up.text
        uploaded_paths.append(up.json()["photo_path"])

    item = client.post(
        "/api/v1/items",
        json={
            "name": "Drok DC-DC Boost Converter Module",
            "location_id": loc["id"],
            "quantity": 1,
            "item_photo": uploaded_paths[0],
        },
    ).json()

    # Convert selected 2 document images into a single reduced-resolution PDF attachment
    pdf_resp = client.post(
        f"/api/v1/items/{item['id']}/attachments/from-photos-pdf",
        json={
            "photo_paths": [uploaded_paths[1], uploaded_paths[2]],
            "title": "Drok Manual & Specs",
            "max_dimension": 1200,
        },
    )
    assert pdf_resp.status_code == 201, pdf_resp.text
    att = pdf_resp.json()
    assert att["attachment_type"] == "pdf"
    assert att["content_type"] == "application/pdf"
    assert att["filename"].endswith(".pdf")
    assert att["title"] == "Drok Manual & Specs"
    assert att["file_path"].startswith("/uploads/attachments/")
    assert att["size_bytes"] > 100

    dl = client.get(att["file_path"])
    assert dl.status_code == 200
    assert dl.content.startswith(b"%PDF-")
    assert b"/Count 2" in dl.content
    assert dl.headers.get("X-Frame-Options") == "SAMEORIGIN"
    assert "frame-ancestors 'self'" in (dl.headers.get("Content-Security-Policy") or "")

    # Frontend test: renderItemView shows all 6 saved images and converts selected images into one PDF
    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not installed")

    js_dir = (Path(__file__).resolve().parent.parent / "app" / "static" / "js").as_posix()
    script = f"""
    globalThis.localStorage = {{ getItem: () => null, setItem() {{}} }};
    globalThis.BroadcastChannel = undefined;

    function makeEl(id) {{
      const classes = new Set();
      return {{
        id,
        value: '',
        textContent: '',
        innerHTML: '',
        style: {{ display: '' }},
        dataset: {{}},
        disabled: false,
        checked: false,
        scrollTop: 0,
        classList: {{
          add(...c) {{ c.forEach(x => classes.add(x)); }},
          remove(...c) {{ c.forEach(x => classes.delete(x)); }},
          toggle(c, force) {{
            if (force === undefined) {{
              if (classes.has(c)) {{ classes.delete(c); return false; }}
              classes.add(c); return true;
            }}
            if (force) classes.add(c); else classes.delete(c);
            return Boolean(force);
          }},
          contains(c) {{ return classes.has(c); }},
        }},
        appendChild() {{}},
        remove() {{}},
        addEventListener() {{}},
        querySelector() {{ return null; }},
      }};
    }}

    const workspace = makeEl('app-workspace');
    const pdfTitleInput = makeEl('item-pdf-title-137');
    pdfTitleInput.value = 'Datasheet Pages';
    const pdfBtn = makeEl('item-convert-pdf-btn-137');
    const elements = {{
      'app-workspace': workspace,
      'toast-shelf': makeEl('toast-shelf'),
      'item-pdf-title-137': pdfTitleInput,
      'item-convert-pdf-btn-137': pdfBtn,
      'item-attachments-list-137': makeEl('item-attachments-list-137'),
      'item-audit-history-137': makeEl('item-audit-history-137'),
      'attachment-viewer-modal': makeEl('attachment-viewer-modal'),
      'attachment-viewer-card': makeEl('attachment-viewer-card'),
      'attachment-viewer-badge': makeEl('attachment-viewer-badge'),
      'attachment-viewer-title': makeEl('attachment-viewer-title'),
      'attachment-viewer-meta': makeEl('attachment-viewer-meta'),
      'attachment-viewer-frame': makeEl('attachment-viewer-frame'),
      'attachment-viewer-img-wrap': makeEl('attachment-viewer-img-wrap'),
      'attachment-viewer-img': makeEl('attachment-viewer-img'),
      'attachment-viewer-expand-btn': makeEl('attachment-viewer-expand-btn'),
      'attachment-viewer-newtab': makeEl('attachment-viewer-newtab'),
      'attachment-viewer-download': makeEl('attachment-viewer-download'),
    }};

    globalThis.window = {{
      location: {{ host: 'localhost:8000', origin: 'http://localhost:8000', hash: '' }},
      addEventListener() {{}},
      matchMedia: () => ({{ matches: false, addEventListener() {{}} }}),
    }};
    Object.defineProperty(globalThis, 'navigator', {{
      value: {{ userAgent: 'Mozilla/5.0 Windows NT 10.0', maxTouchPoints: 0 }},
      configurable: true,
    }});
    globalThis.window.navigator = globalThis.navigator;
    globalThis.document = {{
      readyState: 'complete',
      activeElement: null,
      getElementById: (id) => elements[id] || null,
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener() {{}},
      createElement: (tag) => makeEl(tag),
    }};

    const apiCalls = [];
    globalThis.fetch = async (url, opts = {{}}) => {{
      const u = String(url);
      const m = (opts.method || 'GET').toUpperCase();
      const body = opts.body ? JSON.parse(opts.body) : null;
      apiCalls.push({{ u, m, body }});
      if (u.endsWith('/attachments/from-photos-pdf') && m === 'POST') {{
        return {{
          ok: true,
          status: 201,
          json: async () => ({{
            id: 55,
            item_id: 137,
            file_path: '/uploads/attachments/merged.pdf',
            filename: 'Datasheet_Pages.pdf',
            attachment_type: 'pdf',
            title: 'Datasheet Pages',
            size_bytes: 42000,
          }}),
        }};
      }}
      if (u.endsWith('/attachments') && m === 'GET') {{
        return {{ ok: true, status: 200, json: async () => ([]) }};
      }}
      if (u.endsWith('/api/v1/items/137') && m === 'GET') {{
        return {{ ok: true, status: 200, json: async () => ({{ id: 137, audit_logs: [] }}) }};
      }}
      return {{ ok: true, status: 200, json: async () => ([]) }};
    }};

    const stateMod = await import('file://{js_dir}/state.js');
    const viewsMod = await import('file://{js_dir}/views.js');

    const photos = [1, 2, 3, 4, 5, 6].map((id) => ({{
      id,
      photo_path: `/uploads/originals/bin_p${{id}}.jpg`,
      thumbnail_path: `/uploads/thumbnails/bin_p${{id}}_thumb.webp`,
      photo_type: 'container',
    }}));
    stateMod.state.locationMap.set(62, {{
      id: 62,
      name: 'A9',
      location_type: 'drawer',
      photos,
      children: [],
    }});
    stateMod.state.items = [{{
      id: 137,
      name: 'Drok DC-DC Boost Converter Module',
      location_id: 62,
      item_photo: '/uploads/originals/bin_p1.jpg',
      quantity: 1,
      unit: 'pcs',
      status: 'stored',
    }}];

    viewsMod.renderItemView(137);
    if (!workspace.innerHTML.includes('item-saved-photos-grid')) {{
      throw new Error('Expected renderItemView to render item-saved-photos-grid');
    }}
    for (let i = 1; i <= 6; i++) {{
      if (!workspace.innerHTML.includes(`/uploads/originals/bin_p${{i}}.jpg`)) {{
        throw new Error(`Expected renderItemView to display saved photo ${{i}}`);
      }}
    }}
    if (workspace.innerHTML.includes('item-pdf-title-137')) {{
      throw new Error('Expected default viewing mode NOT to show PDF conversion form controls until triggered from menu');
    }}
    if (!workspace.innerHTML.includes('data-action="toggleItemPhotosMoreMenu"') || !workspace.innerHTML.includes('[137,')) {{
      throw new Error('Expected default viewing mode to include quiet overflow menu trigger for photo actions');
    }}

    // Enter PDF selection mode from the overflow menu action
    viewsMod.toggleItemPdfSelectMode(137, true);
    if (!workspace.innerHTML.includes('item-pdf-title-137')) {{
      throw new Error('Expected PDF selection mode to render PDF toolbar controls');
    }}

    // Select 3 document photos in custom order and convert to 1 PDF
    viewsMod.toggleItemPdfPhotoSelection(137, '/uploads/originals/bin_p4.jpg', true);
    viewsMod.toggleItemPdfPhotoSelection(137, '/uploads/originals/bin_p2.jpg', true);
    viewsMod.toggleItemPdfPhotoSelection(137, '/uploads/originals/bin_p5.jpg', true);
    await viewsMod.convertSelectedItemPhotosToPdf(137);

    const pdfCall = apiCalls.find(c => c.u === '/api/v1/items/137/attachments/from-photos-pdf' && c.m === 'POST');
    if (!pdfCall) {{
      throw new Error('Expected POST /api/v1/items/137/attachments/from-photos-pdf to be called');
    }}
    const expectedOrder = ['/uploads/originals/bin_p4.jpg', '/uploads/originals/bin_p2.jpg', '/uploads/originals/bin_p5.jpg'];
    if (JSON.stringify(pdfCall.body.photo_paths) !== JSON.stringify(expectedOrder)) {{
      throw new Error(`Expected photo_paths in selection order ${{JSON.stringify(expectedOrder)}}, got ${{JSON.stringify(pdfCall.body.photo_paths)}}`);
    }}
    if (workspace.innerHTML.includes('item-pdf-title-137')) {{
      throw new Error('Expected PDF selection mode to exit back to clean viewing mode after creating PDF');
    }}

    // In-app attachment viewer window & fullscreen toggle
    viewsMod.openAttachmentViewer('/uploads/attachments/merged.pdf', 'Datasheet Pages', 'pdf', 'Datasheet_Pages.pdf', '41 KB');
    if (!elements['attachment-viewer-modal'].classList.contains('open')) {{
      throw new Error('Expected openAttachmentViewer to open #attachment-viewer-modal inside the app');
    }}
    if (!String(elements['attachment-viewer-frame'].src || '').startsWith('/uploads/attachments/merged.pdf')) {{
      throw new Error(`Expected #attachment-viewer-frame.src to load PDF, got ${{elements['attachment-viewer-frame'].src}}`);
    }}
    viewsMod.toggleAttachmentViewerFullscreen();
    if (!elements['attachment-viewer-card'].classList.contains('is-fullscreen')) {{
      throw new Error('Expected toggleAttachmentViewerFullscreen to toggle .is-fullscreen on viewer card');
    }}
    viewsMod.closeAttachmentViewerModal();
    if (elements['attachment-viewer-modal'].classList.contains('open')) {{
      throw new Error('Expected closeAttachmentViewerModal to close #attachment-viewer-modal');
    }}
    process.exit(0);
    """
    proc = subprocess.run([node_exe, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"Item saved photos & PDF conversion frontend test failed:\n{proc.stderr}"


def _jpeg_bytes(color=(10, 20, 30)):
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color).save(buf, format="JPEG")
    buf.seek(0)
    return buf


def test_pdf_from_photos_remove_source_photos_does_not_crash(client):
    loc = client.post("/api/v1/locations", json={"name": "PDF Room", "location_type": "room"}).json()
    photo = client.post(
        f"/api/v1/locations/{loc['id']}/photos",
        files={"file": ("a.jpg", _jpeg_bytes(), "image/jpeg")},
    ).json()
    item = client.post("/api/v1/items", json={"name": "Manual", "location_id": loc["id"]}).json()
    resp = client.post(
        f"/api/v1/items/{item['id']}/attachments/from-photos-pdf",
        json={"photo_paths": [photo["photo_path"]], "remove_source_photos": True},
    )
    assert resp.status_code == 201
    assert client.get(f"/api/v1/locations/{loc['id']}/photos").json() == []


def test_pending_reference_blocks_photo_cleanup(client, db_session):
    from app.services.photo_service import photo_service
    up = client.post("/api/v1/photos/upload", files={"file": ("p.jpg", _jpeg_bytes(), "image/jpeg")}).json()
    path = up["original_path"]
    photo_service.register_pending_reference(db_session, path)
    try:
        assert photo_service.cleanup_unreferenced_photo(db_session, path) is False
    finally:
        photo_service.release_pending_references(db_session)
    assert photo_service.cleanup_unreferenced_photo(db_session, path) is True


def test_cmyk_upload_saves_as_jpeg(client):
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("CMYK", (40, 40), (0, 0, 0, 0)).save(buf, format="JPEG")
    buf.seek(0)
    resp = client.post("/api/v1/photos/upload", files={"file": ("cmyk.jpg", buf, "image/jpeg")})
    assert resp.status_code == 200


def test_image_download_blocks_host_resolving_to_private_ip(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock, MagicMock
    from app.services import image_lookup_service
    monkeypatch.setattr(image_lookup_service, "_host_resolves_publicly", lambda host: False)
    http_client = MagicMock()
    http_client.get = AsyncMock()
    saved = asyncio.run(image_lookup_service.download_and_save_image(http_client, "https://evil.example.com/a.png"))
    assert saved is None
    http_client.get.assert_not_called()


def test_sweep_removes_only_old_unreferenced_ai_crops(db_session):
    import os, time
    from app.models.item import Item
    db_session.add(Item(name='anchor'))
    db_session.commit()
    from app.core.config import settings
    from app.services.photo_service import photo_service
    old = settings.ORIGINALS_DIR / "ai_crop_old.jpg"
    fresh = settings.ORIGINALS_DIR / "ai_crop_fresh.jpg"
    for p in (old, fresh):
        p.write_bytes(b"x")
    stale = time.time() - 3 * 24 * 3600
    os.utime(old, (stale, stale))
    assert photo_service.sweep_orphan_ai_crops(db_session) == 1
    assert not old.exists() and fresh.exists()
    fresh.unlink()


def test_oversized_declared_download_is_rejected():
    import asyncio
    import httpx
    from app.services import image_lookup_service as ils
    resp = httpx.Response(200, headers={"content-length": str(ils._MAX_IMAGE_BYTES + 1)})
    try:
        asyncio.run(ils._reject_oversized_response(resp))
        raised = False
    except httpx.HTTPError:
        raised = True
    assert raised


async def test_download_without_content_length_is_capped_while_streaming(monkeypatch):
    from unittest.mock import MagicMock
    from app.services import image_lookup_service as ils

    monkeypatch.setattr(ils, "_MAX_IMAGE_BYTES", 10)
    monkeypatch.setattr(ils.photo_service, "process_and_save", lambda upload: pytest.fail("oversized body must not be saved"))
    big = MagicMock(status_code=200, headers={"content-type": "image/png"}, content=b"x" * 11)

    async def fake_get(url, **kwargs):
        return big

    assert await ils.download_and_save_image(make_http_client(fake_get), "https://upload.wikimedia.org/a.png") is None


def _old_crop(name):
    import os, time
    from app.core.config import settings
    path = settings.ORIGINALS_DIR / name
    path.write_bytes(b"x")
    stale = time.time() - 3 * 24 * 3600
    os.utime(path, (stale, stale))
    return path


def test_cleanup_unused_crops_defaults_to_dry_run_and_keeps_referenced(client):
    unused = _old_crop("ai_crop_unused_x.jpg")
    used = _old_crop("ai_crop_used_x.jpg")
    client.post("/api/v1/items", json={"name": "Holder", "item_photo": "/uploads/originals/ai_crop_used_x.jpg"})
    try:
        dry = client.post("/api/v1/system/cleanup-unused-crops").json()
        assert dry == {"dry_run": True, "unused_crops": 1}
        assert unused.exists() and used.exists()
        real = client.post("/api/v1/system/cleanup-unused-crops?dry_run=false").json()
        assert real == {"dry_run": False, "unused_crops": 1}
        assert not unused.exists() and used.exists()
    finally:
        unused.unlink(missing_ok=True)
        used.unlink(missing_ok=True)


def test_convert_item_to_box_keeps_photo_reference_registered(client, db_session):
    from app.services.photo_service import photo_service
    up = client.post("/api/v1/photos/upload", files={"file": ("c.jpg", _jpeg_bytes(), "image/jpeg")}).json()
    item = client.post("/api/v1/items", json={"name": "Camera", "item_photo": up["original_path"]}).json()
    resp = client.post(f"/api/v1/items/{item['id']}/convert-to-box", json={"keep_item_inside": False})
    assert resp.status_code == 201
    assert photo_service._inflight_refs.get(up["original_path"], 0) == 0
    assert photo_service.cleanup_unreferenced_photo(db_session, up["original_path"]) is False


def test_item_photos_and_location_cards_navigation_and_edge_cases():
    import shutil
    import subprocess
    from pathlib import Path

    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not installed")

    js_dir = (Path(__file__).resolve().parent.parent / "app" / "static" / "js").as_posix()
    script = f"""
    globalThis.localStorage = {{ getItem: () => null, setItem() {{}} }};
    globalThis.requestAnimationFrame = (fn) => fn && fn();
    globalThis.window = {{
      location: {{ origin: 'http://localhost', hash: '#/item/1', pathname: '/' }},
      innerWidth: 1440,
      innerHeight: 900,
      addEventListener() {{}},
      history: {{ pushState() {{}}, replaceState() {{}} }},
    }};
    globalThis.history = globalThis.window.history;
    globalThis.fetch = async () => ({{ ok: true, status: 200, json: async () => ({{ audit_logs: [], attachments: [] }}) }});

    function makeEl(id = '') {{
      const classes = new Set();
      return {{
        id,
        value: '',
        innerHTML: '',
        textContent: '',
        style: {{}},
        dataset: {{}},
        scrollTop: 0,
        classList: {{
          add: (...c) => c.forEach(x => classes.add(x)),
          remove: (...c) => c.forEach(x => classes.delete(x)),
          contains: (c) => classes.has(c),
        }},
      }};
    }}

    const workspace = makeEl('app-workspace');
    globalThis.document = {{
      title: '',
      getElementById: (id) => (id === 'app-workspace' ? workspace : null),
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener() {{}},
    }};

    const stateMod = await import('file://{js_dir}/state.js');
    const viewsMod = await import('file://{js_dir}/views.js');

    const drawerA = {{ id: 101, name: 'Drawer 1', location_type: 'drawer', parent_id: 10, grid_row: 1, grid_col: 1, grid_row_span: 1, grid_col_span: 1, total_item_count: 1, children: [] }};
    const unitA = {{ id: 10, name: 'Day Bed', location_type: 'container', parent_id: 1, container_photo: '/uploads/originals/unit_a.jpg', grid_rows: 1, grid_cols: 3, total_item_count: 1, children: [drawerA] }};
    const roomA = {{ id: 1, name: 'Office', location_type: 'room', parent_id: null, context_photo: '/uploads/originals/room_a.jpg', children: [unitA] }};

    const drawerB = {{ id: 201, name: 'Shelf Top', location_type: 'drawer', parent_id: 20, grid_row: 1, grid_col: 2, grid_row_span: 1, grid_col_span: 1, total_item_count: 1, children: [] }};
    const unitB = {{ id: 20, name: 'Parts Rack', location_type: 'container', parent_id: 2, container_photo: '/uploads/originals/unit_b.jpg', grid_rows: 2, grid_cols: 2, total_item_count: 1, children: [drawerB] }};
    const unitBNoDrawer = {{ id: 21, name: 'Plain Tote', location_type: 'container', parent_id: 2, container_photo: '/uploads/originals/tote.jpg', total_item_count: 1, children: [] }};
    const roomB = {{ id: 2, name: 'Storage Closet', location_type: 'room', parent_id: null, children: [unitB, unitBNoDrawer] }};

    stateMod.state.locations = [roomA, roomB];
    stateMod.indexLocations();

    const item1 = {{ id: 1, name: 'JST Connectors', location_id: 101, item_photo: '/uploads/originals/item1.jpg', attachments: [] }};
    const item2 = {{ id: 2, name: 'M3 Screws', location_id: 201, item_photo: '/uploads/originals/item2.jpg', attachments: [] }};
    const itemNoContainer = {{ id: 3, name: 'Loose Tripod', location_id: 1, item_photo: '/uploads/originals/item3.jpg', attachments: [] }};
    const itemNoSubLoc = {{ id: 4, name: 'Cables', location_id: 21, item_photo: '/uploads/originals/item4.jpg', attachments: [] }};
    stateMod.state.items = [item1, item2, itemNoContainer, itemNoSubLoc];

    function getPhotosLocationGrid(html) {{
      const start = html.indexOf('<div class="item-view-photos-grid"');
      const end = html.indexOf('<div class="item-saved-photos-section');
      if (start === -1 || end === -1 || end <= start) {{
        throw new Error('Could not isolate item-view-photos-grid section');
      }}
      return html.slice(start, end);
    }}

    function getPhotosGallery(html) {{
      const start = html.indexOf('<div class="item-saved-photos-section');
      const end = html.indexOf('<div class="item-where-grid">');
      if (start === -1 || end === -1 || end <= start) {{
        throw new Error('Could not isolate item-saved-photos-section');
      }}
      return html.slice(start, end);
    }}

    // 1. Item 1 in Room 1 -> Unit 10 -> Drawer 101
    viewsMod.renderItemView(1);
    const html1 = workspace.innerHTML;
    const grid1 = getPhotosLocationGrid(html1);
    const gallery1 = getPhotosGallery(html1);
    // Left card stays Item photo with lightbox and Paste/Crop/Replace/Auto-find
    if (!grid1.includes('/uploads/originals/item1.jpg') || !grid1.includes('Item photo')) {{
      throw new Error('Left card must keep Item photo: ' + grid1);
    }}
    for (const tool of ['Paste', 'Crop', 'Replace', 'Auto-find']) {{
      if (!grid1.includes(tool)) {{
        throw new Error(`Left card missing "${{tool}}" button: ` + grid1);
      }}
    }}
    // Middle card shows container photo and navigates to #/unit/10 without lightbox
    if (!grid1.includes('href="#/unit/10"') || !grid1.includes('data-action="handleItemUnitLinkClick"') || !grid1.includes('data-args="[10,') || !grid1.includes('/uploads/originals/unit_a.jpg') || !grid1.includes('Day Bed')) {{
      throw new Error('Middle card missing unit link, photo, or name: ' + grid1);
    }}
    const middleStart1 = grid1.indexOf('href="#/unit/10"');
    const middleEnd1 = grid1.indexOf('</a>', middleStart1);
    const middleAnchor1 = grid1.slice(middleStart1, middleEnd1);
    if (middleAnchor1.includes('openLightbox')) {{
      throw new Error('Middle card must not open lightbox: ' + middleAnchor1);
    }}
    // Right card is purely visual/static
    if (!grid1.includes('is-static-card') || !grid1.includes('Where in Day Bed')) {{
      throw new Error('Right card missing static card or caption: ' + grid1);
    }}
    const rightCardIdx1 = grid1.indexOf('is-static-card');
    const rightCardHtml1 = grid1.slice(rightCardIdx1);
    if (rightCardHtml1.includes('onclick=') || rightCardHtml1.includes('data-action=') || rightCardHtml1.includes('role="button"') || rightCardHtml1.includes('tabindex=') || rightCardHtml1.includes('locateDrawerInUnit') || rightCardHtml1.includes('openLightbox')) {{
      throw new Error('Right card must be purely static without click/button/focus/lightbox attributes: ' + rightCardHtml1);
    }}
    // Photos gallery below stays reverted without extra Auto-find or Replace main photo
    if (gallery1.includes('Auto-find') || gallery1.includes('Replace main photo')) {{
      throw new Error('Photos gallery should stay reverted without extra main-photo actions: ' + gallery1);
    }}

    // 2. Item 2 in Room 2 -> Unit 20 -> Drawer 201 (different container link)
    viewsMod.renderItemView(2);
    const grid2 = getPhotosLocationGrid(workspace.innerHTML);
    if (!grid2.includes('/uploads/originals/item2.jpg') || !grid2.includes('Item photo')) {{
      throw new Error('Item 2 left card should keep Item photo: ' + grid2);
    }}
    if (!grid2.includes('href="#/unit/20"') || !grid2.includes('data-action="handleItemUnitLinkClick"') || !grid2.includes('data-args="[20,') || !grid2.includes('/uploads/originals/unit_b.jpg') || !grid2.includes('Parts Rack')) {{
      throw new Error('Item 2 middle card should link to #/unit/20: ' + grid2);
    }}
    if (!grid2.includes('Where in Parts Rack')) {{
      throw new Error('Item 2 right card missing caption: ' + grid2);
    }}

    // 3. Item with no container -> no broken #/unit/ link
    viewsMod.renderItemView(3);
    const grid3 = getPhotosLocationGrid(workspace.innerHTML);
    if (grid3.includes('#/unit/') || !grid3.includes('No container photo')) {{
      throw new Error('Item with no container should not render a broken #/unit/ link: ' + grid3);
    }}

    // 4. Item with container (id 21) but no location inside -> middle card links to #/unit/21, right card static
    viewsMod.renderItemView(4);
    const grid4 = getPhotosLocationGrid(workspace.innerHTML);
    if (!grid4.includes('href="#/unit/21"') || !grid4.includes('is-static-card')) {{
      throw new Error('Item 4 should link middle card to #/unit/21 and keep right card static: ' + grid4);
    }}

    process.exit(0);
    """
    proc = subprocess.run([node_exe, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"Photos & Location cards test failed:\n{proc.stderr}"


def test_regression_multi_photo_local_ollama_avoids_4096_context_overflow(client):
    import base64
    import io
    from unittest.mock import MagicMock, patch
    from PIL import Image

    drawer = client.post("/api/v1/locations", json={"name": "Drawer 5", "location_type": "drawer"}).json()
    uploaded_ids = []
    for idx, color in enumerate([(180, 40, 40), (40, 80, 160)]):
        buf = io.BytesIO()
        Image.new("RGB", (1600, 1200), color).save(buf, format="JPEG", quality=90)
        up = client.post(
            f"/api/v1/locations/{drawer['id']}/photos",
            files={"file": (f"angle_{idx}.jpg", buf.getvalue(), "image/jpeg")},
        )
        assert up.status_code == 201, up.text
        uploaded_ids.append(up.json()["id"])

    captured_payloads = []
    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.json.return_value = {
        "message": {
            "content": '{"items": [{"name": "Red Heat Gun", "category": "Tools", "estimated_qty": 1, "brief_specs": "1500W", "bbox": [100, 100, 900, 900]}]}'
        }
    }

    async def fake_post(url, json=None, **kwargs):
        captured_payloads.append(json)
        return fake_resp

    with patch("app.services.vision_service.VisionService._post_vision_json", side_effect=fake_post):
        res = client.post(
            f"/api/v1/locations/{drawer['id']}/analyze-photo",
            data={"photo_ids": ",".join(str(i) for i in uploaded_ids), "provider": "local"},
        )

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "success"
    assert body["items"][0]["crop_photo_path"].startswith("/uploads/originals/")

    assert len(captured_payloads) == 1
    sent = captured_payloads[0]
    assert sent["think"] is False
    assert sent["options"]["num_ctx"] >= 16384
    imgs = sent["messages"][0]["images"]
    assert len(imgs) == 2
    for b64 in imgs:
        with Image.open(io.BytesIO(base64.b64decode(b64))) as im:
            assert max(im.size) <= 1024


def test_drawer_photo_showcase_zoom_and_magnifier():
    import shutil
    import subprocess
    from pathlib import Path
    import pytest

    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not installed")

    js_dir = (Path(__file__).resolve().parent.parent / "app" / "static" / "js").as_posix()
    script = f"""
    globalThis.localStorage = {{ getItem: () => null, setItem() {{}} }};
    globalThis.BroadcastChannel = undefined;

    function makeEl(id) {{
      const classes = new Set();
      const listeners = {{}};
      return {{
        id,
        innerHTML: '',
        textContent: '',
        scrollTop: 0,
        style: {{}},
        isConnected: true,
        offsetWidth: 168,
        offsetHeight: 168,
        naturalWidth: 800,
        naturalHeight: 600,
        src: '/uploads/originals/d1_main.jpg',
        currentSrc: '/uploads/originals/d1_main.jpg',
        classList: {{
          add(...c) {{ c.forEach(x => classes.add(x)); }},
          remove(...c) {{ c.forEach(x => classes.delete(x)); }},
          contains(c) {{ return classes.has(c); }},
        }},
        getBoundingClientRect() {{
          return {{ left: 0, top: 0, width: 400, height: 300 }};
        }},
        querySelector() {{ return null; }},
        querySelectorAll() {{ return []; }},
        addEventListener(type, fn) {{
          listeners[type] = listeners[type] || [];
          listeners[type].push(fn);
        }},
        dispatch(type, ev) {{
          (listeners[type] || []).forEach(fn => fn(ev));
        }},
        resetListeners() {{
          Object.keys(listeners).forEach(k => delete listeners[k]);
        }},
        focus() {{}},
      }};
    }}

    const workspace = makeEl('app-workspace');
    const stage151 = makeEl('drawer-photo-stage-151');
    const img151 = makeEl('drawer-photo-stage-img-151');
    const lens151 = makeEl('drawer-photo-magnifier-lens-151');
    const hint151 = makeEl('drawer-photo-stage-hint-151');
    const status151 = makeEl('drawer-photo-zoom-status-151');
    const zoomInBtn151 = makeEl('drawer-photo-zoom-in-btn-151');
    const zoomOutBtn151 = makeEl('drawer-photo-zoom-out-btn-151');
    stage151.querySelector = (sel) => {{
      if (sel === '.drawer-photo-stage-img') return img151;
      if (sel === '.drawer-photo-magnifier-lens') return lens151;
      if (sel === '.drawer-photo-stage-hint') return hint151;
      return null;
    }};

    globalThis.window = {{
      location: {{ host: 'localhost:8000', origin: 'http://localhost:8000', hash: '#/drawer/151' }},
      addEventListener() {{}},
      matchMedia: () => ({{ matches: false, addEventListener() {{}} }}),
    }};
    globalThis.document = {{
      readyState: 'complete',
      getElementById: (id) => {{
        if (id === 'app-workspace') return workspace;
        if (id === 'drawer-photo-stage-151') return stage151;
        if (id === 'drawer-photo-zoom-status-151') return status151;
        if (id === 'drawer-photo-zoom-in-btn-151') return zoomInBtn151;
        if (id === 'drawer-photo-zoom-out-btn-151') return zoomOutBtn151;
        return null;
      }},
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener() {{}},
    }};

    const stateMod = await import('file://{js_dir}/state.js');
    const drawerMod = await import('file://{js_dir}/drawer-view.js');

    stateMod.state.locationMap.set(151, {{
      id: 151,
      name: 'Drawer 1',
      location_type: 'drawer',
      grid_row: 1,
      grid_col: 1,
      photos: [
        {{ id: 10, photo_path: '/uploads/originals/d1_main.jpg', thumbnail_path: '/uploads/thumbnails/d1_main_thumb.webp', photo_type: 'container' }},
        {{ id: 11, photo_path: '/uploads/originals/d1_alt.jpg', thumbnail_path: '/uploads/thumbnails/d1_alt_thumb.webp', photo_type: 'container' }},
      ],
      children: [],
    }});
    stateMod.state.locationMap.set(152, {{
      id: 152,
      name: 'Drawer 2',
      location_type: 'drawer',
      grid_row: 2,
      grid_col: 1,
      photos: [],
      children: [],
    }});
    stateMod.state.locationMap.set(153, {{
      id: 153,
      name: 'Drawer 3',
      location_type: 'drawer',
      grid_row: 3,
      grid_col: 1,
      photos: [
        {{ id: 12, photo_path: '/uploads/originals/d3_only.jpg', thumbnail_path: '/uploads/thumbnails/d3_only_thumb.webp', photo_type: 'container' }},
      ],
      children: [],
    }});
    stateMod.state.items = [];

    // 1. Drawer with photos renders strip above 2-column showcase, zoom-in entrance, full-res main image, magnifier lens, and a11y controls
    drawerMod.renderDrawerView(151);
    const html1 = workspace.innerHTML;
    if (!html1.includes('drawer-main-grid') || !html1.includes('drawer-photo-showcase')) {{
      throw new Error('Expected 2-column drawer-main-grid and drawer-photo-showcase when drawer has photos');
    }}
    if (html1.indexOf('drawer-photos-strip') > html1.indexOf('drawer-main-grid')) {{
      throw new Error('Expected full-width drawer-photos-strip to render above drawer-main-grid');
    }}
    if (!html1.includes('drawer-photos-preview-thumbs')) {{
      throw new Error('Expected multi-photo drawer to include collapsed preview thumbs');
    }}
    if (!html1.includes('drawer-photo-stage is-zooming-in')) {{
      throw new Error('Expected zoom-in entrance class on initial drawer navigation');
    }}
    if (!html1.includes('/uploads/originals/d1_main.jpg')) {{
      throw new Error('Expected main stage to render full-resolution photo URL');
    }}
    if (!html1.includes('drawer-photo-magnifier-lens') || !html1.includes('toggleDrawerPhotoMagnify')) {{
      throw new Error('Expected hover magnifier lens and keyboard-accessible zoom toggle');
    }}

    // 1b. Hover magnifier centers the hovered coordinate inside the 168x168 lens at 2.5x zoom
    stage151.dispatch('pointermove', {{ pointerType: 'mouse', clientX: 100, clientY: 120 }});
    if (!lens151.classList.contains('is-visible')) {{
      throw new Error('Expected pointermove over image bounds to show magnifier lens');
    }}
    // lensHalf = 84, relX = 100, relY = 120, zoom = 2.5 => bgX = 84 - 250 = -166px, bgY = 84 - 300 = -216px
    if (lens151.style.backgroundPosition !== '-166px -216px') {{
      throw new Error(`Expected centered magnifier backgroundPosition "-166px -216px", got "${{lens151.style.backgroundPosition}}"`);
    }}

    // 2. Switching thumbnail updates main stage photo without replaying entrance zoom
    stage151.resetListeners();
    drawerMod.selectDrawerShowcasePhoto(151, 1);
    const html2 = workspace.innerHTML;
    if (!html2.includes('/uploads/originals/d1_alt.jpg')) {{
      throw new Error('Expected second photo to become active in main stage');
    }}
    if (html2.includes('drawer-photo-stage is-zooming-in')) {{
      throw new Error('Expected switching thumbnail not to replay entrance zoom animation');
    }}

    // 3. Toggling keyboard zoom activates is-keyboard-zoomed, renders clickable pill & +/- controls, pans with ArrowRight, zooms up to 10x and down to 1.5x, exits via event-arg toggle, exitDrawerPhotoZoom, and Escape
    stage151.resetListeners();
    drawerMod.toggleDrawerPhotoMagnify(151);
    const html3 = workspace.innerHTML;
    if (!html3.includes('is-keyboard-zoomed') || !html3.includes('aria-pressed="true"')) {{
      throw new Error('Expected keyboard zoom toggle to activate is-keyboard-zoomed and aria-pressed="true"');
    }}
    if (!html3.includes('drawer-photo-stage-hint is-clickable') || !html3.includes('data-args="[151,false]"')) {{
      throw new Error('Expected zoomed view to render clickable overlay exit pill with [151,false]');
    }}
    if (!html3.includes('id="drawer-photo-zoom-in-btn-151"') || !html3.includes('id="drawer-photo-zoom-out-btn-151"')) {{
      throw new Error('Expected zoomed view to render + and - zoom stepper buttons');
    }}
    stage151.dispatch('keydown', {{ key: 'ArrowRight', preventDefault() {{}} }});
    if (img151.style.transformOrigin !== '60% 50%') {{
      throw new Error(`Expected ArrowRight to pan transformOrigin to "60% 50%", got "${{img151.style.transformOrigin}}"`);
    }}
    stage151.dispatch('keydown', {{ key: '+', preventDefault() {{}} }});
    if (img151.style.transform !== 'scale(3)') {{
      throw new Error(`Expected "+" to zoom transform to "scale(3)", got "${{img151.style.transform}}"`);
    }}
    // Zoom further past 4x up to 10x via wheel and stepDrawerPhotoZoom
    stage151.dispatch('wheel', {{ deltaY: -120, preventDefault() {{}} }});
    if (img151.style.transform !== 'scale(3.5)') {{
      throw new Error(`Expected wheel up to zoom to "scale(3.5)", got "${{img151.style.transform}}"`);
    }}
    for (let i = 0; i < 10; i++) {{
      drawerMod.stepDrawerPhotoZoom(151, 1);
    }}
    if (img151.style.transform !== 'scale(10)') {{
      throw new Error(`Expected max zoom to reach "scale(10)", got "${{img151.style.transform}}"`);
    }}
    if (!zoomInBtn151.disabled || zoomOutBtn151.disabled) {{
      throw new Error('Expected zoom-in button disabled and zoom-out button enabled at 10x');
    }}
    for (let i = 0; i < 20; i++) {{
      drawerMod.stepDrawerPhotoZoom(151, -1);
    }}
    if (img151.style.transform !== 'scale(1.5)') {{
      throw new Error(`Expected min zoom to reach "scale(1.5)", got "${{img151.style.transform}}"`);
    }}
    if (!zoomOutBtn151.disabled || zoomInBtn151.disabled) {{
      throw new Error('Expected zoom-out button disabled and zoom-in button enabled at 1.5x');
    }}

    // Clicking "Exit zoom" via events.js passes (MouseEvent, el) as trailing args — must still exit zoom!
    drawerMod.toggleDrawerPhotoMagnify(151, {{ type: 'click' }});
    if (workspace.innerHTML.includes('is-keyboard-zoomed')) {{
      throw new Error('Expected toggleDrawerPhotoMagnify(151, eventObj) to exit zoom');
    }}
    if (drawerMod.exitDrawerPhotoZoom() !== false) {{
      throw new Error('Expected exitDrawerPhotoZoom() to return false when not zoomed');
    }}

    // Re-enter zoom and verify global exitDrawerPhotoZoom() & Escape key both exit
    stage151.resetListeners();
    drawerMod.toggleDrawerPhotoMagnify(151);
    if (drawerMod.exitDrawerPhotoZoom() !== true || workspace.innerHTML.includes('is-keyboard-zoomed')) {{
      throw new Error('Expected exitDrawerPhotoZoom() to exit active zoom and return true');
    }}

    stage151.resetListeners();
    drawerMod.toggleDrawerPhotoMagnify(151);
    stage151.dispatch('keydown', {{ key: 'Escape', preventDefault() {{}} }});
    const htmlAfterEsc = workspace.innerHTML;
    if (htmlAfterEsc.includes('is-keyboard-zoomed')) {{
      throw new Error('Expected Escape key to exit keyboard zoom mode');
    }}

    // 4. Single-photo drawer omits redundant preview thumb in collapsed strip bar
    drawerMod.renderDrawerView(153);
    const htmlSingle = workspace.innerHTML;
    if (!htmlSingle.includes('drawer-main-grid') || htmlSingle.includes('drawer-photos-preview-thumbs')) {{
      throw new Error('Expected single-photo drawer to render showcase grid without redundant collapsed preview thumbs');
    }}

    // 5. Drawer without photos falls back to single-column layout without photo stage
    drawerMod.renderDrawerView(152);
    const htmlEmpty = workspace.innerHTML;
    if (htmlEmpty.includes('drawer-main-grid') || htmlEmpty.includes('drawer-photo-stage')) {{
      throw new Error('Expected drawer without photos to omit 2-column showcase grid');
    }}
    """
    proc = subprocess.run([node_exe, "--input-type=module", "-e", script], capture_output=True, text=True)
    assert proc.returncode == 0, f"Node test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"


def test_regression_shared_attachment_cleanup_and_cow_rotate(client):
    import io
    from pypdf import PdfReader, PdfWriter
    from app.services.photo_service import photo_service

    loc = client.post("/api/v1/locations", json={"name": "PDF Bin"}).json()

    writer = PdfWriter()
    writer.add_blank_page(width=200, height=100)
    pdf_buf = io.BytesIO()
    writer.write(pdf_buf)
    pdf_bytes = pdf_buf.getvalue()

    # Upload an attachment via item 0, or upload/link shared PDF via bulk_create
    seed_item = client.post("/api/v1/items", json={"name": "Seed", "location_id": loc["id"]}).json()
    up_att = client.post(
        f"/api/v1/items/{seed_item['id']}/attachments",
        files={"file": ("catalog.pdf", pdf_bytes, "application/pdf")},
    )
    assert up_att.status_code == 201
    shared_url = up_att.json()["file_path"]
    shared_disk = photo_service.resolve_safe_upload_path(shared_url)
    assert shared_disk.exists()

    bulk = client.post(
        "/api/v1/items/bulk",
        json={
            "location_id": loc["id"],
            "raw_text": "Part Alpha\nPart Beta",
            "source_attachment_path": shared_url,
            "source_attachment_filename": "catalog.pdf",
        },
    )
    assert bulk.status_code == 201
    items = bulk.json()
    assert len(items) == 2
    item1_id, item2_id = items[0]["id"], items[1]["id"]

    # Delete seed_item and item1 -> shared PDF must STILL exist on disk for item2
    assert client.delete(f"/api/v1/items/{seed_item['id']}?permanent=true").status_code == 204
    assert shared_disk.exists()
    assert client.delete(f"/api/v1/items/{item1_id}?permanent=true").status_code == 204
    assert shared_disk.exists()

    # Re-share via another bulk item so we can test copy-on-write rotation
    bulk2 = client.post(
        "/api/v1/items/bulk",
        json={
            "location_id": loc["id"],
            "raw_text": "Part Gamma",
            "source_attachment_path": shared_url,
            "source_attachment_filename": "catalog.pdf",
        },
    )
    assert bulk2.status_code == 201
    item3_id = bulk2.json()[0]["id"]

    atts2 = client.get(f"/api/v1/items/{item2_id}/attachments").json()
    att2_id = atts2[0]["id"]

    rot = client.post(
        f"/api/v1/items/{item2_id}/attachments/{att2_id}/rotate",
        json={"rotation_deg": 90},
    )
    assert rot.status_code == 200
    rotated_url = rot.json()["file_path"]
    assert rotated_url != shared_url
    rotated_disk = photo_service.resolve_safe_upload_path(rotated_url)
    assert rotated_disk.exists()
    assert shared_disk.exists()

    # item3's shared file remains unrotated (0 deg), while item2's new file is rotated 90 deg
    assert PdfReader(str(shared_disk)).pages[0].get("/Rotate", 0) in (0, None)
    assert PdfReader(str(rotated_disk)).pages[0].get("/Rotate") == 90

    # Rotating item2's now-unique file again deletes the previous unique file after commit
    rot2 = client.post(
        f"/api/v1/items/{item2_id}/attachments/{att2_id}/rotate",
        json={"rotation_deg": 90},
    )
    assert rot2.status_code == 200
    rotated2_url = rot2.json()["file_path"]
    assert rotated2_url != rotated_url
    assert not rotated_disk.exists()
    assert photo_service.resolve_safe_upload_path(rotated2_url).exists()

    # Deleting remaining items removes the files from disk
    assert client.delete(f"/api/v1/items/{item2_id}?permanent=true").status_code == 204
    assert not photo_service.resolve_safe_upload_path(rotated2_url).exists()
    assert shared_disk.exists()
    assert client.delete(f"/api/v1/items/{item3_id}?permanent=true").status_code == 204
    assert not shared_disk.exists()


def test_regression_label_scan_apply_new_slot_and_frontend_fixes(client):
    import shutil
    import subprocess
    from pathlib import Path

    room = client.post("/api/v1/locations", json={"name": "Bench Room", "location_type": "room"}).json()
    cabinet = client.post(
        "/api/v1/locations",
        json={
            "name": "Organizer 2x2",
            "location_type": "container",
            "parent_id": room["id"],
            "grid_rows": 2,
            "grid_cols": 2,
        },
    ).json()

    sess = client.post("/api/v1/label-scan/sessions", json={"container_id": cabinet["id"]}).json()
    token = sess["token"]

    apply_resp = client.post(
        f"/api/v1/label-scan/sessions/{token}/apply",
        json={
            "overwrite_existing": False,
            "updates": [
                {
                    "slot_id": None,
                    "grid_row": 1,
                    "grid_col": 1,
                    "name": "10k Resistors",
                    "description": "1/4W 1% Metal Film",
                    "create_starter_item": True,
                }
            ],
        },
    )
    assert apply_resp.status_code == 200
    data = apply_resp.json()
    assert data["created_slots_count"] == 1
    assert data["updated_count"] == 1
    assert data["skipped_existing_count"] == 0
    assert data["created_items_count"] == 1

    tree_list = client.get("/api/v1/locations/tree").json()
    cab_node = next(n for r in tree_list for n in r.get("children", []) if n["id"] == cabinet["id"])
    assert len(cab_node["children"]) == 1
    slot = cab_node["children"][0]
    assert slot["name"] == "10k Resistors"
    assert slot["description"] == "1/4W 1% Metal Film"
    slot_items = client.get(f"/api/v1/locations/{slot['id']}/items").json()
    assert len(slot_items) == 1
    assert slot_items[0]["name"] == "10k Resistors"

    # Frontend: label-scan.js imports pluralize and cleans up window align listeners
    node_exe = shutil.which("node")
    if node_exe:
        js_dir = (Path(__file__).resolve().parent.parent / "app" / "static" / "js").as_posix()
        script = f"""
        globalThis.BroadcastChannel = undefined;
        const windowListeners = new Map();
        const addWin = (type, fn) => {{
          if (!windowListeners.has(type)) windowListeners.set(type, new Set());
          windowListeners.get(type).add(fn);
        }};
        const remWin = (type, fn) => {{
          windowListeners.get(type)?.delete(fn);
        }};
        globalThis.window = {{
          addEventListener: addWin,
          removeEventListener: remWin,
          location: {{ origin: 'http://localhost', hash: '' }},
        }};
        const makeEl = () => ({{
          style: {{}},
          dataset: {{}},
          classList: {{ add() {{}}, remove() {{}}, toggle() {{}} }},
          addEventListener() {{}},
          removeEventListener() {{}},
          getContext: () => ({{
            clearRect() {{}}, save() {{}}, restore() {{}}, beginPath() {{}}, moveTo() {{}},
            lineTo() {{}}, stroke() {{}}, fill() {{}}, arc() {{}}, fillRect() {{}},
            strokeRect() {{}}, fillText() {{}}, drawImage() {{}},
          }}),
          getBoundingClientRect: () => ({{ left: 0, top: 0, width: 400, height: 300 }}),
          querySelector: () => null,
          querySelectorAll: () => [],
        }});
        const modalBody = makeEl();
        const modalEl = makeEl();
        let canvasEl = null;
        globalThis.document = {{
          getElementById(id) {{
            if (id === 'label-scan-modal') return modalEl;
            if (id === 'label-scan-modal-body') return modalBody;
            if (id === 'lscan-align-canvas') return canvasEl;
            return makeEl();
          }},
          querySelector: () => null,
          querySelectorAll: () => [],
          addEventListener() {{}},
        }};
        globalThis.Image = class {{ set src(_) {{}} }};
        const domMod = await import('file://{js_dir}/dom.js');
        if (typeof domMod.pluralize !== 'function') throw new Error('pluralize missing from dom.js');
        const lsSrc = await (await import('node:fs/promises')).readFile('{js_dir}/label-scan.js', 'utf8');
        if (!/import\\s*\\{{[^}}]*\\bpluralize\\b[^}}]*\\}}\\s*from\\s*'\\.\\/dom\\.js'/.test(lsSrc)) {{
          throw new Error('label-scan.js must import pluralize from ./dom.js');
        }}
        const eventsMod = await import('file://{js_dir}/events.js');
        const lsMod = await import('file://{js_dir}/label-scan.js');
        // Open force-close hook check: import succeeds cleanly and listeners remain bounded
        if (typeof lsMod.closeLabelScanModal !== 'function') throw new Error('closeLabelScanModal missing');
        // Verify source registers cleanupAlignCanvasListeners on window listener attach & force-close
        if (!lsSrc.includes('removeEventListener')) {{
          throw new Error('label-scan.js must remove window align listeners');
        }}
        process.exit(0);
        """
        proc = subprocess.run([node_exe, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, f"Node test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"

