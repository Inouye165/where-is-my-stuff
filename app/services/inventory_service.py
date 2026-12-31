from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
from typing import Any, List, Optional
from fastapi import UploadFile
from sqlalchemy import func, insert, select, update
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.database import acquire_write_lock
from app.core.exceptions import AppError, BadRequestError, ConflictError, NotFoundError
from app.models.audit import AuditLog
from app.models.item import Item, ItemAttachment
from app.models.location import Location, LocationPhoto
from app.models.session import IdempotencyKey
from app.repositories.item_repository import item_repository
from app.repositories.location_repository import location_repository
from app.schemas.audit import AuditLogRead
from app.schemas.common import ItemSortOrder, ItemStatus
from app.schemas.item import (
    CategoryCount,
    InventorySummaryResponse,
    ItemAttachmentRead,
    ItemBulkCreate,
    ItemConvertToBoxRequest,
    ItemCreate,
    ItemDetailRead,
    ItemGroupIntoBoxRequest,
    ItemGroupIntoBoxResponse,
    ItemImagesToPdfRequest,
    ItemPageResponse,
    ItemPhotoAttachmentCreate,
    ItemRead,
    ItemUpdate,
    LocationPhotos,
)
from app.services.location_service import LocationHierarchySnapshot, location_service
from app.services.photo_service import ALLOWED_EXTENSIONS, photo_service
from app.services.quick_entry_parser import parse_quick_entry_lines as _parse_quick_entry_lines


class InventoryService:
    @classmethod
    def _existing_thumbnail_names(cls) -> set[str]:
        try:
            return {entry.name for entry in os.scandir(settings.THUMBNAILS_DIR) if entry.is_file()}
        except OSError:
            return set()

    @classmethod
    def _resolve_item_thumbnail(
        cls,
        item_photo: Optional[str],
        thumb_names: Optional[set[str]] = None,
    ) -> Optional[str]:
        if not item_photo:
            return None
        if item_photo.startswith("/uploads/originals/"):
            thumb_name = f"{Path(item_photo).stem}_thumb.webp"
            if thumb_names is not None:
                if thumb_name in thumb_names:
                    return f"/uploads/thumbnails/{thumb_name}"
            else:
                try:
                    if (settings.THUMBNAILS_DIR / thumb_name).is_file():
                        return f"/uploads/thumbnails/{thumb_name}"
                except OSError:
                    pass
        return item_photo

    @classmethod
    def _serialize_with_snapshot(
        cls,
        item: Item,
        snapshot: LocationHierarchySnapshot,
        *,
        include_breadcrumbs: bool = True,
        thumb_names: Optional[set[str]] = None,
    ) -> ItemRead:
        loc_id = item.location_id
        loc = snapshot.loc_by_id.get(loc_id) if loc_id is not None else None
        if include_breadcrumbs:
            crumbs = snapshot.breadcrumbs_for(loc.id) if loc else []
            full_path = snapshot.full_path_for(loc.id) if loc else None
            loc_photos: Optional[LocationPhotos] = snapshot.inherited_photos_for(loc.id) if loc else LocationPhotos()
        else:
            crumbs = []
            full_path = None
            loc_photos = None

        return ItemRead(
            id=item.id,
            name=item.name,
            description=item.description,
            category=item.category,
            tags=item.tags,
            quantity=item.quantity,
            unit=item.unit,
            serial_or_part_number=item.serial_or_part_number,
            item_photo=item.item_photo,
            item_thumbnail=cls._resolve_item_thumbnail(item.item_photo, thumb_names=thumb_names),
            status=getattr(item, "status", "stored") or "stored",
            status_note=getattr(item, "status_note", None),
            location_id=item.location_id,
            placement=getattr(item, "placement", None),
            last_seen_at=item.last_seen_at,
            created_at=item.created_at,
            updated_at=item.updated_at,
            location_name=loc.name if loc else None,
            location_full_path=full_path,
            location_breadcrumbs=crumbs,
            location_photos=loc_photos,
        )

    @classmethod
    def serialize_many(
        cls,
        db: Session,
        items: List[Item],
        *,
        include_breadcrumbs: bool = True,
    ) -> List[ItemRead]:
        if not items:
            return []
        loc_ids = [it.location_id for it in items if it.location_id is not None]
        snapshot = location_service.build_scoped_snapshot(
            db, loc_ids, include_counts=False, include_photos=False
        )
        has_any_photo = any(it.item_photo and it.item_photo.startswith("/uploads/originals/") for it in items)
        thumb_names = cls._existing_thumbnail_names() if has_any_photo else set()
        return [
            cls._serialize_with_snapshot(
                it,
                snapshot,
                include_breadcrumbs=include_breadcrumbs,
                thumb_names=thumb_names,
            )
            for it in items
        ]

    @classmethod
    def to_read_schema(cls, item: Item, db: Session) -> ItemRead:
        loc_ids = [item.location_id] if item.location_id is not None else []
        snapshot = location_service.build_scoped_snapshot(
            db, loc_ids, include_counts=False, include_photos=False
        )
        return cls._serialize_with_snapshot(item, snapshot)

    @classmethod
    def to_detail_schema(cls, item: Item, db: Session) -> ItemDetailRead:
        base = cls.to_read_schema(item, db=db)
        logs = [
            AuditLogRead(
                id=log.id,
                item_id=log.item_id,
                location_id=log.location_id,
                action=log.action,
                notes=log.notes,
                recorded_at=log.recorded_at,
            )
            for log in item.audit_logs
        ]
        attachments = [ItemAttachmentRead.model_validate(a) for a in (item.attachments or [])]
        return ItemDetailRead(**base.model_dump(), audit_logs=logs, attachments=attachments)

    @classmethod
    def list_items(
        cls,
        db: Session,
        category: Optional[str] = None,
        location_id: Optional[int] = None,
        status: Optional[str] = None,
        sort: ItemSortOrder = ItemSortOrder.last_seen_desc,
        limit: int = 100,
        offset: int = 0,
    ) -> List[ItemRead]:
        items = item_repository.list_filtered(
            db,
            category=category,
            location_id=location_id,
            status=status,
            sort=sort,
            limit=limit,
            offset=offset,
        )
        return cls.serialize_many(db, items)

    @classmethod
    def get_summary(cls, db: Session) -> InventorySummaryResponse:
        total, cats = item_repository.summarize_inventory(db)
        trashed = item_repository.count_trash(db)
        return InventorySummaryResponse(
            total_items=total,
            trashed_items=trashed,
            categories=[CategoryCount(name=name, count=count) for name, count in cats],
        )

    @classmethod
    def list_items_page(
        cls,
        db: Session,
        category: Optional[str] = None,
        location_id: Optional[int] = None,
        include_descendants: bool = False,
        status: Optional[str] = None,
        sort: ItemSortOrder = ItemSortOrder.last_seen_desc,
        limit: int = 100,
        cursor: Optional[str] = None,
        q: Optional[str] = None,
        include_total: bool = True,
        include_breadcrumbs: bool = True,
    ) -> ItemPageResponse:
        location_ids = None
        if location_id is not None and include_descendants:
            location_ids = location_repository.get_descendant_ids(db, [location_id])

        search_tokens = None
        search_desc_ids = None
        cleaned_q = (q or "").strip()
        if cleaned_q:
            from app.services.search_tokens import extract_meaningful_tokens

            search_tokens = extract_meaningful_tokens(cleaned_q)
            if search_tokens:
                search_desc_ids = location_repository.search_matching_and_descendant_ids(db, search_tokens)
            else:
                return ItemPageResponse(items=[], total=0 if include_total else None, limit=limit, next_cursor=None, has_more=False)

        rows, total, next_cursor, has_more = item_repository.list_page(
            db,
            category=category,
            location_id=location_id,
            location_ids=location_ids,
            status=status,
            sort=sort,
            limit=limit,
            cursor=cursor,
            search_tokens=search_tokens,
            search_descendant_ids=search_desc_ids,
            include_total=include_total,
        )
        return ItemPageResponse(
            items=cls.serialize_many(db, rows, include_breadcrumbs=include_breadcrumbs),
            total=total,
            limit=limit,
            next_cursor=next_cursor,
            has_more=has_more,
        )

    @classmethod
    def list_items_for_location(cls, db: Session, location_id: int) -> List[ItemRead]:
        loc = location_repository.get_by_id(db, location_id)
        if not loc:
            raise NotFoundError("Location not found.")
        items = item_repository.list_by_location(db, location_id)
        return cls.serialize_many(db, items)

    @classmethod
    def get_detail(cls, db: Session, item_id: int) -> ItemDetailRead:
        item = item_repository.get_by_id(db, item_id, include_audits=True)
        if not item:
            raise NotFoundError("Item not found.")
        return cls.to_detail_schema(item, db=db)

    @classmethod
    def create(cls, db: Session, data: ItemCreate) -> Item:
        if data.location_id is not None:
            loc = location_repository.get_by_id(db, data.location_id)
            if not loc:
                raise NotFoundError(f"Location {data.location_id} does not exist.")

        now = datetime.now(timezone.utc)
        photo_service.register_pending_reference(db, data.item_photo)
        status_val = data.status.value if data.status is not None and hasattr(data.status, "value") else (str(data.status) if data.status is not None else "stored")
        item = Item(
            name=data.name.strip(),
            description=data.description,
            category=data.category.strip() if data.category else None,
            tags=data.tags.strip() if data.tags else None,
            quantity=data.quantity,
            unit=data.unit,
            serial_or_part_number=data.serial_or_part_number,
            item_photo=data.item_photo,
            status=status_val,
            status_note=data.status_note,
            location_id=data.location_id,
            placement=(data.placement or "").strip()[:200] or None,
            last_seen_at=now,
            created_at=now,
            updated_at=now,
        )
        db.add(item)
        db.flush()

        audit = AuditLog(
            item_id=item.id,
            location_id=item.location_id,
            action="created",
            notes="Item initially recorded in inventory",
            recorded_at=now,
        )
        db.add(audit)
        db.flush()
        db.refresh(item)
        return item

    @classmethod
    def _bulk_insert_items(cls, db: Session, items_to_create: List[ItemCreate], location_id: int) -> List[Item]:
        if not items_to_create:
            return []
        now = datetime.now(timezone.utc)
        item_rows: List[dict] = []
        for it_data in items_to_create:
            photo_service.register_pending_reference(db, it_data.item_photo)
            status_val = (
                it_data.status.value
                if it_data.status is not None and hasattr(it_data.status, "value")
                else (str(it_data.status) if it_data.status is not None else "stored")
            )
            item_rows.append(
                {
                    "name": it_data.name.strip(),
                    "description": it_data.description,
                    "category": it_data.category.strip() if it_data.category else None,
                    "tags": it_data.tags.strip() if it_data.tags else None,
                    "quantity": it_data.quantity,
                    "unit": it_data.unit,
                    "serial_or_part_number": it_data.serial_or_part_number,
                    "item_photo": it_data.item_photo,
                    "status": status_val,
                    "status_note": it_data.status_note,
                    "location_id": location_id,
                    "placement": (it_data.placement or "").strip()[:200] or None,
                    "last_seen_at": now,
                    "created_at": now,
                    "updated_at": now,
                }
            )
        item_ids = list(db.execute(insert(Item).returning(Item.id), item_rows).scalars().all())
        audit_rows = [
            {
                "item_id": item_id,
                "location_id": location_id,
                "action": "created",
                "notes": "Item initially recorded in inventory",
                "recorded_at": now,
            }
            for item_id in item_ids
        ]
        db.execute(insert(AuditLog), audit_rows)
        return list(
            db.execute(select(Item).where(Item.id.in_(item_ids)).order_by(Item.id.asc())).scalars().all()
        )

    @classmethod
    def parse_quick_entry_lines(
        cls,
        text: str,
        location_id: int,
        *,
        max_items: Optional[int] = None,
    ) -> List[ItemCreate]:
        return _parse_quick_entry_lines(text, location_id, max_items=max_items)

    @staticmethod
    def _build_assortment_tags(items: List[ItemCreate]) -> Optional[str]:
        seen: set[str] = set()
        tokens: List[str] = []
        for it in items:
            candidates: List[str] = []
            if it.serial_or_part_number and it.serial_or_part_number.strip():
                candidates.append(it.serial_or_part_number.strip())
            if it.name and it.name.strip():
                candidates.append(it.name.strip())
            if it.category and it.category.strip():
                candidates.append(it.category.strip())
            for cand in candidates:
                norm = cand.lower()
                if norm not in seen:
                    seen.add(norm)
                    tokens.append(cand)
        acc = ""
        for tok in tokens:
            nxt = f"{acc}, {tok}" if acc else tok
            if len(nxt) > 300:
                break
            acc = nxt
        return acc or None

    @classmethod
    def bulk_create(cls, db: Session, data: ItemBulkCreate) -> List[Item]:
        loc = location_repository.get_by_id(db, data.location_id)
        if not loc:
            raise NotFoundError(f"Location {data.location_id} not found.")

        items_to_create: List[ItemCreate] = []
        if data.items:
            for it in data.items:
                items_to_create.append(it.model_copy(update={"location_id": data.location_id}))

        raw_input = data.raw_lines or data.raw_text
        if raw_input:
            parsed = cls.parse_quick_entry_lines(raw_input, data.location_id, max_items=501)
            items_to_create.extend(parsed)

        if len(items_to_create) > 500:
            raise BadRequestError("Cannot create more than 500 items in a single bulk request.")

        default_cat = data.category.strip() if data.category and data.category.strip() else None
        if default_cat:
            for it in items_to_create:
                if not it.category:
                    it.category = default_cat

        if not items_to_create:
            raise BadRequestError("No items provided to create.")

        if data.save_mode == "box":
            group_name = (data.assortment_name or "").strip()[:120]
            if not group_name:
                group_name = (f"Assorted {default_cat}" if default_cat else f"Box in {loc.name}")[:120]
            group_photo = data.assortment_photo
            group_context_photo = data.assortment_context_photo
            photo_service.register_pending_reference(db, group_photo)
            photo_service.register_pending_reference(db, group_context_photo)
            group_label = (data.assortment_label or "").strip()[:40] or None
            group_placement = (data.assortment_placement or "").strip()[:200] or None
            child_box = Location(
                name=group_name,
                label=group_label,
                placement=group_placement,
                location_type="box",
                parent_id=loc.id,
                container_photo=group_photo,
                context_photo=group_context_photo,
            )
            db.add(child_box)
            db.flush()

            reassigned_paths: set[str] = set()
            if data.source_photo_ids:
                src_ids = [int(pid) for pid in data.source_photo_ids if pid]
                if src_ids:
                    src_rows = list(
                        db.execute(
                            select(LocationPhoto)
                            .where(
                                LocationPhoto.location_id == loc.id,
                                LocationPhoto.id.in_(src_ids),
                            )
                            .order_by(LocationPhoto.id.asc())
                        )
                        .scalars()
                        .all()
                    )
                    for row in src_rows:
                        row.location_id = child_box.id
                        if row.photo_path:
                            reassigned_paths.add(row.photo_path)
                    if src_rows and not child_box.container_photo:
                        child_box.container_photo = src_rows[0].photo_path
                    db.flush()

                    if reassigned_paths:
                        remaining_parent_photos = list(
                            db.execute(
                                select(LocationPhoto)
                                .where(LocationPhoto.location_id == loc.id)
                                .order_by(LocationPhoto.created_at.desc(), LocationPhoto.id.desc())
                            )
                            .scalars()
                            .all()
                        )
                        if loc.container_photo in reassigned_paths:
                            next_cont = next(
                                (p.photo_path for p in remaining_parent_photos if p.photo_type != "context"),
                                None,
                            )
                            loc.container_photo = next_cont or (
                                remaining_parent_photos[0].photo_path if remaining_parent_photos else None
                            )
                        if loc.context_photo in reassigned_paths:
                            loc.context_photo = next(
                                (p.photo_path for p in remaining_parent_photos if p.photo_type == "context"),
                                None,
                            )
                        db.flush()

            if group_photo and group_photo not in reassigned_paths:
                thumb = (
                    f"/uploads/thumbnails/{Path(group_photo).stem}_thumb.webp"
                    if group_photo.startswith("/uploads/originals/")
                    else None
                )
                location_service.attach_photo(
                    db=db,
                    location_id=child_box.id,
                    photo_path=group_photo,
                    thumbnail_path=thumb,
                    photo_type="container",
                )

            if group_context_photo and group_context_photo not in reassigned_paths:
                ctx_thumb = (
                    f"/uploads/thumbnails/{Path(group_context_photo).stem}_thumb.webp"
                    if group_context_photo.startswith("/uploads/originals/")
                    else None
                )
                location_service.attach_photo(
                    db=db,
                    location_id=child_box.id,
                    photo_path=group_context_photo,
                    thumbnail_path=ctx_thumb,
                    photo_type="context",
                )

            box_items = cls._bulk_insert_items(db, items_to_create, child_box.id)
            cls._link_source_attachment(db, box_items, data)
            db.flush()
            return box_items

        if data.save_mode == "assortment":
            part_lines: List[str] = []
            for it in items_to_create:
                qty_prefix = f"{it.quantity}x " if (it.quantity is not None and it.quantity > 0) else ""
                part_suffix = ""
                if it.serial_or_part_number and it.serial_or_part_number.strip():
                    pn = it.serial_or_part_number.strip()
                    if pn.lower() not in it.name.lower():
                        part_suffix = f" [{pn}]"
                spec_suffix = ""
                if it.description and it.description.strip():
                    spec_suffix = f" — {it.description.strip()}"
                part_lines.append(f"• {qty_prefix}{it.name.strip()}{part_suffix}{spec_suffix}")

            description_text = ("Parts List:\n" + "\n".join(part_lines))[:20_000]
            group_name = (data.assortment_name or "").strip()[:160]
            if not group_name:
                group_name = (f"Assorted {default_cat}" if default_cat else f"Assorted Parts ({loc.name})")[:160]
            group_cat = default_cat or next((it.category for it in items_to_create if it.category), None)
            group_photo = data.assortment_photo or next((it.item_photo for it in items_to_create if it.item_photo), None)
            tags_str = cls._build_assortment_tags(items_to_create)

            kit_data = ItemCreate(
                name=group_name,
                description=description_text,
                category=group_cat,
                tags=tags_str,
                quantity=1,
                unit="kit",
                item_photo=group_photo,
                location_id=data.location_id,
                status=ItemStatus.stored,
            )
            created_kit = cls.create(db, kit_data)
            cls._link_source_attachment(db, [created_kit], data)
            db.flush()
            return [created_kit]

        created_items = cls._bulk_insert_items(db, items_to_create, data.location_id)
        cls._link_source_attachment(db, created_items, data)
        db.flush()
        return created_items

    @classmethod
    def _link_source_attachment(cls, db: Session, items: List[Item], data: ItemBulkCreate) -> None:
        if not items or not data.source_attachment_path:
            return
        disk_path = photo_service.resolve_safe_upload_path(data.source_attachment_path)
        if not disk_path.exists() or not disk_path.is_file():
            return
        ext = disk_path.suffix.lower()
        att_type = "pdf" if ext == ".pdf" else ("image" if ext in {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"} else "document")
        content_type = "application/pdf" if ext == ".pdf" else None
        filename = (data.source_attachment_filename or disk_path.name).strip()[:255] or disk_path.name
        title = (data.source_attachment_title or "").strip()[:200] or None
        size_bytes = disk_path.stat().st_size
        photo_service.register_pending_reference(db, data.source_attachment_path)
        db.add_all(
            [
                ItemAttachment(
                    item_id=item.id,
                    file_path=data.source_attachment_path,
                    thumbnail_path=None,
                    filename=filename,
                    content_type=content_type,
                    attachment_type=att_type,
                    title=title,
                    size_bytes=size_bytes,
                )
                for item in items
            ]
        )

    @classmethod
    def group_items_into_box(cls, db: Session, data: ItemGroupIntoBoxRequest) -> ItemGroupIntoBoxResponse:
        parent = location_repository.get_by_id(db, data.parent_location_id)
        if not parent:
            raise NotFoundError(f"Parent location {data.parent_location_id} not found.")

        unique_ids = list(dict.fromkeys(data.item_ids))
        items = list(
            db.execute(select(Item).where(Item.id.in_(unique_ids), Item.deleted_at.is_(None))).scalars().all()
        )
        if not items:
            raise BadRequestError("No matching items found to move.")

        if data.target_box_id is not None:
            box = location_repository.get_by_id(db, data.target_box_id)
            if not box:
                raise NotFoundError(f"Target box {data.target_box_id} not found.")
        else:
            raw_name = (data.box_name or "").strip()[:120]
            if not raw_name:
                raise BadRequestError("Please enter a Box or Kit name.")
            photo = data.box_photo or next((it.item_photo for it in items if it.item_photo), None)
            photo_service.register_pending_reference(db, photo)
            box = Location(
                name=raw_name,
                placement=(data.box_placement or "").strip()[:200] or None,
                location_type="box",
                parent_id=parent.id,
                container_photo=photo,
            )
            db.add(box)
            db.flush()
            if photo:
                thumb = (
                    f"/uploads/thumbnails/{Path(photo).stem}_thumb.webp"
                    if photo.startswith("/uploads/originals/")
                    else None
                )
                location_service.attach_photo(
                    db=db,
                    location_id=box.id,
                    photo_path=photo,
                    thumbnail_path=thumb,
                    photo_type="container",
                )

        now = datetime.now(timezone.utc)
        for item in items:
            if item.location_id != box.id:
                item.location_id = box.id
                item.last_seen_at = now
                item.updated_at = now
                db.add(
                    AuditLog(
                        item_id=item.id,
                        location_id=box.id,
                        action="moved",
                        notes=f"Moved into {box.name}",
                        recorded_at=now,
                    )
                )

        db.flush()
        box_read = location_service.get_read_by_id(db, box.id)
        return ItemGroupIntoBoxResponse(box=box_read, moved_count=len(items))

    @staticmethod
    def item_etag(item: Item) -> str:
        ts = item.updated_at or item.created_at or datetime.now(timezone.utc)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        else:
            ts = ts.astimezone(timezone.utc)
        ts_us = int(ts.timestamp() * 1_000_000)
        return f'W/"item-{item.id}-{ts_us}"'

    @classmethod
    def _check_if_match(cls, item: Item, if_match: Optional[str]) -> None:
        if not if_match:
            return
        candidates = [tok.strip() for tok in if_match.split(",") if tok.strip()]
        if "*" in candidates:
            return
        current_etag = cls.item_etag(item)
        if current_etag not in candidates and current_etag.removeprefix("W/") not in candidates:
            raise AppError(
                "Item was modified by another request. Refresh and try again.",
                status_code=412,
                error_code="precondition_failed",
            )

    @classmethod
    def update(cls, db: Session, item_id: int, data: ItemUpdate, *, if_match: Optional[str] = None) -> Item:
        acquire_write_lock(db, f"wims_item_{item_id}")
        item = item_repository.get_by_id(db, item_id)
        if not item:
            raise NotFoundError("Item not found.")

        cls._check_if_match(item, if_match)
        old_photo = item.item_photo
        update_dict = data.model_dump(exclude_unset=True)
        expected_updated_at = update_dict.pop("expected_updated_at", None)
        if expected_updated_at is not None and item.updated_at is not None:
            current_ts = (
                item.updated_at.replace(tzinfo=timezone.utc)
                if item.updated_at.tzinfo is None
                else item.updated_at.astimezone(timezone.utc)
            )
            expected_ts = (
                expected_updated_at.replace(tzinfo=timezone.utc)
                if expected_updated_at.tzinfo is None
                else expected_updated_at.astimezone(timezone.utc)
            )
            if current_ts != expected_ts:
                raise ConflictError(
                    "Item was modified by another request. Refresh and try again."
                )
        now = datetime.now(timezone.utc)
        photo_service.register_pending_reference(db, update_dict.get("item_photo"))

        if "status" in update_dict and update_dict["status"] is not None:
            raw_status = update_dict["status"]
            new_status = raw_status.value if hasattr(raw_status, "value") else str(raw_status)
            update_dict["status"] = new_status
            old_status = getattr(item, "status", "stored")
            if new_status != old_status:
                note = update_dict.get("status_note", item.status_note) or ""
                if new_status == "in_use":
                    db.add(
                        AuditLog(
                            item_id=item.id,
                            location_id=item.location_id,
                            action="checked_out",
                            notes=f"Pulled to workbench. {note}".strip(),
                            recorded_at=now,
                        )
                    )
                elif new_status == "stored":
                    db.add(
                        AuditLog(
                            item_id=item.id,
                            location_id=item.location_id,
                            action="returned",
                            notes=f"Returned to bin. {note}".strip(),
                            recorded_at=now,
                        )
                    )
                    item.last_seen_at = now

        if "location_id" in update_dict:
            new_loc_id = update_dict["location_id"]
            if new_loc_id != item.location_id:
                if new_loc_id is not None:
                    loc = location_repository.get_by_id(db, new_loc_id)
                    if not loc:
                        raise NotFoundError(f"Target location {new_loc_id} does not exist.")
                    loc_name = loc.name
                else:
                    loc_name = "Unassigned"

                db.add(
                    AuditLog(
                        item_id=item.id,
                        location_id=new_loc_id,
                        action="moved",
                        notes=f"Relocated to: {loc_name}",
                        recorded_at=now,
                    )
                )
                item.last_seen_at = now

        for key, value in update_dict.items():
            if key in ("name", "category", "tags") and isinstance(value, str):
                setattr(item, key, value.strip() or (None if key != "name" else value.strip()))
            elif key == "placement":
                setattr(item, key, (value or "").strip()[:200] or None)
            else:
                setattr(item, key, value)

        item.updated_at = now
        db.flush()
        db.refresh(item)

        if old_photo and old_photo != item.item_photo:
            photo_service.schedule_photo_cleanup(db, old_photo)

        return item

    @classmethod
    def verify_presence(
        cls,
        db: Session,
        item_id: int,
        notes: Optional[str] = None,
        new_location_id: Optional[int] = None,
    ) -> Item:
        item = item_repository.get_by_id(db, item_id, include_audits=True)
        if not item:
            raise NotFoundError("Item not found.")

        now = datetime.now(timezone.utc)
        if new_location_id is not None and new_location_id != item.location_id:
            loc = location_repository.get_by_id(db, new_location_id)
            if not loc:
                raise NotFoundError(f"Location {new_location_id} not found.")
            item.location_id = new_location_id
            action = "moved_and_verified"
            audit_notes = notes or f"Verified present at updated location: {loc.name}"
        else:
            action = "verified_present"
            audit_notes = notes or "Physical presence verified by user"

        item.last_seen_at = now
        item.updated_at = now
        db.add(
            AuditLog(
                item_id=item.id,
                location_id=item.location_id,
                action=action,
                notes=audit_notes,
                recorded_at=now,
            )
        )
        db.flush()
        db.expire(item, ["audit_logs"])
        db.refresh(item)
        return item

    @classmethod
    def adjust_quantity(
        cls,
        db: Session,
        item_id: int,
        *,
        delta: int,
        note: Optional[str] = None,
        expected_updated_at: Optional[datetime] = None,
    ) -> Item:
        acquire_write_lock(db, f"wims_item_{item_id}")
        item = item_repository.get_by_id(db, item_id)
        if not item:
            raise NotFoundError("Item not found.")
        if expected_updated_at is not None and item.updated_at is not None:
            current_ts = (
                item.updated_at.replace(tzinfo=timezone.utc)
                if item.updated_at.tzinfo is None
                else item.updated_at.astimezone(timezone.utc)
            )
            expected_ts = (
                expected_updated_at.replace(tzinfo=timezone.utc)
                if expected_updated_at.tzinfo is None
                else expected_updated_at.astimezone(timezone.utc)
            )
            if current_ts != expected_ts:
                raise ConflictError("Item was modified by another request. Refresh and try again.")
        now = datetime.now(timezone.utc)
        res = db.execute(
            update(Item)
            .where(
                Item.id == item_id,
                Item.deleted_at.is_(None),
                (func.coalesce(Item.quantity, 0) + delta) >= 0,
                (func.coalesce(Item.quantity, 0) + delta) <= 1_000_000,
            )
            .values(
                quantity=func.coalesce(Item.quantity, 0) + delta,
                updated_at=now,
                last_seen_at=now,
            )
        )
        if (res.rowcount or 0) == 0:  # type: ignore[attr-defined]
            still_live = item_repository.get_by_id(db, item_id)
            if not still_live:
                raise NotFoundError("Item not found.")
            if (int(still_live.quantity or 0) + delta) > 1_000_000:
                raise BadRequestError("Quantity cannot exceed 1,000,000.")
            raise BadRequestError("Quantity cannot become negative.")
        db.add(
            AuditLog(
                item_id=item_id,
                location_id=item.location_id,
                action="quantity_adjusted",
                notes=(f"Quantity adjusted by {delta:+d}. {note or ''}").strip(),
                recorded_at=now,
            )
        )
        db.flush()
        db.expire(item)
        refreshed = item_repository.get_by_id(db, item_id)
        if not refreshed:
            raise NotFoundError("Item not found.")
        return refreshed

    @classmethod
    def check_or_replay_idempotency(
        cls,
        db: Session,
        *,
        endpoint: str,
        key: str,
        payload_obj: Any,
    ) -> tuple[str, Optional[tuple[int, Any]]]:
        """Return (request_hash, cached_response_or_none); raises 409 on payload mismatch."""
        acquire_write_lock(db, "wims_idempotency")
        now = datetime.now(timezone.utc)
        now_db = now.replace(tzinfo=None) if db.get_bind().dialect.name == "sqlite" else now
        db.execute(
            IdempotencyKey.__table__.delete().where(IdempotencyKey.expires_at < now_db)
        )
        canonical = json.dumps(payload_obj, sort_keys=True, separators=(",", ":"), default=str)
        req_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        existing = db.get(IdempotencyKey, (endpoint, key))
        if existing is not None:
            if existing.request_hash != req_hash:
                raise ConflictError("Idempotency-Key was already used with a different request payload.")
            return req_hash, (existing.status_code, json.loads(existing.response_json))
        return req_hash, None

    @classmethod
    def store_idempotency_response(
        cls,
        db: Session,
        *,
        endpoint: str,
        key: str,
        request_hash: str,
        status_code: int,
        response_obj: Any,
        ttl_hours: int = 24,
    ) -> None:
        now = datetime.now(timezone.utc)
        db.add(
            IdempotencyKey(
                endpoint=endpoint,
                key=key,
                request_hash=request_hash,
                status_code=status_code,
                response_json=json.dumps(response_obj, default=str),
                created_at=now,
                expires_at=now + timedelta(hours=ttl_hours),
            )
        )
        db.flush()

    @classmethod
    def delete(cls, db: Session, item_id: int, *, permanent: bool = False) -> None:
        acquire_write_lock(db, f"wims_item_{item_id}")
        item = item_repository.get_by_id(db, item_id, include_deleted=permanent)
        if not item:
            raise NotFoundError("Item not found.")
        if not permanent:
            now = datetime.now(timezone.utc)
            former_path: Optional[str] = None
            if item.location_id is not None:
                snap = location_service.build_scoped_snapshot(
                    db, [item.location_id], include_counts=False, include_photos=False
                )
                raw_path = snap.full_path_for(item.location_id) or None
                former_path = raw_path[:500] if raw_path else None
            item.deleted_from_path = former_path
            item.deleted_at = now
            db.add(
                AuditLog(
                    item_id=item.id,
                    location_id=item.location_id,
                    action="soft_deleted",
                    notes=f"Moved '{item.name}' to Trash (former location: {former_path or 'Needs a home'}).",
                    recorded_at=now,
                )
            )
            db.flush()
            return

        old_photo = item.item_photo
        attachment_files = list(
            db.execute(
                select(ItemAttachment.file_path, ItemAttachment.thumbnail_path).where(
                    ItemAttachment.item_id == item_id
                )
            ).all()
        )
        db.delete(item)
        db.flush()
        if old_photo:
            photo_service.schedule_photo_cleanup(db, old_photo)
        for file_path, thumb_path in attachment_files:
            photo_service.schedule_attachment_cleanup(db, file_path, thumb_path)

    @classmethod
    def list_trash(cls, db: Session, limit: int = 100) -> List[Item]:
        return item_repository.list_trash(db, limit=limit)

    @classmethod
    def restore_item_with_meta(cls, db: Session, item_id: int) -> tuple[Item, bool]:
        item = item_repository.get_by_id(db, item_id, include_deleted=True)
        if not item:
            raise NotFoundError("Item not found.")
        if item.deleted_at is None:
            return item, False
        had_former_location = bool(item.deleted_from_path)
        restored_to_unassigned = False
        if item.location_id is not None:
            if not location_repository.get_by_id(db, item.location_id):
                item.location_id = None
                restored_to_unassigned = True
        elif had_former_location:
            # ON DELETE SET NULL cleared location_id when the former location was deleted.
            restored_to_unassigned = True
        now = datetime.now(timezone.utc)
        former_note = f" (restored to Needs a home; former location '{item.deleted_from_path}' missing)" if restored_to_unassigned else ""
        item.deleted_at = None
        item.deleted_from_path = None
        item.updated_at = now
        item.last_seen_at = now
        db.add(
            AuditLog(
                item_id=item.id,
                location_id=item.location_id,
                action="restored",
                notes=f"Restored '{item.name}' from Trash{former_note}.",
                recorded_at=now,
            )
        )
        db.flush()
        return item, restored_to_unassigned

    @classmethod
    def restore_item(cls, db: Session, item_id: int) -> Item:
        item, _ = cls.restore_item_with_meta(db, item_id)
        return item

    @classmethod
    def purge_expired_trash(
        cls,
        db: Session,
        *,
        retention_days: Optional[int] = None,
        now: Optional[datetime] = None,
        batch_limit: int = 200,
    ) -> dict[str, Any]:
        days = max(1, int(retention_days if retention_days is not None else settings.TRASH_RETENTION_DAYS))
        current = now.astimezone(timezone.utc) if (now and now.tzinfo) else (
            now.replace(tzinfo=timezone.utc) if now else datetime.now(timezone.utc)
        )
        cutoff = current - timedelta(days=days)
        cutoff_db = cutoff.replace(tzinfo=None) if db.get_bind().dialect.name == "sqlite" else cutoff
        expired_ids = list(
            db.execute(
                select(Item.id)
                .where(Item.deleted_at.is_not(None), Item.deleted_at <= cutoff_db)
                .order_by(Item.deleted_at.asc(), Item.id.asc())
                .limit(max(1, min(1000, int(batch_limit))))
            )
            .scalars()
            .all()
        )
        purged = 0
        for item_id in expired_ids:
            iid = int(item_id)
            acquire_write_lock(db, f"wims_item_{iid}")
            candidate = item_repository.get_by_id(db, iid, include_deleted=True)
            if candidate is None or candidate.deleted_at is None:
                continue
            cand_del = (
                candidate.deleted_at.replace(tzinfo=timezone.utc)
                if candidate.deleted_at.tzinfo is None
                else candidate.deleted_at.astimezone(timezone.utc)
            )
            if cand_del > cutoff:
                continue
            cls.delete(db, iid, permanent=True)
            purged += 1
        remaining = int(
            db.execute(
                select(func.count(Item.id)).where(
                    Item.deleted_at.is_not(None),
                    Item.deleted_at <= cutoff_db,
                )
            ).scalar()
            or 0
        )
        return {
            "purged_count": purged,
            "remaining_expired": remaining,
            "retention_days": days,
            "cutoff_at": cutoff,
        }

    @classmethod
    def list_attachments(cls, db: Session, item_id: int) -> List[ItemAttachment]:
        item = item_repository.get_by_id(db, item_id)
        if not item:
            raise NotFoundError("Item not found.")
        return list(
            db.execute(
                select(ItemAttachment)
                .where(ItemAttachment.item_id == item_id)
                .order_by(ItemAttachment.created_at.desc(), ItemAttachment.id.desc())
            )
            .scalars()
            .all()
        )

    @classmethod
    def add_attachment(
        cls,
        db: Session,
        item_id: int,
        file: UploadFile,
        title: Optional[str] = None,
    ) -> ItemAttachment:
        item = item_repository.get_by_id(db, item_id)
        if not item:
            raise NotFoundError("Item not found.")
        meta = photo_service.process_and_save_attachment(file)
        photo_service.schedule_rollback_cleanup(db, meta["file_path"], meta.get("thumbnail_path"))
        att = ItemAttachment(
            item_id=item.id,
            file_path=meta["file_path"],
            thumbnail_path=meta.get("thumbnail_path"),
            filename=meta["filename"],
            content_type=meta.get("content_type"),
            attachment_type=meta["attachment_type"],
            title=(title or "").strip()[:200] or None,
            size_bytes=meta.get("size_bytes", 0),
        )
        db.add(att)
        if att.attachment_type == "image" and not item.item_photo:
            item.item_photo = att.file_path
        db.flush()
        db.refresh(att)
        return att

    @classmethod
    def add_photo_attachment(
        cls,
        db: Session,
        item_id: int,
        data: ItemPhotoAttachmentCreate,
    ) -> ItemAttachment:
        item = item_repository.get_by_id(db, item_id)
        if not item:
            raise NotFoundError("Item not found.")
        disk_path = photo_service.resolve_safe_upload_path(data.photo_path)
        if not disk_path.exists() or not disk_path.is_file():
            raise NotFoundError("Uploaded photo file not found.")
        if disk_path.suffix.lower() not in ALLOWED_EXTENSIONS:
            raise BadRequestError("Attachment file is not a supported image format.")

        thumb_path = data.thumbnail_path
        if not thumb_path and data.photo_path.startswith("/uploads/originals/"):
            candidate_thumb = f"/uploads/thumbnails/{disk_path.stem}_thumb.webp"
            if photo_service.resolve_safe_upload_path(candidate_thumb).exists():
                thumb_path = candidate_thumb

        photo_service.register_pending_reference(db, data.photo_path)
        existing = db.execute(
            select(ItemAttachment).where(
                ItemAttachment.item_id == item.id,
                ItemAttachment.file_path == data.photo_path,
            )
        ).scalar_one_or_none()
        if existing is not None:
            if data.title and not existing.title:
                existing.title = data.title.strip()[:200] or None
            if data.set_as_main or not item.item_photo:
                item.item_photo = data.photo_path
            db.flush()
            db.refresh(existing)
            return existing

        ext = disk_path.suffix.lower()
        mime_map = {
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".webp": "image/webp",
            ".gif": "image/gif",
            ".bmp": "image/bmp",
        }
        att = ItemAttachment(
            item_id=item.id,
            file_path=data.photo_path,
            thumbnail_path=thumb_path,
            filename=disk_path.name,
            content_type=mime_map.get(ext, "image/jpeg"),
            attachment_type="image",
            title=(data.title or "").strip()[:200] or None,
            size_bytes=disk_path.stat().st_size,
        )
        db.add(att)
        if data.set_as_main or not item.item_photo:
            item.item_photo = data.photo_path
        db.flush()
        db.refresh(att)
        return att

    @classmethod
    def create_pdf_attachment_from_photos(
        cls,
        db: Session,
        item_id: int,
        data: ItemImagesToPdfRequest,
    ) -> ItemAttachment:
        item = item_repository.get_by_id(db, item_id)
        if not item:
            raise NotFoundError("Item not found.")

        clean_title = (data.title or "").strip()[:160] or f"{item.name} Document"[:160]
        meta = photo_service.convert_photos_to_pdf_attachment(
            photo_paths=data.photo_paths,
            filename=clean_title,
            max_dimension=data.max_dimension,
        )
        photo_service.schedule_rollback_cleanup(db, meta["file_path"])
        att = ItemAttachment(
            item_id=item.id,
            file_path=meta["file_path"],
            thumbnail_path=None,
            filename=meta["filename"],
            content_type=meta["content_type"],
            attachment_type=meta["attachment_type"],
            title=clean_title,
            size_bytes=meta.get("size_bytes", 0),
        )
        db.add(att)
        db.flush()

        if data.remove_source_photos and item.location_id:
            loc_photos = list(
                db.execute(
                    select(LocationPhoto).where(
                        LocationPhoto.location_id == item.location_id,
                        LocationPhoto.photo_path.in_(data.photo_paths),
                    )
                )
                .scalars()
                .all()
            )
            for lp in loc_photos:
                if lp.photo_path != item.item_photo:
                    location_service.delete_photo(db, item.location_id, lp.id)

        db.refresh(att)
        return att

    @classmethod
    def delete_attachment(cls, db: Session, item_id: int, attachment_id: int) -> None:
        item = item_repository.get_by_id(db, item_id)
        if not item:
            raise NotFoundError("Item not found.")
        att = db.execute(
            select(ItemAttachment).where(
                ItemAttachment.id == attachment_id,
                ItemAttachment.item_id == item_id,
            )
        ).scalar_one_or_none()
        if not att:
            raise NotFoundError("Attachment not found.")
        old_path = att.file_path
        old_thumb = att.thumbnail_path
        db.delete(att)
        if item.item_photo == old_path:
            item.item_photo = None
        db.flush()
        photo_service.schedule_attachment_cleanup(db, old_path, old_thumb)

    @classmethod
    def convert_item_to_box(
        cls,
        db: Session,
        item_id: int,
        data: ItemConvertToBoxRequest,
    ):
        item = item_repository.get_by_id(db, item_id)
        if not item:
            raise NotFoundError("Item not found.")
        box_name = (data.box_name or item.name).strip()[:120]
        if not box_name:
            raise BadRequestError("Box name cannot be empty.")

        if not data.keep_item_inside:
            non_image_atts = [att for att in (item.attachments or []) if att.attachment_type != "image"]
            if non_image_atts:
                raise BadRequestError(
                    "Cannot remove item while converting to a box because it has non-image attachments. "
                    "Keep the item inside the box or delete those attachments first."
                )

        clean_label = (data.box_label or "").strip()[:40] or None
        resolved_placement = (
            (data.box_placement or "").strip()[:200] or None
            if data.box_placement is not None
            else item.placement
        )
        photo_service.register_pending_reference(db, item.item_photo)
        box = Location(
            name=box_name,
            label=clean_label,
            placement=resolved_placement,
            description=item.description,
            location_type="box",
            parent_id=item.location_id,
            container_photo=item.item_photo,
        )
        db.add(box)
        db.flush()

        migrated_photo_paths: set[str] = set()
        if item.item_photo:
            stem = Path(item.item_photo).stem
            thumb_rel = f"/uploads/thumbnails/{stem}_thumb.webp"
            db.add(
                LocationPhoto(
                    location_id=box.id,
                    photo_path=item.item_photo,
                    thumbnail_path=thumb_rel if item.item_photo.startswith("/uploads/originals/") else None,
                    photo_type="container",
                )
            )
            migrated_photo_paths.add(item.item_photo)

        if data.keep_item_inside:
            item.location_id = box.id
            item.last_seen_at = datetime.now(timezone.utc)
            db.add(
                AuditLog(
                    item_id=item.id,
                    location_id=box.id,
                    action="moved",
                    notes=f"Moved into box '{box_name}'",
                )
            )
        else:
            # Migrate extra image attachments onto the new box before deleting the item so photos are preserved.
            for att in list(item.attachments or []):
                if att.attachment_type == "image" and att.file_path and att.file_path not in migrated_photo_paths:
                    photo_service.register_pending_reference(db, att.file_path)
                    if not box.container_photo:
                        box.container_photo = att.file_path
                    stem = Path(att.file_path).stem
                    att_thumb_rel: Optional[str] = att.thumbnail_path or (
                        f"/uploads/thumbnails/{stem}_thumb.webp"
                        if att.file_path.startswith("/uploads/originals/")
                        else None
                    )
                    db.add(
                        LocationPhoto(
                            location_id=box.id,
                            photo_path=att.file_path,
                            thumbnail_path=att_thumb_rel,
                            photo_type="container",
                        )
                    )
                    migrated_photo_paths.add(att.file_path)
            db.delete(item)

        db.flush()
        return location_service.get_read_by_id(db, box.id)


inventory_service = InventoryService()
