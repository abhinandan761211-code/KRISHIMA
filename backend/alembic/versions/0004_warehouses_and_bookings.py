"""Create warehouses and warehouse_bookings

Revision ID: 0004_warehouses_and_bookings
Revises: 0003_orders_and_shipments
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_warehouses_and_bookings"
down_revision: str | None = "0003_orders_and_shipments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "warehouses",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("operator_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("district", sa.String(length=96), nullable=False),
        sa.Column("storage_type", sa.String(length=8), nullable=False),
        sa.Column("capacity_kg", sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column("rate_per_kg_per_day", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_warehouses"),
        sa.ForeignKeyConstraint(
            ["operator_id"], ["users.id"], name="fk_warehouses_operator_id_users",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("capacity_kg > 0", name="ck_warehouses_capacity_positive"),
        sa.CheckConstraint("rate_per_kg_per_day > 0", name="ck_warehouses_rate_positive"),
        sa.CheckConstraint(
            "storage_type IN ('dry', 'cold')", name="ck_warehouses_storage_type_allowed"
        ),
    )
    op.create_index(
        "ix_warehouses_search",
        "warehouses",
        ["is_active", "district", "storage_type"],
        unique=False,
    )
    op.create_index("ix_warehouses_operator_id", "warehouses", ["operator_id"], unique=False)

    op.create_table(
        "warehouse_bookings",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("warehouse_id", sa.BigInteger(), nullable=False),
        sa.Column("requester_id", sa.BigInteger(), nullable=False),
        sa.Column("warehouse_name", sa.String(length=120), nullable=False),
        sa.Column("quantity_kg", sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column("rate_per_kg_per_day", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("total_amount", sa.Numeric(precision=16, scale=2), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="requested", nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_by", sa.String(length=16), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_warehouse_bookings"),
        sa.ForeignKeyConstraint(
            ["warehouse_id"], ["warehouses.id"],
            name="fk_warehouse_bookings_warehouse_id_warehouses",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["requester_id"], ["users.id"],
            name="fk_warehouse_bookings_requester_id_users",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("quantity_kg > 0", name="ck_warehouse_bookings_quantity_positive"),
        sa.CheckConstraint("rate_per_kg_per_day > 0", name="ck_warehouse_bookings_rate_positive"),
        sa.CheckConstraint("total_amount >= 0", name="ck_warehouse_bookings_total_non_negative"),
        sa.CheckConstraint("end_date > start_date", name="ck_warehouse_bookings_date_range_valid"),
        sa.CheckConstraint(
            "status IN ('requested', 'confirmed', 'cancelled')",
            name="ck_warehouse_bookings_status_allowed",
        ),
    )
    op.create_index(
        "ix_bookings_warehouse_dates",
        "warehouse_bookings",
        ["warehouse_id", "status", "start_date", "end_date"],
        unique=False,
    )
    op.create_index("ix_bookings_requester_id", "warehouse_bookings", ["requester_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_bookings_requester_id", table_name="warehouse_bookings")
    op.drop_index("ix_bookings_warehouse_dates", table_name="warehouse_bookings")
    op.drop_table("warehouse_bookings")
    op.drop_index("ix_warehouses_operator_id", table_name="warehouses")
    op.drop_index("ix_warehouses_search", table_name="warehouses")
    op.drop_table("warehouses")
