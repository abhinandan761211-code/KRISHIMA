"""Soil health records

Adds ``soil_health_records``: one lab soil test per row, attached to a farm (and
denormalised to its farmer so ownership checks and list filters are a single predicate).

* Every measurement is nullable — a **partial report** is valid.
* ``ph`` is constrained to ``0–14`` by a CHECK, matching the API validation.
* ``nitrogen``/``phosphorus``/``potassium`` store the value as printed together with the
  ``*_unit`` the lab used (``kg/ha``, ``ppm``, …), so no conversion ever changes the reading.
  A CHECK keeps a value and its unit together.
* ``sample_date`` is date-only; a future date is rejected by the API (India calendar date).

No existing table changes. Rows are deleted with their farm (``ON DELETE CASCADE``).

Revision ID: 0017_soil_health_records
Revises: 0016_harvest_lots
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017_soil_health_records"
down_revision: str | None = "0016_harvest_lots"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "soil_health_records",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("farm_id", sa.BigInteger(), nullable=False),
        sa.Column("farmer_id", sa.BigInteger(), nullable=False),
        sa.Column("sample_date", sa.Date(), nullable=False),
        sa.Column("lab_name", sa.String(length=160), nullable=True),
        sa.Column("reference", sa.String(length=120), nullable=True),
        sa.Column("ph", sa.Numeric(4, 2), nullable=True),
        sa.Column("nitrogen", sa.Numeric(16, 4), nullable=True),
        sa.Column("nitrogen_unit", sa.String(length=24), nullable=True),
        sa.Column("phosphorus", sa.Numeric(16, 4), nullable=True),
        sa.Column("phosphorus_unit", sa.String(length=24), nullable=True),
        sa.Column("potassium", sa.Numeric(16, 4), nullable=True),
        sa.Column("potassium_unit", sa.String(length=24), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_soil_health_records"),
        sa.ForeignKeyConstraint(
            ["farm_id"],
            ["farms.id"],
            name="fk_soil_health_records_farm_id_farms",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["farmer_id"],
            ["users.id"],
            name="fk_soil_health_records_farmer_id_users",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "ph IS NULL OR (ph >= 0 AND ph <= 14)", name="ck_soil_health_records_ph_in_range"
        ),
        sa.CheckConstraint(
            "nitrogen IS NULL OR nitrogen >= 0", name="ck_soil_health_records_nitrogen_non_negative"
        ),
        sa.CheckConstraint(
            "phosphorus IS NULL OR phosphorus >= 0",
            name="ck_soil_health_records_phosphorus_non_negative",
        ),
        sa.CheckConstraint(
            "potassium IS NULL OR potassium >= 0",
            name="ck_soil_health_records_potassium_non_negative",
        ),
        sa.CheckConstraint(
            "nitrogen IS NULL OR nitrogen_unit IS NOT NULL",
            name="ck_soil_health_records_nitrogen_unit_required",
        ),
        sa.CheckConstraint(
            "phosphorus IS NULL OR phosphorus_unit IS NOT NULL",
            name="ck_soil_health_records_phosphorus_unit_required",
        ),
        sa.CheckConstraint(
            "potassium IS NULL OR potassium_unit IS NOT NULL",
            name="ck_soil_health_records_potassium_unit_required",
        ),
    )
    op.create_index(
        "ix_soil_health_records_farm_id", "soil_health_records", ["farm_id"], unique=False
    )
    op.create_index(
        "ix_soil_health_records_farmer_id", "soil_health_records", ["farmer_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_soil_health_records_farmer_id", table_name="soil_health_records")
    op.drop_index("ix_soil_health_records_farm_id", table_name="soil_health_records")
    op.drop_table("soil_health_records")
