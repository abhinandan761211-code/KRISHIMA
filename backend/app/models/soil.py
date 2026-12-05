"""SQLAlchemy model for soil health records (Phase 16).

One row per lab soil test for one farm. Every nutrient value is nullable so a **partial
report** (pH only, or pH + notes) can be stored, and each value keeps the unit printed on
the report beside it. Ownership is denormalised to ``farmer_id`` so API checks never join
through the farm, exactly like crop cycles and harvest lots.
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

# pH: 0–14 with 2 decimals. Nutrients: wide range with 4 decimals (ppm trace figures).
PH = Numeric(4, 2)
NUTRIENT = Numeric(16, 4)


class SoilHealthRecord(Base):
    __tablename__ = "soil_health_records"
    __table_args__ = (
        CheckConstraint("ph IS NULL OR (ph >= 0 AND ph <= 14)", name="ph_in_range"),
        CheckConstraint("nitrogen IS NULL OR nitrogen >= 0", name="nitrogen_non_negative"),
        CheckConstraint("phosphorus IS NULL OR phosphorus >= 0", name="phosphorus_non_negative"),
        CheckConstraint("potassium IS NULL OR potassium >= 0", name="potassium_non_negative"),
        # A unit without its value (or the reverse) would be a half-entered field.
        CheckConstraint(
            "nitrogen IS NULL OR nitrogen_unit IS NOT NULL", name="nitrogen_unit_required"
        ),
        CheckConstraint(
            "phosphorus IS NULL OR phosphorus_unit IS NOT NULL", name="phosphorus_unit_required"
        ),
        CheckConstraint(
            "potassium IS NULL OR potassium_unit IS NOT NULL", name="potassium_unit_required"
        ),
        # A path, a size and a time always travel together: a half-written attachment is a bug.
        CheckConstraint(
            "attachment_path IS NULL OR (attachment_mime IS NOT NULL "
            "AND attachment_size IS NOT NULL AND attachment_uploaded_at IS NOT NULL)",
            name="attachment_complete",
        ),
        Index("ix_soil_health_records_farm_id", "farm_id"),
        Index("ix_soil_health_records_farmer_id", "farmer_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    farm_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("farms.id", ondelete="CASCADE"), nullable=False
    )
    # Denormalised owner, so ownership checks never join through the farm.
    farmer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    # Date-only: a sample is taken on a calendar day, not at an instant.
    sample_date: Mapped[date] = mapped_column(Date, nullable=False)
    lab_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    # Soil Health Card number or lab report reference, as printed.
    reference: Mapped[str | None] = mapped_column(String(120), nullable=True)

    # Every measurement is optional: a report may cover only some of them.
    ph: Mapped[Decimal | None] = mapped_column(PH, nullable=True)

    nitrogen: Mapped[Decimal | None] = mapped_column(NUTRIENT, nullable=True)
    nitrogen_unit: Mapped[str | None] = mapped_column(String(24), nullable=True)
    phosphorus: Mapped[Decimal | None] = mapped_column(NUTRIENT, nullable=True)
    phosphorus_unit: Mapped[str | None] = mapped_column(String(24), nullable=True)
    potassium: Mapped[Decimal | None] = mapped_column(NUTRIENT, nullable=True)
    potassium_unit: Mapped[str | None] = mapped_column(String(24), nullable=True)

    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    # One optional report attachment (Phase 16). The path is server-generated and lives in
    # the private ``krishima-soil-reports`` bucket; the size and MIME are re-checked
    # against storage before they are written here, so a record never claims a file it
    # does not have.
    attachment_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    attachment_mime: Mapped[str | None] = mapped_column(String(64), nullable=True)
    attachment_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    attachment_uploaded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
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
