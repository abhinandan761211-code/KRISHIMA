"""Accept farmer offers: link orders to offers and requests

Accepting an offer creates a **confirmed crop order**. Three additions make that safe:

* ``orders.offer_id`` — the accepted offer. **UNIQUE**, so the database itself prevents a
  retried acceptance from creating a second order (and reserving stock twice).
* ``orders.request_id`` — the purchase request the order fulfils, so "how much is still
  needed" is derived from confirmed/completed orders instead of a stored counter that could
  drift.
* ``purchase_offers.status`` gains ``accepted``.

No stored "remaining quantity": it is always ``request.quantity_kg`` minus the confirmed and
completed orders for that request. That is why cancelling a linked order restores the
requested quantity exactly once — the cancelled order simply stops counting.

Revision ID: 0022_accept_offers
Revises: 0021_purchase_offers
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022_accept_offers"
down_revision: str | None = "0021_purchase_offers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("offer_id", sa.BigInteger(), nullable=True))
    op.add_column("orders", sa.Column("request_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_orders_offer_id_purchase_offers",
        "orders",
        "purchase_offers",
        ["offer_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_orders_request_id_purchase_requests",
        "orders",
        "purchase_requests",
        ["request_id"],
        ["id"],
        ondelete="SET NULL",
    )
    # One order per accepted offer — a retried acceptance cannot reserve stock twice.
    op.create_unique_constraint("uq_orders_offer_id", "orders", ["offer_id"])
    op.create_index("ix_orders_request_id", "orders", ["request_id"], unique=False)

    # ``accepted`` joins the offer status vocabulary.
    op.drop_constraint("ck_purchase_offers_status_allowed", "purchase_offers", type_="check")
    op.create_check_constraint(
        "ck_purchase_offers_status_allowed",
        "purchase_offers",
        "status IN ('pending', 'accepted', 'declined', 'withdrawn')",
    )


def downgrade() -> None:
    # Revert the status vocabulary first; accepted rows must be resolved by the operator.
    op.drop_constraint("ck_purchase_offers_status_allowed", "purchase_offers", type_="check")
    op.create_check_constraint(
        "ck_purchase_offers_status_allowed",
        "purchase_offers",
        "status IN ('pending', 'declined', 'withdrawn')",
    )
    op.drop_index("ix_orders_request_id", table_name="orders")
    op.drop_constraint("uq_orders_offer_id", "orders", type_="unique")
    op.drop_constraint("fk_orders_request_id_purchase_requests", "orders", type_="foreignkey")
    op.drop_constraint("fk_orders_offer_id_purchase_offers", "orders", type_="foreignkey")
    op.drop_column("orders", "request_id")
    op.drop_column("orders", "offer_id")
