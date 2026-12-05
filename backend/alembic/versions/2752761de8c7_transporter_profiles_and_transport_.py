"""Transporter profiles and standalone transport bookings (Transport Services)

Purely additive:

* ``transporter_profiles`` — one per transporter: the districts served (GIN-indexed array)
  and vehicle types, so a farmer can discover a transporter by area and vehicle;
* ``transport_bookings`` — a standalone request to move goods with its own quote and status;
* ``transport_booking_events`` — the booking's status trail;
* ``transport_delivery_proof`` — one note/photo attached at delivery.

Exact pickup/delivery details and the proof are readable only by the two parties, enforced in
the API, not the schema.

Revision ID: 2752761de8c7
Revises: 6be773ece570
Create Date: 2026-12-04 19:12:20.762225
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "2752761de8c7"
down_revision: str | None = "6be773ece570"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "transport_bookings",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "requester_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "transporter_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("vehicle_type", sa.String(length=24), nullable=False),
        sa.Column("weight_kg", sa.Numeric(14, 3), nullable=True),
        sa.Column("pickup_date", sa.Date(), nullable=False),
        sa.Column("pickup_location", sa.String(length=240), nullable=False),
        sa.Column("delivery_location", sa.String(length=240), nullable=False),
        sa.Column("pickup_district", sa.String(length=96), nullable=False),
        sa.Column("delivery_district", sa.String(length=96), nullable=False),
        sa.Column("contact_phone", sa.String(length=20), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="requested"),
        sa.Column("quoted_amount", sa.Numeric(16, 2), nullable=True),
        sa.Column("quote_note", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "status IN ('requested', 'quoted', 'accepted', 'picked_up', 'in_transit', "
            "'delivered', 'cancelled')",
            name="ck_transport_bookings_status_allowed",
        ),
        sa.CheckConstraint("quoted_amount IS NULL OR quoted_amount > 0", name="ck_transport_bookings_quote_positive"),
        sa.CheckConstraint("weight_kg IS NULL OR weight_kg > 0", name="ck_transport_bookings_weight_positive"),
        sa.UniqueConstraint("requester_id", "idempotency_key", name="uq_transport_bookings_requester_idem"),
    )
    op.create_index("ix_transport_bookings_requester_id", "transport_bookings", ["requester_id"])
    op.create_index("ix_transport_bookings_transporter_id", "transport_bookings", ["transporter_id"])
    op.create_index("ix_transport_bookings_status", "transport_bookings", ["status"])

    op.create_table(
        "transporter_profiles",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("company_name", sa.String(length=120), nullable=False),
        sa.Column("service_districts", postgresql.ARRAY(sa.String(length=96)), nullable=False),
        sa.Column("vehicle_types", postgresql.ARRAY(sa.String(length=24)), nullable=False),
        sa.Column("base_fee", sa.Numeric(16, 2), nullable=False, server_default="0"),
        sa.Column("about", sa.Text(), nullable=True),
        sa.Column("is_accepting", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("base_fee >= 0", name="ck_transporter_profiles_base_fee_non_negative"),
        sa.CheckConstraint("length(btrim(company_name)) > 0", name="ck_transporter_profiles_company_name_not_blank"),
        sa.UniqueConstraint("user_id", name="uq_transporter_profiles_user_id"),
    )
    op.create_index(
        "ix_transporter_profiles_districts",
        "transporter_profiles",
        ["service_districts"],
        postgresql_using="gin",
    )

    op.create_table(
        "transport_booking_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "booking_id",
            sa.BigInteger(),
            sa.ForeignKey("transport_bookings.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("from_status", sa.String(length=16), nullable=True),
        sa.Column("to_status", sa.String(length=16), nullable=False),
        sa.Column(
            "actor_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("actor_role", sa.String(length=16), nullable=False),
        sa.Column("note", sa.String(length=240), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_transport_booking_events_booking_id", "transport_booking_events", ["booking_id"])

    op.create_table(
        "transport_delivery_proof",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "booking_id",
            sa.BigInteger(),
            sa.ForeignKey("transport_bookings.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "added_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("storage_path", sa.String(length=240), nullable=True),
        sa.Column("mime_type", sa.String(length=32), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "storage_path IS NOT NULL OR note IS NOT NULL", name="ck_transport_delivery_proof_proof_has_evidence"
        ),
        sa.UniqueConstraint("booking_id", name="uq_transport_delivery_proof_booking_id"),
    )


def downgrade() -> None:
    op.drop_table("transport_delivery_proof")
    op.drop_index("ix_transport_booking_events_booking_id", table_name="transport_booking_events")
    op.drop_table("transport_booking_events")
    op.drop_index(
        "ix_transporter_profiles_districts", table_name="transporter_profiles", postgresql_using="gin"
    )
    op.drop_table("transporter_profiles")
    op.drop_index("ix_transport_bookings_status", table_name="transport_bookings")
    op.drop_index("ix_transport_bookings_transporter_id", table_name="transport_bookings")
    op.drop_index("ix_transport_bookings_requester_id", table_name="transport_bookings")
    op.drop_table("transport_bookings")
