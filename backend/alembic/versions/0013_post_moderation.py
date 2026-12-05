"""Post reporting and content moderation

Adds a moderation decision that is **independent of the author's draft/publication
status**, plus the reader reports that lead to it:

* ``farming_posts.moderation_status`` — ``visible`` (default) or ``hidden``. Readers see
  a post only when it is ``published`` **and** ``visible``; a hidden post drops out of
  the Learn feed, search, detail page and playback while the author's own ``status`` is
  left untouched.
* ``post_reports`` — reader reports with a reason and optional note. A partial unique
  index allows **one open report per reader per post**; reporter identity is returned
  only to moderators.
* ``post_moderation_actions`` — append-only audit of ``hide`` / ``restore`` with the
  moderator, the reason and the timestamp.

Moderation is authorised by the ``MODERATOR_USER_IDS`` configuration allowlist (there
are no staff roles in this codebase), enforced by FastAPI on every moderation route.
Notification kinds ``post_hidden`` / ``post_restored`` are added.

Existing rows default to ``visible``, so nothing already published changes. The new
tables start empty.

Revision ID: 0013_post_moderation
Revises: 0012_trip_quotes_delivery_proof
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013_post_moderation"
down_revision: str | None = "0012_trip_quotes_delivery_proof"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS_0012 = (
    "'order_requested', 'order_confirmed', 'order_cancelled', "
    "'order_completed', 'shipment_assigned', 'shipment_status', "
    "'pickup_details', 'receipt_confirmed', 'issue_reported', "
    "'issue_responded', 'issue_closed', 'payment_submitted', 'payment_confirmed', "
    "'quote_received', 'quote_accepted', 'quote_declined', 'delivery_proof'"
)
_KINDS_0013 = _KINDS_0012 + ", 'post_hidden', 'post_restored'"


def upgrade() -> None:
    # ---- moderation status on posts -----------------------------------------
    op.add_column(
        "farming_posts",
        sa.Column(
            "moderation_status", sa.String(length=12), server_default="visible", nullable=False
        ),
    )
    op.create_check_constraint(
        "moderation_status_allowed",
        "farming_posts",
        "moderation_status IN ('visible', 'hidden')",
    )
    op.create_index(
        "ix_posts_feed_visible",
        "farming_posts",
        ["status", "moderation_status", "published_at"],
        unique=False,
    )

    # ---- reader reports ------------------------------------------------------
    op.create_table(
        "post_reports",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("post_id", sa.BigInteger(), nullable=False),
        sa.Column("reporter_id", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.String(length=16), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="open", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("reviewed_by", sa.BigInteger(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_post_reports"),
        sa.ForeignKeyConstraint(
            ["post_id"], ["farming_posts.id"], name="fk_post_reports_post_id_farming_posts",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["reporter_id"], ["users.id"], name="fk_post_reports_reporter_id_users",
            ondelete="CASCADE",
        ),
        # A moderator account going away keeps the report, without its reviewer.
        sa.ForeignKeyConstraint(
            ["reviewed_by"], ["users.id"], name="fk_post_reports_reviewed_by_users",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "reason IN ('spam', 'harassment', 'misleading', 'other')",
            name="ck_post_reports_reason_allowed",
        ),
        sa.CheckConstraint(
            "status IN ('open', 'dismissed', 'actioned')",
            name="ck_post_reports_status_allowed",
        ),
        sa.CheckConstraint(
            "status = 'open' OR (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)",
            name="ck_post_reports_decision_requires_actor",
        ),
        sa.CheckConstraint(
            "status <> 'open' OR (reviewed_by IS NULL AND reviewed_at IS NULL)",
            name="ck_post_reports_open_report_has_no_decision",
        ),
    )
    op.create_index("ix_post_reports_post_id", "post_reports", ["post_id"], unique=False)
    op.create_index("ix_post_reports_status", "post_reports", ["status", "created_at"], unique=False)
    op.create_index(
        "uq_post_reports_one_open_per_reader",
        "post_reports",
        ["post_id", "reporter_id"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )

    # ---- moderation audit ----------------------------------------------------
    op.create_table(
        "post_moderation_actions",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("post_id", sa.BigInteger(), nullable=False),
        sa.Column("moderator_id", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.String(length=8), nullable=False),
        sa.Column("resulting_status", sa.String(length=12), nullable=False),
        sa.Column("reason", sa.String(length=240), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_post_moderation_actions"),
        sa.ForeignKeyConstraint(
            ["post_id"],
            ["farming_posts.id"],
            name="fk_post_moderation_actions_post_id_farming_posts",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["moderator_id"],
            ["users.id"],
            name="fk_post_moderation_actions_moderator_id_users",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "action IN ('hide', 'restore')",
            name="ck_post_moderation_actions_action_allowed",
        ),
        sa.CheckConstraint(
            "resulting_status IN ('visible', 'hidden')",
            name="ck_post_moderation_actions_resulting_status_allowed",
        ),
    )
    op.create_index(
        "ix_post_moderation_actions_post_id",
        "post_moderation_actions",
        ["post_id", "created_at"],
        unique=False,
    )

    # ---- notification kind ---------------------------------------------------
    op.drop_constraint("kind_allowed", "notifications", type_="check")
    op.create_check_constraint(
        "kind_allowed", "notifications", f"kind IN ({_KINDS_0013})"
    )


def downgrade() -> None:
    op.execute("DELETE FROM notifications WHERE kind IN ('post_hidden', 'post_restored')")
    op.drop_constraint("kind_allowed", "notifications", type_="check")
    op.create_check_constraint(
        "kind_allowed", "notifications", f"kind IN ({_KINDS_0012})"
    )

    op.drop_index("ix_post_moderation_actions_post_id", table_name="post_moderation_actions")
    op.drop_table("post_moderation_actions")

    op.drop_index("uq_post_reports_one_open_per_reader", table_name="post_reports")
    op.drop_index("ix_post_reports_status", table_name="post_reports")
    op.drop_index("ix_post_reports_post_id", table_name="post_reports")
    op.drop_table("post_reports")

    op.drop_index("ix_posts_feed_visible", table_name="farming_posts")
    op.drop_constraint("moderation_status_allowed", "farming_posts", type_="check")
    op.drop_column("farming_posts", "moderation_status")
