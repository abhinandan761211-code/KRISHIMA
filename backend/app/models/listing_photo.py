"""Crop-listing photos (Sell My Crops).

One row per photo attached to a crop listing. Photos live in a **private** Supabase Storage
bucket; only the server-generated ``storage_path`` is stored here, and clients read the image
back through a short-lived signed URL (see :mod:`app.services.listing_photos`).

This is a **separate table**, not a JSON column on ``crop_listings``: an append-only photo
table means an upload can be verified and attached without rewriting the listing row, and the
order of photos is stable. The listing itself is untouched by a photo upload.
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ListingPhoto(Base):
    __tablename__ = "listing_photos"
    __table_args__ = (
        CheckConstraint("size_bytes > 0", name="size_positive"),
        CheckConstraint("position >= 0", name="position_non_negative"),
        # One photo per (listing, position): keeps the gallery order unambiguous.
        Index(
            "uq_listing_photos_listing_position",
            "listing_id",
            "position",
            unique=True,
        ),
        Index("ix_listing_photos_listing_id", "listing_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    listing_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("crop_listings.id", ondelete="CASCADE"), nullable=False
    )
    # Server-generated path inside the private listing-photo bucket; never a client value.
    storage_path: Mapped[str] = mapped_column(String(240), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(32), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # Gallery order, 0-based, assigned by the server when the photo is attached.
    position: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
