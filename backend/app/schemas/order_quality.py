"""Order quality payloads: inspections and certificates (Buyer Workspace)."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer

Qty = Annotated[Decimal, PlainSerializer(lambda v: format(v, "f"), return_type=str)]
Money = Annotated[
    Decimal,
    PlainSerializer(lambda v: format(v.quantize(Decimal("0.01")), "f"), return_type=str),
]

InspectionResult = Literal["passed", "passed_with_notes", "failed", "pending"]
CertificateKind = Literal["organic", "residue_free", "lab_test", "quality_grade", "other"]


class InspectionCreate(BaseModel):
    inspector_name: str = Field(min_length=1, max_length=120)
    result: InspectionResult
    grade: Literal["A", "B", "C"] | None = None
    notes: str | None = Field(default=None, max_length=2000)
    # A private attachment already uploaded via a delivery-proof style signed URL.
    storage_path: str | None = Field(default=None, max_length=240)
    mime_type: str | None = Field(default=None, max_length=64)
    size_bytes: int | None = Field(default=None, gt=0)


class InspectionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    order_id: int
    recorded_by: int
    inspector_name: str
    result: InspectionResult
    grade: str | None
    notes: str | None
    has_attachment: bool = False
    attachment_url: str | None = None
    created_at: datetime


class CertificateCreate(BaseModel):
    kind: CertificateKind
    issuer: str = Field(min_length=1, max_length=160)
    reference_number: str | None = Field(default=None, max_length=80)
    valid_from: date | None = None
    valid_until: date | None = None
    storage_path: str | None = Field(default=None, max_length=240)
    mime_type: str | None = Field(default=None, max_length=64)
    size_bytes: int | None = Field(default=None, gt=0)


class CertificateRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    order_id: int
    added_by: int
    kind: CertificateKind
    issuer: str
    reference_number: str | None
    valid_from: date | None
    valid_until: date | None
    has_attachment: bool = False
    attachment_url: str | None = None
    created_at: datetime


# --- buyer workspace ----------------------------------------------------------


class ActivePurchaseRead(BaseModel):
    order_id: int
    crop: str
    grade: str | None
    quantity_kg: Qty
    price_per_kg: Money
    total_amount: Money
    status: str
    requested_at: datetime
    shipment_status: str | None
    payment_status: str
    next_action: str


class PurchaseRow(ActivePurchaseRead):
    receipt_confirmed_at: datetime | None = None
    open_issues: int = 0


class SpendRead(BaseModel):
    recorded_spend: Money
    produce_spend: Money
    delivery_spend: Money
    orders_paid: int
    payments_awaiting_farmer_confirmation: int
    date_from: date | None
    date_to: date | None
    basis: str


class DashboardCounts(BaseModel):
    active: int
    requested: int
    confirmed: int
    needs_action: int
    open_issues: int


class BuyerDashboard(BaseModel):
    counts: DashboardCounts
    active_purchases: list[ActivePurchaseRead]
    spend: SpendRead


class PurchasePage(BaseModel):
    items: list[PurchaseRow]
    total: int
    limit: int
    offset: int
    state: str


class PublicFarmerProfile(BaseModel):
    farmer_id: int
    name: str
    active_listing_count: int
    districts: list[str]
    verified: bool | None = None


class MandiPriceRead(BaseModel):
    available: bool
    blocked_reason: str | None = None
    source: str | None = None
    market_date: date | None = None
    unit: str | None = None
    crop: str
    district: str | None = None
    items: list[dict] = Field(default_factory=list)
