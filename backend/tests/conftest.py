"""Shared pytest fixtures.

Tests run against a real PostgreSQL database because the constraints under test
(unique email, unique user/role pairs, CHECK-constrained roles, TIMESTAMPTZ) live
in the migration. Set ``TEST_DATABASE_URL`` (or ``DATABASE_URL``) to a database
where the migration has been applied. Each test runs inside an outer
transaction that is rolled back, so the database is left untouched.
"""

import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.db.session import get_db, get_engine
from app.main import app

DATABASE_URL = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL")

# The Worker Account sprint requires the app engine (``settings.database_url`` from
# ``DATABASE_URL``) and the tests (``TEST_DATABASE_URL``) to hit the **same disposable
# database**. Some suites import ``SessionLocal`` directly, which binds to the app setting, so
# a mismatch would silently split the run across two databases. Fail before connecting, and
# never print the URL (it may contain a password).
_app_url = os.getenv("DATABASE_URL")
_test_url = os.getenv("TEST_DATABASE_URL")
if _app_url and _test_url and _app_url != _test_url:
    raise RuntimeError(
        "DATABASE_URL and TEST_DATABASE_URL must point at the same disposable database "
        "for the integration suite; they differ. Set both to the test database (never print them)."
    )

_engine = None
_SessionLocal = None


def _get_engine():
    global _engine, _SessionLocal
    if _engine is None:
        if not DATABASE_URL:
            pytest.skip("TEST_DATABASE_URL or DATABASE_URL must be set for integration tests")
        _engine = create_engine(DATABASE_URL, pool_pre_ping=True)
        _SessionLocal = sessionmaker(bind=_engine, autoflush=False, expire_on_commit=False)
    return _engine


@pytest.fixture(scope="session", autouse=True)
def _require_database() -> None:
    if not DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL or DATABASE_URL must be set for integration tests")
    engine = _get_engine()
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql("SELECT 1 FROM alembic_version LIMIT 1")
    except Exception as exc:  # pragma: no cover - environment setup problem
        pytest.skip(f"database not migrated ({exc}); run 'alembic upgrade head'")


@pytest.fixture
def db_session() -> Iterator[Session]:
    connection = _get_engine().connect()
    transaction = connection.begin()
    session = _SessionLocal(bind=connection)  # type: ignore[misc]

    # Nested transaction per test: commit() inside endpoints just releases this
    # savepoint, and the outer transaction is always rolled back afterwards.
    session.begin_nested()

    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture
def client(db_session: Session) -> Iterator[TestClient]:
    def override_get_db() -> Iterator[Session]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    # /health probes the same database as the rest of the API for this test run.
    app.dependency_overrides[get_engine] = _get_engine
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


# Tables Phase 3 tests write to, in FK-safe truncation order.
_TRUNCATE_ORDER = (
    "worker_case_messages",  # Worker Account: FK to worker_cases, users
    "worker_cases",  # Worker Account: FK to job_applications, jobs, users
    "worker_availability_blocks",  # Worker Account: FK to users
    "staff_role_audit",  # Phase 26: FK to users (actor, target)
    "user_staff_permissions",  # Phase 27: FK to users
    "user_staff_roles",  # Phase 26: FK to users
    "warehouse_stock_movements",  # Phase 28: FK to lots, bookings, warehouses
    "warehouse_stock_lots",  # Phase 28: FK to bookings, warehouses
    "shop_order_payments",  # Retailer Workspace: FK to shop_orders, shops
    "shop_order_price_revisions",  # Retailer Workspace: FK to shop_orders
    "shop_order_allocations",  # Retailer Workspace: FK to shop_orders, batches
    "shop_orders",  # Phase 25: FK to shop_products, shops and users
    "notifications",  # FK to users, orders, shipments, and shop_products (low-stock alerts)
    "shop_product_batches",  # Retailer Workspace: FK to shop_products, shops
    "shop_products",  # Phase 24: FK to shops
    "shops",  # Phase 24: FK to users
    "listing_offer_counters",  # Sell My Crops: FK to listing_offers, crop_listings, users
    "listing_offers",  # Sell My Crops: FK to crop_listings, orders, users
    "listing_photos",  # Sell My Crops: FK to crop_listings
    "purchase_offers",  # Phase 20: FK to purchase_requests and crop_listings
    "purchase_requests",  # Phase 19: FK to users
    "farm_finance_entries",  # Phase 17: FK to farms
    "soil_health_records",  # Phase 16: FK to farms
    "crop_activities",  # Phase 14: FK to crop_cycles
    "harvest_lots",  # Phase 15: FK to crop_cycles
    "crop_cycles",  # Phase 13: FK to farms
    "farms",
    "pilot_feedback",  # Phase 9: FK to users and orders, so it is truncated first
    "post_moderation_actions",  # Phase 12: reference posts and users
    "post_reports",
    "order_payment_events",  # Phase 10: both reference orders
    "order_payments",
    "farming_posts",
    "equipment_maintenance",  # Phase 31: FK to equipment, users
    "service_quotes",  # Equipment services: FK to equipment, rentals, users
    "equipment_rentals",
    "equipment",
    "wage_payments",  # Phase 30: FK to worker_attendance, jobs, users
    "worker_ratings",  # Find Workers: FK to job_applications, jobs, users
    "worker_attendance",  # Phase 29: FK to job_applications, jobs, users
    "job_applications",
    "jobs",
    "worker_profiles",
    "order_inspections",  # Buyer Workspace: FK to orders, users
    "order_certificates",  # Buyer Workspace: FK to orders, users
    "order_issues",
    "order_receipts",
    "order_pickup_details_history",
    "order_pickup_details",
    "shipment_events",
    "shipments",
    "order_status_history",
    "transport_delivery_proof",  # Transport: FK to bookings, users
    "transport_booking_events",  # Transport: FK to bookings, users
    "transport_bookings",  # Transport: FK to users
    "transporter_profiles",  # Transport: FK to users
    "orders",
    "crop_listings",
    "vehicles",  # Phase 32: FK to users; shipments.vehicle_id SET NULL
    "saved_addresses",  # Phase 33: FK to users
    "saved_suppliers",  # Phase 34: FK to users
    "saved_schemes",  # Government schemes: FK to users and schemes
    "schemes",  # Government schemes catalog (staff-managed)
    "user_roles",
    "users",
)


@pytest.fixture
def isolated_client() -> Iterator[TestClient]:
    """A client whose requests **really commit**, on their own connections.

    The ``client`` fixture wraps everything in one rolled-back transaction, which
    is great for isolation but makes cross-connection concurrency impossible (a
    second connection could never see the uncommitted listing/order, and row
    locks would block on a transaction that only ends at teardown).

    Concurrency tests use this fixture instead: each request gets its own session
    from the pool, so ``SELECT ... FOR UPDATE`` genuinely contends. The database is
    truncated before and after so the suite stays self-contained.
    """
    engine = _get_engine()

    def _truncate() -> None:
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "TRUNCATE " + ", ".join(_TRUNCATE_ORDER) + " RESTART IDENTITY CASCADE"
            )

    def override_get_db() -> Iterator[Session]:
        session = _SessionLocal()  # type: ignore[misc]
        try:
            yield session
        finally:
            session.close()

    _truncate()
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides.pop(get_engine, None)
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
        _truncate()


@pytest.fixture
def registered_user(client: TestClient) -> dict:
    payload = {
        "name": "Ramesh Kumar",
        "email": "ramesh@example.com",
        "password": "S3cure-Passw0rd",
        "roles": ["farmer", "transporter"],
    }
    response = client.post("/api/v1/auth/register", json=payload)
    assert response.status_code == 201, response.text
    return payload
