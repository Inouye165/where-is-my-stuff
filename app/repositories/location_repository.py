from typing import Dict, Iterable, List, Optional, Set
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session
from app.models.item import Item
from app.models.location import Location
from app.repositories.item_repository import escape_like


class LocationRepository:
    @staticmethod
    def get_by_id(db: Session, location_id: int) -> Optional[Location]:
        stmt = select(Location).where(Location.id == location_id)
        return db.execute(stmt).scalar_one_or_none()

    @staticmethod
    def list_all_ordered(db: Session) -> List[Location]:
        stmt = select(Location).order_by(Location.id.asc())
        return list(db.execute(stmt).scalars().all())

    @staticmethod
    def list_by_ids(db: Session, ids: Iterable[int]) -> List[Location]:
        id_list = [int(i) for i in set(ids)]
        if not id_list:
            return []
        stmt = select(Location).where(Location.id.in_(id_list)).order_by(Location.id.asc())
        return list(db.execute(stmt).scalars().all())

    @staticmethod
    def get_direct_item_counts(db: Session) -> Dict[int, int]:
        stmt = (
            select(Item.location_id, func.count(Item.id))
            .where(Item.location_id.is_not(None), Item.deleted_at.is_(None))
            .group_by(Item.location_id)
        )
        return {int(loc_id): int(cnt) for loc_id, cnt in db.execute(stmt).all() if loc_id is not None}

    @staticmethod
    def get_direct_item_counts_for(db: Session, location_ids: Iterable[int]) -> Dict[int, int]:
        id_list = [int(i) for i in set(location_ids)]
        if not id_list:
            return {}
        stmt = (
            select(Item.location_id, func.count(Item.id))
            .where(Item.location_id.in_(id_list), Item.deleted_at.is_(None))
            .group_by(Item.location_id)
        )
        return {int(loc_id): int(cnt) for loc_id, cnt in db.execute(stmt).all() if loc_id is not None}

    @staticmethod
    def get_ancestor_ids(db: Session, seed_ids: Iterable[int]) -> Set[int]:
        seeds = [int(i) for i in set(seed_ids)]
        if not seeds:
            return set()

        base_cte = (
            select(Location.id, Location.parent_id)
            .where(Location.id.in_(seeds))
            .cte(name="location_ancestors", recursive=True)
        )
        recursive_part = select(Location.id, Location.parent_id).join(
            base_cte, Location.id == base_cte.c.parent_id
        )
        cte = base_cte.union(recursive_part)
        rows = db.execute(select(cte.c.id)).scalars().all()
        return {int(r) for r in rows}

    @staticmethod
    def get_descendant_ids(db: Session, seed_ids: Iterable[int]) -> Set[int]:
        seeds = [int(i) for i in seed_ids]
        if not seeds:
            return set()

        base_cte = (
            select(Location.id)
            .where(Location.id.in_(seeds))
            .cte(name="location_descendants", recursive=True)
        )
        recursive_part = select(Location.id).join(base_cte, Location.parent_id == base_cte.c.id)
        cte = base_cte.union(recursive_part)
        rows = db.execute(select(cte.c.id)).scalars().all()
        return {int(r) for r in rows}

    @classmethod
    def search_matching_and_descendant_ids(cls, db: Session, tokens: List[str]) -> Set[int]:
        if not tokens:
            return set()
        clauses = []
        for tok in tokens:
            pat = f"%{escape_like(tok)}%"
            clauses.append(Location.name.ilike(pat, escape="\\"))
            clauses.append(Location.label.ilike(pat, escape="\\"))
            clauses.append(Location.placement.ilike(pat, escape="\\"))

        matched = db.execute(select(Location.id).where(or_(*clauses))).scalars().all()
        if not matched:
            return set()
        return cls.get_descendant_ids(db, matched)


location_repository = LocationRepository()

