"""Storage & Warehouse: full lifecycle with lots/balances/history and the farmer summary.

The booking/confirmation concurrency and cancellation rules are covered by
``test_warehouses.py``; these tests cover the farmer-facing storage position (own lots,
balances, receive/dispatch history) end to end, and re-assert operator permissions.
"""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
WAREHOUSES = "/api/v1/warehouses"
BOOKINGS = "/api/v1/warehouse-bookings"
PASSWORD = "S3cure-Passw0rd"


def _d(n: int) -> str:
    return (date.today() + timedelta(days=n)).isoformat()


def _register(client: TestClient, email: str, roles: list[str], name: str = "User") -> str:
    r = client.post(
        REGISTER, json={"name": name, "email": email, "password": PASSWORD, "roles": roles}
    )
    assert r.status_code == 201, r.text
    return email


def _token(client: TestClient, email: str) -> str:
    r = client.post(LOGIN, json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "operator": _token(client, _register(client, "sop@example.com", ["warehouse_operator"], "Op")),
        "farmer": _token(client, _register(client, "sfm@example.com", ["farmer"], "F")),
        "farmer2": _token(client, _register(client, "sfm2@example.com", ["farmer"], "F2")),
    }


def _setup_booking(client: TestClient, cast: dict, qty: str = "300") -> tuple[dict, dict]:
    wh = client.post(
        WAREHOUSES,
        json={
            "name": "Nashik Cold Storage", "district": "Nashik", "storage_type": "cold",
            "capacity_kg": "1000", "rate_per_kg_per_day": "0.75",
        },
        headers=_auth(cast["operator"]),
    ).json()
    booking = client.post(
        BOOKINGS,
        json={"warehouse_id": wh["id"], "quantity_kg": qty, "start_date": _d(1), "end_date": _d(10)},
        headers=_auth(cast["farmer"]),
    ).json()
    client.post(f"{BOOKINGS}/{booking['id']}/confirm", headers=_auth(cast["operator"]))
    return wh, booking


# --- discovery / operator permissions ----------------------------------------


def test_warehouse_discovery_filters(client: TestClient, cast: dict) -> None:
    client.post(
        WAREHOUSES,
        json={"name": "Dry Store", "district": "Pune", "storage_type": "dry",
              "capacity_kg": "500", "rate_per_kg_per_day": "0.50"},
        headers=_auth(cast["operator"]),
    )
    by_type = client.get(
        WAREHOUSES, params={"storage_type": "dry"}, headers=_auth(cast["farmer"])
    ).json()
    assert by_type["total"] == 1
    by_district = client.get(
        WAREHOUSES, params={"district": "pune"}, headers=_auth(cast["farmer"])
    ).json()
    assert by_district["total"] == 1


def test_operator_only_can_create(client: TestClient, cast: dict) -> None:
    r = client.post(
        WAREHOUSES,
        json={"name": "X", "district": "Nashik", "storage_type": "cold",
              "capacity_kg": "100", "rate_per_kg_per_day": "1.00"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 403


# --- receive / dispatch / balances -------------------------------------------


def test_full_storage_lifecycle_and_summary(client: TestClient, cast: dict) -> None:
    wh, booking = _setup_booking(client, cast, qty="300")

    # Operator receives a lot against the confirmed booking.
    lot = client.post(
        f"{BOOKINGS}/{booking['id']}/stock",
        json={"crop": "onion", "grade": "A", "quantity_kg": "200"},
        headers=_auth(cast["operator"]),
    )
    assert lot.status_code == 201, lot.text
    assert lot.json()["remaining_kg"] == "200.000"

    # Farmer sees the same lot (own booking) with a remaining balance.
    farmer_lots = client.get(
        "/api/v1/warehouse-stock-lots", headers=_auth(cast["farmer"])
    ).json()
    assert farmer_lots["total"] == 1
    assert farmer_lots["items"][0]["id"] == lot.json()["id"]

    # Farmer's storage summary reflects reserved 300, received 200, stored 200.
    summary = client.get("/api/v1/warehouse-stock/my-storage", headers=_auth(cast["farmer"])).json()
    assert summary["reserved_kg"] == "300.000"
    assert summary["received_kg"] == "200.000"
    assert summary["stored_kg"] == "200.000"
    assert summary["dispatched_kg"] == "0.000"
    assert len(summary["bookings"]) == 1

    # Operator dispatches 50 kg.
    disp = client.post(
        f"/api/v1/warehouse-stock-lots/{lot.json()['id']}/dispatch",
        json={"quantity_kg": "50"}, headers=_auth(cast["operator"]),
    )
    assert disp.status_code == 201
    assert disp.json()["remaining_kg"] == "150.000"

    # Movements: one in, one out — both visible to the farmer.
    moves = client.get(
        f"/api/v1/warehouse-stock-lots/{lot.json()['id']}/movements", headers=_auth(cast["farmer"])
    ).json()
    assert [m["direction"] for m in moves["items"]] == ["out", "in"]

    summary2 = client.get("/api/v1/warehouse-stock/my-storage", headers=_auth(cast["farmer"])).json()
    assert summary2["stored_kg"] == "150.000"
    assert summary2["dispatched_kg"] == "50.000"


def test_summary_scoped_to_own_bookings(client: TestClient, cast: dict) -> None:
    _setup_booking(client, cast)
    other = client.get("/api/v1/warehouse-stock/my-storage", headers=_auth(cast["farmer2"])).json()
    assert other["bookings"] == []
    assert float(other["reserved_kg"]) == 0


def test_farmer_cannot_receive_stock(client: TestClient, cast: dict) -> None:
    _wh, booking = _setup_booking(client, cast)
    r = client.post(
        f"{BOOKINGS}/{booking['id']}/stock",
        json={"crop": "onion", "grade": "A", "quantity_kg": "10"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 403


def test_other_farmer_cannot_read_lot(client: TestClient, cast: dict) -> None:
    _wh, booking = _setup_booking(client, cast)
    lot = client.post(
        f"{BOOKINGS}/{booking['id']}/stock",
        json={"crop": "onion", "grade": "A", "quantity_kg": "20"},
        headers=_auth(cast["operator"]),
    ).json()
    r = client.get(f"/api/v1/warehouse-stock-lots/{lot['id']}", headers=_auth(cast["farmer2"]))
    assert r.status_code == 404


def test_over_receive_beyond_reservation_conflicts(client: TestClient, cast: dict) -> None:
    _wh, booking = _setup_booking(client, cast, qty="100")
    r = client.post(
        f"{BOOKINGS}/{booking['id']}/stock",
        json={"crop": "onion", "grade": "A", "quantity_kg": "150"},
        headers=_auth(cast["operator"]),
    )
    assert r.status_code == 409


def test_dispatch_beyond_lot_conflicts(client: TestClient, cast: dict) -> None:
    _wh, booking = _setup_booking(client, cast, qty="100")
    lot = client.post(
        f"{BOOKINGS}/{booking['id']}/stock",
        json={"crop": "onion", "grade": "A", "quantity_kg": "40"},
        headers=_auth(cast["operator"]),
    ).json()
    r = client.post(
        f"/api/v1/warehouse-stock-lots/{lot['id']}/dispatch",
        json={"quantity_kg": "60"}, headers=_auth(cast["operator"]),
    )
    assert r.status_code == 409
