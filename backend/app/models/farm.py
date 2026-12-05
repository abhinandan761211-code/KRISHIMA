"""Farm and crop-cycle records for the Farmer workspace (Phase 13).

A farmer owns many farms; a farm holds many crop cycles (one crop, one season). Both are
private to their owner: the API answers **404** for anyone else's record, following the
same convention as listings and orders.

Areas are stored twice, deliberately:
* ``area`` + ``area_unit`` — what the farmer typed (``acres`` or ``hectares``);
* ``area_acres`` — the canonical value, so totals and comparisons never mix units
  (1 hectare = 2.47105 acres).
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
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

AREA = Numeric(12, 3)
AREA_ACRES = Numeric(14, 4)


class Farm(Base):
    __tablename__ = "farms"
    __table_args__ = (
        CheckConstraint("area > 0", name="area_positive"),
        CheckConstraint("area_unit IN ('acres', 'hectares')", name="area_unit_allowed"),
        CheckConstraint("area_acres > 0", name="area_acres_positive"),
        # Two farms for the same farmer cannot share a name — a farmer identifying farms
        # by name in a list needs that to be unambiguous.
        UniqueConstraint("farmer_id", "name", name="uq_farms_farmer_name"),
        Index("ix_farms_farmer_id", "farmer_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    farmer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    village: Mapped[str] = mapped_column(String(120), nullable=False)
    # Stored lower-cased/trimmed, like listing districts.
    district: Mapped[str] = mapped_column(String(96), nullable=False)

    area: Mapped[Decimal] = mapped_column(AREA, nullable=False)
    area_unit: Mapped[str] = mapped_column(String(12), nullable=False)
    area_acres: Mapped[Decimal] = mapped_column(AREA_ACRES, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class CropCycle(Base):
    __tablename__ = "crop_cycles"
    __table_args__ = (
        CheckConstraint("status IN ('planned', 'growing', 'harvested')", name="status_allowed"),
        CheckConstraint("area > 0", name="area_positive"),
        CheckConstraint("area_acres > 0", name="area_acres_positive"),
        # Harvest can never precede sowing. Dates are date-only, so no timezone applies.
        CheckConstraint(
            "expected_harvest_date IS NULL OR expected_harvest_date >= sowing_date",
            name="expected_after_sowing",
        ),
        CheckConstraint(
            "actual_harvest_date IS NULL OR actual_harvest_date >= sowing_date",
            name="actual_after_sowing",
        ),
        # A harvested cycle always has its real harvest date; others never do.
        CheckConstraint(
            "status <> 'harvested' OR actual_harvest_date IS NOT NULL",
            name="harvested_requires_actual_date",
        ),
        CheckConstraint(
            "status = 'harvested' OR actual_harvest_date IS NULL",
            name="actual_date_only_when_harvested",
        ),
        Index("ix_crop_cycles_farm_id", "farm_id"),
        Index("ix_crop_cycles_farmer_id", "farmer_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    farm_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("farms.id", ondelete="CASCADE"), nullable=False
    )
    # Denormalised owner, so ownership checks never need to join through the farm.
    farmer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    crop: Mapped[str] = mapped_column(String(64), nullable=False)
    variety: Mapped[str | None] = mapped_column(String(120), nullable=True)

    sowing_date: Mapped[date] = mapped_column(Date, nullable=False)
    expected_harvest_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    actual_harvest_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    # Area under this cycle, in the farm's unit and as canonical acres. Used to stop a
    # farm being over-committed while cycles are planned or growing.
    area: Mapped[Decimal] = mapped_column(AREA, nullable=False)
    area_acres: Mapped[Decimal] = mapped_column(AREA_ACRES, nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="planned")

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
