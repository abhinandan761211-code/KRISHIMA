"""Pickup details, buyer receipt and order issues (Phase 8A).

All three tables hang off an existing order and follow the Phase 3/7 conventions:
``TIMESTAMPTZ`` instants, ``NUMERIC`` kilograms, and uniqueness constraints that — not
application code — are what make a repeated tap harmless.

``order_pickup_details``
    **One row per order** (``UNIQUE (order_id)``) written by the owning farmer. It can
    be edited until the goods are picked up; edits are kept in
    ``order_pickup_details_history`` so the transporter and buyer can see what changed.

``order_receipts``
    **One row per order** (``UNIQUE (order_id)``) written by the buyer *after* the
    transporter marked the shipment delivered. The row's existence is the receipt, so
    a double tap resolves to the same row instead of a second receipt.

``order_issues``
    A buyer-reported problem: category, description, optional shortfall in kg and a
    status (``open -> responded -> closed``). One response from the farmer, one close
    by the buyer.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.order_extras import ISSUE_CATEGORIES, ISSUE_STATUSES
from app.db.base import Base
from app.models.crop_listing import QUANTITY_KG

_ISSUE_CATEGORY_SQL = "category IN (" + ", ".join(f"'{c}'" for c in ISSUE_CATEGORIES) + ")"
_ISSUE_STATUS_SQL = "status IN (" + ", ".join(f"'{s}'" for s in ISSUE_STATUSES) + ")"


class OrderPickupDetails(Base):
    """The farmer's pickup arrangement for one order (editable until pickup)."""

    __tablename__ = "order_pickup_details"
    __table_args__ = (
        UniqueConstraint("order_id", name="uq_order_pickup_details_order_id"),
        CheckConstraint("pickup_to > pickup_from", name="window_valid"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False
    )
    # Who set it (the owning farmer); kept for audit and for "edited by".
    farmer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )

    # Scheduled pickup window — instants, displayed in India time by the clients.
    pickup_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    pickup_to: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Where: a short address or landmark the transporter can find by eye.
    address: Mapped[str] = mapped_column(String(240), nullable=False)
    # How to reach the farmer ("call on arrival", gate number, ...). Optional.
    contact_note: Mapped[str | None] = mapped_column(String(240), nullable=True)

    # Phase 33: which saved address this pickup was copied from, if any. The details above
    # are still the source of truth — this only records provenance, so editing or deleting
    # the saved address later cannot change what is stored here.
    source_address_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("saved_addresses.id", ondelete="SET NULL"), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class OrderPickupDetailsHistory(Base):
    """Every pickup-details change, snapshotting the new values."""

    __tablename__ = "order_pickup_details_history"
    __table_args__ = (Index("ix_pickup_history_order_id", "order_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False
    )
    pickup_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    pickup_to: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    address: Mapped[str] = mapped_column(String(240), nullable=False)
    contact_note: Mapped[str | None] = mapped_column(String(240), nullable=True)
    # Null means "set for the first time"; otherwise the value that was replaced.
    previous_pickup_from: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    changed_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class OrderReceipt(Base):
    """The buyer's "goods received" confirmation. One per order."""

    __tablename__ = "order_receipts"
    __table_args__ = (
        UniqueConstraint("order_id", name="uq_order_receipts_order_id"),
        Index("ix_order_receipts_buyer_id", "buyer_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False
    )
    # Who confirmed (the buyer) and when. Never updated after creation.
    buyer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    confirmed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # Optional thank-you line from the buyer. Purely informational.
    note: Mapped[str | None] = mapped_column(String(240), nullable=True)


class OrderIssue(Base):
    """A problem reported by the buyer against one order."""

    __tablename__ = "order_issues"
    __table_args__ = (
        CheckConstraint(_ISSUE_CATEGORY_SQL, name="category_allowed"),
        CheckConstraint(_ISSUE_STATUS_SQL, name="status_allowed"),
        CheckConstraint(
            "quantity_short_kg IS NULL OR quantity_short_kg > 0", name="short_positive"
        ),
        CheckConstraint(
            "category = 'short_quantity' OR quantity_short_kg IS NULL",
            name="short_only_for_short_quantity",
        ),
        CheckConstraint(
            "responded_at IS NULL OR response IS NOT NULL", name="response_required_with_date"
        ),
        # A short-quantity report is tied to a real order, so the shortfall is
        # validated against the order quantity in the service (the order is another
        # table, outside the reach of a CHECK).
        Index("ix_order_issues_order_id", "order_id"),
        # At most one live issue per order keeps both sides' attention on one thread.
        # Closing it allows a follow-up issue about the same order later.
        Index(
            "uq_order_issues_one_active",
            "order_id",
            unique=True,
            postgresql_where=text("status <> 'closed'"),
        ),
        Index("ix_order_issues_farmer_id", "farmer_id"),
        Index("ix_order_issues_buyer_id", "buyer_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False
    )
    buyer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    farmer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )

    category: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    # Only for ``short_quantity``: how many kg were missing (``NUMERIC`` like all kg).
    quantity_short_kg: Mapped[Decimal | None] = mapped_column(QUANTITY_KG, nullable=True)

    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="open")
    # The farmer's reply. One response; status becomes ``responded``.
    response: Mapped[str | None] = mapped_column(Text, nullable=True)
    responded_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    closed_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
