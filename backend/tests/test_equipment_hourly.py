"""Equipment: hourly pricing, request → confirm → complete, and operator-led service quotes.

The existing day-rental lifecycle is covered by ``test_equipment.py``; these tests add the
hourly path, the return/complete transition (with unrelated reservations preserved), and the
drone service-quote gate.
"""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
EQUIPMENT = "/api/v1/equipment"
RENTALS = "/api/v1/equipment-rentals"
SERVICES = "/api/v1/equipment-services"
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


def _machine(client: TestClient, token: str, **over) -> dict:
    body = {
        "name": "Mahindra 575 DI",
        "equipment_type": "tractor",
        "district": "Nashik",
        "daily_rate": "1200.00",
    }
    body.update(over)
    r = client.post(EQUIPMENT, json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "owner": _token(client, _register(client, "eo@example.com", ["equipment_owner"], "Owner")),
        "farmer": _token(client, _register(client, "ef1@example.com", ["farmer"], "F1")),
        "farmer2": _token(client, _register(client, "ef2@example.com", ["farmer"], "F2")),
    }


# --- hourly pricing -----------------------------------------------------------


def test_owner_sets_hourly_rate(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"], hourly_rate="250.00", minimum_hours=4)
    assert e["hourly_rate"] == "250.00"
    assert e["minimum_hours"] == 4


def test_minimum_hours_requires_hourly_rate(client: TestClient, cast: dict) -> None:
    r = client.post(
        EQUIPMENT,
        json={
            "name": "Bad", "equipment_type": "tractor", "district": "Nashik",
            "daily_rate": "100.00", "minimum_hours": 2,
        },
        headers=_auth(cast["owner"]),
    )
    assert r.status_code == 422


def test_hourly_quote_applies_minimum(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"], hourly_rate="250.00", minimum_hours=4)
    # Ask for 2 hours; the 4-hour minimum bills.
    r = client.post(
        RENTALS,
        json={
            "equipment_id": e["id"], "start_date": _d(1), "end_date": _d(2),
            "pricing_unit": "hour", "hours": 2,
        },
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["pricing_unit"] == "hour"
    assert body["rented_hours"] == 2
    assert body["total_amount"] == "1000.00"  # 4h minimum × 250
    assert body["daily_rate"] == "1200.00"


def test_hourly_above_minimum(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"], hourly_rate="250.00", minimum_hours=4)
    r = client.post(
        RENTALS,
        json={
            "equipment_id": e["id"], "start_date": _d(1), "end_date": _d(2),
            "pricing_unit": "hour", "hours": 6,
        },
        headers=_auth(cast["farmer"]),
    ).json()
    assert r["total_amount"] == "1500.00"  # 6 × 250


def test_hourly_requires_hours(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"], hourly_rate="250.00")
    r = client.post(
        RENTALS,
        json={"equipment_id": e["id"], "start_date": _d(1), "end_date": _d(2), "pricing_unit": "hour"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


def test_hourly_on_day_only_machine_conflicts(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])  # no hourly rate
    r = client.post(
        RENTALS,
        json={
            "equipment_id": e["id"], "start_date": _d(1), "end_date": _d(2),
            "pricing_unit": "hour", "hours": 3,
        },
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 409


# --- completion / return ------------------------------------------------------


def test_complete_confirmed_frees_dates(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    rental = client.post(
        RENTALS,
        json={"equipment_id": e["id"], "start_date": _d(0), "end_date": _d(2)},
        headers=_auth(cast["farmer"]),
    ).json()
    client.post(f"{RENTALS}/{rental['id']}/confirm", headers=_auth(cast["owner"]))

    done = client.post(f"{RENTALS}/{rental['id']}/complete", headers=_auth(cast["farmer"]))
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "completed"
    assert done.json()["completed_at"] is not None

    # Dates free again for another renter.
    other = client.post(
        RENTALS,
        json={"equipment_id": e["id"], "start_date": _d(0), "end_date": _d(2)},
        headers=_auth(cast["farmer2"]),
    )
    assert other.status_code == 201


def test_complete_is_idempotent(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    rental = client.post(
        RENTALS,
        json={"equipment_id": e["id"], "start_date": _d(0), "end_date": _d(2)},
        headers=_auth(cast["farmer"]),
    ).json()
    client.post(f"{RENTALS}/{rental['id']}/confirm", headers=_auth(cast["owner"]))
    client.post(f"{RENTALS}/{rental['id']}/complete", headers=_auth(cast["farmer"]))
    again = client.post(f"{RENTALS}/{rental['id']}/complete", headers=_auth(cast["farmer"]))
    assert again.status_code == 200
    assert again.json()["status"] == "completed"


def test_complete_before_start_conflicts(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    rental = client.post(
        RENTALS,
        json={"equipment_id": e["id"], "start_date": _d(3), "end_date": _d(5)},
        headers=_auth(cast["farmer"]),
    ).json()
    client.post(f"{RENTALS}/{rental['id']}/confirm", headers=_auth(cast["owner"]))
    r = client.post(f"{RENTALS}/{rental['id']}/complete", headers=_auth(cast["farmer"]))
    assert r.status_code == 409


def test_complete_leaves_unrelated_reservation(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    a = client.post(
        RENTALS,
        json={"equipment_id": e["id"], "start_date": _d(0), "end_date": _d(2)},
        headers=_auth(cast["farmer"]),
    ).json()
    b = client.post(
        RENTALS,
        json={"equipment_id": e["id"], "start_date": _d(5), "end_date": _d(7)},
        headers=_auth(cast["farmer2"]),
    ).json()
    client.post(f"{RENTALS}/{a['id']}/confirm", headers=_auth(cast["owner"]))
    client.post(f"{RENTALS}/{b['id']}/confirm", headers=_auth(cast["owner"]))

    client.post(f"{RENTALS}/{a['id']}/complete", headers=_auth(cast["farmer"]))

    # B is still confirmed and still blocks its dates.
    assert client.get(f"{RENTALS}/{b['id']}", headers=_auth(cast["farmer2"])).json()["status"] == "confirmed"


def test_cancelled_cannot_complete(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    rental = client.post(
        RENTALS,
        json={"equipment_id": e["id"], "start_date": _d(3), "end_date": _d(5)},
        headers=_auth(cast["farmer"]),
    ).json()
    client.post(f"{RENTALS}/{rental['id']}/confirm", headers=_auth(cast["owner"]))
    client.post(f"{RENTALS}/{rental['id']}/cancel", headers=_auth(cast["farmer"]))
    r = client.post(f"{RENTALS}/{rental['id']}/complete", headers=_auth(cast["farmer"]))
    assert r.status_code == 409


# --- drone service quote ------------------------------------------------------


def test_drone_is_flagged_as_service(client: TestClient, cast: dict) -> None:
    d = _machine(client, cast["owner"], equipment_type="drone", name="Agri Drone")
    assert d["requires_service_quote"] is True


def test_drone_direct_rental_refused(client: TestClient, cast: dict) -> None:
    d = _machine(client, cast["owner"], equipment_type="drone", name="Agri Drone")
    r = client.post(
        RENTALS,
        json={"equipment_id": d["id"], "start_date": _d(1), "end_date": _d(2)},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 409
    assert "service" in r.json()["detail"].lower()


def test_service_quote_lifecycle(client: TestClient, cast: dict) -> None:
    d = _machine(client, cast["owner"], equipment_type="drone", name="Agri Drone")

    req = client.post(
        SERVICES,
        json={"equipment_id": d["id"], "acres": "2.5", "requested_date": _d(3)},
        headers=_auth(cast["farmer"]),
    )
    assert req.status_code == 201, req.text
    qid = req.json()["id"]
    assert req.json()["status"] == "requested"

    quoted = client.post(
        f"{SERVICES}/{qid}/quote",
        json={"amount": "3500.00", "note": "2.5 acres"},
        headers=_auth(cast["owner"]),
    )
    assert quoted.status_code == 200
    assert quoted.json()["status"] == "quoted"

    accepted = client.post(f"{SERVICES}/{qid}/accept", headers=_auth(cast["farmer"]))
    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["status"] == "accepted"
    rental_id = accepted.json()["rental_id"]
    assert rental_id is not None

    rental = client.get(f"{RENTALS}/{rental_id}", headers=_auth(cast["farmer"])).json()
    assert rental["status"] == "confirmed"
    assert rental["total_amount"] == "3500.00"


def test_service_request_rejects_non_service_machine(client: TestClient, cast: dict) -> None:
    t = _machine(client, cast["owner"], equipment_type="tractor")
    r = client.post(
        SERVICES,
        json={"equipment_id": t["id"], "acres": "1", "requested_date": _d(2)},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


def test_service_accept_twice_is_idempotent(client: TestClient, cast: dict) -> None:
    d = _machine(client, cast["owner"], equipment_type="drone", name="Drone")
    qid = client.post(
        SERVICES,
        json={"equipment_id": d["id"], "acres": "1", "requested_date": _d(3)},
        headers=_auth(cast["farmer"]),
    ).json()["id"]
    client.post(f"{SERVICES}/{qid}/quote", json={"amount": "1000.00"}, headers=_auth(cast["owner"]))
    first = client.post(f"{SERVICES}/{qid}/accept", headers=_auth(cast["farmer"])).json()
    second = client.post(f"{SERVICES}/{qid}/accept", headers=_auth(cast["farmer"]))
    assert second.status_code == 200
    assert second.json()["rental_id"] == first["rental_id"]


def test_only_owner_quotes(client: TestClient, cast: dict) -> None:
    d = _machine(client, cast["owner"], equipment_type="drone", name="Drone")
    qid = client.post(
        SERVICES,
        json={"equipment_id": d["id"], "acres": "1", "requested_date": _d(3)},
        headers=_auth(cast["farmer"]),
    ).json()["id"]
    # A farmer has no equipment_owner role: the role gate refuses first.
    r = client.post(f"{SERVICES}/{qid}/quote", json={"amount": "1000.00"}, headers=_auth(cast["farmer"]))
    assert r.status_code == 403
