"""Schemas for post reporting and moderation (Phase 12).

Reporter identity appears only in :class:`ReportReview`, the moderator's view — a reader
gets :class:`ReportAccepted`, which confirms the report without exposing anything about
other reporters.
"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.moderation import (
    MODERATION_REASON_MAX_LENGTH,
    REPORT_NOTE_MAX_LENGTH,
    ModerationStatus,
    ReportReason,
    ReportStatus,
)


class ReportCreate(BaseModel):
    """A reader reports a published post."""

    reason: ReportReason
    note: str | None = Field(default=None, max_length=REPORT_NOTE_MAX_LENGTH)

    @field_validator("note")
    @classmethod
    def strip_note(cls, value: str | None) -> str | None:
        return (value or "").strip() or None


class ReportAccepted(BaseModel):
    """What the reporting reader sees: a confirmation, and nothing about anyone else."""

    report_id: int
    post_id: int
    status: ReportStatus
    reason: ReportReason
    created_at: datetime
    # True when this report already existed (a repeated tap is safe).
    already_reported: bool = False


class ReportedPost(BaseModel):
    """A compact view of the reported post for the moderator's preview."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    kind: str
    caption: str | None = None
    body: str | None = None
    status: str
    moderation_status: ModerationStatus
    published_at: datetime | None = None


class ReportReview(BaseModel):
    """A report as a moderator sees it, including the reporter."""

    id: int
    post_id: int
    reason: ReportReason
    note: str | None
    status: ReportStatus
    created_at: datetime
    reviewed_by: int | None
    reviewed_at: datetime | None
    # Reporter identity: moderators only.
    reporter_id: int
    reporter_name: str
    reporter_email: str
    post: ReportedPost
    open_reports_on_post: int = 0


class ReportPage(BaseModel):
    items: list[ReportReview]
    total: int
    limit: int
    offset: int
    open_count: int


class ModerationActionWrite(BaseModel):
    """Hide or restore a post, with an optional reason shown to the author."""

    reason: str | None = Field(default=None, max_length=MODERATION_REASON_MAX_LENGTH)

    @field_validator("reason")
    @classmethod
    def strip_reason(cls, value: str | None) -> str | None:
        text = (value or "").strip()
        return text or None


class ModerationActionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    post_id: int
    moderator_id: int
    action: str
    resulting_status: ModerationStatus
    reason: str | None
    created_at: datetime


class ModerationState(BaseModel):
    """The result of a hide/restore, for the moderator's screen."""

    post_id: int
    moderation_status: ModerationStatus
    changed: bool
    action: ModerationActionRead | None = None
    open_reports: int


__all__ = [
    "ModerationActionRead",
    "ModerationActionWrite",
    "ModerationState",
    "ReportAccepted",
    "ReportCreate",
    "ReportedPost",
    "ReportPage",
    "ReportReview",
]
