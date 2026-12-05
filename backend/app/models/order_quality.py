"""Order-linked quality records: inspections and certificates (Buyer Workspace).

Both hang off an existing crop order and store private attachments (a lab report / inspection
sheet / certificate) in the delivery-proof bucket, readable only by the two trading parties —
never by a transporter, and never by another buyer.

``order_inspections``
    A quality/quantity inspection: inspector name, what was checked, the finding, an optional
    grade awarded, and an optional attachment. Multiple inspections per order are allowed
    (initial + re-check), each written by a farmer or the buyer who is party to the order.

``order_certificates``
    A certificate (organic, residue-free, lab test…) with issuer and validity window, and an
    optional attachment. Multiple certificates per order are allowed.

Attachments reuse ``services.storage`` and the private ``krishima-delivery-proof`` bucket, the
same pattern as delivery proof and listing photos.
"""

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.order_quality import CERTIFICATE_KINDS, INSPECTION_RESULTS
from app.db.base import Base

_RESULT_SQL = "result IN (" + ", ".join(f"'{r}'" for r in INSPECTION_RESULTS) + ")"
_KIND_SQL = "kind IN (" + ", ".join(f"'{k}'" for k in CERTIFICATE_KINDS) + ")"


class OrderInspection(Base):
    __tablename__ = "order_inspections"
    __table_args__ = (
        CheckConstraint(_RESULT_SQL, name="result_allowed"),
        CheckConstraint("grade IS NULL OR grade IN ('A', 'B', 'C')", name="grade_allowed"),
        CheckConstraint(
            "storage_path IS NULL OR mime_type IS NOT NULL",
            name="attachment_needs_mime",
        ),
        Index("ix_order_inspections_order_id", "order_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False
    )
    # Whoever recorded it (a party to the order).
    recorded_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    inspector_name: Mapped[str] = mapped_column(String(120), nullable=False)
    result: Mapped[str] = mapped_column(String(24), nullable=False)
    # Optional grade the inspection awarded (digest of the listed grade).
    grade: Mapped[str | None] = mapped_column(String(1), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Optional private attachment (sheet / photo of the inspection).
    storage_path: Mapped[str | None] = mapped_column(String(240), nullable=True)
    mime_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class OrderCertificate(Base):
    __tablename__ = "order_certificates"
    __table_args__ = (
        CheckConstraint(_KIND_SQL, name="kind_allowed"),
        CheckConstraint(
            "valid_until IS NULL OR valid_from IS NULL OR valid_until >= valid_from",
            name="validity",
        ),
        CheckConstraint(
            "storage_path IS NULL OR mime_type IS NOT NULL",
            name="attachment_needs_mime",
        ),
        Index("ix_order_certificates_order_id", "order_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False
    )
    added_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    issuer: Mapped[str] = mapped_column(String(160), nullable=False)
    reference_number: Mapped[str | None] = mapped_column(String(80), nullable=True)
    valid_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    valid_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    storage_path: Mapped[str | None] = mapped_column(String(240), nullable=True)
    mime_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
