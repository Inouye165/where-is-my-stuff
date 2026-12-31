from concurrent.futures import ThreadPoolExecutor
import io
import logging
import subprocess
from unittest.mock import AsyncMock, MagicMock, patch

from PIL import Image
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.database import Base
from app.core.exceptions import AppError, BadRequestError, PayloadTooLargeError
from app.core.rate_limit import rate_limiter
from app.schemas.document import AttachmentTypesetRequest
from app.services.auth_session_service import auth_session_service
from app.services.document_pdf_service import document_pdf_service
from app.services.document_workflow_service import document_workflow_service
from app.services.image_lookup_service import find_image_url
from app.services.label_scan_service import _call_vision_label_batch, _validate_axis_boundaries
from app.services.photo_service import photo_service
from app.services.scanner_service import scanner_service
from app.services.vision_service import vision_service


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


def test_pr2_9_exception_handlers_redact_session_tokens(client, caplog, monkeypatch):
    from app.services.capture_session_service import capture_session_service
    from sqlalchemy.exc import IntegrityError, OperationalError

    secret_token = "SuperSecretCaptureToken12345"
    wims_logger = logging.getLogger("wims")
    prev_prop = wims_logger.propagate
    wims_logger.propagate = True
    try:
        with caplog.at_level(logging.WARNING, logger="wims"):
            # AppError (404)
            r404 = client.post(
                f"/api/v1/photos/capture-sessions/{secret_token}/upload",
                files={"file": ("a.jpg", _jpeg_bytes(), "image/jpeg")},
            )
            assert r404.status_code == 404

            # IntegrityError (409)
            monkeypatch.setattr(
                capture_session_service,
                "process_upload",
                lambda *a, **kw: (_ for _ in ()).throw(IntegrityError("s", {}, Exception("c"))),
            )
            r409 = client.post(
                f"/api/v1/photos/capture-sessions/{secret_token}/upload",
                files={"file": ("a.jpg", _jpeg_bytes(), "image/jpeg")},
            )
            assert r409.status_code == 409

            # OperationalError (503)
            monkeypatch.setattr(
                capture_session_service,
                "process_upload",
                lambda *a, **kw: (_ for _ in ()).throw(OperationalError("s", {}, Exception("o"))),
            )
            r503 = client.post(
                f"/api/v1/photos/capture-sessions/{secret_token}/upload",
                files={"file": ("a.jpg", _jpeg_bytes(), "image/jpeg")},
            )
            assert r503.status_code == 503
    finally:
        wims_logger.propagate = prev_prop

    joined = "\n".join(r.getMessage() for r in caplog.records if r.name == "wims")
    assert secret_token not in joined
    assert "/capture-sessions/<redacted>/upload" in joined


def test_pr2_8_bulk_raw_lines_cap_and_qty_clamp(client):
    loc = client.post("/api/v1/locations", json={"name": "Bulk Bin", "location_type": "drawer"}).json()

    # 600-line raw_lines payload rejected with 400
    too_many = "\n".join(f"Part {i}" for i in range(600))
    resp_cap = client.post(
        "/api/v1/items/bulk",
        json={"location_id": loc["id"], "raw_lines": too_many},
    )
    assert resp_cap.status_code == 400

    # Huge and zero quantities are clamped to 1..1_000_000 cleanly (never 500)
    resp_qty = client.post(
        "/api/v1/items/bulk",
        json={"location_id": loc["id"], "raw_lines": "99999999999x Huge Widget\n0x Zero Bolt"},
    )
    assert resp_qty.status_code == 201, resp_qty.text
    by_name = {it["name"]: it["quantity"] for it in resp_qty.json()}
    assert by_name["Huge Widget"] == 1_000_000
    assert by_name["Zero Bolt"] == 1


def test_pr2_10_explicit_null_and_nan_boundaries_rejected(client):
    loc = client.post("/api/v1/locations", json={"name": "Bin A", "location_type": "drawer"}).json()
    item = client.post("/api/v1/items", json={"name": "Resistor", "location_id": loc["id"]}).json()

    # Explicit null on non-nullable fields returns 422 (not 409)
    assert client.patch(f"/api/v1/items/{item['id']}", json={"name": None}).status_code == 422
    assert client.patch(f"/api/v1/items/{item['id']}", json={"status": None}).status_code == 422
    assert client.patch(f"/api/v1/locations/{loc['id']}", json={"name": None}).status_code == 422
    assert client.patch(f"/api/v1/locations/{loc['id']}", json={"location_type": None}).status_code == 422

    # NaN / Inf boundaries rejected cleanly
    with pytest.raises(BadRequestError):
        _validate_axis_boundaries([0.0, float("nan"), 1.0], 2, "row_boundaries")
    with pytest.raises(BadRequestError):
        _validate_axis_boundaries([0.0, float("inf"), 1.0], 2, "col_boundaries")

    sess = client.post(
        "/api/v1/label-scan/sessions",
        json={"container_id": loc["id"]},
    ).json()
    bad_nan_json = (
        '{"photo_path": "/uploads/originals/fake.jpg", '
        '"quad": [{"x":0,"y":0},{"x":1,"y":0},{"x":1,"y":1},{"x":0,"y":1}], '
        '"row_boundaries": [0.0, NaN, 1.0]}'
    )
    nan_resp = client.post(
        f"/api/v1/label-scan/sessions/{sess['token']}/analyze",
        content=bad_nan_json,
        headers={"Content-Type": "application/json"},
    )
    assert nan_resp.status_code == 422


@pytest.mark.asyncio
async def test_pr2_10_media_errors_pdf_as_image_and_sane_timeout(client, db_session, monkeypatch):
    # 1. search_by_photo catches DecompressionBombError -> 400
    with patch("app.services.search_service.Image.open", side_effect=Image.DecompressionBombError("bomb")):
        bomb_resp = client.post(
            "/api/v1/search/photo",
            files={"file": ("bomb.jpg", _jpeg_bytes(), "image/jpeg")},
        )
    assert bomb_resp.status_code == 400

    # 2. SANE TimeoutExpired -> 504
    monkeypatch.setattr(settings, "SCANNER_ENABLED", True)
    with patch("app.services.scanner_service.shutil.which", return_value="/usr/bin/scanimage"), patch.object(
        scanner_service,
        "list_scanners",
        return_value={"available": True, "backend": "sane", "devices": [{"id": "s1", "name": "Test SANE"}]},
    ), patch(
        "app.services.scanner_service.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd="scanimage", timeout=75.0),
    ):
        with pytest.raises(AppError) as exc_info:
            scanner_service.scan_page(device_id="s1")
    assert exc_info.value.status_code == 504

    # 3. PDF path passed as image to add_photo_attachment and analyze_bundle -> 400
    loc = client.post("/api/v1/locations", json={"name": "Docs Drawer", "location_type": "drawer"}).json()
    item = client.post("/api/v1/items", json={"name": "Manual Item", "location_id": loc["id"]}).json()
    bad_pdf = client.post(
        f"/api/v1/items/{item['id']}/attachments",
        files={"file": ("corrupt.pdf", b"%PDF-1.4\nnot-a-real-pdf-body", "application/pdf")},
    ).json()
    pdf_url = bad_pdf["file_path"]
    pdf_disk = photo_service.resolve_safe_upload_path(pdf_url)

    assert (
        client.post(
            f"/api/v1/items/{item['id']}/attachments/from-photo",
            json={"photo_path": pdf_url},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/v1/items/analyze-bundle",
            data={"photo_paths": pdf_url},
        ).status_code
        == 400
    )

    # 4. Corrupt PDF handled cleanly in preview, typeset, and vision analyze_pdf (never 500)
    assert (
        client.get(f"/api/v1/items/{item['id']}/attachments/{bad_pdf['id']}/preview?rotation_deg=90").status_code
        == 400
    )
    with pytest.raises(BadRequestError):
        document_workflow_service.create_typeset_from_attachment(
            db_session, item["id"], bad_pdf["id"], AttachmentTypesetRequest()
        )
    with pytest.raises(BadRequestError):
        document_pdf_service.build_enhanced_scan_pdf([pdf_disk])
    pdf_vis = await vision_service.analyze_pdf(pdf_disk)
    assert pdf_vis.status == "fallback"


@pytest.mark.asyncio
async def test_pr2_10_malformed_ai_and_wikimedia_json_shapes(monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "fake-gemini-key")
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "fake-openai-key")

    for provider, body in (
        ("gemini", {"candidates": []}),
        ("openai", {"choices": []}),
        ("gemini", "not-a-dict"),
    ):
        fake_resp = MagicMock(status_code=200)
        fake_resp.json.return_value = body
        with patch.object(vision_service, "_post_vision_json", new=AsyncMock(return_value=fake_resp)):
            out = await vision_service._analyze_pdf_text("sample pdf text " * 10, provider=provider)
        assert out.status == "fallback"

    # Malformed non-list "labels" in label_scan_service._call_vision_label_batch
    bad_lbl_resp = MagicMock(status_code=200)
    bad_lbl_resp.json.return_value = {"candidates": [{"content": {"parts": [{"text": '{"labels": 123}'}]}}]}
    mock_client = AsyncMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.__aexit__.return_value = None
    mock_client.post.return_value = bad_lbl_resp
    with patch("app.services.label_scan_service.httpx.AsyncClient", return_value=mock_client):
        by_coord, _ = await _call_vision_label_batch(
            [("A1", Image.new("RGB", (20, 20), (255, 255, 255)))],
            provider="gemini",
            model="gemini-2.5-flash",
        )
    assert by_coord == {}

    # Non-dict / non-list responses in Wikimedia, Wikipedia, Openverse
    bad_search_resp = MagicMock(status_code=200)
    bad_search_resp.json.return_value = ["unexpected-list"]
    fake_http = AsyncMock()
    fake_http.get.return_value = bad_search_resp
    assert await find_image_url(fake_http, "resistor", "10k", "Electronics") is None


def test_pr2_11_upload_quota_enforced_across_all_write_paths(client, monkeypatch):
    # Upload rotation target BEFORE enabling the 1 MB quota (session UPLOAD_DIR may hold prior test files).
    monkeypatch.setattr(settings, "MAX_TOTAL_UPLOADS_MB", 0)
    loc = client.post("/api/v1/locations", json={"name": "Q Bin", "location_type": "drawer"}).json()
    item = client.post("/api/v1/items", json={"name": "Q Item", "location_id": loc["id"]}).json()
    up = _upload_photo(client, filename="rot_q.jpg")
    att = client.post(
        f"/api/v1/items/{item['id']}/attachments/from-photo",
        json={"photo_path": up["original_path"], "thumbnail_path": up["thumbnail_path"]},
    ).json()

    monkeypatch.setattr(settings, "MAX_TOTAL_UPLOADS_MB", 1)
    settings.ORIGINALS_DIR.mkdir(parents=True, exist_ok=True)
    spacer = settings.ORIGINALS_DIR / "spacer.bin"
    seed_img = settings.ORIGINALS_DIR / "seed_quota_check.jpg"
    spacer.write_bytes(b"x" * (1024 * 1024))
    seed_img.write_bytes(_jpeg_bytes())
    try:
        im = Image.new("RGB", (64, 64), (10, 20, 30))
        with pytest.raises(PayloadTooLargeError):
            photo_service.save_pil_image(im, ext=".jpg")
        with pytest.raises(PayloadTooLargeError):
            photo_service.save_attachment_bytes(b"%PDF-1.4\nhello", "test.pdf")
        with pytest.raises(PayloadTooLargeError):
            photo_service.save_pil_crop(im)
        with pytest.raises(PayloadTooLargeError):
            photo_service.convert_photos_to_pdf_attachment(["/uploads/originals/seed_quota_check.jpg"], "out.pdf")

        rot_resp = client.post(
            f"/api/v1/items/{item['id']}/attachments/{att['id']}/rotate",
            json={"rotation_deg": 90},
        )
        assert rot_resp.status_code == 413
    finally:
        spacer.unlink(missing_ok=True)
        seed_img.unlink(missing_ok=True)


def test_pr2_11_rate_limits_on_qr_unit_setup_and_preview(client, monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_VISION_PER_MIN", 2)
    monkeypatch.setattr(settings, "RATE_LIMIT_UPLOAD_PER_MIN", 2)
    monkeypatch.setattr(settings, "RATE_LIMIT_QR_PER_MIN", 2)
    monkeypatch.setattr(settings, "RATE_LIMIT_PREVIEW_PER_MIN", 2)
    rate_limiter.reset()

    loc = client.post("/api/v1/locations", json={"name": "RL Bin", "location_type": "drawer"}).json()
    item = client.post("/api/v1/items", json={"name": "RL Item", "location_id": loc["id"]}).json()
    pdf_att = client.post(
        f"/api/v1/items/{item['id']}/attachments",
        files={"file": ("doc.pdf", b"%PDF-1.4\n%test\n", "application/pdf")},
    ).json()

    # GET /locations/{id}/qr
    rate_limiter.reset()
    assert client.get(f"/api/v1/locations/{loc['id']}/qr").status_code == 200
    assert client.get(f"/api/v1/locations/{loc['id']}/qr").status_code == 200
    assert client.get(f"/api/v1/locations/{loc['id']}/qr").status_code == 429

    # GET /items/{id}/attachments/{att_id}/preview
    rate_limiter.reset()
    assert client.get(f"/api/v1/items/{item['id']}/attachments/{pdf_att['id']}/preview").status_code == 200
    assert client.get(f"/api/v1/items/{item['id']}/attachments/{pdf_att['id']}/preview").status_code == 200
    assert client.get(f"/api/v1/items/{item['id']}/attachments/{pdf_att['id']}/preview").status_code == 429

    # Unit setup /qr, /unit, /progress
    rate_limiter.reset()
    sess = client.post("/api/v1/unit-setup/sessions", json={}).json()
    tok = sess["token"]
    assert client.get(f"/api/v1/unit-setup/sessions/{tok}/qr").status_code == 200
    assert client.get(f"/api/v1/unit-setup/sessions/{tok}/qr").status_code == 200
    assert client.get(f"/api/v1/unit-setup/sessions/{tok}/qr").status_code == 429

    rate_limiter.reset()
    for _ in range(2):
        client.patch(f"/api/v1/unit-setup/sessions/{tok}/progress", json={"current_drawer_index": 0})
    assert (
        client.patch(f"/api/v1/unit-setup/sessions/{tok}/progress", json={"current_drawer_index": 0}).status_code
        == 429
    )

    rate_limiter.reset()
    for _ in range(2):
        client.post(
            f"/api/v1/unit-setup/sessions/{tok}/unit",
            json={"name": "Rack", "compartment_count": 1, "grid_cols": 1},
        )
    assert (
        client.post(
            f"/api/v1/unit-setup/sessions/{tok}/unit",
            json={"name": "Rack", "compartment_count": 1, "grid_cols": 1},
        ).status_code
        == 429
    )


def test_pr2_11_first_admin_bootstrap_race_is_serialized(tmp_path):
    db_file = tmp_path / "bootstrap_race.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _pragmas(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=5000")
        cur.close()

    Base.metadata.create_all(bind=eng)
    LocalSession = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    def _register(uname: str, allow_self: bool):
        with LocalSession() as s:
            try:
                user = auth_session_service.register_user_locked(
                    s,
                    username=uname,
                    password="StrongPassword123!",
                    desired_role=None,
                    accounts_mode=True,
                    allow_self_registration=allow_self,
                    caller_is_admin=False,
                    auth_enabled=True,
                )
                s.commit()
                return ("ok", user.role)
            except AppError as exc:
                return ("err", exc.status_code)

    # Case 1: ALLOW_SELF_REGISTRATION=False -> exactly 1 admin, other gets 403
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda u: _register(u, False), ["admin_a", "admin_b"]))
    assert sorted(results) == [("err", 403), ("ok", "admin")]

    # Reset and test Case 2: ALLOW_SELF_REGISTRATION=True -> 1 admin + 1 member (never 2 admins)
    Base.metadata.drop_all(bind=eng)
    Base.metadata.create_all(bind=eng)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results2 = list(pool.map(lambda u: _register(u, True), ["user_a", "user_b"]))
    assert sorted(results2) == [("ok", "admin"), ("ok", "member")]
    eng.dispose()
