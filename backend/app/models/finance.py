"""SQLAlchemy model for farm finance entries (Phase 17).

One row per income or expense line on one farm. Amounts are INR in ``NUMERIC(14, 2)`` —
exact decimal money, never a float. The direction lives in ``kind`` (``income`` /
``expense``), so every amount is stored strictly positive and totals are plain sums.

Ownership is denormalised to ``farmer_id`` so list and filter queries never join through
the farm, exactly like crop cycles, harvest lots and soil tests.
"""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

from app.core.finance import ENTRY_KINDS, EXPENSE_CATEGORIES, INCOME_CATEGORIES  # noqa: F401

# INR, two decimal places (paise).
MONEY = Numeric(14, 2)

_ALL_CATEGORIES = tuple(sorted(set(INCOME_CATEGORIES) | set(EXPENSE_CATEGORIES)))
_KIND_SQL = "kind IN (" + ", ".join(f"'{k}'" for k in ENTRY_KINDS) + ")"
_CATEGORY_SQL = "category IN (" + ", ".join(f"'{c}'" for c in _ALL_CATEGORIES) + ")"


class FarmFinanceEntry(Base):
    __tablename__ = "farm_finance_entries"
    __table_args__ = (
        CheckConstraint(_KIND_SQL, name="kind_allowed"),
        CheckConstraint(_CATEGORY_SQL, name="category_allowed"),
        # Amounts are strictly positive; the direction is `kind`, not a sign.
        CheckConstraint("amount > 0", name="amount_positive"),
        # A category must belong to its own kind's vocabulary: "seeds" is never income.
        CheckConstraint(
            "(kind = 'income' AND category IN ("
            + ", ".join(f"'{c}'" for c in INCOME_CATEGORIES)
            + ")) OR (kind = 'expense' AND category IN ("
            + ", ".join(f"'{c}'" for c in EXPENSE_CATEGORIES)
            + "))",
            name="category_matches_kind",
        ),
        Index("ix_farm_finance_entries_farm_id", "farm_id", "entry_date"),
        Index("ix_farm_finance_entries_farmer_id", "farmer_id", "entry_date"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    farm_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("farms.id", ondelete="CASCADE"), nullable=False
    )
    # Denormalised owner, so ownership checks never join through the farm.
    farmer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    # Date-only: money moves on a calendar day, not at an instant.
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)
    category: Mapped[str] = mapped_column(String(24), nullable=False)
    # Always positive; `kind` says which way the money moved.
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
