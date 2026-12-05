"""Buyer purchase requests

Adds ``purchase_requests``: one row per request a Buyer or Retailer posts for a crop they
want to buy.

* ``quantity_kg`` is the canonical quantity (the entered kg/quintal value is kept in
  ``input_quantity`` / ``input_unit``), exactly like listings.
* ``max_price_per_kg`` is the ceiling the requester will pay, INR with 2 decimals.
* ``required_by`` is date-only. Whether a request is still *worth showing to farmers* is
  derived from ``status`` + this date in **India time** in the service, not stored, so the
  requester's own history is unaffected by time passing.

No existing table changes. Rows are deleted with their requester (``ON DELETE CASCADE``).

Revision ID: 0020_purchase_requests
Revises: 0019_farm_finance
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020_purchase_requests"
down_revision: str | None = "0019_farm_finance"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "purchase_requests",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("requester_id", sa.BigInteger(), nullable=False),
        sa.Column("crop", sa.String(length=64), nullable=False),
        sa.Column("district", sa.String(length=96), nullable=False),
        sa.Column("quantity_kg", sa.Numeric(14, 3), nullable=False),
        sa.Column("input_quantity", sa.Numeric(14, 3), nullable=False),
        sa.Column("input_unit", sa.String(length=16), nullable=False),
        sa.Column("max_price_per_kg", sa.Numeric(12, 2), nullable=False),
        sa.Column("required_by", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=8), server_default="open", nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_purchase_requests"),
        sa.ForeignKeyConstraint(
            ["requester_id"],
            ["users.id"],
            name="fk_purchase_requests_requester_id_users",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("quantity_kg > 0", name="ck_purchase_requests_quantity_positive"),
        sa.CheckConstraint("max_price_per_kg > 0", name="ck_purchase_requests_price_positive"),
        sa.CheckConstraint(
            "status IN ('open', 'closed')", name="ck_purchase_requests_status_allowed"
        ),
        sa.CheckConstraint(
            "input_unit IN ('kg', 'quintal')", name="ck_purchase_requests_unit_allowed"
        ),
    )
    op.create_index(
        "ix_purchase_requests_search",
        "purchase_requests",
        ["status", "crop", "district"],
        unique=False,
    )
    op.create_index(
        "ix_purchase_requests_requester_id",
        "purchase_requests",
        ["requester_id"],
        unique=False,
    )
    op.create_index(
        "ix_purchase_requests_required_by",
        "purchase_requests",
        ["required_by"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_purchase_requests_required_by", table_name="purchase_requests")
    op.drop_index("ix_purchase_requests_requester_id", table_name="purchase_requests")
    op.drop_index("ix_purchase_requests_search", table_name="purchase_requests")
    op.drop_table("purchase_requests")
