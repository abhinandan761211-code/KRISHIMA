"""Find Workers additions: wage-band filters, scoped work history, and ratings."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer

Money = Annotated[
    Decimal,
    PlainSerializer(lambda v: format(v.quantize(Decimal("0.01")), "f"), return_type=str),
]


class WorkerRatingCreate(BaseModel):
    score: int = Field(ge=1, le=5, examples=[5])
    comment: str | None = Field(default=None, max_length=1000)


class WorkerRatingRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    application_id: int
    job_id: int
    rater_id: int
    ratee_id: int
    rater_role: Literal["worker", "employer"]
    score: int
    comment: str | None
    created_at: datetime


class WorkerRatingSummary(BaseModel):
    user_id: int
    count: int
    average: float | None


class WorkHistoryItem(BaseModel):
    """One hire as it appears in a scoped work-history list."""

    model_config = ConfigDict(from_attributes=True)

    application_id: int
    job_id: int
    job_title: str
    district: str
    required_skill: str
    status: str
    start_date: str
    end_date: str
    offered_daily_rate: Money
    # Whether the caller may leave a rating on this hire right now.
    can_rate: bool = False
