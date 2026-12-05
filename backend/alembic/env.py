"""Alembic environment: uses the app's settings and model metadata."""

from logging.config import fileConfig

from alembic import context
from alembic.autogenerate import comparators
from alembic.operations import ops
from sqlalchemy import engine_from_config, pool

from app.core.config import settings
from app.db.base import Base
import app.models  # noqa: F401  (registers models on Base.metadata)

config = context.config
config.set_main_option("sqlalchemy.url", settings.sqlalchemy_database_uri.replace("%", "%%"))

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


# --- indexes owned by migrations -----------------------------------------------
#
# The model is the source of truth for *whether* an index exists, but not for its shape.
# Phase 24/25 ship covering composite indexes (``shop_orders`` listed/sorted by
# ``(farmer_id, created_at)``, the catalog by ``(status, district, created_at)``) that cannot
# be expressed as ``index=True`` on one column. Autogenerate would otherwise see them as
# "removed" and offer to drop exactly the indexes the queries rely on.
#
# So: drop requests for these names are ignored, while an index the model defines is still
# created if it is missing. A rename therefore still surfaces as an add, not a silent drop.
MIGRATION_OWNED_INDEXES = frozenset(
    {
        "ix_shop_products_catalog",
        "ix_posts_feed_kind",
        "ix_shop_orders_farmer_id",
        "ix_shop_orders_retailer_id",
        "ix_shop_orders_product_id",
        "ix_shop_orders_status",
        # Retailer Workspace (0039): report indexes and the partial unique index that keeps
        # one pool-allocation row per order cannot be expressed on the model.
        "ix_shop_orders_shop_created",
        "ix_shop_orders_shop_status_confirmed",
        "uq_allocations_one_pool_per_order",
        "ix_shop_order_payments_shop_received",
    }
)


@comparators.dispatch_for("schema")
def _ignore_migration_owned_drops(
    autogen_context, upgrade_ops, schemas=None
) -> None:
    """Drop the DROP INDEX operations for indexes the migrations create themselves.

    Registered as a schema comparator, it runs after autogenerate has built the operation
    list and before Alembic renders it. A ``DropIndexOp`` carries ``index_name``; create and
    simple operations do not, so they are left alone. Anything the model genuinely no longer
    defines still appears.
    """
    upgrade_ops.ops = [
        op
        for op in upgrade_ops.ops
        if not (
            isinstance(op, ops.DropIndexOp)
            and op.index_name in MIGRATION_OWNED_INDEXES
        )
    ]


def include_object(object, name, type_, reflected, compare_to) -> bool:
    """Keep migration-owned indexes out of the reflection comparison."""
    if type_ == "index" and name in MIGRATION_OWNED_INDEXES:
        return False
    return True


def run_migrations_offline() -> None:
    context.configure(
        url=settings.sqlalchemy_database_uri,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            include_object=include_object,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
