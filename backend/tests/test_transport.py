"""Transport Services: discovery, standalone booking, events, proof, and party-only access."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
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


def _profile(client: TestClient, token: str, **over) -> dict:
    body = {
        "company_name": "Patil Transport",
        "service_districts": ["nashik", "pune"],
        "vehicle_types": ["truck", "tempo"],
        "base_fee": "500.00",
    }
    body.update(over)
    r = client.put("/api/v1/transporters/me/profile", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _booking(client: TestClient, token: str, transporter_id: int, **over) -> dict:
    body = {
        "transporter_id": transporter_id,
        "vehicle_type": "truck",
        "weight_kg": "800",
        "pickup_date": _d(2),
        "pickup_location": "Plot 4, Sinnar Road, Nashik",
        "delivery_location": "Mandi Gate 2, Pune",
        "pickup_district": "Nashik",
        "delivery_district": "Pune",
        "contact_phone": "9876543210",
    }
    body.update(over)
    r = client.post("/api/v1/transport-bookings", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def cast(client: TestClient) -> dict:
    t = _token(client, _register(client, "tr1@example.com", ["transporter"], "T1"))
    t2 = _token(client, _register(client, "tr2@example.com", ["transporter"], "T2"))
    farmer = _token(client, _register(client, "tf@example.com", ["farmer"], "F"))
    farmer2 = _token(client, _register(client, "tf2@example.com", ["farmer"], "F2"))
    profile = _profile(client, t)
    _profile(client, t2, company_name="Other", service_districts=["mumbai"],
             vehicle_types=["van"], base_fee="900.00")
    return {
        "transporter": t, "transporter2": t2, "farmer": farmer, "farmer2": farmer2,
        "transporter_id": profile["user_id"],
    }


# --- discovery ----------------------------------------------------------------


def test_profile_upsert(client: TestClient, cast: dict) -> None:
    p = client.get("/api/v1/transporters/me/profile", headers=_auth(cast["transporter"])).json()
    assert p["company_name"] == "Patil Transport"
    assert "nashik" in p["service_districts"]


def test_discover_by_district_and_vehicle(client: TestClient, cast: dict) -> None:
    by_district = client.get(
        "/api/v1/transporters", params={"district": "Nashik"}, headers=_auth(cast["farmer"])
    ).json()
    assert by_district["total"] == 1
    assert by_district["items"][0]["company_name"] == "Patil Transport"

    by_vehicle = client.get(
        "/api/v1/transporters", params={"vehicle_type": "van"}, headers=_auth(cast["farmer"])
    ).json()
    assert by_vehicle["total"] == 1
    assert by_vehicle["items"][0]["company_name"] == "Other"


def test_profile_requires_transporter_role(client: TestClient, cast: dict) -> None:
    r = client.put(
        "/api/v1/transporters/me/profile",
        json={"company_name": "X", "service_districts": ["nashik"], "vehicle_types": ["truck"]},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 403


# --- booking lifecycle --------------------------------------------------------


def test_booking_and_quote_and_accept(client: TestClient, cast: dict) -> None:
    b = _booking(client, cast["farmer"], cast["transporter_id"])
    assert b["status"] == "requested"

    quoted = client.post(
        f"/api/v1/transport-bookings/{b['id']}/quote",
        json={"amount": "1800.00", "note": "incl. tolls"},
        headers=_auth(cast["transporter"]),
    )
    assert quoted.status_code == 200
    assert quoted.json()["status"] == "quoted"

    accepted = client.post(
        f"/api/v1/transport-bookings/{b['id']}/accept", headers=_auth(cast["farmer"])
    )
    assert accepted.status_code == 200
    assert accepted.json()["status"] == "accepted"


def test_status_progression_records_events(client: TestClient, cast: dict) -> None:
    b = _booking(client, cast["farmer"], cast["transporter_id"])
    client.post(f"/api/v1/transport-bookings/{b['id']}/quote", json={"amount": "1000"},
                headers=_auth(cast["transporter"]))
    client.post(f"/api/v1/transport-bookings/{b['id']}/accept", headers=_auth(cast["farmer"]))

    for target in ("picked_up", "in_transit", "delivered"):
        r = client.post(
            f"/api/v1/transport-bookings/{b['id']}/status",
            json={"status": target}, headers=_auth(cast["transporter"]),
        )
        assert r.status_code == 200, r.text
        assert r.json()["status"] == target

    detail = client.get(f"/api/v1/transport-bookings/{b['id']}", headers=_auth(cast["farmer"])).json()
    statuses = [e["to_status"] for e in detail["events"]]
    assert statuses == ["requested", "quoted", "accepted", "picked_up", "in_transit", "delivered"]


def test_invalid_transition_rejected(client: TestClient, cast: dict) -> None:
    b = _booking(client, cast["farmer"], cast["transporter_id"])
    client.post(f"/api/v1/transport-bookings/{b['id']}/quote", json={"amount": "1000"},
                headers=_auth(cast["transporter"]))
    client.post(f"/api/v1/transport-bookings/{b['id']}/accept", headers=_auth(cast["farmer"]))
    # Skip picked_up.
    r = client.post(
        f"/api/v1/transport-bookings/{b['id']}/status",
        json={"status": "delivered"}, headers=_auth(cast["transporter"]),
    )
    assert r.status_code == 409


def test_booking_idempotent(client: TestClient, cast: dict) -> None:
    b = _booking(client, cast["farmer"], cast["transporter_id"], idempotency_key="abc")
    r = client.post(
        "/api/v1/transport-bookings",
        json={
            "transporter_id": cast["transporter_id"], "vehicle_type": "truck",
            "pickup_date": _d(2), "pickup_location": "Plot 4", "delivery_location": "Mandi",
            "pickup_district": "Nashik", "delivery_district": "Pune",
            "idempotency_key": "abc",
        },
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 200
    assert r.json()["id"] == b["id"]


def test_cancel(client: TestClient, cast: dict) -> None:
    b = _booking(client, cast["farmer"], cast["transporter_id"])
    r = client.post(f"/api/v1/transport-bookings/{b['id']}/cancel", headers=_auth(cast["farmer"]))
    assert r.status_code == 200
    assert r.json()["status"] == "cancelled"


def test_delivery_proof_note(client: TestClient, cast: dict) -> None:
    b = _booking(client, cast["farmer"], cast["transporter_id"])
    client.post(f"/api/v1/transport-bookings/{b['id']}/quote", json={"amount": "1000"},
                headers=_auth(cast["transporter"]))
    client.post(f"/api/v1/transport-bookings/{b['id']}/accept", headers=_auth(cast["farmer"]))
    client.post(f"/api/v1/transport-bookings/{b['id']}/status", json={"status": "picked_up"},
                headers=_auth(cast["transporter"]))
    client.post(f"/api/v1/transport-bookings/{b['id']}/status", json={"status": "in_transit"},
                headers=_auth(cast["transporter"]))
    r = client.post(
        f"/api/v1/transport-bookings/{b['id']}/status",
        json={"status": "delivered", "delivery_note": "Handed to gate keeper"},
        headers=_auth(cast["transporter"]),
    )
    assert r.status_code == 200
    assert r.json()["delivery_proof"]["note"] == "Handed to gate keeper"


# --- party-only access --------------------------------------------------------


def test_exact_details_are_party_only(client: TestClient, cast: dict) -> None:
    b = _booking(client, cast["farmer"], cast["transporter_id"])
    # Requester and assigned transporter can read exact details.
    assert client.get(f"/api/v1/transport-bookings/{b['id']}", headers=_auth(cast["farmer"])).status_code == 200
    assert client.get(f"/api/v1/transport-bookings/{b['id']}", headers=_auth(cast["transporter"])).status_code == 200
    # A stranger and another transporter get 404.
    assert client.get(f"/api/v1/transport-bookings/{b['id']}", headers=_auth(cast["farmer2"])).status_code == 404
    assert client.get(f"/api/v1/transport-bookings/{b['id']}", headers=_auth(cast["transporter2"])).status_code == 404


def test_stranger_cannot_cancel(client: TestClient, cast: dict) -> None:
    b = _booking(client, cast["farmer"], cast["transporter_id"])
    r = client.post(f"/api/v1/transport-bookings/{b['id']}/cancel", headers=_auth(cast["farmer2"]))
    assert r.status_code == 404


def test_cannot_book_own_service(client: TestClient, cast: dict) -> None:
    # A transporter booking themselves is refused (they need a requester role too).
    r = client.post(
        "/api/v1/transport-bookings",
        json={
            "transporter_id": cast["transporter_id"], "vehicle_type": "truck",
            "pickup_date": _d(2), "pickup_location": "A place", "delivery_location": "B place",
            "pickup_district": "Nashik", "delivery_district": "Pune",
        },
        headers=_auth(cast["transporter"]),
    )
    assert r.status_code == 403  # lacks a requester role first
