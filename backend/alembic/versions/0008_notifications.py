"""Notification state: per-user in-app notifications

Adds the ``notifications`` table and two order columns:

* ``orders.grade`` — the listing grade snapshotted on the order, so the buyer
  and the farmer both see the grade that was agreed.
* ``orders.idempotency_key`` — a caller-supplied key, **unique per buyer**, that
  makes ``POST /api/v1/orders`` safe to retry after a timeout or a double tap.

Existing orders get both columns as NULL; historical rows never had an
idempotency key, which is exactly what NULL means.

Revision ID: 0008_notifications
Revises: 0007_farming_posts
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008_notifications"
down_revision: str | None = "0007_farming_posts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("grade", sa.String(length=1), nullable=True))
    op.add_column("orders", sa.Column("idempotency_key", sa.String(length=64), nullable=True))
    # NULL keys never collide (Postgres treats NULLs as distinct in a unique index),
    # so legacy orders and key-less clients are unaffected.
    op.create_unique_constraint(
        "uq_orders_buyer_idempotency_key", "orders", ["buyer_id", "idempotency_key"]
    )
    op.create_check_constraint(
        "ck_orders_grade_allowed", "orders", "grade IS NULL OR grade IN ('A', 'B', 'C')"
    )

    op.create_table(
        "notifications",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=True),
        sa.Column("shipment_id", sa.BigInteger(), nullable=True),
        # Identifies the event that produced this notification. Unique per user,
        # so repeating an action (idempotent confirm, retried request, double
        # status update) cannot notify the same person twice.
        sa.Column("event_key", sa.String(length=96), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_notifications"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_notifications_user_id_users", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["order_id"], ["orders.id"], name="fk_notifications_order_id_orders", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name="fk_notifications_shipment_id_shipments",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("user_id", "event_key", name="uq_notifications_user_event"),
        sa.CheckConstraint(
            "kind IN ('order_requested', 'order_confirmed', 'order_cancelled', "
            "'order_completed', 'shipment_assigned', 'shipment_status')",
            name="ck_notifications_kind_allowed",
        ),
    )
    op.create_index(
        "ix_notifications_user_unread",
        "notifications",
        ["user_id", "read_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_notifications_user_unread", table_name="notifications")
    op.drop_table("notifications")
    op.drop_constraint("ck_orders_grade_allowed", "orders", type_="check")
    op.drop_constraint("uq_orders_buyer_idempotency_key", "orders", type_="unique")
    op.drop_column("orders", "idempotency_key")
    op.drop_column("orders", "grade")
