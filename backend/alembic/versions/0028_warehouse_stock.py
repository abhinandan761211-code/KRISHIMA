"""Warehouse physical stock: received lots and inward/outward movements

Adds two append-only tables on top of the existing bookings:

* ``warehouse_stock_lots`` — a crop/grade received against one confirmed booking, with
  ``received_kg``. Remaining stock is derived, never stored as a running balance.
* ``warehouse_stock_movements`` — every ``in`` / ``out`` against a lot, with the actor and
  a per-operator ``idempotency_key`` so a retried submission returns the first movement.

Capacity is unaffected here: the booking's reserved ``quantity_kg`` and the warehouse's
``capacity_kg`` are still the figures the service checks against.

Revision ID: 0028_warehouse_stock
Revises: 0027_staff_permissions
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0028_warehouse_stock"
down_revision: str | None = "0027_staff_permissions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

QUANTITY_KG = sa.Numeric(14, 3)


def upgrade() -> None:
    op.create_table(
        "warehouse_stock_lots",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "booking_id",
            sa.BigInteger(),
            sa.ForeignKey("warehouse_bookings.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "warehouse_id",
            sa.BigInteger(),
            sa.ForeignKey("warehouses.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "requester_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("crop", sa.String(length=64), nullable=False),
        sa.Column("grade", sa.String(length=1), nullable=False),
        sa.Column("received_kg", QUANTITY_KG, nullable=False),
        sa.Column(
            "received_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("received_kg > 0", name="ck_stock_lots_received_positive"),
        sa.CheckConstraint("grade IN ('A', 'B', 'C')", name="ck_stock_lots_grade_allowed"),
        sa.CheckConstraint(
            "length(btrim(crop)) > 0", name="ck_stock_lots_crop_not_blank"
        ),
    )
    op.create_index("ix_stock_lots_warehouse_id", "warehouse_stock_lots", ["warehouse_id"])
    op.create_index("ix_stock_lots_booking_id", "warehouse_stock_lots", ["booking_id"])

    op.create_table(
        "warehouse_stock_movements",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "lot_id",
            sa.BigInteger(),
            sa.ForeignKey("warehouse_stock_lots.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "warehouse_id",
            sa.BigInteger(),
            sa.ForeignKey("warehouses.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "booking_id",
            sa.BigInteger(),
            sa.ForeignKey("warehouse_bookings.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "requester_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("direction", sa.String(length=3), nullable=False),
        sa.Column("quantity_kg", QUANTITY_KG, nullable=False),
        sa.Column(
            "actor_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("quantity_kg > 0", name="ck_stock_movements_quantity_positive"),
        sa.CheckConstraint(
            "direction IN ('in', 'out')", name="ck_stock_movements_direction_allowed"
        ),
        sa.UniqueConstraint(
            "actor_id",
            "idempotency_key",
            name="uq_stock_movements_actor_idempotency_key",
        ),
    )
    op.create_index("ix_stock_movements_lot_id", "warehouse_stock_movements", ["lot_id"])
    op.create_index(
        "ix_stock_movements_warehouse_id", "warehouse_stock_movements", ["warehouse_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_stock_movements_warehouse_id", table_name="warehouse_stock_movements")
    op.drop_index("ix_stock_movements_lot_id", table_name="warehouse_stock_movements")
    op.drop_table("warehouse_stock_movements")
    op.drop_index("ix_stock_lots_booking_id", table_name="warehouse_stock_lots")
    op.drop_index("ix_stock_lots_warehouse_id", table_name="warehouse_stock_lots")
    op.drop_table("warehouse_stock_lots")
