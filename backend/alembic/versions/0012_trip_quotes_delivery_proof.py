"""Trip quotes, delivery proof, and a locked payable amount

Phase 11 builds on the shipment state machine (0003), the manual payment record (0011)
and the existing notification kinds:

* ``shipment_quotes`` — the assigned transporter's fixed trip quote. At most **one open
  quote per order** (partial unique index on ``status = 'quoted'``). The farmer accepts
  (the amount is written to ``order_payments.delivery_charge``) or declines; a revised
  quote supersedes the previous one and every revision stays on the record.
* ``shipment_delivery_proof`` — optional note + one photo attached at the ``delivered``
  transition (``UNIQUE (shipment_id)``). The actor and timestamp stay on
  ``shipment_events``; the buyer receipt stays a separate buyer-only action.

It also adds ``order_payments.payable_locked``: the total the buyer was shown when they
recorded a payment. That is what lets the API refuse a stale amount and stop a delivery
charge being edited behind a submitted reference. ``delivery_charge IS NULL`` continues
to mean *pending* (unknown total); ``0.00`` is a real, free-delivery total.

No existing row is rewritten. Payments recorded before this migration with a still-pending
charge keep their data and are reported by
``GET /api/v1/support/payments/reconciliation`` for a human to reconcile.

Revision ID: 0012_trip_quotes_delivery_proof
Revises: 0011_order_payments
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012_trip_quotes_delivery_proof"
down_revision: str | None = "0011_order_payments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS_0011 = (
    "'order_requested', 'order_confirmed', 'order_cancelled', "
    "'order_completed', 'shipment_assigned', 'shipment_status', "
    "'pickup_details', 'receipt_confirmed', 'issue_reported', "
    "'issue_responded', 'issue_closed', 'payment_submitted', 'payment_confirmed'"
)
_KINDS_0012 = (
    _KINDS_0011 + ", 'quote_received', 'quote_accepted', 'quote_declined', 'delivery_proof'"
)


def upgrade() -> None:
    # ---- locked payable amount on the existing payment row -------------------
    op.add_column(
        "order_payments", sa.Column("payable_locked", sa.Numeric(16, 2), nullable=True)
    )
    op.create_check_constraint(
        "locked_non_negative", "order_payments",
        "payable_locked IS NULL OR payable_locked >= 0",
    )
    # Backfill: a payment already sent/paid had a *known* total only if the charge was
    # agreed; those rows get the total the buyer had seen. Pending-charge rows stay NULL
    # and are surfaced by the reconciliation report rather than guessed at.
    op.execute(
        """
        UPDATE order_payments p
           SET payable_locked = o.total_amount + p.delivery_charge
          FROM orders o
         WHERE p.order_id = o.id
           AND p.status IN ('payment_sent', 'paid')
           AND p.delivery_charge IS NOT NULL
        """
    )
    op.create_check_constraint(
        "sent_requires_locked_amount", "order_payments",
        "status = 'unpaid' OR payable_locked IS NOT NULL",
    )

    # ---- trip quotes ---------------------------------------------------------
    op.create_table(
        "shipment_quotes",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("shipment_id", sa.BigInteger(), nullable=False),
        sa.Column("transporter_id", sa.BigInteger(), nullable=False),
        sa.Column("amount", sa.Numeric(16, 2), nullable=False),
        sa.Column("note", sa.String(length=240), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="quoted", nullable=False),
        sa.Column(
            "quoted_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("decided_by", sa.BigInteger(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revised_by", sa.BigInteger(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_shipment_quotes"),
        sa.ForeignKeyConstraint(
            ["order_id"], ["orders.id"], name="fk_shipment_quotes_order_id_orders", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name="fk_shipment_quotes_shipment_id_shipments",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["transporter_id"],
            ["users.id"],
            name="fk_shipment_quotes_transporter_id_users",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name="fk_shipment_quotes_decided_by_users", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["revised_by"], ["users.id"], name="fk_shipment_quotes_revised_by_users", ondelete="RESTRICT"
        ),
        sa.CheckConstraint(
            "status IN ('quoted', 'accepted', 'declined', 'superseded')",
            name="status_allowed",
        ),
        sa.CheckConstraint("amount > 0", name="amount_positive"),
        sa.CheckConstraint(
            "status IN ('quoted', 'superseded') "
            "OR (decided_by IS NOT NULL AND decided_at IS NOT NULL)",
            name="decision_requires_actor",
        ),
        sa.CheckConstraint(
            "NOT (status IN ('quoted', 'superseded') AND decided_by IS NOT NULL)",
            name="open_quote_has_no_decision",
        ),
        sa.CheckConstraint(
            "status <> 'superseded' OR revised_by IS NOT NULL",
            name="superseded_by_a_revision",
        ),
    )
    op.create_index("ix_shipment_quotes_order_id", "shipment_quotes", ["order_id"], unique=False)
    op.create_index(
        "ix_shipment_quotes_transporter_id", "shipment_quotes", ["transporter_id"], unique=False
    )
    op.create_index(
        "uq_shipment_quotes_one_open",
        "shipment_quotes",
        ["order_id"],
        unique=True,
        postgresql_where=sa.text("status = 'quoted'"),
    )

    # ---- delivery proof ------------------------------------------------------
    op.create_table(
        "shipment_delivery_proof",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("shipment_id", sa.BigInteger(), nullable=False),
        sa.Column("added_by", sa.BigInteger(), nullable=False),
        sa.Column("proof_kind", sa.String(length=8), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("storage_path", sa.String(length=240), nullable=True),
        sa.Column("mime_type", sa.String(length=32), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_shipment_delivery_proof"),
        sa.UniqueConstraint("shipment_id", name="uq_shipment_delivery_proof_shipment_id"),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name="fk_shipment_delivery_proof_order_id_orders",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name="fk_shipment_delivery_proof_shipment_id_shipments",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["added_by"],
            ["users.id"],
            name="fk_shipment_delivery_proof_added_by_users",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "proof_kind IN ('none', 'note', 'photo')",
            name="kind_allowed",
        ),
        sa.CheckConstraint(
            "mime_type IS NULL OR mime_type IN ('image/jpeg', 'image/png', 'image/webp')",
            name="mime_allowed",
        ),
        sa.CheckConstraint(
            "size_bytes IS NULL OR size_bytes > 0",
            name="size_positive",
        ),
        sa.CheckConstraint(
            "proof_kind <> 'photo' OR (storage_path IS NOT NULL AND mime_type IS NOT NULL)",
            name="photo_requires_object",
        ),
        sa.CheckConstraint(
            "proof_kind <> 'note' OR note IS NOT NULL",
            name="note_requires_note",
        ),
        sa.CheckConstraint(
            "storage_path IS NULL OR proof_kind = 'photo'",
            name="object_only_for_photo",
        ),
    )

    # ---- notification kind ---------------------------------------------------
    op.drop_constraint("ck_notifications_kind_allowed", "notifications", type_="check")
    op.create_check_constraint(
        "kind_allowed", "notifications", f"kind IN ({_KINDS_0012})"
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM notifications WHERE kind IN "
        "('quote_received', 'quote_accepted', 'quote_declined', 'delivery_proof')"
    )
    op.drop_constraint("ck_notifications_kind_allowed", "notifications", type_="check")
    op.create_check_constraint(
        "kind_allowed", "notifications", f"kind IN ({_KINDS_0011})"
    )

    op.drop_table("shipment_delivery_proof")

    op.drop_index("uq_shipment_quotes_one_open", table_name="shipment_quotes")
    op.drop_index("ix_shipment_quotes_transporter_id", table_name="shipment_quotes")
    op.drop_index("ix_shipment_quotes_order_id", table_name="shipment_quotes")
    op.drop_table("shipment_quotes")

    op.drop_constraint(
        "ck_order_payments_sent_requires_locked_amount", "order_payments", type_="check"
    )
    op.drop_constraint(
        "ck_order_payments_locked_non_negative", "order_payments", type_="check"
    )
    op.drop_column("order_payments", "payable_locked")
