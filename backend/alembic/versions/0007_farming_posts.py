"""Create farming_posts

Revision ID: 0007_farming_posts
Revises: 0006_equipment_rentals
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_farming_posts"
down_revision: str | None = "0006_equipment_rentals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "farming_posts",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("author_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("category", sa.String(length=48), nullable=False),
        sa.Column("language", sa.String(length=8), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("caption", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=12), server_default="draft", nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("storage_path", sa.String(length=255), nullable=True),
        sa.Column("upload_status", sa.String(length=12), server_default="none", nullable=False),
        sa.Column("upload_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=True),
        sa.Column("mime_type", sa.String(length=64), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_farming_posts"),
        sa.ForeignKeyConstraint(
            ["author_id"], ["users.id"], name="fk_farming_posts_author_id_users",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("kind IN ('text', 'video')", name="kind_allowed"),
        sa.CheckConstraint("status IN ('draft', 'published')", name="status_allowed"),
        sa.CheckConstraint(
            "upload_status IN ('none', 'pending', 'ready', 'rejected')",
            name="upload_status_allowed",
        ),
        sa.CheckConstraint("language ~ '^[a-z]{2,3}$'", name="language_format"),
        sa.CheckConstraint(
            "status <> 'published' OR published_at IS NOT NULL",
            name="published_at_required",
        ),
        # Only video posts may reference a stored object (NULL until upload begins).
        sa.CheckConstraint("kind = 'video' OR storage_path IS NULL", name="storage_path_video_only"),
    )
    op.create_index("ix_posts_feed", "farming_posts", ["status", "published_at"], unique=False)
    op.create_index("ix_posts_author_id", "farming_posts", ["author_id"], unique=False)
    op.create_index(
        "ix_posts_category_language", "farming_posts", ["category", "language"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_posts_category_language", table_name="farming_posts")
    op.drop_index("ix_posts_author_id", table_name="farming_posts")
    op.drop_index("ix_posts_feed", table_name="farming_posts")
    op.drop_table("farming_posts")
