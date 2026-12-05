"""Pickup details, buyer receipt and order issues

Adds three tables plus a widened notification ``kind``:

* ``order_pickup_details`` — one row per order (unique), written by the owning
  farmer: a pickup window (instants), an address/landmark and contact instructions.
  Editable until the goods are picked up.
* ``order_pickup_details_history`` — a snapshot per set/change, so the transporter
  and buyer can see what moved.
* ``order_receipts`` — one row per order (unique). The row's existence *is* the
  buyer's \"received\" confirmation, which is what makes a double tap harmless.
* ``order_issues`` — buyer-reported problems (delay, short quantity, quality, other)
  with one farmer response and one buyer close. A partial unique index allows at
  most one live issue per order while still allowing a follow-up after closing.

No existing column or row changes: every new table starts empty, and old orders
simply have no pickup details or receipt until one is written.

Revision ID: 0009_pickup_receipt_issues
Revises: 0008_notifications
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009_pickup_receipt_issues"
down_revision: str | None = "0008_notifications"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS_0008 = (
    "'order_requested', 'order_confirmed', 'order_cancelled', "
    "'order_completed', 'shipment_assigned', 'shipment_status'"
)
_KINDS_0009 = (
    "'order_requested', 'order_confirmed', 'order_cancelled', "
    "'order_completed', 'shipment_assigned', 'shipment_status', "
    "'pickup_details', 'receipt_confirmed', 'issue_reported', "
    "'issue_responded', 'issue_closed'"
)


def upgrade() -> None:
    # ---- pickup details -----------------------------------------------------
    op.create_table(
        "order_pickup_details",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("farmer_id", sa.BigInteger(), nullable=False),
        sa.Column("pickup_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("pickup_to", sa.DateTime(timezone=True), nullable=False),
        sa.Column("address", sa.String(length=240), nullable=False),
        sa.Column("contact_note", sa.String(length=240), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_order_pickup_details"),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name="fk_order_pickup_details_order_id_orders",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["farmer_id"],
            ["users.id"],
            name="fk_order_pickup_details_farmer_id_users",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("order_id", name="uq_order_pickup_details_order_id"),
        sa.CheckConstraint("pickup_to > pickup_from", name="ck_order_pickup_details_window_valid"),
    )

    op.create_table(
        "order_pickup_details_history",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("pickup_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("pickup_to", sa.DateTime(timezone=True), nullable=False),
        sa.Column("address", sa.String(length=240), nullable=False),
        sa.Column("contact_note", sa.String(length=240), nullable=True),
        sa.Column("previous_pickup_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("changed_by", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_order_pickup_details_history"),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name="fk_order_pickup_details_history_order_id_orders",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["changed_by"],
            ["users.id"],
            name="fk_order_pickup_details_history_changed_by_users",
            ondelete="RESTRICT",
        ),
    )
    op.create_index(
        "ix_pickup_history_order_id", "order_pickup_details_history", ["order_id"], unique=False
    )

    # ---- buyer receipt ------------------------------------------------------
    op.create_table(
        "order_receipts",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("buyer_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "confirmed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("note", sa.String(length=240), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_order_receipts"),
        sa.ForeignKeyConstraint(
            ["order_id"], ["orders.id"], name="fk_order_receipts_order_id_orders", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["buyer_id"],
            ["users.id"],
            name="fk_order_receipts_buyer_id_users",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("order_id", name="uq_order_receipts_order_id"),
    )
    op.create_index("ix_order_receipts_buyer_id", "order_receipts", ["buyer_id"], unique=False)

    # ---- order issues -------------------------------------------------------
    op.create_table(
        "order_issues",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("buyer_id", sa.BigInteger(), nullable=False),
        sa.Column("farmer_id", sa.BigInteger(), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("quantity_short_kg", sa.Numeric(precision=14, scale=3), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="open", nullable=False),
        sa.Column("response", sa.Text(), nullable=True),
        sa.Column("responded_by", sa.BigInteger(), nullable=True),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_by", sa.BigInteger(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_order_issues"),
        sa.ForeignKeyConstraint(
            ["order_id"], ["orders.id"], name="fk_order_issues_order_id_orders", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["buyer_id"], ["users.id"], name="fk_order_issues_buyer_id_users", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["farmer_id"], ["users.id"], name="fk_order_issues_farmer_id_users", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["responded_by"],
            ["users.id"],
            name="fk_order_issues_responded_by_users",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["closed_by"], ["users.id"], name="fk_order_issues_closed_by_users", ondelete="RESTRICT"
        ),
        sa.CheckConstraint(
            "category IN ('delay', 'short_quantity', 'quality', 'other')",
            name="ck_order_issues_category_allowed",
        ),
        sa.CheckConstraint(
            "status IN ('open', 'responded', 'closed')",
            name="ck_order_issues_status_allowed",
        ),
        sa.CheckConstraint(
            "quantity_short_kg IS NULL OR quantity_short_kg > 0",
            name="ck_order_issues_short_positive",
        ),
        sa.CheckConstraint(
            "category = 'short_quantity' OR quantity_short_kg IS NULL",
            name="ck_order_issues_short_only_for_short_quantity",
        ),
        sa.CheckConstraint(
            "responded_at IS NULL OR response IS NOT NULL",
            name="ck_order_issues_response_required_with_date",
        ),
    )
    op.create_index("ix_order_issues_order_id", "order_issues", ["order_id"], unique=False)
    op.create_index("ix_order_issues_farmer_id", "order_issues", ["farmer_id"], unique=False)
    op.create_index("ix_order_issues_buyer_id", "order_issues", ["buyer_id"], unique=False)
    # One live issue per order; closing it allows a follow-up later.
    op.create_index(
        "uq_order_issues_one_active",
        "order_issues",
        ["order_id"],
        unique=True,
        postgresql_where=sa.text("status <> 'closed'"),
    )

    # ---- notification kind --------------------------------------------------
    op.drop_constraint("ck_notifications_kind_allowed", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_kind_allowed", "notifications", f"kind IN ({_KINDS_0009})"
    )


def downgrade() -> None:
    # Rows of the new kinds cannot exist under the narrower constraint.
    op.execute(
        "DELETE FROM notifications WHERE kind IN "
        "('pickup_details', 'receipt_confirmed', 'issue_reported', "
        "'issue_responded', 'issue_closed')"
    )
    op.drop_constraint("ck_notifications_kind_allowed", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_kind_allowed", "notifications", f"kind IN ({_KINDS_0008})"
    )

    op.drop_index("uq_order_issues_one_active", table_name="order_issues")
    op.drop_index("ix_order_issues_buyer_id", table_name="order_issues")
    op.drop_index("ix_order_issues_farmer_id", table_name="order_issues")
    op.drop_index("ix_order_issues_order_id", table_name="order_issues")
    op.drop_table("order_issues")

    op.drop_index("ix_order_receipts_buyer_id", table_name="order_receipts")
    op.drop_table("order_receipts")

    op.drop_index("ix_pickup_history_order_id", table_name="order_pickup_details_history")
    op.drop_table("order_pickup_details_history")

    op.drop_table("order_pickup_details")
