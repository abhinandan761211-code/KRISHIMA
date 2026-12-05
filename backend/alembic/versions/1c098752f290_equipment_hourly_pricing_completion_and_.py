"""Equipment hourly pricing, completion, and operator-led service quotes

Purely additive and safe over existing data:

* ``equipment.hourly_rate`` / ``minimum_hours`` — optional hourly pricing next to the daily
  rate (both NULL for every existing machine, which keeps the day model unchanged);
* ``equipment_rentals.pricing_unit`` / ``hourly_rate`` / ``rented_hours`` / ``completed_at`` —
  an hourly quote and the return/complete timestamp. Existing rows keep ``pricing_unit NULL``,
  which the API reads as *day*;
* widens the rental status CHECK to allow ``completed``;
* ``service_quotes`` — the request → quote → accept handshake for operator-led services such
  as drone spraying, whose acceptance creates the confirmed rental.

Revision ID: 1c098752f290
Revises: 0abb26dd08fe
Create Date: 2026-12-04 18:54:22.359769
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "1c098752f290"
down_revision: str | None = "0abb26dd08fe"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_RENTAL_STATUSES = "('requested', 'confirmed', 'cancelled')"
_NEW_RENTAL_STATUSES = "('requested', 'confirmed', 'completed', 'cancelled')"


def upgrade() -> None:
    op.create_table(
        "service_quotes",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "equipment_id",
            sa.BigInteger(),
            sa.ForeignKey("equipment.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "requester_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "owner_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("equipment_name", sa.String(length=120), nullable=False),
        sa.Column("district", sa.String(length=96), nullable=False),
        sa.Column("acres", sa.Numeric(12, 3), nullable=False),
        sa.Column("requested_date", sa.Date(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=12), nullable=False, server_default="requested"),
        sa.Column("quoted_amount", sa.Numeric(16, 2), nullable=True),
        sa.Column("quote_note", sa.Text(), nullable=True),
        sa.Column("quoted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "rental_id",
            sa.BigInteger(),
            sa.ForeignKey("equipment_rentals.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "status IN ('requested', 'quoted', 'accepted', 'declined', 'cancelled')",
            name="status_allowed",
        ),
        sa.CheckConstraint("acres > 0", name="acres_positive"),
        sa.CheckConstraint(
            "quoted_amount IS NULL OR quoted_amount > 0", name="quoted_amount_positive"
        ),
    )
    op.create_index("ix_service_quotes_equipment_id", "service_quotes", ["equipment_id"])
    op.create_index("ix_service_quotes_requester_id", "service_quotes", ["requester_id"])
    op.create_index("ix_service_quotes_owner_id", "service_quotes", ["owner_id"])

    op.add_column("equipment", sa.Column("hourly_rate", sa.Numeric(10, 2), nullable=True))
    op.add_column("equipment", sa.Column("minimum_hours", sa.Integer(), nullable=True))
    op.create_check_constraint(
        op.f("ck_equipment_ck_equipment_hourly_rate_positive"),
        "equipment",
        "hourly_rate IS NULL OR hourly_rate > 0",
    )
    op.create_check_constraint(
        op.f("ck_equipment_ck_equipment_minimum_hours_positive"),
        "equipment",
        "minimum_hours IS NULL OR minimum_hours > 0",
    )

    op.add_column(
        "equipment_rentals", sa.Column("pricing_unit", sa.String(length=8), nullable=True)
    )
    op.add_column(
        "equipment_rentals", sa.Column("hourly_rate", sa.Numeric(10, 2), nullable=True)
    )
    op.add_column("equipment_rentals", sa.Column("rented_hours", sa.Integer(), nullable=True))
    op.add_column(
        "equipment_rentals", sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.drop_constraint(
        op.f("ck_equipment_rentals_ck_equipment_rentals_status_allowed"),
        "equipment_rentals",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_equipment_rentals_ck_equipment_rentals_status_allowed"),
        "equipment_rentals",
        f"status IN {_NEW_RENTAL_STATUSES}",
    )
    op.create_check_constraint(
        op.f("ck_equipment_rentals_pricing_unit_allowed"),
        "equipment_rentals",
        "pricing_unit IS NULL OR pricing_unit IN ('day', 'hour')",
    )
    op.create_check_constraint(
        op.f("ck_equipment_rentals_rented_hours_positive"),
        "equipment_rentals",
        "rented_hours IS NULL OR rented_hours > 0",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_equipment_rentals_rented_hours_positive"), "equipment_rentals", type_="check"
    )
    op.drop_constraint(
        op.f("ck_equipment_rentals_pricing_unit_allowed"), "equipment_rentals", type_="check"
    )
    # Revert any completed rentals to confirmed so the old CHECK holds.
    op.execute("UPDATE equipment_rentals SET status = 'confirmed' WHERE status = 'completed'")
    op.drop_constraint(
        op.f("ck_equipment_rentals_ck_equipment_rentals_status_allowed"),
        "equipment_rentals",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_equipment_rentals_ck_equipment_rentals_status_allowed"),
        "equipment_rentals",
        f"status IN {_OLD_RENTAL_STATUSES}",
    )
    op.drop_column("equipment_rentals", "completed_at")
    op.drop_column("equipment_rentals", "rented_hours")
    op.drop_column("equipment_rentals", "hourly_rate")
    op.drop_column("equipment_rentals", "pricing_unit")

    op.drop_constraint(
        op.f("ck_equipment_ck_equipment_minimum_hours_positive"), "equipment", type_="check"
    )
    op.drop_constraint(
        op.f("ck_equipment_ck_equipment_hourly_rate_positive"), "equipment", type_="check"
    )
    op.drop_column("equipment", "minimum_hours")
    op.drop_column("equipment", "hourly_rate")

    op.drop_index("ix_service_quotes_owner_id", table_name="service_quotes")
    op.drop_index("ix_service_quotes_requester_id", table_name="service_quotes")
    op.drop_index("ix_service_quotes_equipment_id", table_name="service_quotes")
    op.drop_table("service_quotes")
