"""Pilot feedback (Phase 9).

One row per submission: who wrote it, what confused them, and optionally which of
*their own* orders it is about. The order link is validated in the service (the
caller must be the buyer or farmer on that order), so feedback can never be used to
peek at somebody else's order.

Review state (``reviewed_at`` / ``reviewed_by``) belongs to the **pilot operator** and
is entirely separate from ``order_issues.status`` — a buyer's problem thread is
untouched by someone marking the feedback about it as reviewed.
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

from app.db.base import Base


class PilotFeedback(Base):
    __tablename__ = "pilot_feedback"
    __table_args__ = (
        # ``screen`` is the client route the user was on; a short, free-form label.
        CheckConstraint("length(btrim(message)) >= 5", name="message_not_empty"),
        # Reviewed and reviewer travel together, like the Phase 3 cancel pair.
        CheckConstraint(
            "(reviewed_at IS NULL AND reviewed_by IS NULL) "
            "OR (reviewed_at IS NOT NULL AND reviewed_by IS NOT NULL)",
            name="review_pair_together",
        ),
        Index("ix_pilot_feedback_user_id", "user_id"),
        Index("ix_pilot_feedback_created_at", "created_at"),
        # The support desk lists unreviewed first; this serves that filter.
        Index(
            "ix_pilot_feedback_unreviewed",
            "created_at",
            postgresql_where=text("reviewed_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # Denormalised at submission so the support desk can show the role that got stuck.
    role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Where they were stuck, e.g. ``/farmer`` or ``/orders/12``.
    screen: Mapped[str | None] = mapped_column(String(120), nullable=True)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    # Optional: one of the caller's own orders. Never another account's.
    order_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("orders.id", ondelete="SET NULL"), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
