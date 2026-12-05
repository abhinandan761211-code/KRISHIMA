"""Photo posts: a third post kind with its own image upload

Extends ``farming_posts`` so a post can be a **photo** as well as text or video:

* ``kind_allowed`` accepts ``'photo'``;
* ``storage_path_video_only`` becomes ``kind IN ('video', 'photo') OR storage_path IS NULL``,
  so a photo post may reference one stored object — in its own private bucket — exactly like
  a video post does;
* the feed gets a covering index on ``(status, moderation_status, kind, published_at)`` so the
  new ``kind`` filter (text / photo / video) stays a single index scan.

The upload-columns set (``storage_path``, ``upload_status``, ``upload_verified_at``,
``size_bytes``, ``mime_type``) is reused unchanged: a photo verifies through the same
"pending → ready/rejected" lifecycle the video upload already uses. Existing rows are
untouched — every current row is ``text`` or ``video``, and both stay valid.

Unique to photos: one JPEG, PNG or WebP image up to 8 MB, held in the dedicated private
bucket named by ``SUPABASE_POST_PHOTO_BUCKET`` (default ``krishima-post-photos``), signed
through the same server-side upload pattern.

Revision ID: 0037_photo_posts
Revises: 0036_low_stock_notifications
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0037_photo_posts"
down_revision: str | None = "0036_low_stock_notifications"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Both check constraints are dropped by their convention-generated final names. The model
# declares them as ``kind_allowed`` / ``storage_path_video_only`` under the metadata naming
# convention ``ck_%(table_name)s_%(constraint_name)s``.
_KIND_CONSTRAINT = "ck_farming_posts_kind_allowed"
_STORAGE_CONSTRAINT = "ck_farming_posts_storage_path_video_only"


def _drop_if_present(constraint: str, table: str = "farming_posts") -> None:
    """Drop a check constraint if it exists, tolerating a differently-named one.

    Names are read straight from ``pg_constraint`` because the SQLAlchemy inspector re-applies
    the metadata naming convention to reflected names, which would double the prefix. Raw DDL is
    used for the same reason: ``op.drop_constraint`` also re-applies the convention. When the
    expected name is absent, the constraint is found by a fragment of its definition, so the
    migration works whether the earlier constraint was named bare or with the prefix.
    """
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "SELECT conname, pg_get_constraintdef(oid) AS def "
            "FROM pg_constraint "
            "WHERE conrelid = to_regclass(:t) AND contype = 'c'"
        ),
        {"t": table},
    ).fetchall()
    actual = {name for name, _def in rows}
    if constraint in actual:
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {constraint}")
        return
    fragment = "kind IN" if "kind" in constraint else "storage_path"
    for name, definition in rows:
        if fragment in (definition or ""):
            op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
            return


def upgrade() -> None:
    _drop_if_present(_KIND_CONSTRAINT)
    op.create_check_constraint(
        "kind_allowed", "farming_posts", "kind IN ('text', 'video', 'photo')"
    )

    _drop_if_present(_STORAGE_CONSTRAINT)
    op.create_check_constraint(
        "storage_path_video_only",
        "farming_posts",
        "kind IN ('video', 'photo') OR storage_path IS NULL",
    )

    op.create_index(
        "ix_posts_feed_kind",
        "farming_posts",
        ["status", "moderation_status", "kind", "published_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_posts_feed_kind", table_name="farming_posts")

    # A photo post cannot survive the narrower constraints, so remove those rows first.
    op.execute("DELETE FROM farming_posts WHERE kind = 'photo'")

    _drop_if_present(_STORAGE_CONSTRAINT)
    op.create_check_constraint(
        "storage_path_video_only",
        "farming_posts",
        "kind = 'video' OR storage_path IS NULL",
    )

    _drop_if_present(_KIND_CONSTRAINT)
    op.create_check_constraint(
        "kind_allowed", "farming_posts", "kind IN ('text', 'video')"
    )
