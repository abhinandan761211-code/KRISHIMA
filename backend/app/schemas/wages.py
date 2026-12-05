"""Schemas for worker wage tracking."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_serializer

# Money serialises as a fixed 2-decimal string, like the rest of the API.
Money = Annotated[
    Decimal, PlainSerializer(lambda v: format(Decimal(v).quantize(Decimal("0.01")), "f"), return_type=str)
]

PAYMENT_METHODS = ("cash", "upi", "bank_transfer", "other")


class WagePaymentCreate(BaseModel):
    """Record a payment for one approved workday.

    There is deliberately **no amount field**: the amount is calculated on the server from
    the daily rate snapshotted when the worker was hired.
    """

    method: str = Field(pattern="^(cash|upi|bank_transfer|other)$")
    reference: str | None = Field(default=None, max_length=120)


class WagePaymentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    attendance_id: int
    job_id: int
    worker_id: int
    daily_rate: Money
    amount: Money
    rate_unit: str = "daily"
    hours_worked: Decimal | None = None
    method: str
    reference: str | None
    recorded_by: int
    paid_at: datetime

    @field_serializer("paid_at")
    def _serialise_utc(self, value: datetime | None) -> str | None:
        # Money figures are business data; instants are UTC, like attendance.
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


class WageSummaryRead(BaseModel):
    """Earned, paid and pending for one worker on one job."""

    job_id: int
    worker_id: int
    daily_rate: Money
    rate_unit: str = "daily"
    # Only approved workdays count toward earnings.
    approved_days: int
    earned: Money
    paid: Money
    pending: Money
    # Approved workdays, for the UI to show what is covered.
    approved_workdays: list[str] = Field(default_factory=list)


class WorkerWageRow(BaseModel):
    """One hired worker on a job, with their wage summary (owner's view)."""

    worker_id: int
    worker_name: str
    application_id: int
    summary: WageSummaryRead
