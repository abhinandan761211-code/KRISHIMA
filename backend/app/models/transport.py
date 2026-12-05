"""Transporter profiles and standalone transport bookings (Transport Services).

Two things the crop-order shipment flow did not cover:

* **Discovery** — a transporter's profile lists the **districts** they serve and the
  **vehicle types** they can move, so a farmer can find someone by service area and vehicle.
* **Standalone booking** — moving goods that are not tied to a crop order (e.g. taking produce
  to a mandi, or supplies to a farm). A booking has its own pickup/delivery locations, a
  quote, a status trail (events) and a delivery proof photo.

Exact pickup/delivery details and the proof are visible only to the two parties (requester and
the assigned transporter) — everyone else gets a 404.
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
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.core.transport import TRANSPORT_BOOKING_STATUSES
from app.db.base import Base

CAPACITY_KG = Numeric(14, 3)
MONEY = Numeric(16, 2)

_BOOKING_STATUS_SQL = (
    "status IN (" + ", ".join(f"'{s}'" for s in TRANSPORT_BOOKING_STATUSES) + ")"
)


class TransporterProfile(Base):
    """What a transporter offers: the districts they serve, vehicle types and base fee."""

    __tablename__ = "transporter_profiles"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_transporter_profiles_user_id"),
        CheckConstraint("length(btrim(company_name)) > 0", name="company_name_not_blank"),
        CheckConstraint("base_fee >= 0", name="base_fee_non_negative"),
        Index("ix_transporter_profiles_districts", "service_districts", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    company_name: Mapped[str] = mapped_column(String(120), nullable=False)
    # Lower-cased district names the transporter will serve.
    service_districts: Mapped[list[str]] = mapped_column(ARRAY(String(96)), nullable=False)
    # Vehicle types they operate, drawn from the shared vehicle catalogue.
    vehicle_types: Mapped[list[str]] = mapped_column(ARRAY(String(24)), nullable=False)
    # Indicative starting charge in INR (a quote may differ).
    base_fee: Mapped[Decimal] = mapped_column(MONEY, nullable=False, server_default="0")
    about: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_accepting: Mapped[bool] = mapped_column(nullable=False, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class TransportBooking(Base):
    """A standalone request to move goods from one place to another.

    Location details (the exact pickup/drop addresses, contact, and proof) are private to the
    requester and the assigned transporter. The booking keeps its own quote and status trail;
    it never touches crop-order stock.
    """

    __tablename__ = "transport_bookings"
    __table_args__ = (
        UniqueConstraint(
            "requester_id", "idempotency_key", name="uq_transport_bookings_requester_idem"
        ),
        CheckConstraint(_BOOKING_STATUS_SQL, name="status_allowed"),
        CheckConstraint(
            "weight_kg IS NULL OR weight_kg > 0", name="weight_positive"
        ),
        CheckConstraint(
            "quoted_amount IS NULL OR quoted_amount > 0",
            name="quote_positive",
        ),
        Index("ix_transport_bookings_requester_id", "requester_id"),
        Index("ix_transport_bookings_transporter_id", "transporter_id"),
        Index("ix_transport_bookings_status", "status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    requester_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    # The chosen transporter, once the requester picks one (nullable while open to quotes).
    transporter_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    vehicle_type: Mapped[str] = mapped_column(String(24), nullable=False)
    weight_kg: Mapped[Decimal | None] = mapped_column(CAPACITY_KG, nullable=True)
    pickup_date: Mapped[date] = mapped_column(Date, nullable=False)

    # Exact locations — party-only.
    pickup_location: Mapped[str] = mapped_column(String(240), nullable=False)
    delivery_location: Mapped[str] = mapped_column(String(240), nullable=False)
    pickup_district: Mapped[str] = mapped_column(String(96), nullable=False)
    delivery_district: Mapped[str] = mapped_column(String(96), nullable=False)
    contact_phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="requested")
    quoted_amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    quote_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    idempotency_key: Mapped[str | None] = mapped_column(String(64), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class TransportBookingEvent(Base):
    """The booking's status trail — who moved it and when."""

    __tablename__ = "transport_booking_events"
    __table_args__ = (Index("ix_transport_booking_events_booking_id", "booking_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    booking_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("transport_bookings.id", ondelete="CASCADE"), nullable=False
    )
    from_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    to_status: Mapped[str] = mapped_column(String(16), nullable=False)
    actor_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    actor_role: Mapped[str] = mapped_column(String(16), nullable=False)
    note: Mapped[str | None] = mapped_column(String(240), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class TransportDeliveryProof(Base):
    """Note and/or private photo attached when the transporter marks the booking delivered."""

    __tablename__ = "transport_delivery_proof"
    __table_args__ = (
        UniqueConstraint("booking_id", name="uq_transport_delivery_proof_booking_id"),
        CheckConstraint(
            "storage_path IS NOT NULL OR note IS NOT NULL",
            name="proof_has_evidence",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    booking_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("transport_bookings.id", ondelete="CASCADE"), nullable=False
    )
    added_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    storage_path: Mapped[str | None] = mapped_column(String(240), nullable=True)
    mime_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
