"""Saved suppliers: a buyer or retailer bookmarking a farmer (Phase 34).

One row per **(buyer/retailer, farmer)** pair — enforced by a unique constraint — so a
repeated save is a no-op rather than a duplicate. The pair is directional: a buyer saving
a farmer says nothing about the reverse, and each account sees only its own rows.

The farmer's display name and active-listing count are **not** stored here. They are read
at request time using the same ``CropListing.status == 'active'`` rule the marketplace
uses, so a saved supplier never shows a stale count.
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class SavedSupplier(Base):
    __tablename__ = "saved_suppliers"
    __table_args__ = (
        # At most one record per (account, farmer) pair.
        UniqueConstraint(
            "owner_id", "supplier_id", name="uq_saved_suppliers_owner_supplier"
        ),
        Index("ix_saved_suppliers_owner_id", "owner_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    # The buyer or retailer who saved the supplier.
    owner_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # The farmer being saved.
    supplier_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
