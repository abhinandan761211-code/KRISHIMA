"""Ratings left after a completed hire (Find Workers).

A rating is only valid **once the work is done**: the rater must be a participant in a hired
application whose job's schedule has ended. Two directions exist:

* the **employer** rates the **worker** after the job ends;
* the **worker** rates the **employer** after the job ends.

``(application_id, rater_id)`` is unique, so each side leaves exactly one rating per hire, and
the pair of the rater and the ratee is stored explicitly so a profile's public rating never
needs to join back through roles.
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class WorkerRating(Base):
    __tablename__ = "worker_ratings"
    __table_args__ = (
        UniqueConstraint(
            "application_id", "rater_id", name="uq_worker_ratings_application_rater"
        ),
        CheckConstraint("score BETWEEN 1 AND 5", name="score_range"),
        Index("ix_worker_ratings_ratee_id", "ratee_id"),
        Index("ix_worker_ratings_application_id", "application_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    application_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("job_applications.id", ondelete="CASCADE"), nullable=False
    )
    job_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    rater_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    ratee_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    # ``worker`` when the employer rates the worker; ``employer`` the other way round.
    rater_role: Mapped[str] = mapped_column(String(12), nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
