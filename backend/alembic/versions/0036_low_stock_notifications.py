"""Low-stock notification kind for shop products

Extends the existing ``notifications`` table so a shop owner can be told when a published
product moves to or below its ``low_stock_threshold``:

* ``kind`` gains ``low_stock``;
* ``event_key`` widens to 160 characters — a stock notification is keyed by product *and* a
  per-product sequence (``product:{id}:low_stock:{n}``), which no longer fits 96;
* ``product_id`` (nullable, ``ON DELETE CASCADE``) points at the ``shop_products`` row — the
  notifications table had no product column, and a shop notice is about a product, not an order.

The event key makes the alert happen once per low period: the first stock movement that brings
the product to or below its threshold writes one row (``...:1``); later movements while it stays
low never reach the writer (the caller only fires on an above → at/below transition).
Restocking to the threshold or above makes the next fall a new low period, so it writes the
next key (``...:2``) and a fresh alert.

Revision ID: 0036_low_stock_notifications
Revises: 0035_low_stock_threshold
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0036_low_stock_notifications"
down_revision: str | None = "0035_low_stock_threshold"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS_BEFORE = (
    "'order_requested', 'order_confirmed', 'order_cancelled', "
    "'order_completed', 'shipment_assigned', 'shipment_status', "
    "'pickup_details', 'receipt_confirmed', 'issue_reported', "
    "'issue_responded', 'issue_closed', 'payment_submitted', 'payment_confirmed', "
    "'quote_received', 'quote_accepted', 'quote_declined', 'delivery_proof', "
    "'post_hidden', 'post_restored'"
)
_KINDS_AFTER = _KINDS_BEFORE + ", 'low_stock'"


def upgrade() -> None:
    op.add_column("notifications", sa.Column("product_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_notifications_product_id_shop_products",
        "notifications",
        "shop_products",
        ["product_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.alter_column(
        "notifications",
        "event_key",
        existing_type=sa.String(length=96),
        type_=sa.String(length=160),
        existing_nullable=False,
    )

    # Naming convention: ``create_check_constraint`` prefixes a bare name as
    # ``ck_notifications_<name>``. To end up with exactly ``ck_notifications_kind_allowed``
    # (the name the earlier notification migrations left), use raw DDL for both sides.
    op.execute("ALTER TABLE notifications DROP CONSTRAINT ck_notifications_kind_allowed")
    op.execute(
        "ALTER TABLE notifications ADD CONSTRAINT ck_notifications_kind_allowed "
        f"CHECK (kind IN ({_KINDS_AFTER}))"
    )


def downgrade() -> None:
    # Every low-stock row must go before the narrower key/kind can be restored.
    op.execute("DELETE FROM notifications WHERE kind = 'low_stock'")

    op.execute("ALTER TABLE notifications DROP CONSTRAINT ck_notifications_kind_allowed")
    op.execute(
        "ALTER TABLE notifications ADD CONSTRAINT ck_notifications_kind_allowed "
        f"CHECK (kind IN ({_KINDS_BEFORE}))"
    )

    op.alter_column(
        "notifications",
        "event_key",
        existing_type=sa.String(length=160),
        type_=sa.String(length=96),
        existing_nullable=False,
    )
    op.drop_constraint(
        "fk_notifications_product_id_shop_products", "notifications", type_="foreignkey"
    )
    op.drop_column("notifications", "product_id")
