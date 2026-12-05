"""Manual payment tracking for crop orders

Money moves outside the platform (UPI, bank transfer, cash). These tables record what
both sides agree happened, and nothing here changes an order or a shipment:

* ``order_payments`` — one row per order (unique). The farmer's agreed
  ``delivery_charge``, the buyer's ``reference`` / ``method`` submission, and the
  farmer's confirmation. ``status`` is ``unpaid`` -> ``payment_sent`` -> ``paid``.
* ``order_payment_events`` — append-only history of each change (charge set, reference
  submitted or corrected, payment confirmed) so a disputed amount has a record.

The payment status is deliberately separate from delivery: an order can be delivered and
unpaid, or paid before delivery. No existing column or row changes; both tables start
empty, and the notification ``kind`` gains ``payment_submitted`` / ``payment_confirmed``.

Revision ID: 0011_order_payments
Revises: 0010_pilot_feedback
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011_order_payments"
down_revision: str | None = "0010_pilot_feedback"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS_0010 = (
    "'order_requested', 'order_confirmed', 'order_cancelled', "
    "'order_completed', 'shipment_assigned', 'shipment_status', "
    "'pickup_details', 'receipt_confirmed', 'issue_reported', "
    "'issue_responded', 'issue_closed'"
)
_KINDS_0011 = _KINDS_0010 + ", 'payment_submitted', 'payment_confirmed'"

_STATUSES = "'unpaid', 'payment_sent', 'paid'"
_METHODS = "'upi', 'bank_transfer', 'cash', 'other'"
_EVENTS = "'charge_set', 'submitted', 'reference_updated', 'confirmed'"


def upgrade() -> None:
    op.create_table(
        "order_payments",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("farmer_id", sa.BigInteger(), nullable=False),
        sa.Column("buyer_id", sa.BigInteger(), nullable=False),
        sa.Column("delivery_charge", sa.Numeric(16, 2), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="unpaid", nullable=False),
        sa.Column("method", sa.String(length=16), nullable=True),
        sa.Column("reference", sa.String(length=96), nullable=True),
        sa.Column("submitted_by", sa.BigInteger(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_by", sa.BigInteger(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_order_payments"),
        sa.UniqueConstraint("order_id", name="uq_order_payments_order_id"),
        sa.ForeignKeyConstraint(
            ["order_id"], ["orders.id"], name="fk_order_payments_order_id_orders", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["farmer_id"], ["users.id"], name="fk_order_payments_farmer_id_users", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["buyer_id"], ["users.id"], name="fk_order_payments_buyer_id_users", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["submitted_by"],
            ["users.id"],
            name="fk_order_payments_submitted_by_users",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["confirmed_by"],
            ["users.id"],
            name="fk_order_payments_confirmed_by_users",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(f"status IN ({_STATUSES})", name="ck_order_payments_status_allowed"),
        sa.CheckConstraint(
            f"method IS NULL OR method IN ({_METHODS})", name="ck_order_payments_method_allowed"
        ),
        sa.CheckConstraint(
            "delivery_charge IS NULL OR delivery_charge >= 0",
            name="ck_order_payments_charge_non_negative",
        ),
        sa.CheckConstraint(
            "status <> 'unpaid' OR (reference IS NULL AND submitted_at IS NULL "
            "AND submitted_by IS NULL)",
            name="ck_order_payments_unpaid_has_no_reference",
        ),
        sa.CheckConstraint(
            "status = 'unpaid' OR (reference IS NOT NULL AND method IS NOT NULL "
            "AND submitted_at IS NOT NULL AND submitted_by IS NOT NULL)",
            name="ck_order_payments_sent_requires_reference",
        ),
        sa.CheckConstraint(
            "status <> 'paid' OR (confirmed_at IS NOT NULL AND confirmed_by IS NOT NULL)",
            name="ck_order_payments_paid_requires_confirmation",
        ),
        sa.CheckConstraint(
            "status = 'paid' OR (confirmed_at IS NULL AND confirmed_by IS NULL)",
            name="ck_order_payments_confirmation_only_when_paid",
        ),
    )
    op.create_index("ix_order_payments_order_id", "order_payments", ["order_id"], unique=False)
    op.create_index("ix_order_payments_buyer_id", "order_payments", ["buyer_id"], unique=False)
    op.create_index("ix_order_payments_farmer_id", "order_payments", ["farmer_id"], unique=False)

    op.create_table(
        "order_payment_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("event", sa.String(length=24), nullable=False),
        sa.Column("amount", sa.Numeric(16, 2), nullable=True),
        sa.Column("reference", sa.String(length=96), nullable=True),
        sa.Column("method", sa.String(length=16), nullable=True),
        sa.Column("actor_id", sa.BigInteger(), nullable=False),
        sa.Column("actor_role", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_order_payment_events"),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name="fk_order_payment_events_order_id_orders",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name="fk_order_payment_events_actor_id_users",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            f"event IN ({_EVENTS})", name="ck_order_payment_events_event_allowed"
        ),
        sa.CheckConstraint(
            "amount IS NULL OR amount >= 0", name="ck_order_payment_events_amount_non_negative"
        ),
    )
    op.create_index(
        "ix_order_payment_events_order_id", "order_payment_events", ["order_id"], unique=False
    )

    # ---- notification kind --------------------------------------------------
    op.drop_constraint("ck_notifications_kind_allowed", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_kind_allowed", "notifications", f"kind IN ({_KINDS_0011})"
    )


def downgrade() -> None:
    # Rows of the new kinds cannot exist under the narrower constraint.
    op.execute(
        "DELETE FROM notifications WHERE kind IN ('payment_submitted', 'payment_confirmed')"
    )
    op.drop_constraint("ck_notifications_kind_allowed", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_kind_allowed", "notifications", f"kind IN ({_KINDS_0010})"
    )

    op.drop_index("ix_order_payment_events_order_id", table_name="order_payment_events")
    op.drop_table("order_payment_events")
    op.drop_index("ix_order_payments_farmer_id", table_name="order_payments")
    op.drop_index("ix_order_payments_buyer_id", table_name="order_payments")
    op.drop_index("ix_order_payments_order_id", table_name="order_payments")
    op.drop_table("order_payments")
