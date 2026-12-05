"""Schemas for trip quotes and delivery proof (Phase 11)."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator

from app.core.delivery import PROOF_NOTE_MAX_LENGTH, PROOF_ALLOWED_MIME, QuoteStatus

Money = Annotated[
    Decimal, PlainSerializer(lambda v: format(v.quantize(Decimal("0.01")), "f"), return_type=str)
]


class QuoteCreate(BaseModel):
    """The assigned transporter's fixed trip quote in INR."""

    amount: Decimal = Field(gt=0, le=Decimal("10000000"), examples=[350])
    note: str | None = Field(default=None, max_length=240)

    @field_validator("amount")
    @classmethod
    def two_places(cls, value: Decimal) -> Decimal:
        if value.as_tuple().exponent < -2:  # type: ignore[operator]
            raise ValueError("amount supports at most 2 decimal places (paise)")
        return value

    @field_validator("note")
    @classmethod
    def strip_note(cls, value: str | None) -> str | None:
        return (value or "").strip() or None


class QuoteRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    order_id: int
    shipment_id: int
    transporter_id: int
    amount: Money
    note: str | None
    status: QuoteStatus
    quoted_at: datetime
    decided_by: int | None
    decided_at: datetime | None


class QuotePage(BaseModel):
    items: list[QuoteRead]
    # The open quote (what the farmer still has to decide), or None.
    open_quote: QuoteRead | None = None


class ProofUploadRequest(BaseModel):
    """Ask for a signed upload URL before marking the shipment delivered."""

    mime_type: str = Field(examples=[PROOF_ALLOWED_MIME[0]])


class ProofUploadTicket(BaseModel):
    upload_url: str
    storage_path: str
    expires_in: int
    max_bytes: int
    mime_type: str


class ProofRead(BaseModel):
    proof_kind: str
    note: str | None
    has_photo: bool
    mime_type: str | None = None
    size_bytes: int | None = None
    added_by: int
    created_at: datetime
    # Short-lived signed URL, only for the parties on the order.
    photo_url: str | None = None
    photo_expires_in: int | None = None


class ProofNote(BaseModel):
    """A note-only proof, attached at the delivered transition."""

    note: str = Field(min_length=1, max_length=PROOF_NOTE_MAX_LENGTH)

    @field_validator("note")
    @classmethod
    def strip(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("note must not be blank")
        return text


__all__ = [
    "ProofNote",
    "ProofRead",
    "ProofUploadRequest",
    "ProofUploadTicket",
    "QuoteCreate",
    "QuotePage",
    "QuoteRead",
]
