"""Farm Supplies: supply categories, catalog filters, comparable unit price, delivery.

The existing shop/cart/checkout lifecycle (request → confirm → collect, stock, low-stock) is
covered by ``test_shop.py``; these tests cover the Farm-Supplies additions and re-assert the
preserved behaviour (farmer ordering permission, low-stock alert) still holds.
"""

from fastapi.testclient import TestClient

import pytest

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
PASSWORD = "S3cure-Passw0rd"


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
    retailer = _token(client, _register(client, "sr@example.com", ["retailer"], "Shop"))
    farmer = _token(client, _register(client, "sf@example.com", ["farmer"], "Farmer"))
    # Create the shop once for the whole module.
    r = client.post(
        "/api/v1/shops",
        json={"name": "Agri Supplies", "district": "Nashik", "description": "Everything"},
        headers=_auth(retailer),
    )
    assert r.status_code == 201, r.text
    return {"retailer": retailer, "farmer": farmer}


def _product(client: TestClient, token: str, **over) -> dict:
    body = {
        "name": "Hybrid onion seed",
        "price_per_unit": "450.00",
        "unit_label": "5 kg",
        "stock_units": 20,
        "category": "seeds",
    }
    body.update(over)
    r = client.post("/api/v1/shop/products", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


# --- categories ---------------------------------------------------------------


@pytest.mark.parametrize("category", ["seeds", "fertilizer", "crop_protection", "farm_tool"])
def test_all_supply_categories_accepted(client: TestClient, cast: dict, category: str) -> None:
    p = _product(client, cast["retailer"], category=category, name=f"{category} item")
    assert p["category"] == category


def test_unknown_category_rejected(client: TestClient, cast: dict) -> None:
    r = client.post(
        "/api/v1/shop/products",
        json={
            "name": "Mystery",
            "price_per_unit": "10.00",
            "unit_label": "piece",
            "stock_units": 1,
            "category": "livestock",
        },
        headers=_auth(cast["retailer"]),
    )
    assert r.status_code == 422


# --- comparable unit price ----------------------------------------------------


def test_unit_price_per_kg_from_weight_pack(client: TestClient, cast: dict) -> None:
    p = _product(client, cast["retailer"], price_per_unit="450.00", unit_label="5 kg")
    assert p["unit_price_base_unit"] == "kg"
    assert p["unit_price_amount"] == "90.0000"


def test_unit_price_per_litre_from_volume_pack(client: TestClient, cast: dict) -> None:
    p = _product(
        client, cast["retailer"], price_per_unit="800.00", unit_label="500 ml",
        category="crop_protection", name="Fungicide",
    )
    assert p["unit_price_base_unit"] == "l"
    assert p["unit_price_amount"] == "1600.0000"


def test_unit_price_per_piece(client: TestClient, cast: dict) -> None:
    p = _product(client, cast["retailer"], price_per_unit="300.00", unit_label="piece",
                 category="farm_tool", name="Hoe")
    assert p["unit_price_base_unit"] == "piece"
    assert p["unit_price_amount"] == "300.0000"


def test_unparseable_unit_label_has_no_unit_price(client: TestClient, cast: dict) -> None:
    p = _product(client, cast["retailer"], unit_label="bundle-of-some", name="Odd")
    assert p["unit_price_base_unit"] is None
    assert p["unit_price_amount"] is None


# --- catalog filters ----------------------------------------------------------


def test_catalog_filters_by_category(client: TestClient, cast: dict) -> None:
    _product(client, cast["retailer"], category="seeds", name="Seed A")
    _product(client, cast["retailer"], category="fertilizer", name="Urea B")

    body = client.get(
        "/api/v1/catalog/products", params={"category": "fertilizer"}, headers=_auth(cast["farmer"])
    ).json()
    assert body["total"] == 1
    assert body["items"][0]["name"] == "Urea B"


def test_catalog_filters_by_search_and_price(client: TestClient, cast: dict) -> None:
    _product(client, cast["retailer"], name="DAP fertilizer", price_per_unit="1350.00",
             category="fertilizer", unit_label="50 kg")
    _product(client, cast["retailer"], name="Potash fertilizer", price_per_unit="900.00",
             category="fertilizer", unit_label="50 kg")

    by_name = client.get(
        "/api/v1/catalog/products", params={"search": "potash"}, headers=_auth(cast["farmer"])
    ).json()
    assert by_name["total"] == 1
    assert by_name["items"][0]["name"] == "Potash fertilizer"

    by_price = client.get(
        "/api/v1/catalog/products",
        params={"max_price_per_unit": "1000.00"}, headers=_auth(cast["farmer"]),
    ).json()
    assert by_price["total"] == 1


def test_catalog_still_requires_signin(client: TestClient, cast: dict) -> None:
    assert client.get("/api/v1/catalog/products").status_code == 401


# --- delivery status ----------------------------------------------------------


def test_order_defaults_to_pickup(client: TestClient, cast: dict) -> None:
    p = _product(client, cast["retailer"])
    order = client.post(
        f"/api/v1/shop-orders/{p['id']}/request",
        json={"quantity_units": 2}, headers=_auth(cast["farmer"]),
    ).json()
    assert order["delivery_status"] == "not_required"


def test_delivery_lifecycle(client: TestClient, cast: dict) -> None:
    p = _product(client, cast["retailer"], stock_units=10)
    order = client.post(
        f"/api/v1/shop-orders/{p['id']}/request",
        json={"quantity_units": 2, "delivery_requested": True}, headers=_auth(cast["farmer"]),
    ).json()
    assert order["delivery_status"] == "pending"

    early = client.post(f"/api/v1/shop-orders/{order['id']}/deliver", headers=_auth(cast["retailer"]))
    assert early.status_code == 409

    client.post(f"/api/v1/shop-orders/{order['id']}/confirm", headers=_auth(cast["retailer"]))
    delivered = client.post(f"/api/v1/shop-orders/{order['id']}/deliver", headers=_auth(cast["retailer"]))
    assert delivered.status_code == 201
    assert delivered.json()["delivery_status"] == "delivered"
    assert delivered.json()["delivered_at"] is not None

    # Idempotent.
    again = client.post(f"/api/v1/shop-orders/{order['id']}/deliver", headers=_auth(cast["retailer"]))
    assert again.status_code == 200


def test_deliver_pickup_order_conflicts(client: TestClient, cast: dict) -> None:
    p = _product(client, cast["retailer"], stock_units=10)
    order = client.post(
        f"/api/v1/shop-orders/{p['id']}/request",
        json={"quantity_units": 1}, headers=_auth(cast["farmer"]),
    ).json()
    client.post(f"/api/v1/shop-orders/{order['id']}/confirm", headers=_auth(cast["retailer"]))
    r = client.post(f"/api/v1/shop-orders/{order['id']}/deliver", headers=_auth(cast["retailer"]))
    assert r.status_code == 409


def test_farmer_cannot_deliver(client: TestClient, cast: dict) -> None:
    p = _product(client, cast["retailer"], stock_units=10)
    order = client.post(
        f"/api/v1/shop-orders/{p['id']}/request",
        json={"quantity_units": 1, "delivery_requested": True}, headers=_auth(cast["farmer"]),
    ).json()
    client.post(f"/api/v1/shop-orders/{order['id']}/confirm", headers=_auth(cast["retailer"]))
    r = client.post(f"/api/v1/shop-orders/{order['id']}/deliver", headers=_auth(cast["farmer"]))
    assert r.status_code == 403


# --- preserved behaviour ------------------------------------------------------


def test_farmer_ordering_permission_preserved(client: TestClient, cast: dict) -> None:
    """A retailer (no farmer role) still cannot place a farmer order."""
    p = _product(client, cast["retailer"], stock_units=10)
    r = client.post(
        f"/api/v1/shop-orders/{p['id']}/request",
        json={"quantity_units": 1}, headers=_auth(cast["retailer"]),
    )
    assert r.status_code == 403


def test_low_stock_behaviour_preserved(client: TestClient, cast: dict) -> None:
    p = _product(client, cast["retailer"], stock_units=3, low_stock_threshold=3)
    assert p["low_stock"] is True  # at/below threshold on creation
    # Restock above threshold clears it.
    updated = client.patch(
        f"/api/v1/shop/products/{p['id']}",
        json={
            "name": p["name"],
            "price_per_unit": p["price_per_unit"],
            "unit_label": p["unit_label"],
            "stock_units": 10,
            "category": p["category"],
            "low_stock_threshold": 3,
        },
        headers=_auth(cast["retailer"]),
    ).json()
    assert updated["low_stock"] is False
