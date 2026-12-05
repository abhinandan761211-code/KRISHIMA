"""Transporter vehicles and shipment assignment (Phase 32).

The contract under test:

* a transporter adds, edits, lists and pauses **their own** vehicles (positive capacity);
* the assigned transporter links an **active** vehicle they own to a shipment before pickup;
* capacity must cover the shipment weight — the 800 kg example;
* paused vehicles are refused; reassignment before pickup works; changes after pickup are
  rejected;
* vehicle assignment is optional, and its details are visible to the farmer, the buyer and
  the assigned transporter, and are **preserved** on a completed shipment;
* a pickup and a vehicle change cannot race (shipment row lock).
"""

import threading
import time
import uuid
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.order import Shipment

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
LISTINGS = "/api/v1/listings"
ORDERS = "/api/v1/orders"
SHIPMENTS = "/api/v1/shipments"
VEHICLES = "/api/v1/vehicles"
PASSWORD = "S3cure-Passw0rd"
PICKUP = (date.today() + timedelta(days=7)).isoformat()


# --- helpers ------------------------------------------------------------------


def _email(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}@example.com"


def _register(client: TestClient, roles: list[str], name: str) -> dict:
    r = client.post(
        REGISTER,
        json={"name": name, "email": _email("veh"), "password": PASSWORD, "roles": roles},
    )
    assert r.status_code == 201, r.text
    return r.json()


def _token(client: TestClient, email: str) -> str:
    r = client.post(LOGIN, json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _vehicle(client: TestClient, token: str, *, reg: str | None = None, capacity: str = "800", vtype: str = "truck"):
    registration = reg or f"MH{uuid.uuid4().hex[:4].upper()} AB {uuid.uuid4().int % 9999:04d}"
    return client.post(
        VEHICLES,
        json={"registration_number": registration, "vehicle_type": vtype, "capacity_kg": capacity},
        headers=_auth(token),
    )


def _shipment(client: TestClient, cast: dict, kg: str = "500") -> dict:
    """A confirmed order with an assigned (not yet picked up) shipment."""
    listing = client.post(
        LISTINGS,
        json={
            "crop": "onion",
            "grade": "A",
            "quantity": "2000",
            "unit": "kg",
            "price_per_kg": "18.50",
            "district": "Nashik",
            "pickup_date": PICKUP,
        },
        headers=_auth(cast["farmer"]),
    ).json()
    order = client.post(
        ORDERS,
        json={"listing_id": listing["id"], "quantity": kg, "unit": "kg"},
        headers=_auth(cast["buyer"]),
    ).json()
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
    r = client.post(
        f"{ORDERS}/{order['id']}/shipment",
        json={"transporter_id": cast["transporter_id"]},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _assign(client: TestClient, token: str, shipment_id: int, vehicle_id: int):
    return client.put(
        f"{SHIPMENTS}/{shipment_id}/vehicle",
        json={"vehicle_id": vehicle_id},
        headers=_auth(token),
    )


def _advance(client: TestClient, token: str, shipment_id: int, step: str):
    return client.patch(
        f"{SHIPMENTS}/{shipment_id}/status", json={"status": step}, headers=_auth(token)
    )


@pytest.fixture
def cast(isolated_client: TestClient) -> dict:
    client = isolated_client
    farmer = _register(client, ["farmer"], "Farmer")
    buyer = _register(client, ["buyer"], "Buyer")
    transporter = _register(client, ["transporter"], "Transporter")
    return {
        "farmer": _token(client, farmer["email"]),
        "buyer": _token(client, buyer["email"]),
        "transporter": _token(client, transporter["email"]),
        "transporter_id": transporter["id"],
    }


# --- vehicle management -------------------------------------------------------


def test_add_edit_list_and_pause(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client

    created = _vehicle(client, cast["transporter"], reg="mh15 ab 1234", capacity="800")
    assert created.status_code == 201, created.text
    vehicle = created.json()
    # Registration is normalised (upper-case, single spaces).
    assert vehicle["registration_number"] == "MH15 AB 1234"
    assert vehicle["capacity_kg"] == "800"
    assert vehicle["vehicle_type"] == "truck"
    assert vehicle["is_active"] is True

    edited = client.patch(
        f"{VEHICLES}/{vehicle['id']}",
        json={"capacity_kg": "1200", "vehicle_type": "tempo"},
        headers=_auth(cast["transporter"]),
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["capacity_kg"] == "1200"
    assert edited.json()["vehicle_type"] == "tempo"

    paused = client.patch(
        f"{VEHICLES}/{vehicle['id']}", json={"is_active": False}, headers=_auth(cast["transporter"])
    )
    assert paused.status_code == 200
    assert paused.json()["is_active"] is False

    # Paused vehicles are kept, and can be filtered out.
    everything = client.get(VEHICLES, headers=_auth(cast["transporter"])).json()
    assert [v["is_active"] for v in everything] == [False]
    active_only = client.get(
        VEHICLES, params={"include_paused": False}, headers=_auth(cast["transporter"])
    ).json()
    assert active_only == []


def test_capacity_must_be_positive(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client
    for capacity in ("0", "-50"):
        r = _vehicle(client, cast["transporter"], capacity=capacity)
        assert r.status_code == 422, (capacity, r.text)


def test_duplicate_registration_is_refused(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client
    assert _vehicle(client, cast["transporter"], reg="MH12 CD 5678").status_code == 201
    dup = _vehicle(client, cast["transporter"], reg="mh12  cd   5678")
    assert dup.status_code == 409, dup.text


# --- the 800 kg example -------------------------------------------------------


def test_assign_800kg_vehicle_to_500kg_shipment(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client
    shipment = _shipment(client, cast, kg="500")
    vehicle = _vehicle(client, cast["transporter"], capacity="800").json()

    r = _assign(client, cast["transporter"], shipment["id"], vehicle["id"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["vehicle_id"] == vehicle["id"]
    assert body["vehicle_registration_number"] == vehicle["registration_number"]
    assert body["vehicle_type"] == "truck"
    assert float(body["vehicle_capacity_kg"]) == 800.0
    assert body["vehicle_assigned_at"]


def test_insufficient_capacity_is_refused(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client
    shipment = _shipment(client, cast, kg="800")
    small = _vehicle(client, cast["transporter"], capacity="500").json()

    r = _assign(client, cast["transporter"], shipment["id"], small["id"])
    assert r.status_code == 409, r.text
    assert "500" in r.json()["detail"] and "800" in r.json()["detail"]

    # Nothing was written.
    detail = client.get(f"{SHIPMENTS}/{shipment['id']}", headers=_auth(cast["farmer"])).json()
    assert detail["shipment"]["vehicle_id"] is None

    # Exact capacity is enough.
    exact = _vehicle(client, cast["transporter"], capacity="800").json()
    assert _assign(client, cast["transporter"], shipment["id"], exact["id"]).status_code == 200


def test_paused_vehicle_cannot_be_assigned(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client
    shipment = _shipment(client, cast, kg="500")
    vehicle = _vehicle(client, cast["transporter"], capacity="800").json()
    client.patch(
        f"{VEHICLES}/{vehicle['id']}", json={"is_active": False}, headers=_auth(cast["transporter"])
    )

    r = _assign(client, cast["transporter"], shipment["id"], vehicle["id"])
    assert r.status_code == 409, r.text
    assert "paused" in r.json()["detail"].lower()

    # A fixed capacity paired with a paused -> resumed vehicle works again.
    client.patch(
        f"{VEHICLES}/{vehicle['id']}", json={"is_active": True}, headers=_auth(cast["transporter"])
    )
    assert _assign(client, cast["transporter"], shipment["id"], vehicle["id"]).status_code == 200


# --- reassignment and the pickup cutoff ---------------------------------------


def test_reassign_before_pickup(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client
    shipment = _shipment(client, cast, kg="500")
    first = _vehicle(client, cast["transporter"], capacity="800").json()
    second = _vehicle(client, cast["transporter"], capacity="1500", vtype="tempo").json()

    assert _assign(client, cast["transporter"], shipment["id"], first["id"]).status_code == 200
    again = _assign(client, cast["transporter"], shipment["id"], second["id"])
    assert again.status_code == 200, again.text
    assert again.json()["vehicle_id"] == second["id"]
    assert again.json()["vehicle_registration_number"] == second["registration_number"]


def test_assignment_rejected_after_pickup(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client
    shipment = _shipment(client, cast, kg="500")
    vehicle = _vehicle(client, cast["transporter"], capacity="800").json()
    other = _vehicle(client, cast["transporter"], capacity="900").json()

    assert _assign(client, cast["transporter"], shipment["id"], vehicle["id"]).status_code == 200
    assert _advance(client, cast["transporter"], shipment["id"], "picked_up").status_code == 200

    late = _assign(client, cast["transporter"], shipment["id"], other["id"])
    assert late.status_code == 409, late.text
    assert "pickup" in late.json()["detail"].lower()

    # Clearing is refused too.
    assert (
        client.delete(f"{SHIPMENTS}/{shipment['id']}/vehicle", headers=_auth(cast["transporter"])).status_code
        == 409
    )


def test_vehicle_can_be_cleared_before_pickup(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client
    shipment = _shipment(client, cast, kg="500")
    vehicle = _vehicle(client, cast["transporter"], capacity="800").json()

    assert _assign(client, cast["transporter"], shipment["id"], vehicle["id"]).status_code == 200
    cleared = client.delete(
        f"{SHIPMENTS}/{shipment['id']}/vehicle", headers=_auth(cast["transporter"])
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["vehicle_id"] is None
    assert cleared.json()["vehicle_registration_number"] is None


# --- visibility and preservation ----------------------------------------------


def test_farmer_buyer_transporter_see_the_vehicle(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client
    shipment = _shipment(client, cast, kg="500")
    vehicle = _vehicle(client, cast["transporter"], capacity="800").json()
    _assign(client, cast["transporter"], shipment["id"], vehicle["id"])

    for who in ("farmer", "buyer", "transporter"):
        detail = client.get(f"{SHIPMENTS}/{shipment['id']}", headers=_auth(cast[who]))
        assert detail.status_code == 200, (who, detail.text)
        body = detail.json()
        # The farmer and buyer read the shipment under "shipment"; the transporter too.
        ship = body.get("shipment", body)
        assert ship["vehicle_registration_number"] == vehicle["registration_number"], who


def test_vehicle_details_survive_completion_and_edits(
    isolated_client: TestClient, cast: dict
) -> None:
    """A completed shipment keeps the snapshot, even if the vehicle is later paused/edited."""
    client = isolated_client
    shipment = _shipment(client, cast, kg="500")
    vehicle = _vehicle(client, cast["transporter"], capacity="800").json()
    _assign(client, cast["transporter"], shipment["id"], vehicle["id"])
    registration_at_assignment = vehicle["registration_number"]

    for step in ("picked_up", "in_transit", "delivered"):
        assert _advance(client, cast["transporter"], shipment["id"], step).status_code == 200

    # The owner now pauses and renames the vehicle.
    client.patch(
        f"{VEHICLES}/{vehicle['id']}",
        json={"is_active": False, "capacity_kg": "999"},
        headers=_auth(cast["transporter"]),
    )

    for who in ("farmer", "buyer", "transporter"):
        body = client.get(f"{SHIPMENTS}/{shipment['id']}", headers=_auth(cast[who])).json()
        ship = body.get("shipment", body)
        assert ship["status"] == "delivered"
        assert ship["vehicle_registration_number"] == registration_at_assignment
        assert float(ship["vehicle_capacity_kg"]) == 800.0, "the snapshot, not 999"


def test_assignment_is_optional(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client
    shipment = _shipment(client, cast, kg="500")
    # A shipment with no vehicle is valid all the way through delivery.
    for step in ("picked_up", "in_transit", "delivered"):
        assert _advance(client, cast["transporter"], shipment["id"], step).status_code == 200

    body = client.get(f"{SHIPMENTS}/{shipment['id']}", headers=_auth(cast["farmer"])).json()
    ship = body.get("shipment", body)
    assert ship["vehicle_id"] is None
    assert ship["vehicle_registration_number"] is None


# --- cross-account access -----------------------------------------------------


def test_cross_account_access_is_denied(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client
    shipment = _shipment(client, cast, kg="500")
    vehicle = _vehicle(client, cast["transporter"], capacity="800").json()

    other = _register(client, ["transporter"], "Other Transporter")
    other_token = _token(client, other["email"])
    other_vehicle = _vehicle(client, other_token, capacity="900").json()

    # Another transporter cannot see or edit this vehicle.
    assert (
        client.patch(
            f"{VEHICLES}/{vehicle['id']}", json={"capacity_kg": "1000"}, headers=_auth(other_token)
        ).status_code
        == 404
    )
    assert [v["id"] for v in client.get(VEHICLES, headers=_auth(other_token)).json()] == [
        other_vehicle["id"]
    ]

    # Nor assign this shipment (not theirs), nor their own vehicle to it.
    assert _assign(client, other_token, shipment["id"], other_vehicle["id"]).status_code == 404
    assert _assign(client, cast["transporter"], shipment["id"], other_vehicle["id"]).status_code == 404

    # The farmer and buyer cannot manage vehicles at all.
    assert _vehicle(client, cast["farmer"]).status_code == 403
    assert (
        _assign(client, cast["farmer"], shipment["id"], vehicle["id"]).status_code == 403
    )


# --- race: assignment vs pickup ----------------------------------------------


def test_pickup_and_vehicle_change_cannot_race(
    isolated_client: TestClient, cast: dict
) -> None:
    """A vehicle change must never land *after* the shipment was picked up.

    Asserting "one 409 and one 200" would be wrong: the swap may legitimately happen first
    and the pickup second, in which case both succeed and that is correct. The invariant
    that actually matters is temporal — ``vehicle_assigned_at`` must not be later than
    ``picked_up_at``. Without the shipment row lock (and the re-read under it) the swap
    sails through with a 200 while the shipment is already picked up, which this catches.

    Contention is forced: an outside session holds the shipment row, so both requests
    queue behind it.
    """
    client = isolated_client
    shipment = _shipment(client, cast, kg="500")
    first = _vehicle(client, cast["transporter"], capacity="800").json()
    second = _vehicle(client, cast["transporter"], capacity="1200").json()
    assert _assign(client, cast["transporter"], shipment["id"], first["id"]).status_code == 200

    holder = SessionLocal()
    holder.execute(select(Shipment).where(Shipment.id == shipment["id"]).with_for_update()).first()

    results: dict[str, int] = {}

    def do_pickup() -> None:
        results["pickup"] = _advance(
            client, cast["transporter"], shipment["id"], "picked_up"
        ).status_code

    def do_swap() -> None:
        results["swap"] = _assign(
            client, cast["transporter"], shipment["id"], second["id"]
        ).status_code

    threads = [threading.Thread(target=do_pickup), threading.Thread(target=do_swap)]
    for t in threads:
        t.start()
    time.sleep(1.0)
    holder.commit()
    holder.close()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "pickup/vehicle race deadlocked"

    with SessionLocal() as db:
        row = db.execute(
            select(Shipment.status, Shipment.vehicle_assigned_at, Shipment.picked_up_at).where(
                Shipment.id == shipment["id"]
            )
        ).one()

    status, assigned_at, picked_up_at = row
    assert status == "picked_up", row
    # The core invariant: no vehicle change after pickup.
    assert not (
        assigned_at is not None and picked_up_at is not None and assigned_at > picked_up_at
    ), f"vehicle changed after pickup: {results} {row}"
