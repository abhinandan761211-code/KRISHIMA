"""Saved addresses for any account (Phase 33).

Any of the eight public account roles can keep a list of addresses — a farmer's farm gate,
a buyer's warehouse, a transporter's depot. Ownership is a plain ``user_id`` and every
query is scoped by it.

Addresses are **mutable**. That is why a pickup arrangement copies the chosen address's
details onto the order instead of pointing at the row: editing an address later must not
rewrite the pickup details of an order already in flight.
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
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

# E.164-ish with spaces/hyphens allowed; kept deliberately permissive but bounded.
CONTACT_MAX_LENGTH = 20
PIN_CODE_LENGTH = 6


class SavedAddress(Base):
    __tablename__ = "saved_addresses"
    __table_args__ = (
        CheckConstraint("length(btrim(label)) > 0", name="ck_saved_addresses_label_not_blank"),
        CheckConstraint("length(btrim(address)) > 0", name="ck_saved_addresses_address_not_blank"),
        CheckConstraint("length(btrim(district)) > 0", name="ck_saved_addresses_district_not_blank"),
        # Indian PIN codes are exactly six digits.
        CheckConstraint("pin_code ~ '^[0-9]{6}$'", name="ck_saved_addresses_pin_code_format"),
        Index("ix_saved_addresses_user_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # A short name the user recognises: "Home farm", "Bhosari warehouse".
    label: Mapped[str] = mapped_column(String(60), nullable=False)
    address: Mapped[str] = mapped_column(String(240), nullable=False)
    village_or_city: Mapped[str] = mapped_column(String(120), nullable=False)
    # Normalised like every other district in the app (lower-case, single spaces).
    district: Mapped[str] = mapped_column(String(96), nullable=False)
    pin_code: Mapped[str] = mapped_column(String(PIN_CODE_LENGTH), nullable=False)
    contact_number: Mapped[str | None] = mapped_column(
        String(CONTACT_MAX_LENGTH), nullable=True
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
