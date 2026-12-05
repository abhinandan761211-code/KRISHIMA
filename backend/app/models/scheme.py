"""Government scheme catalog and a farmer's saved schemes.

Two tables:

* ``schemes`` — the catalog. Only staff publish entries; a **published** row is visible to
  farmers, a ``draft`` or ``archived`` one is not. Every publishable row carries a
  ``source_url`` and ``last_verified_on`` (enforced in :mod:`app.core.schemes`), so a farmer
  never sees a scheme whose status was not checked against an official source.
* ``saved_schemes`` — one row per **(farmer, scheme)** pair, unique, so a repeated save is
  a no-op. Each account sees only its own rows.

A scheme's coverage is either **national** (everywhere) or **state** (``state`` set,
optionally narrowed to a list of ``districts`` — an empty list means the whole state).
The coverage rule is applied in SQL by the service; nothing here decides visibility.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Scheme(Base):
    __tablename__ = "schemes"
    __table_args__ = (
        CheckConstraint(
            "category IN ('income_support', 'crop_insurance', 'irrigation', 'equipment_subsidy')",
            name="ck_schemes_category_allowed",
        ),
        CheckConstraint(
            "level IN ('national', 'state')", name="ck_schemes_level_allowed"
        ),
        CheckConstraint(
            "status IN ('draft', 'published', 'archived')",
            name="ck_schemes_status_allowed",
        ),
        CheckConstraint(
            "application_status IN ('open', 'closed', 'unverified')",
            name="ck_schemes_application_status_allowed",
        ),
        CheckConstraint("length(btrim(name)) > 0", name="ck_schemes_name_not_blank"),
        CheckConstraint(
            "length(btrim(benefit_summary)) > 0",
            name="ck_schemes_benefit_not_blank",
        ),
        # A state scheme must name its state; a national one must not.
        CheckConstraint(
            "(level = 'state' AND state IS NOT NULL) OR (level = 'national' AND state IS NULL)",
            name="ck_schemes_level_state_match",
        ),
        # Only a confirmed-open scheme may carry a deadline.
        CheckConstraint(
            "deadline IS NULL OR application_status = 'open'",
            name="ck_schemes_deadline_only_when_open",
        ),
        Index("ix_schemes_status", "status"),
        Index("ix_schemes_state", "state"),
        Index("ix_schemes_category", "category"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)

    name: Mapped[str] = mapped_column(String(160), nullable=False)
    category: Mapped[str] = mapped_column(String(24), nullable=False)
    level: Mapped[str] = mapped_column(String(12), nullable=False)
    # Lower-cased/trimmed state ("maharashtra") for a state scheme; NULL for national.
    state: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Districts a state scheme covers (empty = the whole state). Lower-cased, trimmed.
    districts: Mapped[list[str]] = mapped_column(
        ARRAY(String(96)), nullable=False, server_default="{}"
    )

    benefit_summary: Mapped[str] = mapped_column(Text, nullable=False)
    # One short line of basic eligibility, shown on the card and in the detail sheet.
    eligibility_summary: Mapped[str] = mapped_column(Text, nullable=False)
    # "Are you likely eligible?" bullets.
    eligibility_criteria: Mapped[list[str]] = mapped_column(
        ARRAY(String(400)), nullable=False, server_default="{}"
    )
    # "Documents to keep ready" — a plain checklist, no uploads in this release.
    required_documents: Mapped[list[str]] = mapped_column(
        ARRAY(String(240)), nullable=False, server_default="{}"
    )

    application_status: Mapped[str] = mapped_column(String(12), nullable=False)
    # Confirmed deadline only (NULL unless an official source confirmed it).
    deadline: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Official online application channel, when one exists.
    apply_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Verified in-person / offline instructions, when there is no online channel.
    offline_instructions: Mapped[str | None] = mapped_column(Text, nullable=True)

    # The official Government source a person checked.
    source_name: Mapped[str] = mapped_column(String(160), nullable=False)
    source_url: Mapped[str] = mapped_column(String(500), nullable=False)
    # The date the source was last reviewed by a person (YYYY-MM-DD).
    last_verified_on: Mapped[date] = mapped_column(Date, nullable=False)

    # Staff-side publishing state; only ``published`` is visible to farmers.
    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="draft")

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class SavedScheme(Base):
    __tablename__ = "saved_schemes"
    __table_args__ = (
        # At most one record per (farmer, scheme) pair.
        UniqueConstraint(
            "farmer_id", "scheme_id", name="uq_saved_schemes_farmer_scheme"
        ),
        Index("ix_saved_schemes_farmer_id", "farmer_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    farmer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    scheme_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("schemes.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
