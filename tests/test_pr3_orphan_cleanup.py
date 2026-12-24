from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import time
from unittest.mock import AsyncMock

from PIL import Image
import pytest

from app.core.config import settings
from app.models.session import CaptureSessionRecord, LabelScanSessionRecord
from app.services.capture_session_service import capture_session_service
from app.services.label_scan_service import label_scan_service
from app.services.photo_service import photo_service
from app.services.vision_service import vision_service


def _png_bytes(color=(240, 240, 240), size=(240, 180)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color=color).save(buf, format="PNG")
    return buf.getvalue()


def _jpeg_bytes(color=(60, 120, 180), size=(240, 180)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color=color).save(buf, format="JPEG")
    return buf.getvalue()


def _minimal_pdf_bytes() -> bytes:
    return (
        b"%PDF-1.4\n"
        b"1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n"
        b"2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n"
        b"3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >>endobj\n"
        b"xref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \n"
        b"trailer<< /Size 4 /Root 1 0 R >>\nstartxref\n190\n%%EOF\n"
    )


def _save_prefixed_image(prefix: str, ext: str = ".png", age_hours: float = 0.0) -> dict:
    meta = photo_service.save_pil_image(
        Image.new("RGB", (80, 60), color=(90, 140, 200)),
        ext=ext,
        prefix=prefix,
    )
    if age_hours > 0:
        old_ts = time.time() - (age_hours * 3600.0)
        for key in ("original_path", "thumbnail_path"):
            p = photo_service.resolve_safe_upload_path(meta[key])
            if p.exists():
                os.utime(p, (old_ts, old_ts))
    return meta


def _save_attachment_file(filename: str, content: bytes = b"%PDF-1.4 test", age_hours: float = 0.0) -> str:
    meta = photo_service.save_attachment_bytes(
        content,
        filename=filename,
        content_type="application/pdf",
        attachment_type="pdf",
        ext=".pdf",
    )
    if age_hours > 0:
        old_ts = time.time() - (age_hours * 3600.0)
        p = photo_service.resolve_safe_upload_path(meta["file_path"])
        if p.exists():
            os.utime(p, (old_ts, old_ts))
    return meta["file_path"]


def _disk_exists(url: str) -> bool:
    return photo_service.resolve_safe_upload_path(url).exists()


def _unlink_urls(*urls: str) -> None:
    for url in urls:
        if url:
            photo_service.delete_upload_url(url)


def test_pr3_document_studio_cleanup_on_reenhance_and_save(client):
    created_urls: list[str] = []
    try:
        loc = client.post("/api/v1/locations", json={"name": "Doc Shelf", "location_type": "shelf"}).json()
        item = client.post("/api/v1/items", json={"name": "Multimeter", "location_id": loc["id"]}).json()

        src_up = client.post(
            "/api/v1/photos/upload",
            files={"file": ("manual.jpg", _jpeg_bytes(), "image/jpeg")},
        )
        assert src_up.status_code == 200
        src_url = src_up.json()["original_path"]
        created_urls.append(src_url)

        # First enhance creates doc_* intermediate #1
        enh1 = client.post(
            "/api/v1/documents/enhance",
            json={"photo_path": src_url, "options": {"preset": "auto_document"}},
        )
        assert enh1.status_code == 200, enh1.text
        enh1_url = enh1.json()["enhanced_path"]
        enh1_thumb = enh1.json()["thumbnail_path"]
        created_urls.append(enh1_url)
        assert _disk_exists(enh1_url)

        # Second enhance supersedes enh1_url
        enh2 = client.post(
            "/api/v1/documents/enhance",
            json={
                "photo_path": src_url,
                "previous_enhanced_path": enh1_url,
                "options": {"preset": "auto_document"},
            },
        )
        assert enh2.status_code == 200, enh2.text
        enh2_url = enh2.json()["enhanced_path"]
        created_urls.append(enh2_url)
        assert not _disk_exists(enh1_url), "Superseded doc_* intermediate should be removed"
        assert not _disk_exists(enh1_thumb), "Superseded doc_* thumbnail should be removed"
        assert _disk_exists(enh2_url)
        assert _disk_exists(src_url)

        # Stage additional intermediates: stitch_*, scan_*, and a shared doc_* referenced by another item
        stitch_meta = _save_prefixed_image("stitch_")
        scan_meta = _save_prefixed_image("scan_")
        shared_doc_meta = _save_prefixed_image("doc_")
        created_urls.extend([stitch_meta["original_path"], scan_meta["original_path"], shared_doc_meta["original_path"]])

        shared_item = client.post(
            "/api/v1/items",
            json={"name": "Shared Ref Item", "location_id": loc["id"], "item_photo": shared_doc_meta["original_path"]},
        )
        assert shared_item.status_code == 201

        save_res = client.post(
            f"/api/v1/items/{item['id']}/documents",
            json={
                "title": "Meter Manual",
                "pages": [
                    {"source_path": src_url, "enhanced_path": enh2_url},
                    {"source_path": scan_meta["original_path"]},
                ],
                "superseded_paths": [stitch_meta["original_path"], shared_doc_meta["original_path"]],
                "save_enhanced_pdf": True,
                "save_typeset_pdf": False,
                "auto_enhance_unprocessed": False,
            },
        )
        assert save_res.status_code == 201, save_res.text
        saved_pdf_url = save_res.json()["enhanced_pdf"]["file_path"]
        created_urls.append(saved_pdf_url)

        assert _disk_exists(saved_pdf_url), "Saved PDF output must be preserved"
        assert _disk_exists(src_url), "Non-intermediate original photo must be preserved"
        assert not _disk_exists(enh2_url), "Consumed doc_* enhanced page should be cleaned up"
        assert not _disk_exists(scan_meta["original_path"]), "Consumed scan_* page should be cleaned up"
        assert not _disk_exists(stitch_meta["original_path"]), "Superseded stitch_* file should be cleaned up"
        assert _disk_exists(shared_doc_meta["original_path"]), "Shared doc_* still referenced by item must be kept"
    finally:
        _unlink_urls(*created_urls)


def test_pr3_capture_session_expiry_cleans_unreferenced_only(db_session, client):
    created_urls: list[str] = []
    try:
        loc = client.post("/api/v1/locations", json={"name": "Rack", "location_type": "shelf"}).json()
        orphan_meta = _save_prefixed_image("cap_orphan_", ext=".jpg")
        kept_meta = _save_prefixed_image("cap_kept_", ext=".jpg")
        created_urls.extend([orphan_meta["original_path"], kept_meta["original_path"]])

        item_res = client.post(
            "/api/v1/items",
            json={"name": "Attached Item", "location_id": loc["id"], "item_photo": kept_meta["original_path"]},
        )
        assert item_res.status_code == 201

        now = datetime.now(timezone.utc)
        expired_at = (now - timedelta(hours=2)).replace(tzinfo=None)
        created_at = (now - timedelta(hours=3)).replace(tzinfo=None)
        db_session.add(
            CaptureSessionRecord(
                token="expired_cap_token_pr3",
                label="Expired Capture",
                location_id=loc["id"],
                status="uploaded",
                photos_json=json.dumps([orphan_meta, kept_meta]),
                created_at=created_at,
                expires_at=expired_at,
            )
        )
        db_session.commit()

        capture_session_service._prune_expired(db_session, now)
        db_session.commit()

        assert db_session.get(CaptureSessionRecord, "expired_cap_token_pr3") is None
        assert not _disk_exists(orphan_meta["original_path"])
        assert not _disk_exists(orphan_meta["thumbnail_path"])
        assert _disk_exists(kept_meta["original_path"])
    finally:
        _unlink_urls(*created_urls)


def test_pr3_label_scan_overwrite_error_apply_and_expiry_cleanup(db_session, client, monkeypatch):
    created_urls: list[str] = []
    try:
        loc = client.post("/api/v1/locations", json={"name": "Organizer", "location_type": "container"}).json()
        # Configure 1x1 grid so analyze_session_photo can run cleanly
        grid_res = client.put(
            f"/api/v1/locations/{loc['id']}/grid",
            json={"grid_rows": 1, "grid_cols": 1},
        )
        assert grid_res.status_code == 200, grid_res.text

        # 1. Overwrite overview & closeup photos
        sess = client.post("/api/v1/label-scan/sessions", json={"container_id": loc["id"]}).json()
        tok = sess["token"]

        ov1 = client.post(
            f"/api/v1/label-scan/sessions/{tok}/upload",
            files={"file": ("ov1.jpg", _jpeg_bytes(color=(220, 220, 220)), "image/jpeg")},
        )
        assert ov1.status_code == 200
        ov1_url = ov1.json()["original_path"]
        created_urls.append(ov1_url)

        ov2 = client.post(
            f"/api/v1/label-scan/sessions/{tok}/upload",
            files={"file": ("ov2.jpg", _jpeg_bytes(color=(210, 210, 210)), "image/jpeg")},
        )
        assert ov2.status_code == 200
        ov2_url = ov2.json()["original_path"]
        created_urls.append(ov2_url)
        assert not _disk_exists(ov1_url), "Overwritten overview photo should be deleted"
        assert _disk_exists(ov2_url)

        cu1 = client.post(
            f"/api/v1/label-scan/sessions/{tok}/upload",
            data={"zone_id": "zone-a"},
            files={"file": ("cu1.jpg", _jpeg_bytes(color=(200, 200, 200)), "image/jpeg")},
        )
        assert cu1.status_code == 200
        cu1_url = cu1.json()["original_path"]
        created_urls.append(cu1_url)

        cu2 = client.post(
            f"/api/v1/label-scan/sessions/{tok}/upload",
            data={"zone_id": "zone-a"},
            files={"file": ("cu2.jpg", _jpeg_bytes(color=(190, 190, 190)), "image/jpeg")},
        )
        assert cu2.status_code == 200
        cu2_url = cu2.json()["original_path"]
        created_urls.append(cu2_url)
        assert not _disk_exists(cu1_url), "Overwritten zone closeup photo should be deleted"
        assert _disk_exists(cu2_url)

        # 2. Failed analyze_session_photo cleans up generated ai_crop_* files
        from app.services import label_scan_service as lss_mod

        created_crops: list[str] = []
        orig_save_crop = photo_service.save_pil_crop

        def _tracking_save_crop(*args, **kwargs):
            url = orig_save_crop(*args, **kwargs)
            if url:
                created_crops.append(url)
                created_urls.append(url)
            return url

        monkeypatch.setattr(photo_service, "save_pil_crop", _tracking_save_crop)
        monkeypatch.setattr(lss_mod, "_get_rapidocr", lambda: None)
        monkeypatch.setattr(
            lss_mod,
            "_call_vision_label_batch",
            AsyncMock(side_effect=RuntimeError("boom in vlm")),
        )

        with pytest.raises(RuntimeError, match="boom in vlm"):
            client.post(
                f"/api/v1/label-scan/sessions/{tok}/analyze",
                json={
                    "photo_path": ov2_url,
                    "quad": [{"x": 0.0, "y": 0.0}, {"x": 1.0, "y": 0.0}, {"x": 1.0, "y": 1.0}, {"x": 0.0, "y": 1.0}],
                    "row_boundaries": [0.0, 1.0],
                    "col_boundaries": [0.0, 1.0],
                    "use_ollama_refinement": True,
                },
            )
        assert created_crops, "Expected test to generate at least one ai_crop_*"
        for crop_url in created_crops:
            assert not _disk_exists(crop_url), f"Crop {crop_url} should be cleaned up on analyze failure"

        # 3. Successful apply_labels cleans up remaining session files
        apply_res = client.post(
            f"/api/v1/label-scan/sessions/{tok}/apply",
            json={"updates": [{"grid_row": 1, "grid_col": 1, "name": "M3 Screws"}]},
        )
        assert apply_res.status_code == 200, apply_res.text
        assert not _disk_exists(ov2_url), "Overview photo should be removed after successful apply"
        assert not _disk_exists(cu2_url), "Closeup photo should be removed after successful apply"

        # 4. Expired label scan session cleanup preserves attached files
        exp_orphan = _save_prefixed_image("ls_exp_orphan_", ext=".jpg")
        exp_kept = _save_prefixed_image("ls_exp_kept_", ext=".jpg")
        exp_crop = _save_prefixed_image("ai_crop_", ext=".jpg")
        created_urls.extend([exp_orphan["original_path"], exp_kept["original_path"], exp_crop["original_path"]])

        item_res = client.post(
            "/api/v1/items",
            json={"name": "Kept Label Item", "location_id": loc["id"], "item_photo": exp_kept["original_path"]},
        )
        assert item_res.status_code == 201

        now = datetime.now(timezone.utc)
        db_session.add(
            LabelScanSessionRecord(
                token="expired_label_tok_pr3",
                container_id=loc["id"],
                container_name="Organizer",
                status="ready_for_review",
                overview_photo_path=exp_orphan["original_path"],
                closeup_photos_json=json.dumps([exp_kept]),
                results_json=json.dumps([{"crop_photo_path": exp_crop["original_path"]}]),
                created_at=(now - timedelta(hours=3)).replace(tzinfo=None),
                expires_at=(now - timedelta(hours=2)).replace(tzinfo=None),
            )
        )
        db_session.commit()

        label_scan_service._prune_expired(db_session, now)
        db_session.commit()

        assert db_session.get(LabelScanSessionRecord, "expired_label_tok_pr3") is None
        assert not _disk_exists(exp_orphan["original_path"])
        assert not _disk_exists(exp_crop["original_path"])
        assert _disk_exists(exp_kept["original_path"])
    finally:
        _unlink_urls(*created_urls)


def test_pr3_analyze_drawer_pdf_error_cleans_saved_pdf(client, monkeypatch):
    loc = client.post("/api/v1/locations", json={"name": "Drawer 1", "location_type": "container"}).json()
    before_pdfs = set(settings.ATTACHMENTS_DIR.glob("*.pdf"))

    monkeypatch.setattr(
        vision_service,
        "analyze_pdf",
        AsyncMock(side_effect=RuntimeError("vision pdf failure")),
    )

    with pytest.raises(RuntimeError, match="vision pdf failure"):
        client.post(
            f"/api/v1/locations/{loc['id']}/analyze-pdf",
            files={"file": ("catalog.pdf", _minimal_pdf_bytes(), "application/pdf")},
        )
    after_pdfs = set(settings.ATTACHMENTS_DIR.glob("*.pdf"))
    assert after_pdfs == before_pdfs, f"Expected no leaked PDFs, found: {after_pdfs - before_pdfs}"


def test_pr3_analyze_bundle_mid_batch_error_cleans_saved_files(client):
    existing_meta = _save_prefixed_image("bundle_keep_", ext=".jpg")
    before_orig = set(settings.ORIGINALS_DIR.iterdir())
    before_att = set(settings.ATTACHMENTS_DIR.iterdir())
    try:
        resp = client.post(
            "/api/v1/items/analyze-bundle",
            data={"existing_image_paths": existing_meta["original_path"]},
            files=[
                ("files", ("good.jpg", _jpeg_bytes(), "image/jpeg")),
                ("files", ("bad.png", b"not actually a png", "image/png")),
            ],
        )
        assert resp.status_code == 400, resp.text
        after_orig = set(settings.ORIGINALS_DIR.iterdir())
        after_att = set(settings.ATTACHMENTS_DIR.iterdir())
        assert after_orig == before_orig, f"Mid-batch failure leaked originals: {after_orig - before_orig}"
        assert after_att == before_att, f"Mid-batch failure leaked attachments: {after_att - before_att}"
        assert _disk_exists(existing_meta["original_path"]), "Pre-existing image must not be deleted on rollback"
    finally:
        _unlink_urls(existing_meta["original_path"])


def test_pr3_orphan_upload_sweeper_guardrails_and_cleanup(db_session, client):
    created_urls: list[str] = []
    try:
        loc = client.post("/api/v1/locations", json={"name": "Main Bin", "location_type": "container"}).json()
        # Ensure DB is non-empty (empty-DB guard allows sweeping once items/locations exist)
        aged_doc = _save_prefixed_image("doc_", age_hours=80.0)
        aged_stitch = _save_prefixed_image("stitch_", age_hours=80.0)
        aged_scan = _save_prefixed_image("scan_", age_hours=80.0)
        aged_crop = _save_prefixed_image("ai_crop_", age_hours=80.0)
        aged_orig = _save_prefixed_image("misc_", ext=".jpg", age_hours=80.0)
        aged_att = _save_attachment_file("orphan_old.pdf", age_hours=80.0)
        recent_doc = _save_prefixed_image("doc_", age_hours=2.0)
        active_cap = _save_prefixed_image("cap_live_", ext=".jpg", age_hours=80.0)
        active_ls_ov = _save_prefixed_image("ls_live_", ext=".jpg", age_hours=80.0)
        active_ls_crop = _save_prefixed_image("ai_crop_", ext=".jpg", age_hours=80.0)

        created_urls.extend(
            [
                aged_doc["original_path"],
                aged_stitch["original_path"],
                aged_scan["original_path"],
                aged_crop["original_path"],
                aged_orig["original_path"],
                aged_att,
                recent_doc["original_path"],
                active_cap["original_path"],
                active_ls_ov["original_path"],
                active_ls_crop["original_path"],
            ]
        )

        now = datetime.now(timezone.utc)
        db_session.add(
            CaptureSessionRecord(
                token="active_cap_pr3",
                label="Live Capture",
                location_id=loc["id"],
                status="uploaded",
                photos_json=json.dumps([active_cap]),
                created_at=now.replace(tzinfo=None),
                expires_at=(now + timedelta(minutes=30)).replace(tzinfo=None),
            )
        )
        db_session.add(
            LabelScanSessionRecord(
                token="active_ls_pr3",
                container_id=loc["id"],
                container_name="Main Bin",
                status="ready_for_review",
                overview_photo_path=active_ls_ov["original_path"],
                closeup_photos_json="[]",
                results_json=json.dumps([{"crop_photo_path": active_ls_crop["original_path"]}]),
                created_at=now.replace(tzinfo=None),
                expires_at=(now + timedelta(minutes=30)).replace(tzinfo=None),
            )
        )
        db_session.commit()

        # (a) Default dry_run=True and 72h cutoff
        dry_res = client.post("/api/v1/system/cleanup-orphan-uploads")
        assert dry_res.status_code == 200, dry_res.text
        dry = dry_res.json()
        assert dry["dry_run"] is True
        assert dry["min_age_hours"] == 72.0
        assert dry["deleted_count"] == 0
        assert dry["bytes_reclaimed"] == 0
        assert dry["candidate_count"] >= 6
        assert dry["would_reclaim_bytes"] > 0
        assert dry["skipped_recent_count"] >= 1
        assert dry["skipped_referenced_count"] >= 3
        for expected in (
            aged_doc["original_path"],
            aged_stitch["original_path"],
            aged_scan["original_path"],
            aged_crop["original_path"],
            aged_orig["original_path"],
            aged_att,
        ):
            assert expected in dry["sample_paths"]
            assert _disk_exists(expected), "dry_run=True must not delete files"

        # (b) dry_run=False deletes aged unreferenced files only
        del_res = client.post("/api/v1/system/cleanup-orphan-uploads?dry_run=false")
        assert del_res.status_code == 200, del_res.text
        real = del_res.json()
        assert real["dry_run"] is False
        assert real["deleted_count"] == real["candidate_count"]
        assert real["deleted_count"] >= 6
        assert real["bytes_reclaimed"] > 0

        for deleted in (
            aged_doc["original_path"],
            aged_doc["thumbnail_path"],
            aged_stitch["original_path"],
            aged_scan["original_path"],
            aged_crop["original_path"],
            aged_orig["original_path"],
            aged_att,
        ):
            assert not _disk_exists(deleted), f"Aged orphan {deleted} should be deleted"

        for protected in (
            recent_doc["original_path"],
            active_cap["original_path"],
            active_ls_ov["original_path"],
            active_ls_crop["original_path"],
        ):
            assert _disk_exists(protected), f"Protected file {protected} must remain on disk"
    finally:
        _unlink_urls(*created_urls)
