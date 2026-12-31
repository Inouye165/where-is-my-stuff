from datetime import datetime, timezone
from typing import List, Optional, Union
from fastapi import APIRouter, Depends, File, Form, Header, Query, Response, UploadFile, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.database import get_db
from app.core.exceptions import BadRequestError
from app.schemas.audit import AuditVerifyRequest
from app.schemas.common import ItemSortOrder, ItemStatus
from app.schemas.item import (
    FindItemImageResponse,
    InventorySummaryResponse,
    ItemAttachmentRead,
    ItemBulkCreate,
    ItemBundleAnalysisResponse,
    ItemConvertToBoxRequest,
    ItemCreate,
    ItemDetailRead,
    ItemFromBundleCreate,
    ItemGroupIntoBoxRequest,
    ItemGroupIntoBoxResponse,
    ItemImagesToPdfRequest,
    ItemPageResponse,
    ItemPhotoAttachmentCreate,
    ItemQuantityDeltaRequest,
    ItemRead,
    ItemTrashResponse,
    ItemUpdate,
    TrashedItemRead,
    TrashPurgeResponse,
)
from app.schemas.location import LocationRead
from app.services.image_lookup_service import import_image_for_item
from app.services.inventory_service import inventory_service
from app.services.item_bundle_service import item_bundle_service

router = APIRouter(prefix="/items", tags=["Items"])


@router.post("", response_model=ItemRead, status_code=status.HTTP_201_CREATED)
def create_item(data: ItemCreate, db: Session = Depends(get_db, scope="function")) -> ItemRead:
    item = inventory_service.create(db, data)
    return inventory_service.to_read_schema(item, db=db)


@router.post("/bulk", response_model=List[ItemRead], status_code=status.HTTP_201_CREATED)
def create_items_bulk(
    data: ItemBulkCreate,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key", max_length=128),
    db: Session = Depends(get_db, scope="function"),
) -> Union[List[ItemRead], JSONResponse]:
    clean_key = (idempotency_key or "").strip() or None
    if clean_key is not None and any(ord(ch) < 33 or ord(ch) > 126 for ch in clean_key):
        raise BadRequestError("Idempotency-Key header must contain printable ASCII characters only.")
    req_hash = ""
    if clean_key is not None:
        req_hash, cached = inventory_service.check_or_replay_idempotency(
            db,
            endpoint="POST:/api/v1/items/bulk",
            key=clean_key,
            payload_obj=data.model_dump(mode="json"),
        )
        if cached is not None:
            cached_status, cached_body = cached
            return JSONResponse(status_code=cached_status, content=cached_body)
    items = inventory_service.bulk_create(db, data)
    result = inventory_service.serialize_many(db, items)
    if clean_key is not None:
        inventory_service.store_idempotency_response(
            db,
            endpoint="POST:/api/v1/items/bulk",
            key=clean_key,
            request_hash=req_hash,
            status_code=status.HTTP_201_CREATED,
            response_obj=[r.model_dump(mode="json") for r in result],
        )
    return result


@router.post("/analyze-bundle", response_model=ItemBundleAnalysisResponse)
async def analyze_item_bundle(
    location_id: Optional[int] = Form(default=None),
    urls: Optional[str] = Form(default=None, max_length=10_000),
    pasted_text: Optional[str] = Form(default=None, max_length=50_000),
    photo_paths: Optional[List[str]] = Form(default=None),
    provider: Optional[str] = Form(default=None, max_length=32),
    model: Optional[str] = Form(default=None, max_length=128),
    files: Optional[List[UploadFile]] = File(default=None),
) -> ItemBundleAnalysisResponse:
    return await item_bundle_service.analyze_bundle(
        location_id=location_id,
        files=files,
        photo_paths=photo_paths,
        urls=urls,
        pasted_text=pasted_text,
        provider=provider,
        model=model,
    )


@router.post("/from-bundle", response_model=ItemDetailRead, status_code=status.HTTP_201_CREATED)
def create_item_from_bundle(
    data: ItemFromBundleCreate,
    db: Session = Depends(get_db, scope="function"),
) -> ItemDetailRead:
    return item_bundle_service.create_item_from_bundle(db, data)


@router.post("/group-into-box", response_model=ItemGroupIntoBoxResponse, status_code=status.HTTP_201_CREATED)
def group_items_into_box(data: ItemGroupIntoBoxRequest, db: Session = Depends(get_db, scope="function")) -> ItemGroupIntoBoxResponse:
    return inventory_service.group_items_into_box(db, data)


@router.post("/{item_id}/convert-to-box", response_model=LocationRead, status_code=status.HTTP_201_CREATED)
def convert_item_to_box(
    item_id: int,
    data: Optional[ItemConvertToBoxRequest] = None,
    db: Session = Depends(get_db, scope="function"),
) -> LocationRead:
    return LocationRead.model_validate(inventory_service.convert_item_to_box(db, item_id, data or ItemConvertToBoxRequest()))


@router.get("", response_model=List[ItemRead])
def list_items(
    category: Optional[str] = Query(default=None, max_length=80, description="Filter by category"),
    location_id: Optional[int] = Query(default=None, ge=1, description="Filter by direct location ID"),
    item_status: Optional[ItemStatus] = Query(default=None, alias="status", description="Filter by status"),
    sort: ItemSortOrder = Query(default=ItemSortOrder.last_seen_desc, description="Whitelisted sort order"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db, scope="function"),
) -> List[ItemRead]:
    status_val = item_status.value if item_status is not None else None
    return inventory_service.list_items(
        db,
        category=category,
        location_id=location_id,
        status=status_val,
        sort=sort,
        limit=limit,
        offset=offset,
    )


@router.get("/summary", response_model=InventorySummaryResponse)
def get_inventory_summary(
    db: Session = Depends(get_db, scope="function"),
) -> InventorySummaryResponse:
    return inventory_service.get_summary(db)


@router.get("/page", response_model=ItemPageResponse)
def list_items_page(
    category: Optional[str] = Query(default=None, max_length=80, description="Filter by category"),
    location_id: Optional[int] = Query(default=None, ge=1, description="Filter by location ID"),
    include_descendants: bool = Query(default=False, description="Include items in all descendant locations"),
    item_status: Optional[ItemStatus] = Query(default=None, alias="status", description="Filter by status"),
    sort: ItemSortOrder = Query(default=ItemSortOrder.last_seen_desc, description="Whitelisted sort order"),
    limit: int = Query(default=100, ge=1, le=200),
    cursor: Optional[str] = Query(default=None, max_length=256),
    q: Optional[str] = Query(default=None, max_length=300, description="Server-side keyword filter"),
    include_total: bool = Query(default=True, description="Include exact total count (set false on deep pages to skip COUNT(*))"),
    include_breadcrumbs: bool = Query(default=True, description="Include repeated breadcrumb chains and empty location_photos"),
    db: Session = Depends(get_db, scope="function"),
) -> ItemPageResponse:
    status_val = item_status.value if item_status is not None else None
    return inventory_service.list_items_page(
        db,
        category=category,
        location_id=location_id,
        include_descendants=include_descendants,
        status=status_val,
        sort=sort,
        limit=limit,
        cursor=cursor,
        q=q,
        include_total=include_total,
        include_breadcrumbs=include_breadcrumbs,
    )


@router.get(
    "/trash",
    response_model=ItemTrashResponse,
    summary="List recoverable soft-deleted items",
    responses={401: {"description": "Authentication required."}},
)
def list_trashed_items(
    limit: int = Query(default=100, ge=1, le=200),
    db: Session = Depends(get_db, scope="function"),
) -> ItemTrashResponse:
    from app.repositories.item_repository import item_repository
    from app.repositories.location_repository import location_repository

    rows = inventory_service.list_trash(db, limit=limit)
    base_list = inventory_service.serialize_many(db, rows)
    loc_ids = {r.location_id for r in rows if r.location_id is not None}
    existing_loc_ids = {loc.id for loc in location_repository.list_by_ids(db, loc_ids)} if loc_ids else set()
    now_utc = datetime.now(timezone.utc)
    retention_days = settings.TRASH_RETENTION_DAYS
    serialized = []
    for base, row in zip(base_list, rows, strict=False):
        days_remaining: Optional[int] = None
        if row.deleted_at is not None:
            del_utc = row.deleted_at.replace(tzinfo=timezone.utc) if row.deleted_at.tzinfo is None else row.deleted_at.astimezone(timezone.utc)
            elapsed_days = max(0, (now_utc - del_utc).days)
            days_remaining = max(0, retention_days - elapsed_days)
        loc_exists = bool(row.location_id is not None and row.location_id in existing_loc_ids)
        serialized.append(
            TrashedItemRead(
                **base.model_dump(),
                deleted_at=row.deleted_at,
                deleted_from_path=row.deleted_from_path or base.location_full_path,
                original_location_exists=loc_exists,
                days_remaining=days_remaining,
            )
        )
    total_trash = item_repository.count_trash(db)
    return ItemTrashResponse(
        items=serialized,
        total=total_trash,
        retention_days=retention_days,
        auto_purge_enabled=settings.TRASH_AUTO_PURGE_ENABLED,
    )


@router.post(
    "/trash/purge-expired",
    response_model=TrashPurgeResponse,
    summary="Permanently delete items past Trash retention window",
    responses={401: {"description": "Authentication required."}},
)
def purge_expired_trash(
    batch_limit: int = Query(default=200, ge=1, le=500),
    db: Session = Depends(get_db, scope="function"),
) -> TrashPurgeResponse:
    res = inventory_service.purge_expired_trash(
        db,
        retention_days=settings.TRASH_RETENTION_DAYS,
        batch_limit=batch_limit,
    )
    return TrashPurgeResponse(**res)


@router.get(
    "/{item_id}",
    response_model=ItemDetailRead,
    summary="Get item details and audit history",
    responses={
        401: {"description": "Authentication required."},
        404: {"description": "Item not found or in Trash."},
    },
)
def get_item(item_id: int, response: Response, db: Session = Depends(get_db, scope="function")) -> ItemDetailRead:
    from app.repositories.item_repository import item_repository

    item = item_repository.get_by_id(db, item_id, include_audits=True)
    if not item:
        from app.core.exceptions import NotFoundError

        raise NotFoundError("Item not found.")
    response.headers["ETag"] = inventory_service.item_etag(item)
    return inventory_service.to_detail_schema(item, db=db)


@router.post(
    "/{item_id}/restore",
    response_model=ItemRead,
    summary="Restore a soft-deleted item from Trash",
    responses={
        401: {"description": "Authentication required."},
        404: {"description": "Item not found."},
    },
)
def restore_item(item_id: int, response: Response, db: Session = Depends(get_db, scope="function")) -> ItemRead:
    item, restored_to_unassigned = inventory_service.restore_item_with_meta(db, item_id)
    response.headers["ETag"] = inventory_service.item_etag(item)
    base = inventory_service.to_read_schema(item, db=db)
    return base.model_copy(update={"restored_to_unassigned": restored_to_unassigned})


@router.post(
    "/{item_id}/quantity",
    response_model=ItemRead,
    summary="Atomically adjust an item's quantity by delta",
    responses={
        400: {"description": "Resulting quantity would be negative."},
        401: {"description": "Authentication required."},
        404: {"description": "Item not found."},
        409: {"description": "Item was modified by another request."},
    },
)
def adjust_item_quantity(
    item_id: int,
    data: ItemQuantityDeltaRequest,
    response: Response,
    db: Session = Depends(get_db, scope="function"),
) -> ItemRead:
    item = inventory_service.adjust_quantity(
        db,
        item_id,
        delta=data.delta,
        note=data.note,
        expected_updated_at=data.expected_updated_at,
    )
    response.headers["ETag"] = inventory_service.item_etag(item)
    return inventory_service.to_read_schema(item, db=db)


@router.patch("/{item_id}", response_model=ItemRead)
@router.put("/{item_id}", response_model=ItemRead)
def update_item(
    item_id: int,
    data: ItemUpdate,
    response: Response,
    if_match: Optional[str] = Header(default=None, alias="If-Match"),
    db: Session = Depends(get_db, scope="function"),
) -> ItemRead:
    item = inventory_service.update(db, item_id, data, if_match=if_match)
    response.headers["ETag"] = inventory_service.item_etag(item)
    return inventory_service.to_read_schema(item, db=db)


@router.post("/{item_id}/verify", response_model=ItemDetailRead)
def verify_item_presence(
    item_id: int,
    req: Optional[AuditVerifyRequest] = None,
    db: Session = Depends(get_db, scope="function"),
) -> ItemDetailRead:
    notes = req.notes if req else None
    new_loc = req.location_id if req else None
    item = inventory_service.verify_presence(db, item_id, notes=notes, new_location_id=new_loc)
    return inventory_service.to_detail_schema(item, db=db)


@router.get("/{item_id}/attachments", response_model=List[ItemAttachmentRead])
def list_item_attachments(item_id: int, db: Session = Depends(get_db, scope="function")) -> List[ItemAttachmentRead]:
    return [ItemAttachmentRead.model_validate(a) for a in inventory_service.list_attachments(db, item_id)]


@router.post("/{item_id}/attachments", response_model=ItemAttachmentRead, status_code=status.HTTP_201_CREATED)
def upload_item_attachment(
    item_id: int,
    file: UploadFile = File(...),
    title: Optional[str] = Form(default=None, max_length=200),
    db: Session = Depends(get_db, scope="function"),
) -> ItemAttachmentRead:
    att = inventory_service.add_attachment(db=db, item_id=item_id, file=file, title=title)
    return ItemAttachmentRead.model_validate(att)


@router.post(
    "/{item_id}/attachments/from-photo",
    response_model=ItemAttachmentRead,
    status_code=status.HTTP_201_CREATED,
)
def attach_photo_to_item(
    item_id: int,
    data: ItemPhotoAttachmentCreate,
    db: Session = Depends(get_db, scope="function"),
) -> ItemAttachmentRead:
    att = inventory_service.add_photo_attachment(db=db, item_id=item_id, data=data)
    return ItemAttachmentRead.model_validate(att)


@router.post(
    "/{item_id}/attachments/from-photos-pdf",
    response_model=ItemAttachmentRead,
    status_code=status.HTTP_201_CREATED,
)
def convert_item_photos_to_pdf_attachment(
    item_id: int,
    data: ItemImagesToPdfRequest,
    db: Session = Depends(get_db, scope="function"),
) -> ItemAttachmentRead:
    att = inventory_service.create_pdf_attachment_from_photos(db=db, item_id=item_id, data=data)
    return ItemAttachmentRead.model_validate(att)


@router.delete("/{item_id}/attachments/{attachment_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_item_attachment(item_id: int, attachment_id: int, db: Session = Depends(get_db, scope="function")) -> None:
    inventory_service.delete_attachment(db=db, item_id=item_id, attachment_id=attachment_id)
    return None


@router.post("/{item_id}/find-image", response_model=FindItemImageResponse)
async def find_and_import_item_image(item_id: int, db: Session = Depends(get_db, scope="function")) -> FindItemImageResponse:
    return await import_image_for_item(db.get_bind(), item_id)


@router.delete(
    "/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an item (soft-delete to Trash by default)",
    responses={
        401: {"description": "Authentication required."},
        404: {"description": "Item not found."},
    },
)
def delete_item(
    item_id: int,
    permanent: bool = Query(default=False, description="When true, permanently delete item and schedule file cleanup."),
    db: Session = Depends(get_db, scope="function"),
) -> None:
    inventory_service.delete(db, item_id, permanent=permanent)
    return None
