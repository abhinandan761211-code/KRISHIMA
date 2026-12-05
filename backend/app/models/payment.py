"""Manual payment tracking for crop orders (Phase 10).

Money moves outside the platform in the pilot. These two tables record the agreement so
both parties see the same facts:

``order_payments``
    **One row per order** (``UNIQUE (order_id)``), created lazily the first time either
    side records something. Holds the agreed delivery charge, the buyer's payment
    reference and the farmer's confirmation. ``status`` is ``unpaid`` ->
    ``payment_sent`` -> ``paid``.

``order_payment_events``
    Append-only history: who set a charge, who submitted a reference, who confirmed it.
    A reference correction is a new row, so a disputed amount has a record rather than a
    single mutable field.

The ``CHECK`` constraints, not application code, are what keep the states honest: a row
cannot claim ``payment_sent`` without a reference, and cannot claim ``paid`` without a
confirmer and a timestamp. Payment status never touches ``orders.status`` or
``shipments.status`` — delivery and payment are separate questions.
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
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.payments import PAYMENT_METHODS, PAYMENT_STATUSES
from app.db.base import Base

_STATUS_SQL = "status IN (" + ", ".join(f"'{s}'" for s in PAYMENT_STATUSES) + ")"
_METHOD_SQL = "method IN (" + ", ".join(f"'{m}'" for m in PAYMENT_METHODS) + ")"
_EVENT_SQL = "event IN ('charge_set', 'submitted', 'reference_updated', 'confirmed')"

MONEY = Numeric(16, 2)


class OrderPayment(Base):
    """The payment record for one order. At most one row per order."""

    __tablename__ = "order_payments"
    __table_args__ = (
        UniqueConstraint("order_id", name="uq_order_payments_order_id"),
        CheckConstraint(_STATUS_SQL, name="status_allowed"),
        CheckConstraint(f"method IS NULL OR {_METHOD_SQL}", name="method_allowed"),
        # A delivery charge, once agreed, is a real amount (zero is allowed = free).
        CheckConstraint(
            "delivery_charge IS NULL OR delivery_charge >= 0", name="charge_non_negative"
        ),
        # unpaid: nothing was sent yet.
        CheckConstraint(
            "status <> 'unpaid' OR (reference IS NULL AND submitted_at IS NULL "
            "AND submitted_by IS NULL)",
            name="unpaid_has_no_reference",
        ),
        # payment_sent / paid: a reference, a method, who sent it and when.
        CheckConstraint(
            "status = 'unpaid' OR (reference IS NOT NULL AND method IS NOT NULL "
            "AND submitted_at IS NOT NULL AND submitted_by IS NOT NULL)",
            name="sent_requires_reference",
        ),
        # paid: exactly one farmer confirmation, with its own timestamp.
        CheckConstraint(
            "status <> 'paid' OR (confirmed_at IS NOT NULL AND confirmed_by IS NOT NULL)",
            name="paid_requires_confirmation",
        ),
        CheckConstraint(
            "status = 'paid' OR (confirmed_at IS NULL AND confirmed_by IS NULL)",
            name="confirmation_only_when_paid",
        ),
        # Phase 11: the amount the buyer was shown and paid is frozen while money is on
        # its way or confirmed. It cannot exist before a reference was submitted.
        CheckConstraint(
            "status = 'unpaid' OR payable_locked IS NOT NULL",
            name="sent_requires_locked_amount",
        ),
        CheckConstraint(
            "payable_locked IS NULL OR payable_locked >= 0", name="locked_non_negative"
        ),
        Index("ix_order_payments_order_id", "order_id"),
        Index("ix_order_payments_buyer_id", "buyer_id"),
        Index("ix_order_payments_farmer_id", "farmer_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False
    )
    farmer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    buyer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )

    # Agreed once by the owning farmer; NULL means "not agreed" (shown as to be agreed).
    delivery_charge: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)

    # The order's produce amount is locked; the delivery charge is either agreed or
    # still pending (NULL). ``payable_locked`` freezes the total at payment submission.
    payable_locked: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)

    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="unpaid")

    # How the buyer says they paid. Set together with the reference.
    method: Mapped[str | None] = mapped_column(String(16), nullable=True)
    reference: Mapped[str | None] = mapped_column(String(96), nullable=True)
    submitted_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # The farmer's confirmation that the money arrived. Never cleared once set.
    confirmed_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class OrderPaymentEvent(Base):
    """Append-only record of every payment change, for both sides to see."""

    __tablename__ = "order_payment_events"
    __table_args__ = (
        CheckConstraint(_EVENT_SQL, name="event_allowed"),
        CheckConstraint(
            "amount IS NULL OR amount >= 0", name="amount_non_negative"
        ),
        Index("ix_order_payment_events_order_id", "order_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False
    )
    event: Mapped[str] = mapped_column(String(24), nullable=False)
    # Snapshot of the value this event produced (charge, or the total after it).
    amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    reference: Mapped[str | None] = mapped_column(String(96), nullable=True)
    method: Mapped[str | None] = mapped_column(String(16), nullable=True)
    actor_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    actor_role: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
