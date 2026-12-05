"""Schemas for saved suppliers."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class SavedSupplierCreate(BaseModel):
    supplier_id: int = Field(gt=0, description="The farmer account to save")


class SavedSupplierRead(BaseModel):
    """A saved farmer, with the data the marketplace already exposes."""

    model_config = ConfigDict(from_attributes=True)

    farmer_id: int
    farmer_name: str
    # Live count of listings visible in the marketplace (status = 'active').
    active_listing_count: int
    saved_at: datetime


class SavedSupplierDeleteResult(BaseModel):
    supplier_id: int
    removed: bool
