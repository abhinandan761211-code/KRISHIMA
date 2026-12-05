"""Pydantic schemas for pilot feedback (Phase 9).

Feedback is free text plus optional context; the only structured field is the
optional order link, which the API validates against the caller's own orders.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

FeedbackReviewFilter = Literal["all", "unreviewed", "reviewed"]


class FeedbackCreate(BaseModel):
    """What the "Give feedback" form sends."""

    message: str = Field(
        min_length=5,
        max_length=2000,
        examples=["I could not find where to change the pickup time."],
    )
    screen: str | None = Field(
        default=None,
        max_length=120,
        examples=["/farmer"],
        description="The screen the user was on; the app sends its route.",
    )
    order_id: int | None = Field(
        default=None,
        gt=0,
        description="Optional: one of the caller's own orders.",
    )

    @field_validator("message")
    @classmethod
    def strip_message(cls, value: str) -> str:
        text = value.strip()
        if len(text) < 5:
            raise ValueError("Describe what happened in at least 5 characters")
        return text

    @field_validator("screen")
    @classmethod
    def strip_screen(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        return text[:120] or None


class FeedbackRead(BaseModel):
    """One feedback entry, as its author sees it (review state included, so the
    author can tell it was read — without seeing who reviewed it)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    role: str | None
    screen: str | None
    message: str
    order_id: int | None
    created_at: datetime
    reviewed_at: datetime | None = None


class FeedbackSupportRead(FeedbackRead):
    """What the pilot operator sees: the author and the review state as well."""

    user_id: int
    user_name: str
    user_email: str
    reviewed_by: int | None


class FeedbackPage(BaseModel):
    items: list[FeedbackRead]
    total: int
    limit: int
    offset: int


class SupportFeedbackPage(BaseModel):
    items: list[FeedbackSupportRead]
    total: int
    unreviewed: int
    limit: int
    offset: int


class ReviewResult(BaseModel):
    """Marking feedback reviewed. Repeating it returns the same timestamp."""

    id: int
    reviewed_at: datetime
    reviewed_by: int


class SupportIssueRead(BaseModel):
    """An order issue as the pilot operator sees it: who, what, and the current state."""

    id: int
    order_id: int
    buyer_id: int
    farmer_id: int
    category: str
    description: str
    quantity_short_kg: str | None
    status: str
    response: str | None
    responded_at: datetime | None
    closed_at: datetime | None
    created_at: datetime


class SupportIssuePage(BaseModel):
    items: list[SupportIssueRead]
    total: int
    limit: int
    offset: int


class SupportAccess(BaseModel):
    """Whether the signed-in account is a configured pilot operator."""

    is_support_operator: bool
