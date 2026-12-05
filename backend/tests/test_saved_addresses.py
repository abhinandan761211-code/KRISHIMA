"""Saved addresses and copying one into an order's pickup details (Phase 33).

The contract under test:

* any of the eight public roles can create, list, edit and delete **their own** addresses;
* another account cannot read, edit or delete them (404), nor use one for a pickup;
* a farmer can set pickup details by picking a saved address, and the details are
  **copied** onto the order — so editing the saved address afterwards does not change an
  existing pickup;
* manual address entry still works.
"""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
ADDRESSES = "/api/v1/addresses"
LISTINGS = "/api/v1/listings"
ORDERS = "/api/v1/orders"
PASSWORD = "S3cure-Passw0rd"
PICKUP_DATE = (date.today() + timedelta(days=7)).isoformat()

ALL_EIGHT = [
    "farmer",
    "buyer",
    "retailer",
    "transporter",
    "warehouse_operator",
    "worker",
    "content_creator",
    "equipment_owner",
]


# --- helpers ------------------------------------------------------------------


def _email(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}@example.com"


def _register(client: TestClient, roles: list[str], name: str) -> dict:
    r = client.post(
        REGISTER,
        json={"name": name, "email": _email("addr"), "password": PASSWORD, "roles": roles},
    )
    assert r.status_code == 201, r.text
    return r.json()


def _token(client: TestClient, email: str) -> str:
    r = client.post(LOGIN, json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _address_body(**overrides) -> dict:
    body = {
        "label": "Home farm",
        "address": "Gate 2, Dindori road",
        "village_or_city": "Ozar",
        "district": "Nashik",
        "pin_code": "422002",
        "contact_number": "+91 98765 43210",
    }
    body.update(overrides)
    return body


def _create(client: TestClient, token: str, **overrides):
    return client.post(ADDRESSES, json=_address_body(**overrides), headers=_auth(token))


def _confirmed_order(client: TestClient, farmer: str, buyer: str) -> dict:
    listing = client.post(
        LISTINGS,
        json={
            "crop": "onion",
            "grade": "A",
            "quantity": "1000",
            "unit": "kg",
            "price_per_kg": "18.50",
            "district": "Nashik",
            "pickup_date": PICKUP_DATE,
        },
        headers=_auth(farmer),
    ).json()
    order = client.post(
        ORDERS,
        json={"listing_id": listing["id"], "quantity": "100", "unit": "kg"},
        headers=_auth(buyer),
    ).json()
    confirmed = client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(farmer))
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()


def _window() -> tuple[str, str]:
    start = datetime.now(UTC) + timedelta(days=1)
    return start.isoformat(), (start + timedelta(hours=2)).isoformat()


def _set_pickup(client: TestClient, farmer: str, order_id: int, **payload):
    frm, to = _window()
    body = {"pickup_from": frm, "pickup_to": to, **payload}
    return client.put(f"{ORDERS}/{order_id}/pickup-details", json=body, headers=_auth(farmer))


@pytest.fixture
def cast(isolated_client: TestClient) -> dict:
    client = isolated_client
    farmer = _register(client, ["farmer"], "Farmer")
    buyer = _register(client, ["buyer"], "Buyer")
    return {
        "farmer": _token(client, farmer["email"]),
        "farmer_id": farmer["id"],
        "buyer": _token(client, buyer["email"]),
        "buyer_id": buyer["id"],
    }


# --- CRUD across all eight roles ----------------------------------------------


@pytest.mark.parametrize("role", ALL_EIGHT)
def test_every_public_role_can_save_an_address(isolated_client: TestClient, role: str) -> None:
    client = isolated_client
    account = _register(client, [role], f"{role} user")
    token = _token(client, account["email"])

    created = _create(client, token)
    assert created.status_code == 201, (role, created.text)
    body = created.json()
    assert body["label"] == "Home farm"
    assert body["district"] == "nashik"  # normalised like every other district
    assert body["pin_code"] == "422002"
    assert body["user_id"] == account["id"]

    listed = client.get(ADDRESSES, headers=_auth(token))
    assert listed.status_code == 200
    assert [a["id"] for a in listed.json()] == [body["id"]]


def test_create_list_edit_delete(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client
    created = _create(client, cast["farmer"])
    assert created.status_code == 201, created.text
    addr = created.json()

    edited = client.patch(
        f"{ADDRESSES}/{addr['id']}",
        json={"label": "Farm gate", "pin_code": "422003"},
        headers=_auth(cast["farmer"]),
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["label"] == "Farm gate"
    assert edited.json()["pin_code"] == "422003"
    # Untouched fields are unchanged.
    assert edited.json()["village_or_city"] == "Ozar"

    # Clearing the optional contact number is explicit.
    cleared = client.patch(
        f"{ADDRESSES}/{addr['id']}", json={"contact_number": None}, headers=_auth(cast["farmer"])
    )
    assert cleared.status_code == 200
    assert cleared.json()["contact_number"] is None

    deleted = client.delete(f"{ADDRESSES}/{addr['id']}", headers=_auth(cast["farmer"]))
    assert deleted.status_code == 204
    assert client.get(ADDRESSES, headers=_auth(cast["farmer"])).json() == []
    assert client.get(f"{ADDRESSES}/{addr['id']}", headers=_auth(cast["farmer"])).status_code == 404


def test_validation(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client
    # PIN code must be six digits.
    assert _create(client, cast["farmer"], pin_code="4220").status_code == 422
    assert _create(client, cast["farmer"], pin_code="ABCDEF").status_code == 422
    # Unknown district is rejected like everywhere else in the app.
    bad = _create(client, cast["farmer"], district="Atlantis")
    assert bad.status_code == 422, bad.text
    # Blank label.
    assert _create(client, cast["farmer"], label="   ").status_code == 422


# --- ownership ----------------------------------------------------------------


def test_another_account_cannot_use_the_saved_address(
    isolated_client: TestClient, cast: dict
) -> None:
    client = isolated_client
    addr = _create(client, cast["farmer"]).json()

    # The buyer cannot read, edit or delete the farmer's address.
    assert client.get(f"{ADDRESSES}/{addr['id']}", headers=_auth(cast["buyer"])).status_code == 404
    assert (
        client.patch(
            f"{ADDRESSES}/{addr['id']}", json={"label": "Hijacked"}, headers=_auth(cast["buyer"])
        ).status_code
        == 404
    )
    assert client.delete(f"{ADDRESSES}/{addr['id']}", headers=_auth(cast["buyer"])).status_code == 404
    # And it never appears in the buyer's list.
    assert client.get(ADDRESSES, headers=_auth(cast["buyer"])).json() == []

    # The farmer still owns it, unchanged.
    own = client.get(f"{ADDRESSES}/{addr['id']}", headers=_auth(cast["farmer"]))
    assert own.status_code == 200
    assert own.json()["label"] == "Home farm"


def test_another_farmers_address_cannot_be_selected_for_a_pickup(
    isolated_client: TestClient, cast: dict
) -> None:
    """The core ownership test: a foreign saved address cannot be used on your order."""
    client = isolated_client
    other_farmer = _register(client, ["farmer"], "Other Farmer")
    other_token = _token(client, other_farmer["email"])
    theirs = _create(client, other_token, label="Their farm").json()

    order = _confirmed_order(client, cast["farmer"], cast["buyer"])

    r = _set_pickup(client, cast["farmer"], order["id"], saved_address_id=theirs["id"])
    assert r.status_code == 404, r.text
    # Nothing was written.
    detail = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["farmer"])).json()
    assert detail["pickup_details"] is None


# --- copying a saved address onto an order ------------------------------------


def test_saved_address_is_copied_onto_the_order(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client
    addr = _create(client, cast["farmer"]).json()
    order = _confirmed_order(client, cast["farmer"], cast["buyer"])

    r = _set_pickup(client, cast["farmer"], order["id"], saved_address_id=addr["id"])
    assert r.status_code == 200, r.text
    pickup = r.json()
    # The structured fields are folded into the pickup's free-text address.
    assert "Gate 2, Dindori road" in pickup["address"]
    assert "Ozar" in pickup["address"]
    assert "PIN 422002" in pickup["address"]
    assert pickup["contact_note"] == "Call +91 98765 43210"


def test_editing_the_address_does_not_change_an_existing_pickup(
    isolated_client: TestClient, cast: dict
) -> None:
    """The headline guarantee: the order keeps the details it was given."""
    client = isolated_client
    addr = _create(client, cast["farmer"]).json()
    order = _confirmed_order(client, cast["farmer"], cast["buyer"])

    original = _set_pickup(client, cast["farmer"], order["id"], saved_address_id=addr["id"]).json()
    original_address = original["address"]
    original_note = original["contact_note"]

    # The farmer now rewrites the saved address completely.
    client.patch(
        f"{ADDRESSES}/{addr['id']}",
        json={
            "address": "Completely different place",
            "village_or_city": "Pune",
            "district": "Pune",
            "pin_code": "411001",
            "contact_number": "+91 90000 00000",
        },
        headers=_auth(cast["farmer"]),
    )

    after = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["farmer"])).json()
    assert after["pickup_details"]["address"] == original_address
    assert after["pickup_details"]["contact_note"] == original_note

    # Deleting the saved address is equally harmless.
    assert client.delete(f"{ADDRESSES}/{addr['id']}", headers=_auth(cast["farmer"])).status_code == 204
    final = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["farmer"])).json()
    assert final["pickup_details"]["address"] == original_address
    assert final["pickup_details"]["contact_note"] == original_note


def test_manual_entry_still_works(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client
    order = _confirmed_order(client, cast["farmer"], cast["buyer"])

    r = _set_pickup(
        client,
        cast["farmer"],
        order["id"],
        address="Gate 4, Pimpalgaon mandi",
        contact_note="Ring twice",
    )
    assert r.status_code == 200, r.text
    assert r.json()["address"] == "Gate 4, Pimpalgaon mandi"
    assert r.json()["contact_note"] == "Ring twice"


def test_explicit_contact_note_overrides_the_saved_contact(
    isolated_client: TestClient, cast: dict
) -> None:
    client = isolated_client
    addr = _create(client, cast["farmer"]).json()
    order = _confirmed_order(client, cast["farmer"], cast["buyer"])

    r = _set_pickup(
        client,
        cast["farmer"],
        order["id"],
        saved_address_id=addr["id"],
        contact_note="Ask for Ramesh at the gate",
    )
    assert r.status_code == 200
    assert r.json()["contact_note"] == "Ask for Ramesh at the gate"


def test_neither_address_nor_saved_id_is_rejected(
    isolated_client: TestClient, cast: dict
) -> None:
    client = isolated_client
    order = _confirmed_order(client, cast["farmer"], cast["buyer"])
    r = _set_pickup(client, cast["farmer"], order["id"])
    assert r.status_code == 422, r.text
    assert "saved_address_id" in r.json()["detail"]
