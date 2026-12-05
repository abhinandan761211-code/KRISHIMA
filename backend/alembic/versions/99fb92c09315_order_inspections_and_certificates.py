"""Order inspections and certificates (Buyer Workspace)

Purely additive: two new order-linked tables, both empty on upgrade, so existing rows and
callers are untouched.

* ``order_inspections`` — a quality/quantity inspection (result, optional grade, notes and an
  optional private attachment) recorded by a party to the order.
* ``order_certificates`` — a certificate (organic, residue-free, lab test…) with issuer,
  validity window and an optional private attachment.

Attachments use the private delivery-proof bucket and are exposed only through short-lived
signed URLs to the order's two parties.

Revision ID: 99fb92c09315
Revises: 2752761de8c7
Create Date: 2026-12-04 20:02:53.099916
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "99fb92c09315"
down_revision: str | None = "2752761de8c7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "order_certificates",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "order_id",
            sa.BigInteger(),
            sa.ForeignKey("orders.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "added_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("issuer", sa.String(length=160), nullable=False),
        sa.Column("reference_number", sa.String(length=80), nullable=True),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("storage_path", sa.String(length=240), nullable=True),
        sa.Column("mime_type", sa.String(length=64), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "kind IN ('organic', 'residue_free', 'lab_test', 'quality_grade', 'other')",
            name="ck_order_certificates_kind_allowed",
        ),
        sa.CheckConstraint(
            "storage_path IS NULL OR mime_type IS NOT NULL",
            name="ck_order_certificates_attachment_needs_mime",
        ),
        sa.CheckConstraint(
            "valid_until IS NULL OR valid_from IS NULL OR valid_until >= valid_from",
            name="ck_order_certificates_validity",
        ),
    )
    op.create_index("ix_order_certificates_order_id", "order_certificates", ["order_id"])

    op.create_table(
        "order_inspections",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "order_id",
            sa.BigInteger(),
            sa.ForeignKey("orders.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "recorded_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("inspector_name", sa.String(length=120), nullable=False),
        sa.Column("result", sa.String(length=24), nullable=False),
        sa.Column("grade", sa.String(length=1), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("storage_path", sa.String(length=240), nullable=True),
        sa.Column("mime_type", sa.String(length=64), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "grade IS NULL OR grade IN ('A', 'B', 'C')",
            name="ck_order_inspections_grade_allowed",
        ),
        sa.CheckConstraint(
            "result IN ('passed', 'passed_with_notes', 'failed', 'pending')",
            name="ck_order_inspections_result_allowed",
        ),
        sa.CheckConstraint(
            "storage_path IS NULL OR mime_type IS NOT NULL",
            name="ck_order_inspections_attachment_needs_mime",
        ),
    )
    op.create_index("ix_order_inspections_order_id", "order_inspections", ["order_id"])


def downgrade() -> None:
    op.drop_index("ix_order_inspections_order_id", table_name="order_inspections")
    op.drop_table("order_inspections")
    op.drop_index("ix_order_certificates_order_id", table_name="order_certificates")
    op.drop_table("order_certificates")
