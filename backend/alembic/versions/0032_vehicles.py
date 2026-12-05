"""Transporter vehicles and the vehicle a shipment carries

Two changes:

* ``vehicles`` — a transporter's fleet: registration number (unique), type, positive load
  capacity in kg, and an ``is_active`` flag used as "paused";
* ``shipments.vehicle_*`` — a **snapshot** of the vehicle assigned to a shipment, written
  when it is assigned. Storing the details on the shipment (rather than only the FK) is
  what lets a completed shipment keep the exact registration, type and capacity that made
  the trip, even if the vehicle is renamed, re-typed, paused or later removed.

Vehicle assignment is optional: every ``vehicle_*`` column is nullable, so existing
shipments and shipments without a vehicle remain valid.

Revision ID: 0032_vehicles
Revises: 0031_equipment_maintenance
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0032_vehicles"
down_revision: str | None = "0031_equipment_maintenance"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "vehicles",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "transporter_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("registration_number", sa.String(length=24), nullable=False),
        sa.Column("vehicle_type", sa.String(length=24), nullable=False),
        sa.Column("capacity_kg", sa.Numeric(14, 3), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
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
        sa.CheckConstraint("capacity_kg > 0", name="ck_vehicles_capacity_positive"),
        sa.CheckConstraint(
            "vehicle_type IN ('truck', 'tempo', 'tractor_trolley', 'pickup', 'van', 'other')",
            name="ck_vehicles_type_allowed",
        ),
        sa.UniqueConstraint("registration_number", name="uq_vehicles_registration_number"),
    )
    op.create_index("ix_vehicles_transporter_id", "vehicles", ["transporter_id"])

    # Optional vehicle on a shipment, with its details snapshotted at assignment time.
    op.add_column(
        "shipments",
        sa.Column(
            "vehicle_id",
            sa.BigInteger(),
            sa.ForeignKey("vehicles.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "shipments", sa.Column("vehicle_registration_number", sa.String(length=24), nullable=True)
    )
    op.add_column("shipments", sa.Column("vehicle_type", sa.String(length=24), nullable=True))
    op.add_column(
        "shipments", sa.Column("vehicle_capacity_kg", sa.Numeric(14, 3), nullable=True)
    )
    op.add_column(
        "shipments", sa.Column("vehicle_assigned_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("shipments", "vehicle_assigned_at")
    op.drop_column("shipments", "vehicle_capacity_kg")
    op.drop_column("shipments", "vehicle_type")
    op.drop_column("shipments", "vehicle_registration_number")
    op.drop_column("shipments", "vehicle_id")
    op.drop_index("ix_vehicles_transporter_id", table_name="vehicles")
    op.drop_table("vehicles")
