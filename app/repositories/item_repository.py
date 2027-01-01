import base64
from datetime import datetime, timezone
import json
import re
from typing import Any, List, Optional, Set, Tuple
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.orm import Session, selectinload
from app.core.exceptions import BadRequestError
from app.core.logging_config import logger
from app.models.item import Item, ItemAttachment
from app.models.location import Location, LocationPhoto
from app.models.session import CaptureSessionRecord, LabelScanSessionRecord
from app.schemas.common import ItemSortOrder


_FTS_TOKEN_CLEAN_RE = re.compile(r"[^\w\-_.]+")
_PG_TSQUERY_CLEAN_RE = re.compile(r"[^\w]+")


def escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def build_sqlite_fts_query(tokens: List[str]) -> Optional[str]:
    """Build a safe FTS5 prefix OR query from user tokens (zero syntax injection)."""
    parts: List[str] = []
    seen: Set[str] = set()
    for raw in tokens:
        cleaned = _FTS_TOKEN_CLEAN_RE.sub("", raw.lower()).strip("-_.")
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        parts.append(f'"{cleaned}"*')
    return " OR ".join(parts) if parts else None


def build_pg_tsquery(tokens: List[str]) -> Optional[str]:
    """Build a safe PostgreSQL to_tsquery('simple', ...) query.

    Splits compound tokens on punctuation (e.g. 'USB-C', '2.2k') and groups their
    parts with '&' so single-character suffixes do not flood results via OR.
    """
    groups: List[str] = []
    seen_groups: Set[str] = set()
    for raw in tokens:
        pieces: List[str] = []
        for piece in _PG_TSQUERY_CLEAN_RE.split(raw.lower()):
            if piece and piece not in pieces:
                pieces.append(piece)
        if not pieces:
            continue
        expr = f"{pieces[0]}:*" if len(pieces) == 1 else "(" + " & ".join(f"{p}:*" for p in pieces) + ")"
        if expr not in seen_groups:
            seen_groups.add(expr)
            groups.append(expr)
    return " | ".join(groups) if groups else None


_PG_TSV_SQL = (
    "to_tsvector('simple', "
    "coalesce(items.name, '') || ' ' || "
    "coalesce(items.serial_or_part_number, '') || ' ' || "
    "coalesce(items.category, '') || ' ' || "
    "coalesce(items.tags, '') || ' ' || "
    "coalesce(items.placement, '') || ' ' || "
    "coalesce(items.description, ''))"
)


_SORT_MAP = {
    ItemSortOrder.last_seen_desc: (Item.last_seen_at.desc(), Item.id.desc()),
    ItemSortOrder.last_seen_asc: (Item.last_seen_at.asc(), Item.id.asc()),
    ItemSortOrder.name_asc: (func.lower(Item.name).asc(), Item.id.asc()),
    ItemSortOrder.name_desc: (func.lower(Item.name).desc(), Item.id.desc()),
    ItemSortOrder.qty_desc: (func.coalesce(Item.quantity, 0).desc(), Item.id.desc()),
    ItemSortOrder.updated_desc: (Item.updated_at.desc(), Item.id.desc()),
}


def _as_utc_iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).isoformat()
    return dt.astimezone(timezone.utc).isoformat()


def encode_item_cursor(sort: ItemSortOrder, item: Item) -> str:
    if sort in (ItemSortOrder.last_seen_desc, ItemSortOrder.last_seen_asc):
        val: Any = _as_utc_iso(item.last_seen_at)
    elif sort == ItemSortOrder.updated_desc:
        val = _as_utc_iso(item.updated_at)
    elif sort in (ItemSortOrder.name_asc, ItemSortOrder.name_desc):
        val = (item.name or "").lower()
    elif sort == ItemSortOrder.qty_desc:
        val = int(item.quantity or 0)
    else:
        val = _as_utc_iso(item.last_seen_at)
    raw = json.dumps({"s": sort.value, "v": val, "id": int(item.id)}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_item_cursor(cursor: str, expected_sort: ItemSortOrder) -> Tuple[Any, int]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if not isinstance(payload, dict) or payload.get("s") != expected_sort.value:
            raise ValueError("Cursor sort mismatch")
        item_id = int(payload["id"])
        raw_val = payload["v"]
        if expected_sort in (
            ItemSortOrder.last_seen_desc,
            ItemSortOrder.last_seen_asc,
            ItemSortOrder.updated_desc,
        ):
            dt = datetime.fromisoformat(str(raw_val))
            val: Any = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
        elif expected_sort in (ItemSortOrder.name_asc, ItemSortOrder.name_desc):
            if not isinstance(raw_val, str):
                raise ValueError("Invalid string cursor value")
            val = raw_val
        elif expected_sort == ItemSortOrder.qty_desc:
            val = int(raw_val)
        else:
            raise ValueError("Unsupported sort")
        return val, item_id
    except Exception as exc:
        raise BadRequestError("Invalid pagination cursor.") from exc


def _apply_item_filters(
    stmt: Any,
    category: Optional[str] = None,
    location_id: Optional[int] = None,
    location_ids: Optional[Set[int]] = None,
    status: Optional[str] = None,
) -> Any:
    if category:
        stmt = stmt.where(func.lower(Item.category) == category.strip().lower())
    if location_ids is not None:
        if location_ids:
            stmt = stmt.where(Item.location_id.in_(location_ids))
        else:
            stmt = stmt.where(Item.id == -1)
    elif location_id is not None:
        stmt = stmt.where(Item.location_id == location_id)
    if status:
        stmt = stmt.where(Item.status == status)
    return stmt


def _build_like_search_clause(tokens: List[str], descendant_location_ids: Set[int]) -> Any:
    item_clauses = []
    for tok in tokens:
        pat = f"%{escape_like(tok)}%"
        item_clauses.append(
            or_(
                Item.name.ilike(pat, escape="\\"),
                Item.description.ilike(pat, escape="\\"),
                Item.category.ilike(pat, escape="\\"),
                Item.tags.ilike(pat, escape="\\"),
                Item.serial_or_part_number.ilike(pat, escape="\\"),
                Item.placement.ilike(pat, escape="\\"),
            )
        )
    final_filter = or_(*item_clauses)
    if descendant_location_ids:
        final_filter = or_(final_filter, Item.location_id.in_(descendant_location_ids))
    return final_filter


class ItemRepository:
    @staticmethod
    def get_by_id(
        db: Session,
        item_id: int,
        include_audits: bool = False,
        include_deleted: bool = False,
    ) -> Optional[Item]:
        stmt = select(Item).where(Item.id == item_id)
        if not include_deleted:
            stmt = stmt.where(Item.deleted_at.is_(None))
        if include_audits:
            stmt = stmt.options(selectinload(Item.audit_logs), selectinload(Item.attachments))
        return db.execute(stmt).scalar_one_or_none()

    @staticmethod
    def list_trash(db: Session, limit: int = 100) -> List[Item]:
        stmt = (
            select(Item)
            .where(Item.deleted_at.is_not(None))
            .order_by(Item.deleted_at.desc(), Item.id.desc())
            .limit(limit)
        )
        return list(db.execute(stmt).scalars().all())

    @staticmethod
    def count_trash(db: Session) -> int:
        return int(
            db.execute(select(func.count(Item.id)).where(Item.deleted_at.is_not(None))).scalar() or 0
        )

    @staticmethod
    def list_filtered(
        db: Session,
        category: Optional[str] = None,
        location_id: Optional[int] = None,
        status: Optional[str] = None,
        sort: ItemSortOrder = ItemSortOrder.last_seen_desc,
        limit: int = 100,
        offset: int = 0,
    ) -> List[Item]:
        stmt = _apply_item_filters(
            select(Item).where(Item.deleted_at.is_(None)),
            category=category,
            location_id=location_id,
            status=status,
        )
        order_clauses = _SORT_MAP.get(sort, (Item.last_seen_at.desc(), Item.id.desc()))
        stmt = stmt.order_by(*order_clauses).offset(max(0, offset)).limit(limit)
        return list(db.execute(stmt).scalars().all())

    @staticmethod
    def summarize_inventory(db: Session) -> Tuple[int, List[Tuple[str, int]]]:
        total = int(
            db.execute(select(func.count(Item.id)).where(Item.deleted_at.is_(None))).scalar() or 0
        )
        cat_rows = db.execute(
            select(Item.category, func.count(Item.id))
            .where(Item.deleted_at.is_(None), Item.category.is_not(None), Item.category != "")
            .group_by(Item.category)
            .order_by(func.lower(Item.category).asc())
        ).all()
        categories = [(str(name), int(cnt)) for name, cnt in cat_rows if name]
        return total, categories

    @staticmethod
    def _lookup_indexed_ids(db: Session, tokens: List[str], limit: int = 2500) -> Tuple[List[int], bool]:
        """Query SQLite FTS5 or PostgreSQL GIN tsvector inside a savepoint.

        Returns (matched_ids_in_rank_order, index_available).
        """
        dialect = db.get_bind().dialect.name
        matched_ids: List[int] = []
        seen_ids: Set[int] = set()
        if dialect == "sqlite":
            fts_q = build_sqlite_fts_query(tokens)
            if not fts_q:
                return [], True
            try:
                with db.begin_nested():
                    fts_rows = db.execute(
                        text(
                            "SELECT rowid FROM items_fts WHERE items_fts MATCH :q "
                            "ORDER BY bm25(items_fts, 10.0, 2.0, 4.0, 4.0, 8.0, 3.5) LIMIT :lim"
                        ),
                        {"q": fts_q, "lim": limit},
                    ).scalars().all()
                for rid in fts_rows:
                    iid = int(rid)
                    if iid not in seen_ids:
                        seen_ids.add(iid)
                        matched_ids.append(iid)
                return matched_ids, True
            except Exception as exc:
                logger.warning("SQLite FTS5 search failed; falling back to ILIKE: %s", exc)
                return [], False
        if dialect == "postgresql":
            pg_q = build_pg_tsquery(tokens)
            if not pg_q:
                return [], True
            try:
                with db.begin_nested():
                    pg_rows = db.execute(
                        text(
                            f"SELECT items.id FROM items "  # noqa: S608
                            f"WHERE items.deleted_at IS NULL AND {_PG_TSV_SQL} @@ to_tsquery('simple', :q) "
                            f"ORDER BY ts_rank_cd({_PG_TSV_SQL}, to_tsquery('simple', :q)) DESC, "
                            "items.last_seen_at DESC, items.id DESC LIMIT :lim"
                        ),
                        {"q": pg_q, "lim": limit},
                    ).scalars().all()
                for rid in pg_rows:
                    iid = int(rid)
                    if iid not in seen_ids:
                        seen_ids.add(iid)
                        matched_ids.append(iid)
                return matched_ids, True
            except Exception as exc:
                logger.warning("PostgreSQL tsvector search failed; falling back to ILIKE: %s", exc)
                return [], False
        return [], False

    @classmethod
    def list_page(
        cls,
        db: Session,
        category: Optional[str] = None,
        location_id: Optional[int] = None,
        location_ids: Optional[Set[int]] = None,
        status: Optional[str] = None,
        sort: ItemSortOrder = ItemSortOrder.last_seen_desc,
        limit: int = 100,
        cursor: Optional[str] = None,
        search_tokens: Optional[List[str]] = None,
        search_descendant_ids: Optional[Set[int]] = None,
        include_total: bool = True,
    ) -> Tuple[List[Item], Optional[int], Optional[str], bool]:
        search_clause: Any = None
        if search_tokens:
            desc_ids = search_descendant_ids or set()
            dialect = db.get_bind().dialect.name
            clauses: List[Any] = []
            unmatched_tokens: List[str] = []
            indexed_ok = False

            if dialect == "sqlite":
                fts_q = build_sqlite_fts_query(search_tokens)
                if fts_q:
                    try:
                        with db.begin_nested():
                            db.execute(text("SELECT 1 FROM items_fts WHERE items_fts MATCH :q LIMIT 1"), {"q": fts_q}).first()
                            # Identify individual tokens with 0 FTS hits (e.g. mid-token "4056" in "charger 4056").
                            for tok in search_tokens:
                                tq = build_sqlite_fts_query([tok])
                                if tq:
                                    hit = db.execute(
                                        text("SELECT 1 FROM items_fts WHERE items_fts MATCH :q LIMIT 1"),
                                        {"q": tq},
                                    ).first()
                                    if hit is None:
                                        unmatched_tokens.append(tok)
                        indexed_ok = True
                        clauses.append(
                            Item.id.in_(
                                text("SELECT rowid FROM items_fts WHERE items_fts MATCH :wims_fts_q").bindparams(
                                    wims_fts_q=fts_q
                                )
                            )
                        )
                    except Exception as exc:
                        logger.warning("SQLite FTS5 list_page failed; falling back to ILIKE: %s", exc)
                        indexed_ok = False
            elif dialect == "postgresql":
                pg_q = build_pg_tsquery(search_tokens)
                if pg_q:
                    try:
                        with db.begin_nested():
                            db.execute(
                                text(f"SELECT 1 FROM items WHERE items.deleted_at IS NULL AND {_PG_TSV_SQL} @@ to_tsquery('simple', :q) LIMIT 1"),  # noqa: S608
                                {"q": pg_q},
                            ).first()
                            for tok in search_tokens:
                                tq = build_pg_tsquery([tok])
                                if tq:
                                    hit = db.execute(
                                        text(f"SELECT 1 FROM items WHERE items.deleted_at IS NULL AND {_PG_TSV_SQL} @@ to_tsquery('simple', :q) LIMIT 1"),  # noqa: S608
                                        {"q": tq},
                                    ).first()
                                    if hit is None:
                                        unmatched_tokens.append(tok)
                        indexed_ok = True
                        clauses.append(
                            text(f"{_PG_TSV_SQL} @@ to_tsquery('simple', :wims_pg_q)").bindparams(  # noqa: S608
                                wims_pg_q=pg_q
                            )
                        )
                    except Exception as exc:
                        logger.warning("PostgreSQL tsvector list_page failed; falling back to ILIKE: %s", exc)
                        indexed_ok = False

            if not indexed_ok:
                search_clause = _build_like_search_clause(search_tokens, desc_ids)
            else:
                if unmatched_tokens:
                    clauses.append(_build_like_search_clause(unmatched_tokens, set()))
                if desc_ids:
                    clauses.append(Item.location_id.in_(desc_ids))
                search_clause = or_(*clauses) if len(clauses) > 1 else clauses[0]

        total: Optional[int] = None
        if include_total:
            count_stmt = _apply_item_filters(
                select(func.count(Item.id)).where(Item.deleted_at.is_(None)),
                category=category,
                location_id=location_id,
                location_ids=location_ids,
                status=status,
            )
            if search_clause is not None:
                count_stmt = count_stmt.where(search_clause)
            total = int(db.execute(count_stmt).scalar() or 0)

        stmt = _apply_item_filters(
            select(Item).where(Item.deleted_at.is_(None)),
            category=category,
            location_id=location_id,
            location_ids=location_ids,
            status=status,
        )
        if search_clause is not None:
            stmt = stmt.where(search_clause)
        if cursor:
            val, cid = decode_item_cursor(cursor, sort)
            if isinstance(val, datetime) and db.get_bind().dialect.name == "sqlite":
                val = val.astimezone(timezone.utc).replace(tzinfo=None)

            if sort == ItemSortOrder.last_seen_desc:
                stmt = stmt.where(or_(Item.last_seen_at < val, and_(Item.last_seen_at == val, Item.id < cid)))
            elif sort == ItemSortOrder.last_seen_asc:
                stmt = stmt.where(or_(Item.last_seen_at > val, and_(Item.last_seen_at == val, Item.id > cid)))
            elif sort == ItemSortOrder.updated_desc:
                stmt = stmt.where(or_(Item.updated_at < val, and_(Item.updated_at == val, Item.id < cid)))
            elif sort == ItemSortOrder.name_asc:
                lname = func.lower(Item.name)
                stmt = stmt.where(or_(lname > val, and_(lname == val, Item.id > cid)))
            elif sort == ItemSortOrder.name_desc:
                lname = func.lower(Item.name)
                stmt = stmt.where(or_(lname < val, and_(lname == val, Item.id < cid)))
            elif sort == ItemSortOrder.qty_desc:
                qty_expr = func.coalesce(Item.quantity, 0)
                stmt = stmt.where(or_(qty_expr < val, and_(qty_expr == val, Item.id < cid)))

        order_clauses = _SORT_MAP.get(sort, (Item.last_seen_at.desc(), Item.id.desc()))
        rows = list(db.execute(stmt.order_by(*order_clauses).limit(limit + 1)).scalars().all())
        has_more = len(rows) > limit
        page_rows = rows[:limit]
        next_cursor = encode_item_cursor(sort, page_rows[-1]) if (has_more and page_rows) else None
        return page_rows, total, next_cursor, has_more

    @staticmethod
    def list_by_location(db: Session, location_id: int) -> List[Item]:
        stmt = (
            select(Item)
            .where(Item.location_id == location_id, Item.deleted_at.is_(None))
            .order_by(Item.last_seen_at.desc(), Item.id.desc())
        )
        return list(db.execute(stmt).scalars().all())

    @staticmethod
    def list_recent(db: Session, limit: int = 100) -> List[Item]:
        stmt = (
            select(Item)
            .where(Item.deleted_at.is_(None))
            .order_by(Item.updated_at.desc(), Item.id.desc())
            .limit(limit)
        )
        return list(db.execute(stmt).scalars().all())

    @classmethod
    def search_items(
        cls,
        db: Session,
        tokens: List[str],
        descendant_location_ids: Set[int],
        limit: int = 100,
    ) -> List[Item]:
        if not tokens:
            return []
        matched_ids, indexed_ok = cls._lookup_indexed_ids(db, tokens, limit=limit)
        seen_ids: Set[int] = set(matched_ids)

        if matched_ids:
            id_stmt = select(Item).where(Item.id.in_(matched_ids), Item.deleted_at.is_(None))
            fetched = list(db.execute(id_stmt).scalars().all())
            by_id = {it.id: it for it in fetched}
            # Preserve index rank order (SQLite FTS5 BM25 / PostgreSQL ts_rank_cd).
            results = [by_id[iid] for iid in matched_ids if iid in by_id]
        else:
            results = []

        # Include location matches even when indexed hits saturated `limit`,
        # and run substring fallback when indexed hits have room (e.g. "4056" -> "TP4056").
        if not indexed_ok:
            like_filter = and_(Item.deleted_at.is_(None), _build_like_search_clause(tokens, descendant_location_ids))
            like_stmt = (
                select(Item)
                .where(like_filter)
                .order_by(Item.last_seen_at.desc(), Item.id.desc())
                .limit(limit)
            )
            results = list(db.execute(like_stmt).scalars().all())
        else:
            if descendant_location_ids:
                loc_filter: Any = and_(Item.deleted_at.is_(None), Item.location_id.in_(descendant_location_ids))
                if seen_ids:
                    loc_filter = and_(loc_filter, Item.id.not_in(seen_ids))
                loc_stmt = (
                    select(Item)
                    .where(loc_filter)
                    .order_by(Item.last_seen_at.desc(), Item.id.desc())
                    .limit(limit)
                )
                for loc_item in db.execute(loc_stmt).scalars().all():
                    if loc_item.id not in seen_ids:
                        seen_ids.add(loc_item.id)
                        results.append(loc_item)

            if len(results) < limit:
                remaining = max(0, limit - len(results))
                like_filter = and_(Item.deleted_at.is_(None), _build_like_search_clause(tokens, set()))
                if seen_ids:
                    like_filter = and_(like_filter, Item.id.not_in(seen_ids))
                like_stmt = (
                    select(Item)
                    .where(like_filter)
                    .order_by(Item.last_seen_at.desc(), Item.id.desc())
                    .limit(remaining)
                )
                results.extend(db.execute(like_stmt).scalars().all())

        return results[:limit]

    @staticmethod
    def _add_upload_ref(target: Set[str], value: Any) -> None:
        if isinstance(value, str) and value.startswith("/uploads/"):
            target.add(value)

    @classmethod
    def collect_active_session_photo_urls(cls, db: Session) -> Set[str]:
        now = datetime.now(timezone.utc)
        now_db = now.replace(tzinfo=None) if db.get_bind().dialect.name == "sqlite" else now
        refs: Set[str] = set()

        cap_rows = db.execute(
            select(CaptureSessionRecord.photos_json).where(CaptureSessionRecord.expires_at >= now_db)
        ).scalars()
        for raw_json in cap_rows:
            try:
                items = json.loads(raw_json or "[]")
            except (ValueError, TypeError):
                continue
            if not isinstance(items, list):
                continue
            for entry in items:
                if isinstance(entry, dict):
                    cls._add_upload_ref(refs, entry.get("original_path"))
                    cls._add_upload_ref(refs, entry.get("thumbnail_path"))

        label_rows = db.execute(
            select(
                LabelScanSessionRecord.overview_photo_path,
                LabelScanSessionRecord.closeup_photos_json,
                LabelScanSessionRecord.results_json,
            ).where(
                LabelScanSessionRecord.status != "completed",
                LabelScanSessionRecord.expires_at >= now_db,
            )
        ).all()
        for overview_path, closeups_raw, results_raw in label_rows:
            cls._add_upload_ref(refs, overview_path)
            for raw_json, key in ((closeups_raw, "original_path"), (closeups_raw, "thumbnail_path"), (results_raw, "crop_photo_path")):
                try:
                    items = json.loads(raw_json or "[]")
                except (ValueError, TypeError):
                    continue
                if not isinstance(items, list):
                    continue
                for entry in items:
                    if isinstance(entry, dict):
                        cls._add_upload_ref(refs, entry.get(key))

        return refs

    @classmethod
    def collect_all_referenced_upload_urls(cls, db: Session) -> Set[str]:
        refs: Set[str] = set()
        for val in db.execute(select(Item.item_photo).where(Item.item_photo.isnot(None))).scalars():
            cls._add_upload_ref(refs, val)
        for c_photo, ctx_photo in db.execute(
            select(Location.container_photo, Location.context_photo).where(
                or_(Location.container_photo.isnot(None), Location.context_photo.isnot(None))
            )
        ).all():
            cls._add_upload_ref(refs, c_photo)
            cls._add_upload_ref(refs, ctx_photo)
        for p_path, t_path in db.execute(select(LocationPhoto.photo_path, LocationPhoto.thumbnail_path)).all():
            cls._add_upload_ref(refs, p_path)
            cls._add_upload_ref(refs, t_path)
        for f_path, t_path in db.execute(select(ItemAttachment.file_path, ItemAttachment.thumbnail_path)).all():
            cls._add_upload_ref(refs, f_path)
            cls._add_upload_ref(refs, t_path)
        refs.update(cls.collect_active_session_photo_urls(db))
        return refs

    @classmethod
    def count_photo_references(cls, db: Session, photo_url: str) -> int:
        if not photo_url:
            return 0
        item_refs = db.execute(
            select(func.count(Item.id)).where(Item.item_photo == photo_url)
        ).scalar() or 0
        loc_refs = db.execute(
            select(func.count(Location.id)).where(
                or_(Location.container_photo == photo_url, Location.context_photo == photo_url)
            )
        ).scalar() or 0
        loc_photo_refs = db.execute(
            select(func.count(LocationPhoto.id)).where(
                or_(LocationPhoto.photo_path == photo_url, LocationPhoto.thumbnail_path == photo_url)
            )
        ).scalar() or 0
        att_refs = db.execute(
            select(func.count(ItemAttachment.id)).where(
                or_(ItemAttachment.file_path == photo_url, ItemAttachment.thumbnail_path == photo_url)
            )
        ).scalar() or 0
        total = int(item_refs) + int(loc_refs) + int(loc_photo_refs) + int(att_refs)
        if total == 0 and photo_url in cls.collect_active_session_photo_urls(db):
            return 1
        return total


item_repository = ItemRepository()

