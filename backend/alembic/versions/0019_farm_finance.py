"""Farm finance entries

Adds ``farm_finance_entries``: one income or expense line per row, attached to a farm (and
denormalised to its farmer so list, filter and ownership queries are a single indexed
predicate).

* ``amount`` is ``NUMERIC(14, 2)`` INR — exact decimal money, never a float.
* ``kind`` (``income`` / ``expense``) carries the direction, so every amount is strictly
  positive and totals are plain sums.
* A CHECK keeps ``category`` inside its own kind's vocabulary (``seeds`` is never income).
* ``entry_date`` is date-only; the API defaults the range to the current India month.

No existing table changes. Rows are deleted with their farm (``ON DELETE CASCADE``).

Revision ID: 0019_farm_finance
Revises: 0018_soil_report_attachment
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019_farm_finance"
down_revision: str | None = "0018_soil_report_attachment"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INCOME = ("crop_sale", "subsidy", "rental_income", "other")
EXPENSE = ("seeds", "fertiliser", "labour", "equipment", "transport", "irrigation", "pesticide", "other")


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def upgrade() -> None:
    op.create_table(
        "farm_finance_entries",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("farm_id", sa.BigInteger(), nullable=False),
        sa.Column("farmer_id", sa.BigInteger(), nullable=False),
        sa.Column("entry_date", sa.Date(), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("category", sa.String(length=24), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_farm_finance_entries"),
        sa.ForeignKeyConstraint(
            ["farm_id"],
            ["farms.id"],
            name="fk_farm_finance_entries_farm_id_farms",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["farmer_id"],
            ["users.id"],
            name="fk_farm_finance_entries_farmer_id_users",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("kind IN ('income', 'expense')", name="ck_farm_finance_entries_kind_allowed"),
        sa.CheckConstraint(
            f"category IN ({_in(sorted(set(INCOME) | set(EXPENSE)))})",
            name="ck_farm_finance_entries_category_allowed",
        ),
        sa.CheckConstraint("amount > 0", name="ck_farm_finance_entries_amount_positive"),
        sa.CheckConstraint(
            f"(kind = 'income' AND category IN ({_in(INCOME)})) "
            f"OR (kind = 'expense' AND category IN ({_in(EXPENSE)}))",
            name="ck_farm_finance_entries_category_matches_kind",
        ),
    )
    op.create_index(
        "ix_farm_finance_entries_farm_id",
        "farm_finance_entries",
        ["farm_id", "entry_date"],
        unique=False,
    )
    op.create_index(
        "ix_farm_finance_entries_farmer_id",
        "farm_finance_entries",
        ["farmer_id", "entry_date"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_farm_finance_entries_farmer_id", table_name="farm_finance_entries")
    op.drop_index("ix_farm_finance_entries_farm_id", table_name="farm_finance_entries")
    op.drop_table("farm_finance_entries")
