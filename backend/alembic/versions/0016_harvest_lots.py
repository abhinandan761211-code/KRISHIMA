"""Harvest lots and listing allocation

Adds ``harvest_lots`` — the produce a farmer actually picked from one crop cycle — and
links listings to a lot so a farmer can never list more than was harvested.

* ``harvest_lots.quantity_kg`` is the harvested quantity in kg (the entered unit is kept
  in ``input_quantity`` / ``input_unit``).
* ``harvest_lots.allocated_kg`` is the kg held by the lot's **live** listings; the CHECK
  keeps ``0 <= allocated_kg <= quantity_kg``.
* ``crop_listings.harvest_lot_id`` (nullable, ``ON DELETE SET NULL``) links a listing to
  its lot; ``crop_listings.allocated_kg`` records how much of the lot that listing holds.

Closing a listing is handled in the service, not here: it releases the unsold, unreserved
stock back to the lot while confirmed/delivered stock stays accounted for.

Existing listings are unaffected: ``harvest_lot_id`` stays NULL and ``allocated_kg``
defaults to 0, so pre-harvest listings keep working exactly as before.

Revision ID: 0016_harvest_lots
Revises: 0015_crop_activities
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016_harvest_lots"
down_revision: str | None = "0015_crop_activities"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "harvest_lots",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("cycle_id", sa.BigInteger(), nullable=False),
        sa.Column("farmer_id", sa.BigInteger(), nullable=False),
        sa.Column("crop", sa.String(length=64), nullable=False),
        sa.Column("grade", sa.String(length=1), nullable=False),
        sa.Column("harvest_date", sa.Date(), nullable=False),
        sa.Column("quantity_kg", sa.Numeric(14, 3), nullable=False),
        sa.Column("input_quantity", sa.Numeric(14, 3), nullable=False),
        sa.Column("input_unit", sa.String(length=16), nullable=False),
        sa.Column("allocated_kg", sa.Numeric(14, 3), server_default="0", nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_harvest_lots"),
        sa.ForeignKeyConstraint(
            ["cycle_id"],
            ["crop_cycles.id"],
            name="fk_harvest_lots_cycle_id_crop_cycles",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["farmer_id"], ["users.id"], name="fk_harvest_lots_farmer_id_users", ondelete="CASCADE"
        ),
        sa.CheckConstraint("quantity_kg > 0", name="ck_harvest_lots_quantity_positive"),
        sa.CheckConstraint("allocated_kg >= 0", name="ck_harvest_lots_allocated_non_negative"),
        sa.CheckConstraint(
            "allocated_kg <= quantity_kg", name="ck_harvest_lots_allocated_within_quantity"
        ),
        sa.CheckConstraint("grade IN ('A', 'B', 'C')", name="ck_harvest_lots_grade_allowed"),
    )
    op.create_index("ix_harvest_lots_farmer_id", "harvest_lots", ["farmer_id"], unique=False)
    op.create_index("ix_harvest_lots_cycle_id", "harvest_lots", ["cycle_id"], unique=False)

    op.add_column("crop_listings", sa.Column("harvest_lot_id", sa.BigInteger(), nullable=True))
    op.add_column(
        "crop_listings",
        sa.Column(
            "allocated_kg", sa.Numeric(14, 3), server_default="0", nullable=False
        ),
    )
    op.create_foreign_key(
        "fk_crop_listings_harvest_lot_id_harvest_lots",
        "crop_listings",
        "harvest_lots",
        ["harvest_lot_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_crop_listings_harvest_lot_id", "crop_listings", ["harvest_lot_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_crop_listings_harvest_lot_id", table_name="crop_listings")
    op.drop_constraint(
        "fk_crop_listings_harvest_lot_id_harvest_lots", "crop_listings", type_="foreignkey"
    )
    op.drop_column("crop_listings", "allocated_kg")
    op.drop_column("crop_listings", "harvest_lot_id")
    op.drop_index("ix_harvest_lots_cycle_id", table_name="harvest_lots")
    op.drop_index("ix_harvest_lots_farmer_id", table_name="harvest_lots")
    op.drop_table("harvest_lots")
