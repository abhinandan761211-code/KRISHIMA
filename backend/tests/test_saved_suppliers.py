"""Saved suppliers (Phase 34).

The contract under test:

* a buyer or retailer saves, removes and lists **farmer** accounts as suppliers;
* at most one record per (owner, farmer) pair, and repeated saves/removals are safe;
* each account sees only its own saved suppliers;
* the farmer's display name and **active listing count** use the marketplace's visibility
  rule, so a closed listing does not count;
* an invalid supplier role (non-farmer) is rejected, as is saving yourself;
* other roles cannot use the feature at all.
"""

import uuid
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
LISTINGS = "/api/v1/listings"
SUPPLIERS = "/api/v1/saved-suppliers"
PASSWORD = "S3cure-Passw0rd"
PICKUP_DATE = (date.today() + timedelta(days=7)).isoformat()


# --- helpers ------------------------------------------------------------------


def _email(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}@example.com"


def _register(client: TestClient, roles: list[str], name: str) -> dict:
    r = client.post(
        REGISTER,
        json={"name": name, "email": _email("sup"), "password": PASSWORD, "roles": roles},
    )
    assert r.status_code == 201, r.text
    return r.json()


def _token(client: TestClient, email: str) -> str:
    r = client.post(LOGIN, json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _save(client: TestClient, token: str, supplier_id: int):
    return client.post(SUPPLIERS, json={"supplier_id": supplier_id}, headers=_auth(token))


def _remove(client: TestClient, token: str, supplier_id: int):
    return client.delete(f"{SUPPLIERS}/{supplier_id}", headers=_auth(token))


def _listing(client: TestClient, farmer_token: str, *, qty: str = "1000"):
    return client.post(
        LISTINGS,
        json={
            "crop": "onion",
            "grade": "A",
            "quantity": qty,
            "unit": "kg",
            "price_per_kg": "18.50",
            "district": "Nashik",
            "pickup_date": PICKUP_DATE,
        },
        headers=_auth(farmer_token),
    )


@pytest.fixture
def cast(isolated_client: TestClient) -> dict:
    client = isolated_client
    farmer = _register(client, ["farmer"], "Ramesh Patil")
    buyer = _register(client, ["buyer"], "Buyer")
    retailer = _register(client, ["retailer"], "Retailer")
    return {
        "farmer": _token(client, farmer["email"]),
        "farmer_id": farmer["id"],
        "buyer": _token(client, buyer["email"]),
        "buyer_id": buyer["id"],
        "retailer": _token(client, retailer["email"]),
        "retailer_id": retailer["id"],
    }


# --- saving -------------------------------------------------------------------


def test_buyer_and_retailer_can_save_a_farmer(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client

    for who in ("buyer", "retailer"):
        r = _save(client, cast[who], cast["farmer_id"])
        assert r.status_code == 201, (who, r.text)
        body = r.json()
        assert body["farmer_id"] == cast["farmer_id"]
        assert body["farmer_name"] == "Ramesh Patil"
        assert body["active_listing_count"] == 0
        assert body["saved_at"]


def test_active_listing_count_uses_marketplace_visibility(
    isolated_client: TestClient, cast: dict
) -> None:
    client = isolated_client

    # Two active listings and one that will be closed.
    first = _listing(client, cast["farmer"]).json()
    _listing(client, cast["farmer"])
    third = _listing(client, cast["farmer"]).json()
    closed = client.post(f"{LISTINGS}/{first['id']}/close", headers=_auth(cast["farmer"]))
    assert closed.status_code == 200, closed.text

    saved = _save(client, cast["buyer"], cast["farmer_id"]).json()
    assert saved["active_listing_count"] == 2, (first["id"], third["id"])

    # The list recomputes the count, so it follows later changes.
    _listing(client, cast["farmer"])
    listed = client.get(SUPPLIERS, headers=_auth(cast["buyer"])).json()
    assert listed[0]["active_listing_count"] == 3


def test_duplicate_saves_are_safe(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client

    first = _save(client, cast["buyer"], cast["farmer_id"])
    assert first.status_code == 201
    original = first.json()

    for _ in range(3):
        again = _save(client, cast["buyer"], cast["farmer_id"])
        # A repeat is a 200 with the same record, not a second row.
        assert again.status_code == 200, again.text
        assert again.json()["farmer_id"] == original["farmer_id"]
        assert again.json()["saved_at"] == original["saved_at"]

    listed = client.get(SUPPLIERS, headers=_auth(cast["buyer"])).json()
    assert len(listed) == 1


def test_invalid_supplier_role_is_rejected(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client
    transporter = _register(client, ["transporter"], "Transporter")

    r = _save(client, cast["buyer"], transporter["id"])
    assert r.status_code == 422, r.text
    assert "farmer" in r.json()["detail"].lower()

    # A buyer cannot be saved either.
    assert _save(client, cast["buyer"], cast["retailer_id"]).status_code == 422
    # Saving yourself is refused.
    assert _save(client, cast["buyer"], cast["buyer_id"]).status_code == 422
    # Unknown account.
    assert _save(client, cast["buyer"], 99999999).status_code == 404


def test_only_buyer_or_retailer_may_use_the_feature(
    isolated_client: TestClient, cast: dict
) -> None:
    client = isolated_client
    other_farmer = _register(client, ["farmer"], "Other Farmer")
    other_token = _token(client, other_farmer["email"])

    # A farmer cannot save suppliers, nor list them.
    assert _save(client, other_token, cast["farmer_id"]).status_code == 403
    assert client.get(SUPPLIERS, headers=_auth(other_token)).status_code == 403
    assert _remove(client, other_token, cast["farmer_id"]).status_code == 403

    # Nor can an unauthenticated caller.
    assert client.get(SUPPLIERS).status_code == 401


# --- removal ------------------------------------------------------------------


def test_removal_and_repeat_removal(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client
    assert _save(client, cast["buyer"], cast["farmer_id"]).status_code == 201

    first = _remove(client, cast["buyer"], cast["farmer_id"])
    assert first.status_code == 200, first.text
    assert first.json() == {"supplier_id": cast["farmer_id"], "removed": True}
    assert client.get(SUPPLIERS, headers=_auth(cast["buyer"])).json() == []

    # Repeating the removal is safe and reports that nothing was removed.
    again = _remove(client, cast["buyer"], cast["farmer_id"])
    assert again.status_code == 200
    assert again.json()["removed"] is False


def test_saving_again_after_removal_works(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client
    _save(client, cast["buyer"], cast["farmer_id"])
    _remove(client, cast["buyer"], cast["farmer_id"])

    back = _save(client, cast["buyer"], cast["farmer_id"])
    assert back.status_code == 201, back.text
    assert len(client.get(SUPPLIERS, headers=_auth(cast["buyer"])).json()) == 1


# --- isolation ----------------------------------------------------------------


def test_each_account_sees_only_its_own_suppliers(
    isolated_client: TestClient, cast: dict
) -> None:
    client = isolated_client
    second_farmer = _register(client, ["farmer"], "Second Farmer")
    second_token = _token(client, second_farmer["email"])

    _save(client, cast["buyer"], cast["farmer_id"])
    _save(client, cast["buyer"], second_farmer["id"])
    _save(client, cast["retailer"], second_farmer["id"])

    buyer_list = client.get(SUPPLIERS, headers=_auth(cast["buyer"])).json()
    assert {r["farmer_id"] for r in buyer_list} == {cast["farmer_id"], second_farmer["id"]}

    retailer_list = client.get(SUPPLIERS, headers=_auth(cast["retailer"])).json()
    assert [r["farmer_id"] for r in retailer_list] == [second_farmer["id"]]

    # The farmers themselves saved nobody, so their lists are empty — and a farmer's
    # list is a 403 rather than someone else's data.
    assert client.get(SUPPLIERS, headers=_auth(second_token)).status_code == 403


def test_cross_account_access_is_denied(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client
    _save(client, cast["buyer"], cast["farmer_id"])

    # Another buyer's removal must not touch this buyer's record.
    other_buyer = _register(client, ["buyer"], "Other Buyer")
    other_token = _token(client, other_buyer["email"])
    response = _remove(client, other_token, cast["farmer_id"])
    # The operation is scoped to the caller, so it removes nothing of theirs...
    assert response.status_code == 200
    assert response.json()["removed"] is False
    # ...and the original owner still has the farmer saved.
    assert len(client.get(SUPPLIERS, headers=_auth(cast["buyer"])).json()) == 1
    # The other buyer's list is empty.
    assert client.get(SUPPLIERS, headers=_auth(other_token)).json() == []


# --- ordering -----------------------------------------------------------------


def test_list_is_newest_first(isolated_client: TestClient, cast: dict) -> None:
    client = isolated_client
    farmers = []
    for i in range(3):
        account = _register(client, ["farmer"], f"Farmer {i}")
        farmers.append((account["id"], _token(client, account["email"])))
        assert _save(client, cast["buyer"], account["id"]).status_code == 201

    listed = client.get(SUPPLIERS, headers=_auth(cast["buyer"])).json()
    assert [r["farmer_id"] for r in listed] == [f[0] for f in reversed(farmers)]
