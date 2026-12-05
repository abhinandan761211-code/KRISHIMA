"""Listing photos and buyer offers on crop listings (Sell My Crops)

Purely additive, so an upgrade over existing data is safe:

* ``listing_photos`` — private-bucket photo attachments for a crop listing, ordered;
* ``listing_offers`` — a **buyer's** proposal to buy from a listing (the mirror of the
  farmer offers on a purchase request), one pending per buyer per listing;
* ``listing_offer_counters`` — a farmer's price-only counter on a buyer offer, at most one
  open per offer;
* ``orders.listing_offer_id`` — the accepted listing offer that produced an order. It is a
  **separate nullable column** from ``orders.offer_id`` (which references ``purchase_offers``)
  and is unique, so a retried acceptance returns the original order instead of reserving
  stock twice.

Revision ID: e0508e9f3b11
Revises: 0038_government_schemes
Create Date: 2026-12-04 18:37:26.293281
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e0508e9f3b11"
down_revision: str | None = "0038_government_schemes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "listing_offers",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "listing_id",
            sa.BigInteger(),
            sa.ForeignKey("crop_listings.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "buyer_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "farmer_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("quantity_kg", sa.Numeric(14, 3), nullable=False),
        sa.Column("price_per_kg", sa.Numeric(12, 2), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False, server_default="pending"),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "decided_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'declined', 'withdrawn', 'superseded', 'countered')",
            name="ck_listing_offers_status_allowed",
        ),
        sa.CheckConstraint("price_per_kg > 0", name="ck_listing_offers_price_positive"),
        sa.CheckConstraint("quantity_kg > 0", name="ck_listing_offers_quantity_positive"),
    )
    op.create_index("ix_listing_offers_listing_id", "listing_offers", ["listing_id"])
    op.create_index("ix_listing_offers_buyer_id", "listing_offers", ["buyer_id"])
    op.create_index("ix_listing_offers_farmer_id", "listing_offers", ["farmer_id"])
    # One *pending* offer per buyer per listing, enforced under contention.
    op.create_index(
        "uq_listing_offers_one_pending",
        "listing_offers",
        ["listing_id", "buyer_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )

    op.create_table(
        "listing_photos",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "listing_id",
            sa.BigInteger(),
            sa.ForeignKey("crop_listings.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # Server-generated path inside the private listing-photo bucket.
        sa.Column("storage_path", sa.String(length=240), nullable=False),
        sa.Column("mime_type", sa.String(length=32), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("position >= 0", name="ck_listing_photos_position_non_negative"),
        sa.CheckConstraint("size_bytes > 0", name="ck_listing_photos_size_positive"),
    )
    op.create_index("ix_listing_photos_listing_id", "listing_photos", ["listing_id"])
    op.create_index(
        "uq_listing_photos_listing_position",
        "listing_photos",
        ["listing_id", "position"],
        unique=True,
    )

    op.create_table(
        "listing_offer_counters",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "offer_id",
            sa.BigInteger(),
            sa.ForeignKey("listing_offers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "listing_id",
            sa.BigInteger(),
            sa.ForeignKey("crop_listings.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "farmer_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "buyer_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("original_price_per_kg", sa.Numeric(12, 2), nullable=False),
        sa.Column("proposed_price_per_kg", sa.Numeric(12, 2), nullable=False),
        sa.Column("quantity_kg", sa.Numeric(14, 3), nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=12), nullable=False, server_default="open"),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "decided_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "agreed_offer_id",
            sa.BigInteger(),
            sa.ForeignKey("listing_offers.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "status IN ('open', 'agreed', 'declined', 'withdrawn')",
            name="ck_listing_offer_counters_status_allowed",
        ),
        sa.CheckConstraint(
            "proposed_price_per_kg > 0", name="ck_listing_offer_counters_price_positive"
        ),
    )
    op.create_index(
        "ix_listing_offer_counters_offer_id", "listing_offer_counters", ["offer_id"]
    )
    op.create_index(
        "ix_listing_offer_counters_listing_id", "listing_offer_counters", ["listing_id"]
    )
    op.create_index(
        "uq_listing_offer_counters_one_open",
        "listing_offer_counters",
        ["offer_id"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )

    op.add_column("orders", sa.Column("listing_offer_id", sa.BigInteger(), nullable=True))
    op.create_unique_constraint("uq_orders_listing_offer_id", "orders", ["listing_offer_id"])
    op.create_foreign_key(
        op.f("fk_orders_listing_offer_id_listing_offers"),
        "orders",
        "listing_offers",
        ["listing_offer_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_orders_listing_offer_id_listing_offers"), "orders", type_="foreignkey"
    )
    op.drop_constraint("uq_orders_listing_offer_id", "orders", type_="unique")
    op.drop_column("orders", "listing_offer_id")

    op.drop_index(
        "uq_listing_offer_counters_one_open",
        table_name="listing_offer_counters",
        postgresql_where=sa.text("status = 'open'"),
    )
    op.drop_index("ix_listing_offer_counters_listing_id", table_name="listing_offer_counters")
    op.drop_index("ix_listing_offer_counters_offer_id", table_name="listing_offer_counters")
    op.drop_table("listing_offer_counters")

    op.drop_index("uq_listing_photos_listing_position", table_name="listing_photos")
    op.drop_index("ix_listing_photos_listing_id", table_name="listing_photos")
    op.drop_table("listing_photos")

    op.drop_index(
        "uq_listing_offers_one_pending",
        table_name="listing_offers",
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.drop_index("ix_listing_offers_farmer_id", table_name="listing_offers")
    op.drop_index("ix_listing_offers_buyer_id", table_name="listing_offers")
    op.drop_index("ix_listing_offers_listing_id", table_name="listing_offers")
    op.drop_table("listing_offers")
