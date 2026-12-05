"""Transporter vehicles (Phase 32).

A transporter keeps a small fleet and links one **active** vehicle to a shipment before
pickup. Capacity is in whole kilograms, positive, and must cover the shipment's weight.

A vehicle is *paused*, never deleted, so a shipment that referenced it keeps a coherent
record; and the transport snapshot written onto the shipment at assignment time means the
details survive even if the vehicle is renamed or paused later.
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

from app.db.base import Base

# Same precision as shipment quantities elsewhere in the app.
CAPACITY_KG = Numeric(14, 3)

VEHICLE_TYPES = ("truck", "tempo", "tractor_trolley", "pickup", "van", "other")


class Vehicle(Base):
    __tablename__ = "vehicles"
    __table_args__ = (
        CheckConstraint("capacity_kg > 0", name="ck_vehicles_capacity_positive"),
        CheckConstraint(
            "vehicle_type IN ('truck', 'tempo', 'tractor_trolley', 'pickup', 'van', 'other')",
            name="ck_vehicles_type_allowed",
        ),
        # Registration numbers are unique across the fleet that KRISHIMA knows about, so a
        # shipment's reference to "MH15 AB 1234" identifies one physical vehicle.
        UniqueConstraint("registration_number", name="uq_vehicles_registration_number"),
        Index("ix_vehicles_transporter_id", "transporter_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    transporter_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    # Stored upper-cased with single spaces, e.g. "MH15 AB 1234".
    registration_number: Mapped[str] = mapped_column(String(24), nullable=False)
    vehicle_type: Mapped[str] = mapped_column(String(24), nullable=False)
    capacity_kg: Mapped[Decimal] = mapped_column(CAPACITY_KG, nullable=False)
    is_active: Mapped[bool] = mapped_column(nullable=False, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
