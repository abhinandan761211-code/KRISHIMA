"""Pydantic schemas for in-app notifications (Phase 7A)."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class NotificationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    order_id: int | None
    shipment_id: int | None
    product_id: int | None
    payload: dict[str, Any] | None
    read_at: datetime | None
    created_at: datetime


class NotificationPage(BaseModel):
    items: list[NotificationRead]
    total: int
    unread: int
    limit: int
    offset: int


class UnreadCount(BaseModel):
    unread: int


class MarkReadResult(BaseModel):
    """Outcome of marking one notification read. Repeating it changes nothing."""

    id: int
    read_at: datetime | None


class MarkAllReadResult(BaseModel):
    marked: int
