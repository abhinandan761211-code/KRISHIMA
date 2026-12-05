"""Worker support cases: a grievance raised by a worker against one of their own assignments.

A case is **private to the worker who raised it and to support staff** (the members holding the
support permission). Details are never exposed through any other route. Every case is tied to a
hired application, so the worker can only speak about work that is actually theirs.

``worker_case_messages`` is append-only: a worker (or support) adds a message, and the thread is
the full history. ``status`` moves ``open -> resolved|closed``; a resolved case can be reopened by
the worker replying.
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
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

WORKER_CASE_CATEGORIES = ("wage", "attendance", "workplace", "other")
WORKER_CASE_STATUSES = ("open", "resolved", "closed")


class WorkerCase(Base):
    __tablename__ = "worker_cases"
    __table_args__ = (
        CheckConstraint(
            "category IN ('wage', 'attendance', 'workplace', 'other')",
            name="category_allowed",
        ),
        CheckConstraint(
            "status IN ('open', 'resolved', 'closed')", name="status_allowed"
        ),
        Index("ix_worker_cases_worker", "worker_id", "status"),
        Index("ix_worker_cases_status", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    worker_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    application_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("job_applications.id", ondelete="CASCADE"), nullable=False
    )
    job_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    category: Mapped[str] = mapped_column(String(24), nullable=False)
    subject: Mapped[str] = mapped_column(String(140), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="open")

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class WorkerCaseMessage(Base):
    __tablename__ = "worker_case_messages"
    __table_args__ = (
        CheckConstraint(
            "author_role IN ('worker', 'support')", name="author_role_allowed"
        ),
        Index("ix_worker_case_messages_case", "case_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    case_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("worker_cases.id", ondelete="CASCADE"), nullable=False
    )
    author_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    author_role: Mapped[str] = mapped_column(String(12), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
