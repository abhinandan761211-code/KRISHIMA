"""Phase 2 API tests: crop listings, permissions, unit conversion, and search."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

LISTINGS = "/api/v1/listings"
REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"

PICKUP = (date.today() + timedelta(days=7)).isoformat()


def _register(client: TestClient, email: str, roles: list[str], name: str = "User") -> str:
    r = client.post(
        REGISTER,
        json={"name": name, "email": email, "password": "S3cure-Passw0rd", "roles": roles},
    )
    assert r.status_code == 201, r.text
    return email


def _token(client: TestClient, email: str) -> str:
    r = client.post(LOGIN, json={"email": email, "password": "S3cure-Passw0rd"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _body(**overrides) -> dict:
    data = {
        "crop": "onion",
        "grade": "A",
        "quantity": "20",
        "unit": "quintal",
        "price_per_kg": "18.50",
        "district": "Nashik",
        "pickup_date": PICKUP,
    }
    data.update(overrides)
    return data


@pytest.fixture
def farmer_token(client: TestClient) -> str:
    return _token(client, _register(client, "farmer1@example.com", ["farmer"]))


@pytest.fixture
def other_farmer_token(client: TestClient) -> str:
    return _token(client, _register(client, "farmer2@example.com", ["farmer"]))


@pytest.fixture
def buyer_token(client: TestClient) -> str:
    return _token(client, _register(client, "buyer1@example.com", ["buyer"]))


@pytest.fixture
def retailer_token(client: TestClient) -> str:
    return _token(client, _register(client, "retailer1@example.com", ["retailer"]))


def _create(client: TestClient, token: str, **overrides) -> dict:
    r = client.post(LISTINGS, json=_body(**overrides), headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


# --- conversion and money ---------------------------------------------------


def test_quintals_are_converted_to_kg(client: TestClient, farmer_token: str) -> None:
    listing = _create(client, farmer_token, quantity="20", unit="quintal")
    assert listing["quantity_kg"] == "2000.000"
    assert listing["available_kg"] == "2000.000"
    # The farmer's input is preserved for display.
    assert listing["input_quantity"] == "20.000"
    assert listing["input_unit"] == "quintal"


def test_kg_input_is_stored_as_is(client: TestClient, farmer_token: str) -> None:
    listing = _create(client, farmer_token, quantity="750.5", unit="kg")
    assert listing["quantity_kg"] == "750.500"
    assert listing["input_quantity"] == "750.500"


@pytest.mark.parametrize("alias", ["quintal", "quintals", "QTL", "q"])
def test_unit_aliases(client: TestClient, farmer_token: str, alias: str) -> None:
    listing = _create(client, farmer_token, quantity="1", unit=alias)
    assert listing["quantity_kg"] == "100.000"
    assert listing["input_unit"] == "quintal"


def test_price_is_decimal_inr_per_kg(client: TestClient, farmer_token: str) -> None:
    listing = _create(client, farmer_token, price_per_kg="18.50")
    # Serialised as a string so no float rounding is introduced.
    assert listing["price_per_kg"] == "18.50"
    assert isinstance(listing["price_per_kg"], str)


def test_price_with_more_than_two_decimals_rejected(client: TestClient, farmer_token: str) -> None:
    r = client.post(LISTINGS, json=_body(price_per_kg="18.555"), headers=_auth(farmer_token))
    assert r.status_code == 422


def test_crop_and_district_are_normalised(client: TestClient, farmer_token: str) -> None:
    listing = _create(client, farmer_token, crop="  Onion ", district="  Nashik ")
    assert listing["crop"] == "onion"
    assert listing["district"] == "nashik"


def test_unknown_crop_rejected(client: TestClient, farmer_token: str) -> None:
    r = client.post(LISTINGS, json=_body(crop="unobtainium"), headers=_auth(farmer_token))
    assert r.status_code == 422


def test_unknown_district_rejected(client: TestClient, farmer_token: str) -> None:
    r = client.post(LISTINGS, json=_body(district="Atlantis"), headers=_auth(farmer_token))
    assert r.status_code == 422


def test_past_pickup_date_rejected(client: TestClient, farmer_token: str) -> None:
    past = (date.today() - timedelta(days=1)).isoformat()
    r = client.post(LISTINGS, json=_body(pickup_date=past), headers=_auth(farmer_token))
    assert r.status_code == 422


def test_zero_quantity_rejected(client: TestClient, farmer_token: str) -> None:
    r = client.post(LISTINGS, json=_body(quantity="0"), headers=_auth(farmer_token))
    assert r.status_code == 422


def test_non_farmer_cannot_publish(client: TestClient, buyer_token: str) -> None:
    r = client.post(LISTINGS, json=_body(), headers=_auth(buyer_token))
    assert r.status_code == 403
    assert "farmer" in r.json()["detail"]


def test_anonymous_cannot_publish(client: TestClient) -> None:
    assert client.post(LISTINGS, json=_body()).status_code == 401


# --- search -----------------------------------------------------------------


def test_buyer_searches_active_listings(
    client: TestClient, farmer_token: str, buyer_token: str
) -> None:
    listing = _create(client, farmer_token)
    r = client.get(LISTINGS, params={"crop": "Onion", "district": "NASHIK"}, headers=_auth(buyer_token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == listing["id"]
    assert body["items"][0]["quantity_kg"] == "2000.000"


def test_retailer_can_search(client: TestClient, farmer_token: str, retailer_token: str) -> None:
    _create(client, farmer_token)
    r = client.get(LISTINGS, params={"crop": "onion"}, headers=_auth(retailer_token))
    assert r.status_code == 200
    assert r.json()["total"] == 1


def test_search_filters_by_district(client: TestClient, farmer_token: str, buyer_token: str) -> None:
    _create(client, farmer_token, district="Nashik")
    _create(client, farmer_token, district="Pune")
    r = client.get(LISTINGS, params={"district": "pune"}, headers=_auth(buyer_token))
    assert r.json()["total"] == 1
    assert r.json()["items"][0]["district"] == "pune"


def test_search_filters_by_max_price(
    client: TestClient, farmer_token: str, buyer_token: str
) -> None:
    _create(client, farmer_token, price_per_kg="10.00")
    _create(client, farmer_token, price_per_kg="30.00")
    r = client.get(LISTINGS, params={"max_price_per_kg": "15"}, headers=_auth(buyer_token))
    assert [i["price_per_kg"] for i in r.json()["items"]] == ["10.00"]


def test_search_excludes_closed_listings(
    client: TestClient, farmer_token: str, buyer_token: str
) -> None:
    listing = _create(client, farmer_token)
    assert client.get(LISTINGS, headers=_auth(buyer_token)).json()["total"] == 1

    closed = client.post(f"{LISTINGS}/{listing['id']}/close", headers=_auth(farmer_token))
    assert closed.status_code == 200
    assert closed.json()["status"] == "closed"

    assert client.get(LISTINGS, params={"crop": "onion"}, headers=_auth(buyer_token)).json()["total"] == 0


def test_farmer_cannot_search_marketplace(
    client: TestClient, farmer_token: str
) -> None:
    r = client.get(LISTINGS, params={"crop": "onion"}, headers=_auth(farmer_token))
    assert r.status_code == 403


def test_anonymous_cannot_search(client: TestClient) -> None:
    assert client.get(LISTINGS).status_code == 401


def test_search_pagination(client: TestClient, farmer_token: str, buyer_token: str) -> None:
    for i in range(3):
        _create(client, farmer_token, price_per_kg=f"{10 + i}.00")
    r = client.get(LISTINGS, params={"limit": 2, "offset": 0}, headers=_auth(buyer_token))
    body = r.json()
    assert body["total"] == 3
    assert len(body["items"]) == 2
    # Cheapest first.
    assert body["items"][0]["price_per_kg"] == "10.00"


# --- ownership and edit -----------------------------------------------------


def test_farmer_edits_own_listing(client: TestClient, farmer_token: str) -> None:
    listing = _create(client, farmer_token)
    r = client.patch(
        f"{LISTINGS}/{listing['id']}",
        json={"price_per_kg": "22.75", "quantity": "25", "unit": "quintal"},
        headers=_auth(farmer_token),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["price_per_kg"] == "22.75"
    assert body["quantity_kg"] == "2500.000"
    assert body["available_kg"] == "2500.000"


def test_other_farmer_cannot_edit(client: TestClient, farmer_token: str, other_farmer_token: str) -> None:
    listing = _create(client, farmer_token)
    r = client.patch(
        f"{LISTINGS}/{listing['id']}", json={"price_per_kg": "1.00"}, headers=_auth(other_farmer_token)
    )
    assert r.status_code == 404
    # Unchanged for the owner.
    mine = client.get(f"{LISTINGS}/{listing['id']}", headers=_auth(farmer_token)).json()
    assert mine["price_per_kg"] == "18.50"


def test_other_farmer_cannot_close(client: TestClient, farmer_token: str, other_farmer_token: str) -> None:
    listing = _create(client, farmer_token)
    r = client.post(f"{LISTINGS}/{listing['id']}/close", headers=_auth(other_farmer_token))
    assert r.status_code == 404
    still_active = client.get(f"{LISTINGS}/{listing['id']}", headers=_auth(farmer_token)).json()
    assert still_active["status"] == "active"


def test_cannot_edit_closed_listing(client: TestClient, farmer_token: str) -> None:
    listing = _create(client, farmer_token)
    client.post(f"{LISTINGS}/{listing['id']}/close", headers=_auth(farmer_token))
    r = client.patch(
        f"{LISTINGS}/{listing['id']}", json={"price_per_kg": "5.00"}, headers=_auth(farmer_token)
    )
    assert r.status_code == 409


def test_double_close_conflicts(client: TestClient, farmer_token: str) -> None:
    listing = _create(client, farmer_token)
    assert client.post(f"{LISTINGS}/{listing['id']}/close", headers=_auth(farmer_token)).status_code == 200
    again = client.post(f"{LISTINGS}/{listing['id']}/close", headers=_auth(farmer_token))
    assert again.status_code == 409


def test_empty_update_rejected(client: TestClient, farmer_token: str) -> None:
    listing = _create(client, farmer_token)
    r = client.patch(f"{LISTINGS}/{listing['id']}", json={}, headers=_auth(farmer_token))
    assert r.status_code == 422


def test_quantity_update_requires_unit(client: TestClient, farmer_token: str) -> None:
    listing = _create(client, farmer_token)
    r = client.patch(f"{LISTINGS}/{listing['id']}", json={"quantity": "5"}, headers=_auth(farmer_token))
    assert r.status_code == 422


# --- visibility -------------------------------------------------------------


def test_closed_listing_hidden_from_buyer_but_visible_to_owner(
    client: TestClient, farmer_token: str, buyer_token: str
) -> None:
    listing = _create(client, farmer_token)
    client.post(f"{LISTINGS}/{listing['id']}/close", headers=_auth(farmer_token))

    assert client.get(f"{LISTINGS}/{listing['id']}", headers=_auth(buyer_token)).status_code == 404
    owner_view = client.get(f"{LISTINGS}/{listing['id']}", headers=_auth(farmer_token))
    assert owner_view.status_code == 200
    assert owner_view.json()["status"] == "closed"


def test_farmer_lists_only_own_listings(
    client: TestClient, farmer_token: str, other_farmer_token: str
) -> None:
    _create(client, farmer_token, crop="onion")
    _create(client, other_farmer_token, crop="tomato")

    r = client.get(f"{LISTINGS}/mine", headers=_auth(farmer_token))
    assert r.status_code == 200
    crops = [i["crop"] for i in r.json()["items"]]
    assert crops == ["onion"]


def test_reference_endpoints_expose_pilot_catalogue(client: TestClient) -> None:
    crops = client.get(f"{LISTINGS}/crops")
    districts = client.get(f"{LISTINGS}/districts")
    assert crops.status_code == 200 and "onion" in crops.json()
    assert districts.status_code == 200 and "nashik" in districts.json()


def test_quantity_stored_as_numeric_not_float(client: TestClient, farmer_token: str, db_session) -> None:
    from sqlalchemy import text

    listing = _create(client, farmer_token, quantity="20", unit="quintal")
    row = db_session.execute(
        text("select quantity_kg, price_per_kg, pg_typeof(quantity_kg)::text, "
             "pg_typeof(price_per_kg)::text from crop_listings where id = :id"),
        {"id": listing["id"]},
    ).one()
    assert row[0] == Decimal("2000.000")
    assert row[1] == Decimal("18.50")
    assert row[2] == "numeric"
    assert row[3] == "numeric"
