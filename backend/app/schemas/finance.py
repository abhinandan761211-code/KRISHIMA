"""Schemas for farm finance (Phase 17).

Money is ``Decimal`` in INR and serialises as a string (``"5000.00"``) so no float rounding
can creep into amounts or totals. The **totals are computed on the server** — the client
never adds money itself — and are returned alongside the filtered entries.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator

from app.core.finance import (
    NOTE_MAX_LENGTH,
    EntryKind,
    normalise_amount,
)
from app.schemas.listing import Qty

Money = Annotated[
    Decimal, PlainSerializer(lambda v: format(v.quantize(Decimal("0.01")), "f"), return_type=str)
]


class FinanceEntryWrite(BaseModel):
    """Add or edit one income/expense line. The farm is in the path, not the body."""

    entry_date: date = Field(examples=["2026-12-05"])
    kind: EntryKind
    category: str = Field(min_length=1, max_length=24, examples=["seeds"])
    amount: Decimal = Field(gt=0, examples=["5000.00"], description="INR, strictly positive")
    note: str | None = Field(default=None, max_length=NOTE_MAX_LENGTH)

    @field_validator("amount")
    @classmethod
    def valid_amount(cls, value: Decimal) -> Decimal:
        try:
            return normalise_amount(value)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("note")
    @classmethod
    def strip_note(cls, value: str | None) -> str | None:
        return " ".join((value or "").split()) or None


class FinanceEntryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    farm_id: int
    entry_date: date
    kind: EntryKind
    category: str
    amount: Money
    note: str | None
    created_at: datetime
    updated_at: datetime
    # Resolved for display so a row needs no extra lookups.
    farm_name: str | None = None
    category_label: str | None = None


class FinanceTotals(BaseModel):
    """Server-computed totals for the filtered range."""

    income: Money
    expense: Money
    net: Money
    entry_count: int


class FinancePage(BaseModel):
    items: list[FinanceEntryRead]
    totals: FinanceTotals
    # Echoed back so the UI can show exactly which range the totals cover.
    start_date: date
    end_date: date
    farm_id: int | None = None


class FinanceSummary(BaseModel):
    """One row per farm for the current month, plus the overall total."""

    farm_id: int
    farm_name: str
    income: Money
    expense: Money
    net: Money
    entry_count: int


class FinanceOverview(BaseModel):
    start_date: date
    end_date: date
    farms: list[FinanceSummary]
    totals: FinanceTotals


# --- confirmed crop payments (read-only) ------------------------------------ #


class ConfirmedPaymentRow(BaseModel):
    """One crop order whose payment the farmer confirmed."""

    order_id: int
    crop: str
    quantity_kg: Qty
    crop_amount: Money = Field(description="Agreed crop money — the revenue that counts")
    delivery_charge: Money | None = Field(
        default=None, description="Shown separately; never part of crop revenue"
    )
    confirmed_at: datetime
    method: str | None
    farm_id: int | None = Field(default=None, description="Harvest-linked farm, if any")
    farm_name: str = Field(description="Farm name, or 'No farm linked'")
    farm_linked: bool


class ConfirmedPaymentsPage(BaseModel):
    items: list[ConfirmedPaymentRow]
    # Dedicated revenue total — reported separately from recorded cash flow.
    confirmed_crop_revenue: Money
    confirmed_delivery_total: Money
    entry_count: int
    start_date: date
    end_date: date
    farm_id: int | None = None


__all__ = [
    "ConfirmedPaymentRow",
    "ConfirmedPaymentsPage",
    "FinanceEntryRead",
    "FinanceEntryWrite",
    "FinanceOverview",
    "FinancePage",
    "FinanceSummary",
    "FinanceTotals",
]
