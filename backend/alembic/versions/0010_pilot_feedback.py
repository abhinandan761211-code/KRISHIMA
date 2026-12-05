"""Pilot feedback

Adds ``pilot_feedback``: one row per submission from the in-app **Give feedback**
form — who wrote it, the role and screen they were on, the message, and optionally
one of **their own** orders.

Review state (``reviewed_at`` / ``reviewed_by``) is set only by a pilot operator whose
user id is listed in ``SUPPORT_OPERATOR_IDS``. It is deliberately a separate column
from ``order_issues.status``: reviewing feedback never opens, answers or closes a
buyer's order issue.

No existing table changes; the table starts empty.

Revision ID: 0010_pilot_feedback
Revises: 0009_pickup_receipt_issues
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010_pilot_feedback"
down_revision: str | None = "0009_pickup_receipt_issues"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "pilot_feedback",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=True),
        sa.Column("screen", sa.String(length=120), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by", sa.BigInteger(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_pilot_feedback"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_pilot_feedback_user_id_users", ondelete="CASCADE"
        ),
        # Feedback about a deleted order is kept; only the link is dropped.
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name="fk_pilot_feedback_order_id_orders",
            ondelete="SET NULL",
        ),
        # A reviewer account going away must not delete the feedback.
        sa.ForeignKeyConstraint(
            ["reviewed_by"],
            ["users.id"],
            name="fk_pilot_feedback_reviewed_by_users",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint("length(btrim(message)) >= 5", name="ck_pilot_feedback_message_not_empty"),
        sa.CheckConstraint(
            "(reviewed_at IS NULL AND reviewed_by IS NULL) "
            "OR (reviewed_at IS NOT NULL AND reviewed_by IS NOT NULL)",
            name="ck_pilot_feedback_review_pair_together",
        ),
    )
    op.create_index("ix_pilot_feedback_user_id", "pilot_feedback", ["user_id"], unique=False)
    op.create_index("ix_pilot_feedback_created_at", "pilot_feedback", ["created_at"], unique=False)
    op.create_index(
        "ix_pilot_feedback_unreviewed",
        "pilot_feedback",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("reviewed_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_pilot_feedback_unreviewed", table_name="pilot_feedback")
    op.drop_index("ix_pilot_feedback_created_at", table_name="pilot_feedback")
    op.drop_index("ix_pilot_feedback_user_id", table_name="pilot_feedback")
    op.drop_table("pilot_feedback")
