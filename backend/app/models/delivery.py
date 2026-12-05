"""Trip quotes and delivery proof (Phase 11).

``shipment_quotes``
    The assigned transporter's fixed trip quote in INR, one **open** quote per order
    (partial unique index on ``status = 'quoted'``). The farmer accepts (it becomes the
    order's delivery charge) or declines. Every revision is its own row, so the
    negotiation is fully visible.

``shipment_delivery_proof``
    Optional note + one photo attached by the transporter when marking the shipment
    ``delivered`` (``UNIQUE (shipment_id)``). The actor and timestamp live on the
    regular ``shipment_events`` row for that transition; the proof adds the evidence.
    It never replaces the buyer receipt, which stays a separate buyer-only action.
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
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.delivery import DELIVERY_PROOF_KINDS, PROOF_ALLOWED_MIME, QUOTE_STATUSES
from app.db.base import Base

MONEY = Numeric(16, 2)

_QUOTE_STATUS_SQL = "status IN (" + ", ".join(f"'{s}'" for s in QUOTE_STATUSES) + ")"
_PROOF_KIND_SQL = "proof_kind IN (" + ", ".join(f"'{k}'" for k in DELIVERY_PROOF_KINDS) + ")"
_MIME_SQL = "mime_type IS NULL OR mime_type IN (" + ", ".join(f"'{m}'" for m in PROOF_ALLOWED_MIME) + ")"


class ShipmentQuote(Base):
    """A fixed trip quote from the assigned transporter."""

    __tablename__ = "shipment_quotes"
    __table_args__ = (
        CheckConstraint(_QUOTE_STATUS_SQL, name="status_allowed"),
        CheckConstraint("amount > 0", name="amount_positive"),
        # A decision always carries who made it and when.
        CheckConstraint(
            "status IN ('quoted', 'superseded') "
            "OR (decided_by IS NOT NULL AND decided_at IS NOT NULL)",
            name="decision_requires_actor",
        ),
        CheckConstraint(
            "NOT (status IN ('quoted', 'superseded') AND decided_by IS NOT NULL)",
            name="open_quote_has_no_decision",
        ),
        CheckConstraint(
            "status <> 'superseded' OR revised_by IS NOT NULL",
            name="superseded_by_a_revision",
        ),
        # At most one open quote per order.
        Index(
            "uq_shipment_quotes_one_open",
            "order_id",
            unique=True,
            postgresql_where=text("status = 'quoted'"),
        ),
        Index("ix_shipment_quotes_order_id", "order_id"),
        Index("ix_shipment_quotes_transporter_id", "transporter_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False
    )
    shipment_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("shipments.id", ondelete="CASCADE"), nullable=False
    )
    transporter_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )

    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    note: Mapped[str | None] = mapped_column(String(240), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="quoted")

    quoted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    decided_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Set on the superseded row when the transporter sends a revision.
    revised_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )


class ShipmentDeliveryProof(Base):
    """Optional delivery evidence attached at the ``delivered`` transition."""

    __tablename__ = "shipment_delivery_proof"
    __table_args__ = (
        UniqueConstraint("shipment_id", name="uq_shipment_delivery_proof_shipment_id"),
        CheckConstraint(_PROOF_KIND_SQL, name="proof_kind_allowed"),
        CheckConstraint(_MIME_SQL, name="mime_allowed"),
        CheckConstraint("size_bytes IS NULL OR size_bytes > 0", name="size_positive"),
        # A photo proof means a stored object and its type; a note means a note.
        CheckConstraint(
            "proof_kind <> 'photo' OR (storage_path IS NOT NULL AND mime_type IS NOT NULL)",
            name="photo_requires_object",
        ),
        CheckConstraint(
            "proof_kind <> 'note' OR note IS NOT NULL", name="note_proof_requires_note"
        ),
        CheckConstraint(
            "storage_path IS NULL OR proof_kind = 'photo'", name="object_only_for_photo"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False
    )
    shipment_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("shipments.id", ondelete="CASCADE"), nullable=False
    )
    added_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )

    proof_kind: Mapped[str] = mapped_column(String(8), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Server-chosen path inside the private proof bucket; never a client value.
    storage_path: Mapped[str | None] = mapped_column(String(240), nullable=True)
    mime_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
