from datetime import datetime
from typing import TYPE_CHECKING, Any, List, Optional
from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.core.database import Base, UTCDateTimeType, utc_now

if TYPE_CHECKING:
    from app.models.item import Item


class Location(Base):
    __tablename__ = "locations"
    __table_args__ = (
        CheckConstraint("length(trim(name)) > 0", name="ck_locations_name_nonblank"),
        CheckConstraint("(grid_row IS NULL) = (grid_col IS NULL)", name="ck_locations_grid_pair"),
        CheckConstraint("grid_rows IS NULL OR grid_rows >= 1", name="ck_locations_grid_rows_pos"),
        CheckConstraint("grid_cols IS NULL OR grid_cols >= 1", name="ck_locations_grid_cols_pos"),
        CheckConstraint("grid_row IS NULL OR grid_row >= 1", name="ck_locations_grid_row_pos"),
        CheckConstraint("grid_col IS NULL OR grid_col >= 1", name="ck_locations_grid_col_pos"),
        CheckConstraint("grid_row_span IS NULL OR grid_row_span >= 1", name="ck_locations_grid_row_span_pos"),
        CheckConstraint("grid_col_span IS NULL OR grid_col_span >= 1", name="ck_locations_grid_col_span_pos"),
        CheckConstraint("parent_id IS NULL OR parent_id != id", name="ck_locations_no_self_parent"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    label: Mapped[Optional[str]] = mapped_column(String(40), nullable=True, index=True)
    placement: Mapped[Optional[str]] = mapped_column(String(200), nullable=True, index=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    location_type: Mapped[str] = mapped_column(String(50), nullable=False, default="room", index=True)
    parent_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("locations.id", ondelete="CASCADE"), nullable=True, index=True
    )

    container_photo: Mapped[Optional[str]] = mapped_column(String(300), nullable=True, index=True)
    context_photo: Mapped[Optional[str]] = mapped_column(String(300), nullable=True, index=True)

    grid_rows: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    grid_cols: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    grid_config: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    grid_row: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    grid_col: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    grid_row_span: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    grid_col_span: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    created_at: Mapped[datetime] = mapped_column(UTCDateTimeType(), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTimeType(), default=utc_now, onupdate=utc_now, nullable=False
    )

    parent: Mapped[Optional["Location"]] = relationship(
        "Location", remote_side=[id], back_populates="children"
    )
    children: Mapped[List["Location"]] = relationship(
        "Location", back_populates="parent", cascade="all, delete-orphan"
    )
    items: Mapped[List["Item"]] = relationship("Item", back_populates="location")
    photos: Mapped[List["LocationPhoto"]] = relationship(
        "LocationPhoto",
        back_populates="location",
        cascade="all, delete-orphan",
        order_by="LocationPhoto.created_at.desc(), LocationPhoto.id.desc()",
    )

    def get_breadcrumbs(self) -> List[dict[str, Any]]:
        crumbs: List[dict[str, Any]] = []
        curr: Optional[Location] = self
        visited: set[int] = set()
        while curr and curr.id not in visited:
            visited.add(curr.id)
            crumbs.insert(
                0,
                {
                    "id": curr.id,
                    "name": curr.name,
                    "label": curr.label,
                    "placement": curr.placement,
                    "location_type": curr.location_type,
                },
            )
            curr = curr.parent
        return crumbs

    @property
    def full_path(self) -> str:
        return " > ".join(c["name"] for c in self.get_breadcrumbs())


class LocationPhoto(Base):
    __tablename__ = "location_photos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    location_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("locations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    photo_path: Mapped[str] = mapped_column(String(300), nullable=False, index=True)
    thumbnail_path: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    caption: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    photo_type: Mapped[str] = mapped_column(String(32), nullable=False, default="container")
    created_at: Mapped[datetime] = mapped_column(UTCDateTimeType(), default=utc_now, nullable=False)

    location: Mapped["Location"] = relationship("Location", back_populates="photos")
