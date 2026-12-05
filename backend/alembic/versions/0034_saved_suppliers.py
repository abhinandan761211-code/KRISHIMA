"""Saved suppliers: a buyer or retailer bookmarking a farmer

``saved_suppliers`` holds one row per (owner, supplier) pair. The unique constraint
``uq_saved_suppliers_owner_supplier`` is the "at most one record" rule, so a repeated save
cannot create a duplicate.

Both links are ``ON DELETE CASCADE``: deleting either account removes the bookmark, which
has no meaning without both parties.

The farmer's name and active-listing count are **derived at request time** from
``crop_listings`` (the same ``status = 'active'`` rule the marketplace uses), so nothing
here goes stale.

Revision ID: 0034_saved_suppliers
Revises: 0033_saved_addresses
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0034_saved_suppliers"
down_revision: str | None = "0033_saved_addresses"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "saved_suppliers",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "owner_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "supplier_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "owner_id", "supplier_id", name="uq_saved_suppliers_owner_supplier"
        ),
    )
    op.create_index("ix_saved_suppliers_owner_id", "saved_suppliers", ["owner_id"])


def downgrade() -> None:
    op.drop_index("ix_saved_suppliers_owner_id", table_name="saved_suppliers")
    op.drop_table("saved_suppliers")
