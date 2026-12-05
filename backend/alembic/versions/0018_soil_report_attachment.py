"""Soil report attachments

Adds one optional report attachment to each soil health record: the Soil Health Card or
lab report the farmer was given.

* ``attachment_path`` — server-generated object path in the dedicated **private**
  ``krishima-soil-reports`` bucket (``soil/<farm>/<test>/<uuid>.<ext>``).
* ``attachment_mime`` / ``attachment_size`` — what FastAPI verified against storage before
  writing the row, so a record never claims a file that is missing or of the wrong type.
* ``attachment_uploaded_at`` — when the verification passed.

All four are nullable: existing rows and records without a report stay valid. Dropping the
column does not delete a stored object (storage lifecycle is separate), but the API removes
the object when a report is replaced or removed.

Revision ID: 0018_soil_report_attachment
Revises: 0017_soil_health_records
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018_soil_report_attachment"
down_revision: str | None = "0017_soil_health_records"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "soil_health_records", sa.Column("attachment_path", sa.String(length=512), nullable=True)
    )
    op.add_column(
        "soil_health_records", sa.Column("attachment_mime", sa.String(length=64), nullable=True)
    )
    op.add_column(
        "soil_health_records", sa.Column("attachment_size", sa.BigInteger(), nullable=True)
    )
    op.add_column(
        "soil_health_records",
        sa.Column("attachment_uploaded_at", sa.DateTime(timezone=True), nullable=True),
    )
    # A path, a size and a time always travel together: a half-written attachment is a bug.
    op.create_check_constraint(
        "ck_soil_health_records_attachment_complete",
        "soil_health_records",
        "attachment_path IS NULL OR (attachment_mime IS NOT NULL "
        "AND attachment_size IS NOT NULL AND attachment_uploaded_at IS NOT NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_soil_health_records_attachment_complete",
        "soil_health_records",
        type_="check",
    )
    op.drop_column("soil_health_records", "attachment_uploaded_at")
    op.drop_column("soil_health_records", "attachment_size")
    op.drop_column("soil_health_records", "attachment_mime")
    op.drop_column("soil_health_records", "attachment_path")
