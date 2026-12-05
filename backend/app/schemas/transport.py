"""Transport Services payloads: transporter profiles and standalone bookings."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator

Money = Annotated[
    Decimal,
    PlainSerializer(lambda v: format(v.quantize(Decimal("0.01")), "f"), return_type=str),
]


def _districts(values: list[str]) -> list[str]:
    cleaned = [" ".join(v.split()).lower() for v in values if v and v.strip()]
    if not cleaned:
        raise ValueError("at least one district is required")
    return sorted(set(cleaned))


# --- profiles -----------------------------------------------------------------


class TransporterProfileWrite(BaseModel):
    company_name: str = Field(min_length=1, max_length=120)
    service_districts: list[str] = Field(min_length=1)
    vehicle_types: list[Literal["truck", "tempo", "tractor_trolley", "pickup", "van", "other"]] = (
        Field(min_length=1)
    )
    base_fee: Decimal = Field(default=Decimal("0"), ge=0, examples=["500.00"])
    about: str | None = Field(default=None, max_length=2000)
    is_accepting: bool = True

    @field_validator("service_districts")
    @classmethod
    def tidy_districts(cls, value: list[str]) -> list[str]:
        return _districts(value)


class TransporterProfileRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    company_name: str
    service_districts: list[str]
    vehicle_types: list[str]
    base_fee: Money
    about: str | None
    is_accepting: bool
    created_at: datetime
    updated_at: datetime


class TransporterProfilePage(BaseModel):
    items: list[TransporterProfileRead]
    total: int
    limit: int
    offset: int


# --- bookings -----------------------------------------------------------------


class TransportBookingCreate(BaseModel):
    transporter_id: int = Field(gt=0)
    vehicle_type: Literal["truck", "tempo", "tractor_trolley", "pickup", "van", "other"]
    weight_kg: Decimal | None = Field(default=None, gt=0)
    pickup_date: date
    pickup_location: str = Field(min_length=3, max_length=240)
    delivery_location: str = Field(min_length=3, max_length=240)
    pickup_district: str = Field(min_length=1, max_length=96)
    delivery_district: str = Field(min_length=1, max_length=96)
    contact_phone: str | None = Field(default=None, max_length=20)
    notes: str | None = Field(default=None, max_length=1000)
    idempotency_key: str | None = Field(default=None, max_length=64)


class TransportQuoteSubmit(BaseModel):
    amount: Decimal = Field(gt=0, examples=["1800.00"])
    note: str | None = Field(default=None, max_length=1000)


class TransportStatusUpdate(BaseModel):
    status: Literal["picked_up", "in_transit", "delivered"]
    delivery_note: str | None = Field(default=None, max_length=1000)
    proof_storage_path: str | None = Field(default=None, max_length=240)


class TransportEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    booking_id: int
    from_status: str | None
    to_status: str
    actor_id: int
    actor_role: str
    note: str | None
    created_at: datetime


class TransportProofRead(BaseModel):
    has_photo: bool
    note: str | None
    mime_type: str | None
    photo_url: str | None
    photo_expires_in: int | None


class TransportBookingRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    requester_id: int
    transporter_id: int | None
    vehicle_type: str
    weight_kg: Decimal | None
    pickup_date: date
    pickup_location: str
    delivery_location: str
    pickup_district: str
    delivery_district: str
    contact_phone: str | None
    notes: str | None
    status: str
    quoted_amount: Money | None = None
    quote_note: str | None
    created_at: datetime
    updated_at: datetime


class TransportBookingDetail(TransportBookingRead):
    events: list[TransportEventRead] = []
    delivery_proof: TransportProofRead | None = None
    viewer_role: str | None = None


class TransportBookingPage(BaseModel):
    items: list[TransportBookingRead]
    total: int
    limit: int
    offset: int
