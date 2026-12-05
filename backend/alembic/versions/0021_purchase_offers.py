"""Farmer offers on purchase requests

Adds ``purchase_offers``: one row per proposal from a farmer against a buyer's purchase
request, made from one of the farmer's own listings.

* ``quantity_kg`` / ``price_per_kg`` are the offer's terms; the buyer's request bounds both
  (enforced by the API).
* ``district`` snapshots the listing's pickup district so the buyer sees where the goods
  are even if the listing is edited later.
* ``status`` is ``pending`` -> ``declined`` (buyer) | ``withdrawn`` (farmer). History rows
  are kept for the two parties, never deleted.
* One **pending** offer per farmer per request, enforced by a partial unique index so
  declined/withdrawn history never blocks a later proposal.

Nothing here reserves stock: an offer is a proposal, and acceptance (a later feature) will
reserve through the normal order workflow.

Revision ID: 0021_purchase_offers
Revises: 0020_purchase_requests
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021_purchase_offers"
down_revision: str | None = "0020_purchase_requests"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "purchase_offers",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("request_id", sa.BigInteger(), nullable=False),
        sa.Column("farmer_id", sa.BigInteger(), nullable=False),
        sa.Column("listing_id", sa.BigInteger(), nullable=False),
        sa.Column("district", sa.String(length=96), nullable=False),
        sa.Column("quantity_kg", sa.Numeric(14, 3), nullable=False),
        sa.Column("price_per_kg", sa.Numeric(12, 2), nullable=False),
        sa.Column("status", sa.String(length=12), server_default="pending", nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_purchase_offers"),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["purchase_requests.id"],
            name="fk_purchase_offers_request_id_purchase_requests",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["farmer_id"],
            ["users.id"],
            name="fk_purchase_offers_farmer_id_users",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["listing_id"],
            ["crop_listings.id"],
            name="fk_purchase_offers_listing_id_crop_listings",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"],
            ["users.id"],
            name="fk_purchase_offers_decided_by_users",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint("quantity_kg > 0", name="ck_purchase_offers_quantity_positive"),
        sa.CheckConstraint("price_per_kg > 0", name="ck_purchase_offers_price_positive"),
        sa.CheckConstraint(
            "status IN ('pending', 'declined', 'withdrawn')",
            name="ck_purchase_offers_status_allowed",
        ),
    )
    op.create_index("ix_purchase_offers_request_id", "purchase_offers", ["request_id"], unique=False)
    op.create_index("ix_purchase_offers_farmer_id", "purchase_offers", ["farmer_id"], unique=False)
    # At most one pending offer per farmer per request.
    op.create_index(
        "uq_purchase_offers_one_pending",
        "purchase_offers",
        ["request_id", "farmer_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )


def downgrade() -> None:
    op.drop_index("uq_purchase_offers_one_pending", table_name="purchase_offers")
    op.drop_index("ix_purchase_offers_farmer_id", table_name="purchase_offers")
    op.drop_index("ix_purchase_offers_request_id", table_name="purchase_offers")
    op.drop_table("purchase_offers")
