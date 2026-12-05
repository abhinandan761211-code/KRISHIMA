"""Schemas for worker attendance."""

from datetime import UTC, date, datetime

from pydantic import BaseModel, ConfigDict, field_serializer


def _as_utc(value: datetime | None) -> str | None:
    """Serialise an instant as UTC (``...Z``), whatever zone the connection used.

    ``TIMESTAMPTZ`` values come back in the connection's timezone (the local PostgreSQL
    cluster here reports Asia/Kolkata), so without this the API would leak server-local
    offsets. Attendance is defined in UTC, and the payload says so.
    """
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


class AttendanceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    application_id: int
    job_id: int
    worker_id: int
    # Asia/Kolkata calendar date the shift belongs to.
    workday: date
    # Stored as UTC instants.
    check_in_at: datetime
    check_out_at: datetime | None
    # 'present' until the job owner approves the completed day.
    status: str
    approved_by: int | None
    approved_at: datetime | None

    @field_serializer("check_in_at", "check_out_at", "approved_at")
    def _serialise_utc(self, value: datetime | None) -> str | None:
        return _as_utc(value)


class AttendancePage(BaseModel):
    items: list[AttendanceRead]
    total: int
