"""Government schemes: catalog and a farmer's saved schemes

Two tables, both new (nothing existing is changed):

* ``schemes`` — the staff-managed catalog. A published row must carry an official
  ``source_url`` and a ``last_verified_on`` date; the API enforces that, but the columns are
  ``NOT NULL`` here so a hand-inserted row cannot be published without them either.
* ``saved_schemes`` — one row per (farmer, scheme) pair, ``ON DELETE CASCADE`` on both
  sides so a bookmark disappears with either account or a deleted scheme.

``districts`` / ``eligibility_criteria`` / ``required_documents`` are ``text[]`` (same as
``worker_profiles.skills``), so list ordering is preserved and no join is needed to read a
checklist.

Revision ID: 0038_government_schemes
Revises: 0037_photo_posts
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0038_government_schemes"
down_revision: str | None = "0037_photo_posts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "schemes",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("category", sa.String(length=24), nullable=False),
        sa.Column("level", sa.String(length=12), nullable=False),
        sa.Column("state", sa.String(length=64), nullable=True),
        sa.Column(
            "districts",
            postgresql.ARRAY(sa.String(length=96)),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("benefit_summary", sa.Text(), nullable=False),
        sa.Column("eligibility_summary", sa.Text(), nullable=False),
        sa.Column(
            "eligibility_criteria",
            postgresql.ARRAY(sa.String(length=400)),
            nullable=False,
            server_default="{}",
        ),
        sa.Column(
            "required_documents",
            postgresql.ARRAY(sa.String(length=240)),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("application_status", sa.String(length=12), nullable=False),
        sa.Column("deadline", sa.Date(), nullable=True),
        sa.Column("apply_url", sa.String(length=500), nullable=True),
        sa.Column("offline_instructions", sa.Text(), nullable=True),
        sa.Column("source_name", sa.String(length=160), nullable=False),
        sa.Column("source_url", sa.String(length=500), nullable=False),
        sa.Column("last_verified_on", sa.Date(), nullable=False),
        sa.Column(
            "status", sa.String(length=12), nullable=False, server_default="draft"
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
            "category IN ('income_support', 'crop_insurance', 'irrigation', 'equipment_subsidy')",
            name="ck_schemes_category_allowed",
        ),
        sa.CheckConstraint(
            "level IN ('national', 'state')", name="ck_schemes_level_allowed"
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'published', 'archived')",
            name="ck_schemes_status_allowed",
        ),
        sa.CheckConstraint(
            "application_status IN ('open', 'closed', 'unverified')",
            name="ck_schemes_application_status_allowed",
        ),
        sa.CheckConstraint("length(btrim(name)) > 0", name="ck_schemes_name_not_blank"),
        sa.CheckConstraint(
            "length(btrim(benefit_summary)) > 0", name="ck_schemes_benefit_not_blank"
        ),
        sa.CheckConstraint(
            "(level = 'state' AND state IS NOT NULL) OR (level = 'national' AND state IS NULL)",
            name="ck_schemes_level_state_match",
        ),
        sa.CheckConstraint(
            "deadline IS NULL OR application_status = 'open'",
            name="ck_schemes_deadline_only_when_open",
        ),
    )
    op.create_index("ix_schemes_status", "schemes", ["status"])
    op.create_index("ix_schemes_state", "schemes", ["state"])
    op.create_index("ix_schemes_category", "schemes", ["category"])

    op.create_table(
        "saved_schemes",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "farmer_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "scheme_id",
            sa.BigInteger(),
            sa.ForeignKey("schemes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "farmer_id", "scheme_id", name="uq_saved_schemes_farmer_scheme"
        ),
    )
    op.create_index("ix_saved_schemes_farmer_id", "saved_schemes", ["farmer_id"])


def downgrade() -> None:
    op.drop_index("ix_saved_schemes_farmer_id", table_name="saved_schemes")
    op.drop_table("saved_schemes")
    op.drop_index("ix_schemes_category", table_name="schemes")
    op.drop_index("ix_schemes_state", table_name="schemes")
    op.drop_index("ix_schemes_status", table_name="schemes")
    op.drop_table("schemes")
