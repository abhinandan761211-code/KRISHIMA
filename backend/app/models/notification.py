"""In-app notifications (Phase 7A).

A notification is one row per *recipient* per *event*. ``event_key`` is unique
together with ``user_id``, so re-running an idempotent action (a repeated
confirmation, a retried order request, a double status update) can never create
a second copy for the same person.

Notifications are derived from the existing order and shipment events:

| Event | Recipient | ``kind`` |
| --- | --- | --- |
| order requested | farmer | ``order_requested`` |
| order confirmed | buyer | ``order_confirmed`` |
| order cancelled | the other party (and the transporter, if assigned) | ``order_cancelled`` |
| shipment delivered → order completed | farmer and buyer | ``order_completed`` |
| shipment assigned | transporter | ``shipment_assigned`` |
| shipment picked up / in transit | farmer and buyer | ``shipment_status`` |
| pickup details set or changed | assigned transporter, and the buyer | ``pickup_details`` |
| buyer confirmed receipt | farmer (and the transporter) | ``receipt_confirmed`` |
| buyer reported an issue | farmer | ``issue_reported`` |
| farmer responded to an issue | buyer | ``issue_responded`` |
| buyer closed an issue | farmer | ``issue_closed`` |
| a published product fell to or below its low-stock threshold | shop owner | ``low_stock`` |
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
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.db.base import Base

NOTIFICATION_KINDS = (
    "order_requested",
    "order_confirmed",
    "order_cancelled",
    "order_completed",
    "shipment_assigned",
    "shipment_status",
    # Phase 8A
    "pickup_details",
    "receipt_confirmed",
    "issue_reported",
    "issue_responded",
    "issue_closed",
    # Phase 10
    "payment_submitted",
    "payment_confirmed",
    # Phase 11
    "quote_received",
    "quote_accepted",
    "quote_declined",
    "delivery_proof",
    # Phase 12
    "post_hidden",
    "post_restored",
    # Phase 24/36: a shop product fell to or below its low-stock threshold
    "low_stock",
    # Worker Account: hiring invitations, decisions, and support
    "job_invitation",
    "invitation_decided",
    "attendance_approved",
    "wage_paid",
    "worker_case_reply",
)


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("user_id", "event_key", name="uq_notifications_user_event"),
        CheckConstraint(
            "kind IN (" + ", ".join(f"'{k}'" for k in NOTIFICATION_KINDS) + ")",
            name="kind_allowed",
        ),
        Index("ix_notifications_user_unread", "user_id", "read_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    order_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("orders.id", ondelete="CASCADE"), nullable=True
    )
    shipment_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("shipments.id", ondelete="CASCADE"), nullable=True
    )
    # A shop-product notice has no order; the product it is about travels here.
    product_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("shop_products.id", ondelete="CASCADE"), nullable=True
    )
    # Identifies the source event (e.g. ``order:12:confirmed``). Never reused. A low-stock key
    # encodes the restocking threshold epoch, so it needs more than the order keys did.
    event_key: Mapped[str] = mapped_column(String(160), nullable=False)
    # Extra display data (crop, quantity, status) so the list needs no extra reads.
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
