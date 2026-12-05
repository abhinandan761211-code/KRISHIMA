"""Saved addresses for any account, and the pickup's link to one

``saved_addresses`` holds a label, address, village/city, district, six-digit PIN code and
an optional contact number, owned by a ``user_id``. All eight public roles may use it.

``order_pickup_details.source_address_id`` records *which* saved address a pickup was
copied from. It is ``SET NULL`` on delete and is **provenance only**: the pickup's own
``address`` / ``contact_note`` remain the source of truth, so editing or deleting a saved
address never rewrites an existing order's pickup details.

Revision ID: 0033_saved_addresses
Revises: 0032_vehicles
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0033_saved_addresses"
down_revision: str | None = "0032_vehicles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "saved_addresses",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("label", sa.String(length=60), nullable=False),
        sa.Column("address", sa.String(length=240), nullable=False),
        sa.Column("village_or_city", sa.String(length=120), nullable=False),
        sa.Column("district", sa.String(length=96), nullable=False),
        sa.Column("pin_code", sa.String(length=6), nullable=False),
        sa.Column("contact_number", sa.String(length=20), nullable=True),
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
            "length(btrim(label)) > 0", name="ck_saved_addresses_label_not_blank"
        ),
        sa.CheckConstraint(
            "length(btrim(address)) > 0", name="ck_saved_addresses_address_not_blank"
        ),
        sa.CheckConstraint(
            "length(btrim(district)) > 0", name="ck_saved_addresses_district_not_blank"
        ),
        sa.CheckConstraint(
            "pin_code ~ '^[0-9]{6}$'", name="ck_saved_addresses_pin_code_format"
        ),
    )
    op.create_index("ix_saved_addresses_user_id", "saved_addresses", ["user_id"])

    op.add_column(
        "order_pickup_details",
        sa.Column(
            "source_address_id",
            sa.BigInteger(),
            sa.ForeignKey("saved_addresses.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("order_pickup_details", "source_address_id")
    op.drop_index("ix_saved_addresses_user_id", table_name="saved_addresses")
    op.drop_table("saved_addresses")
