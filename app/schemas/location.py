from typing import List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.schemas.common import LocationType, UTCDateTime, validate_name, validate_safe_photo_ref

LocationPhotoType = Literal["container", "context"]


class Breadcrumb(BaseModel):
    id: int
    name: str
    label: Optional[str] = None
    placement: Optional[str] = None
    location_type: str


class AutoGenerateChildren(BaseModel):
    prefix: str = Field(default="Drawer", min_length=1, max_length=60)
    start: int = Field(default=1, ge=0, le=500)
    end: int = Field(default=5, ge=0, le=500)
    child_type: LocationType = Field(default=LocationType.bin)


class LocationBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    label: Optional[str] = Field(default=None, max_length=40)
    placement: Optional[str] = Field(default=None, max_length=200)
    description: Optional[str] = Field(default=None, max_length=2000)
    location_type: LocationType = Field(default=LocationType.room)
    parent_id: Optional[int] = Field(default=None, ge=1)
    container_photo: Optional[str] = Field(default=None, max_length=300)
    context_photo: Optional[str] = Field(default=None, max_length=300)
    grid_rows: Optional[int] = Field(default=None, ge=1, le=26)
    grid_cols: Optional[int] = Field(default=None, ge=1, le=26)
    grid_config: Optional[str] = Field(default=None, max_length=4000)
    grid_row: Optional[int] = Field(default=None, ge=1, le=26)
    grid_col: Optional[int] = Field(default=None, ge=1, le=26)
    grid_row_span: Optional[int] = Field(default=None, ge=1, le=26)
    grid_col_span: Optional[int] = Field(default=None, ge=1, le=26)

    @field_validator("name")
    @classmethod
    def check_name(cls, v: Optional[str]) -> Optional[str]:
        return validate_name(v)

    @field_validator("container_photo", "context_photo")
    @classmethod
    def check_photo_paths(cls, v: Optional[str]) -> Optional[str]:
        return validate_safe_photo_ref(v)

    @model_validator(mode="after")
    def reject_explicit_nulls(self) -> "LocationUpdate":
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("name cannot be null.")
        if "location_type" in self.model_fields_set and self.location_type is None:
            raise ValueError("location_type cannot be null.")
        return self


class LocationCreate(LocationBase):
    auto_generate_children: Optional[AutoGenerateChildren] = None


class LocationUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    label: Optional[str] = Field(default=None, max_length=40)
    placement: Optional[str] = Field(default=None, max_length=200)
    description: Optional[str] = Field(default=None, max_length=2000)
    location_type: Optional[LocationType] = None
    parent_id: Optional[int] = Field(default=None, ge=1)
    container_photo: Optional[str] = Field(default=None, max_length=300)
    context_photo: Optional[str] = Field(default=None, max_length=300)
    grid_rows: Optional[int] = Field(default=None, ge=1, le=26)
    grid_cols: Optional[int] = Field(default=None, ge=1, le=26)
    grid_config: Optional[str] = Field(default=None, max_length=4000)
    grid_row: Optional[int] = Field(default=None, ge=1, le=26)
    grid_col: Optional[int] = Field(default=None, ge=1, le=26)
    grid_row_span: Optional[int] = Field(default=None, ge=1, le=26)
    grid_col_span: Optional[int] = Field(default=None, ge=1, le=26)

    @field_validator("name")
    @classmethod
    def check_name(cls, v: Optional[str]) -> Optional[str]:
        return validate_name(v)

    @field_validator("container_photo", "context_photo")
    @classmethod
    def check_photo_paths(cls, v: Optional[str]) -> Optional[str]:
        return validate_safe_photo_ref(v)

    @model_validator(mode="after")
    def reject_explicit_nulls(self) -> "LocationUpdate":
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("name cannot be null.")
        if "location_type" in self.model_fields_set and self.location_type is None:
            raise ValueError("location_type cannot be null.")
        return self


class LocationPhotoRead(BaseModel):
    id: int
    location_id: int
    photo_path: str
    thumbnail_path: Optional[str] = None
    caption: Optional[str] = None
    photo_type: str = "container"
    created_at: UTCDateTime

    model_config = ConfigDict(from_attributes=True)


class LocationPhotoAttach(BaseModel):
    photo_path: str = Field(..., min_length=1, max_length=300)
    thumbnail_path: Optional[str] = Field(default=None, max_length=300)
    caption: Optional[str] = Field(default=None, max_length=200)
    photo_type: LocationPhotoType = "container"

    @field_validator("photo_path", "thumbnail_path")
    @classmethod
    def check_photo_paths(cls, v: Optional[str]) -> Optional[str]:
        return validate_safe_photo_ref(v)


class LocationRead(BaseModel):
    id: int
    name: str
    label: Optional[str] = None
    placement: Optional[str] = None
    description: Optional[str] = None
    location_type: str
    parent_id: Optional[int] = None
    container_photo: Optional[str] = None
    context_photo: Optional[str] = None
    photos: List[LocationPhotoRead] = Field(default_factory=list)
    grid_rows: Optional[int] = None
    grid_cols: Optional[int] = None
    grid_config: Optional[str] = None
    grid_row: Optional[int] = None
    grid_col: Optional[int] = None
    grid_row_span: Optional[int] = None
    grid_col_span: Optional[int] = None
    full_path: str
    breadcrumbs: List[Breadcrumb] = Field(default_factory=list)
    item_count: int = 0
    total_item_count: int = 0
    child_count: int = 0
    created_at: UTCDateTime
    updated_at: UTCDateTime

    model_config = ConfigDict(from_attributes=True)


class GridSlotEnsureRequest(BaseModel):
    grid_row: int = Field(..., ge=1, le=26)
    grid_col: int = Field(..., ge=1, le=26)
    grid_row_span: int = Field(default=1, ge=1, le=26)
    grid_col_span: int = Field(default=1, ge=1, le=26)
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    location_type: Optional[LocationType] = None


class GridSlotSpec(BaseModel):
    id: Optional[int] = Field(default=None, ge=1)
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    location_type: LocationType = Field(default=LocationType.drawer)
    grid_row: int = Field(..., ge=1, le=26)
    grid_col: int = Field(..., ge=1, le=26)
    grid_row_span: int = Field(default=1, ge=1, le=26)
    grid_col_span: int = Field(default=1, ge=1, le=26)
    merge_from_ids: List[int] = Field(default_factory=list, max_length=676)


class LocationGridSave(BaseModel):
    grid_rows: int = Field(..., ge=1, le=26)
    grid_cols: int = Field(..., ge=1, le=26)
    grid_config: Optional[str] = Field(default=None, max_length=4000)
    slots: List[GridSlotSpec] = Field(default_factory=list, max_length=676)


class GridSlotMoveRequest(BaseModel):
    source_id: int = Field(..., ge=1)
    target_id: Optional[int] = Field(default=None, ge=1)
    target_row: Optional[int] = Field(default=None, ge=1, le=26)
    target_col: Optional[int] = Field(default=None, ge=1, le=26)


class LocationTree(LocationRead):
    children: List["LocationTree"] = Field(default_factory=list)


LocationTree.model_rebuild()
