"""Post reports and moderation actions (Phase 12).

``post_reports``
    A reader's report of a published post. **One open report per reader per post** is
    enforced by a partial unique index (``status = 'open'``), so a second tap resolves
    to the existing report instead of creating another. Reporter identity is stored but
    only ever returned to a moderator.

``post_moderation_actions``
    Append-only audit of moderator decisions (``hide`` / ``restore``), with the actor,
    the reason and the timestamp. Hiding a post also closes its open reports as
    ``actioned``; dismissing a report is recorded on the report itself.

Visibility for readers is ``farming_posts.status = 'published' AND
farming_posts.moderation_status = 'visible'`` — moderation status is a separate column
so an author's draft/publication state is never overwritten by a moderator.
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.moderation import (
    MODERATION_REASON_MAX_LENGTH,
    MODERATION_STATUSES,
    REPORT_REASONS,
    REPORT_STATUSES,
)
from app.db.base import Base

_REASON_SQL = "reason IN (" + ", ".join(f"'{r}'" for r in REPORT_REASONS) + ")"
_STATUS_SQL = "status IN (" + ", ".join(f"'{s}'" for s in REPORT_STATUSES) + ")"
_MODERATION_SQL = "moderation_status IN (" + ", ".join(f"'{m}'" for m in MODERATION_STATUSES) + ")"
_ACTION_SQL = "action IN ('hide', 'restore')"


class PostReport(Base):
    """A reader-reported post."""

    __tablename__ = "post_reports"
    __table_args__ = (
        CheckConstraint(_REASON_SQL, name="reason_allowed"),
        CheckConstraint(_STATUS_SQL, name="status_allowed"),
        # A decision carries who made it and when.
        CheckConstraint(
            "status = 'open' OR (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)",
            name="decision_requires_actor",
        ),
        CheckConstraint(
            "status <> 'open' OR (reviewed_by IS NULL AND reviewed_at IS NULL)",
            name="open_report_has_no_decision",
        ),
        # One open report per reader per post; a reporter may report again after a
        # previous report was dismissed.
        Index(
            "uq_post_reports_one_open_per_reader",
            "post_id",
            "reporter_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
        Index("ix_post_reports_post_id", "post_id"),
        Index("ix_post_reports_status", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    post_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("farming_posts.id", ondelete="CASCADE"), nullable=False
    )
    # Who reported. Returned only to moderators.
    reporter_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    reason: Mapped[str] = mapped_column(String(16), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="open")

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    reviewed_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PostModerationAction(Base):
    """Append-only record of a moderator hiding or restoring a post."""

    __tablename__ = "post_moderation_actions"
    __table_args__ = (
        CheckConstraint(_ACTION_SQL, name="action_allowed"),
        CheckConstraint(_MODERATION_SQL, name="resulting_status_allowed"),
        Index("ix_post_moderation_actions_post_id", "post_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    post_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("farming_posts.id", ondelete="CASCADE"), nullable=False
    )
    moderator_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    action: Mapped[str] = mapped_column(String(8), nullable=False)
    # What the post became after this action (mirrors the post's moderation_status).
    resulting_status: Mapped[str] = mapped_column(String(12), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(MODERATION_REASON_MAX_LENGTH), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
