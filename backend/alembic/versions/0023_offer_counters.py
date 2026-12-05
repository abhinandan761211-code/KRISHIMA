"""Buyer counter-offers on a pending farmer offer

A counter-offer is **price-only**: the buyer proposes a different INR/kg for the same
quantity, inside the request's current budget. Two changes make that work:

* ``offer_counters`` — one row per proposal, holding the farmer's original rate, the
  proposed rate, and the outcome. A partial unique index allows only **one open** counter
  per offer, so a repeated submission cannot open two.
* ``purchase_offers.status`` gains ``countered`` (waiting for the farmer) and
  ``superseded`` (replaced by the offer created when the farmer agreed).

Agreeing does not rewrite the original offer's price. It creates a **new** pending offer at
the proposed rate and marks the original ``superseded``, so every rate that was ever in
effect stays in the history. Declining the counter returns the original offer to
``pending``, which makes it acceptable again under the usual checks.

Revision ID: 0023_offer_counters
Revises: 0022_accept_offers
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0023_offer_counters"
down_revision: str | None = "0022_accept_offers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OFFER_STATUSES = "('pending', 'accepted', 'declined', 'withdrawn', 'superseded', 'countered')"

_COUNTER_STATUSES = "('open', 'agreed', 'declined', 'withdrawn')"


def upgrade() -> None:
    # ``countered`` joins the offer vocabulary. Widened in place so no existing row changes.
    op.drop_constraint("ck_purchase_offers_status_allowed", "purchase_offers", type_="check")
    op.create_check_constraint(
        "ck_purchase_offers_status_allowed",
        "purchase_offers",
        f"status IN {_OFFER_STATUSES}",
    )

    op.create_table(
        "offer_counters",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "offer_id",
            sa.BigInteger(),
            sa.ForeignKey("purchase_offers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "request_id",
            sa.BigInteger(),
            sa.ForeignKey("purchase_requests.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "buyer_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "farmer_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("original_price_per_kg", sa.Numeric(12, 2), nullable=False),
        sa.Column("proposed_price_per_kg", sa.Numeric(12, 2), nullable=False),
        # Price-only, so this always equals the offer's quantity at the time of the counter.
        sa.Column("quantity_kg", sa.Numeric(14, 3), nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column(
            "status", sa.String(length=12), nullable=False, server_default=sa.text("'open'")
        ),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "decided_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "agreed_offer_id",
            sa.BigInteger(),
            sa.ForeignKey("purchase_offers.id", ondelete="SET NULL"),
            nullable=True,
        ),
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
            "proposed_price_per_kg > 0", name="ck_offer_counters_price_positive"
        ),
        sa.CheckConstraint(
            f"status IN {_COUNTER_STATUSES}", name="ck_offer_counters_status_allowed"
        ),
    )
    # One open counter per offer — the database, not the service, is the last word.
    op.create_index(
        "uq_offer_counters_one_open",
        "offer_counters",
        ["offer_id"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )
    op.create_index("ix_offer_counters_offer_id", "offer_counters", ["offer_id"])
    op.create_index("ix_offer_counters_request_id", "offer_counters", ["request_id"])


def downgrade() -> None:
    op.drop_index("ix_offer_counters_request_id", table_name="offer_counters")
    op.drop_index("ix_offer_counters_offer_id", table_name="offer_counters")
    op.drop_index("uq_offer_counters_one_open", table_name="offer_counters")
    op.drop_table("offer_counters")

    # Narrow the vocabulary again; countered offers must be resolved first.
    op.drop_constraint("ck_purchase_offers_status_allowed", "purchase_offers", type_="check")
    op.create_check_constraint(
        "ck_purchase_offers_status_allowed",
        "purchase_offers",
        "status IN ('pending', 'accepted', 'declined', 'withdrawn')",
    )
