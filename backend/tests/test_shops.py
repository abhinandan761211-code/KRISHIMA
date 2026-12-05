"""Phase 24 tests: retailer shops and the farm-tool product catalog.

Focused on the four things the feature turns on:

* **ownership** — one shop per retailer, and only its owner may change it or its products;
* **invalid price or stock** — rejected in the API and again by the database;
* **published catalog visibility** — only published products, district filter, zero stock
  still listed as out of stock;
* **pausing** — a paused product leaves the catalog but stays on the owner's list.

Nothing here reserves or moves stock: a product's ``stock_units`` is a plain catalog count.
"""

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
SHOPS = "/api/v1/shops"
SHOP_PRODUCTS = "/api/v1/shop/products"
CATALOG = "/api/v1/catalog/products"

PASSWORD = "S3cure-Passw0rd"


# --- helpers ----------------------------------------------------------------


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


def _shop(client: TestClient, token: str, *, name="Nashik Tools", district="Nashik", desc="Tools"):
    return client.post(
        SHOPS, json={"name": name, "district": district, "description": desc}, headers=_auth(token)
    )


def _product(
    client: TestClient,
    token: str,
    *,
    name: str = "Steel hoe",
    price: str = "450.00",
    unit: str = "piece",
    stock: object = 12,
):
    return client.post(
        SHOP_PRODUCTS,
        json={
            "name": name,
            "price_per_unit": price,
            "unit_label": unit,
            "stock_units": stock,
            "category": "farm_tool",
        },
        headers=_auth(token),
    )


def _catalog(client: TestClient, token: str, **params):
    return client.get(CATALOG, params=params, headers=_auth(token))


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "retailer": _token(client, _register(client, "sp-retailer@example.com", ["retailer"], "R")),
        "retailer2": _token(
            client, _register(client, "sp-retailer2@example.com", ["retailer"], "R2")
        ),
        "farmer": _token(client, _register(client, "sp-farmer@example.com", ["farmer"], "F")),
        "buyer": _token(client, _register(client, "sp-buyer@example.com", ["buyer"], "B")),
    }


@pytest.fixture
def shop(client: TestClient, cast: dict) -> dict:
    r = _shop(client, cast["retailer"])
    assert r.status_code == 201, r.text
    return r.json()


# --- shop ------------------------------------------------------------------


def test_retailer_creates_one_shop(client: TestClient, cast: dict) -> None:
    r = _shop(client, cast["retailer"], name="  Nashik   Farm Tools ", district="nashik")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["name"] == "Nashik Farm Tools", "name is tidied"
    assert body["district"] == "nashik", "district is normalised like a listing's"
    assert body["description"] == "Tools"
    # A second shop is refused: one shop per retailer.
    again = _shop(client, cast["retailer"], name="Another")
    assert again.status_code == 409
    assert "already have a shop" in again.json()["detail"].lower()


def test_retailer_edits_the_shop(client: TestClient, cast: dict, shop: dict) -> None:
    r = client.patch(
        f"{SHOPS}/{shop['id']}",
        json={"name": "Nashik Agri Tools", "district": "Pune", "description": None},
        headers=_auth(cast["retailer"]),
    )
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "Nashik Agri Tools"
    assert r.json()["district"] == "pune"
    assert r.json()["description"] is None


def test_editing_the_shop_moves_its_products(client: TestClient, cast: dict, shop: dict) -> None:
    """Products carry a copy of the district; it must follow the shop."""
    product = _product(client, cast["retailer"]).json()
    assert product["district"] == "nashik"
    client.patch(
        f"{SHOPS}/{shop['id']}",
        json={"name": "Nashik Tools", "district": "Pune"},
        headers=_auth(cast["retailer"]),
    )
    listed = client.get(SHOP_PRODUCTS, headers=_auth(cast["retailer"])).json()["items"]
    assert [p["district"] for p in listed] == ["pune"]
    # And the old district no longer shows it.
    assert _catalog(client, cast["farmer"], district="Nashik").json()["total"] == 0
    assert _catalog(client, cast["farmer"], district="Pune").json()["total"] == 1


def test_shop_requires_the_retailer_role(client: TestClient, cast: dict) -> None:
    assert _shop(client, cast["farmer"]).status_code == 403
    assert _shop(client, cast["buyer"]).status_code == 403


def test_anonymous_cannot_create_a_shop(client: TestClient) -> None:
    r = client.post(SHOPS, json={"name": "X", "district": "Nashik"})
    assert r.status_code == 401


def test_unknown_district_is_rejected(client: TestClient, cast: dict) -> None:
    r = _shop(client, cast["retailer"], district="Atlantis")
    assert r.status_code == 422


def test_other_retailer_cannot_see_or_edit_your_shop(
    client: TestClient, cast: dict, shop: dict
) -> None:
    assert client.get(f"{SHOPS}/{shop['id']}", headers=_auth(cast["retailer2"])).status_code == 404
    r = client.patch(
        f"{SHOPS}/{shop['id']}",
        json={"name": "Hijacked", "district": "Nashik"},
        headers=_auth(cast["retailer2"]),
    )
    assert r.status_code == 404
    # Unchanged.
    mine = client.get(f"{SHOPS}/{shop['id']}", headers=_auth(cast["retailer"])).json()
    assert mine["name"] == "Nashik Tools"


def test_my_shop_includes_paused_products(client: TestClient, cast: dict, shop: dict) -> None:
    a = _product(client, cast["retailer"], name="Hoe").json()
    b = _product(client, cast["retailer"], name="Spade").json()
    client.post(f"{SHOP_PRODUCTS}/{b['id']}/pause", headers=_auth(cast["retailer"]))
    mine = client.get(f"{SHOPS}/mine", headers=_auth(cast["retailer"])).json()
    assert mine["product_count"] == 2
    assert {p["name"]: p["status"] for p in mine["products"]} == {
        "Hoe": "published",
        "Spade": "paused",
    }
    assert {p["id"] for p in mine["products"]} == {a["id"], b["id"]}


def test_my_shop_is_404_without_a_shop(client: TestClient, cast: dict) -> None:
    assert client.get(f"{SHOPS}/mine", headers=_auth(cast["retailer"])).status_code == 404


# --- products: ownership ----------------------------------------------------


def test_product_requires_a_shop_first(client: TestClient, cast: dict) -> None:
    r = _product(client, cast["retailer"])
    assert r.status_code == 404
    assert "shop" in r.json()["detail"].lower()


def test_only_the_owner_can_edit_a_product(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"]).json()
    r = client.patch(
        f"{SHOP_PRODUCTS}/{product['id']}",
        json={"name": "Cheap hoe", "price_per_unit": "1.00", "unit_label": "piece", "stock_units": 99},
        headers=_auth(cast["retailer2"]),
    )
    assert r.status_code == 404, "someone else's product is never confirmed to exist"
    # Still the original.
    mine = client.get(SHOP_PRODUCTS, headers=_auth(cast["retailer"])).json()["items"][0]
    assert mine["name"] == "Steel hoe"
    assert mine["price_per_unit"] == "450.00"


def test_only_the_owner_can_publish_or_pause(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"]).json()
    assert client.post(f"{SHOP_PRODUCTS}/{product['id']}/pause", headers=_auth(cast["retailer2"])).status_code == 404
    assert client.post(f"{SHOP_PRODUCTS}/{product['id']}/publish", headers=_auth(cast["retailer2"])).status_code == 404
    status_now = client.get(SHOP_PRODUCTS, headers=_auth(cast["retailer"])).json()["items"][0]
    assert status_now["status"] == "published"


def test_product_endpoints_need_the_retailer_role(client: TestClient, cast: dict, shop: dict) -> None:
    assert _product(client, cast["farmer"]).status_code == 403
    assert client.get(SHOP_PRODUCTS, headers=_auth(cast["farmer"])).status_code == 403


# --- products: invalid price or stock ---------------------------------------


@pytest.mark.parametrize("price", ["0", "-5.00", "1000000.01", "450.005"])
def test_invalid_price_is_rejected(client: TestClient, cast: dict, shop: dict, price: str) -> None:
    assert _product(client, cast["retailer"], price=price).status_code == 422


@pytest.mark.parametrize("stock", [-1, 1.5, "1.5"])
def test_invalid_stock_is_rejected(client: TestClient, cast: dict, shop: dict, stock) -> None:
    r = _product(client, cast["retailer"], stock=stock)
    assert r.status_code == 422, r.text
    # Nothing was created.
    assert client.get(SHOP_PRODUCTS, headers=_auth(cast["retailer"])).json()["total"] == 0


def test_valid_boundary_values_are_accepted(client: TestClient, cast: dict, shop: dict) -> None:
    r = _product(client, cast["retailer"], price="0.01", stock=0)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["price_per_unit"] == "0.01"
    assert body["stock_units"] == 0
    assert body["in_stock"] is False, "zero stock is out of stock, not an error"


def test_price_is_serialised_as_money(client: TestClient, cast: dict, shop: dict) -> None:
    body = _product(client, cast["retailer"], price="450.5").json()
    assert body["price_per_unit"] == "450.50", "money keeps two decimals"


def test_blank_name_or_unit_is_rejected(client: TestClient, cast: dict, shop: dict) -> None:
    assert _product(client, cast["retailer"], name="   ").status_code == 422
    assert _product(client, cast["retailer"], unit="  ").status_code == 422


def test_unsupported_category_is_rejected(client: TestClient, cast: dict, shop: dict) -> None:
    r = client.post(
        SHOP_PRODUCTS,
        json={"name": "Pesticide", "price_per_unit": "450.00", "unit_label": "bottle",
              "stock_units": 4, "category": "chemical"},
        headers=_auth(cast["retailer"]),
    )
    assert r.status_code == 422


def test_database_rejects_a_negative_stock(isolated_client: TestClient) -> None:
    """The check is enforced twice: the API refuses it, and the column refuses it too.

    Real committed connections (``isolated_client``): the row must actually exist for a
    separate connection to violate the check on it.
    """
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    from tests.conftest import _get_engine

    c = isolated_client
    retailer = _token(c, _register(c, "db-retailer@example.com", ["retailer"], "R"))
    assert _shop(c, retailer).status_code == 201
    product = _product(c, retailer).json()

    with pytest.raises(IntegrityError):
        with _get_engine().begin() as conn:
            conn.execute(
                text("update shop_products set stock_units = -3 where id = :i"),
                {"i": product["id"]},
            )

    # Still valid, and still whole units.
    after = c.get(SHOP_PRODUCTS, headers=_auth(retailer)).json()["items"][0]
    assert after["stock_units"] == 12


# --- published catalog visibility -------------------------------------------


def test_catalog_shows_only_published_products(
    client: TestClient, cast: dict, shop: dict
) -> None:
    _product(client, cast["retailer"], name="Hoe")
    paused = _product(client, cast["retailer"], name="Spade").json()
    client.post(f"{SHOP_PRODUCTS}/{paused['id']}/pause", headers=_auth(cast["retailer"]))

    catalog = _catalog(client, cast["farmer"]).json()
    assert [p["name"] for p in catalog["items"]] == ["Hoe"]
    assert catalog["total"] == 1
    # The owner still sees both.
    assert client.get(SHOP_PRODUCTS, headers=_auth(cast["retailer"])).json()["total"] == 2


def test_zero_stock_is_listed_as_out_of_stock(client: TestClient, cast: dict, shop: dict) -> None:
    _product(client, cast["retailer"], name="Hoe", stock=0)
    _product(client, cast["retailer"], name="Spade", stock=3)
    items = {p["name"]: p for p in _catalog(client, cast["farmer"]).json()["items"]}
    assert items["Hoe"]["in_stock"] is False
    assert items["Hoe"]["stock_units"] == 0
    assert items["Spade"]["in_stock"] is True
    # Out of stock does not hide it: zero-stock products stay in the catalog.
    assert len(items) == 2


def test_catalog_filters_by_district(client: TestClient, cast: dict) -> None:
    _shop(client, cast["retailer"], name="N", district="Nashik")
    _product(client, cast["retailer"], name="Nashik hoe")
    r2 = _shop(client, cast["retailer2"], name="P", district="Pune")
    assert r2.status_code == 201, r2.text
    _product(client, cast["retailer2"], name="Pune hoe")

    nashik = _catalog(client, cast["farmer"], district="Nashik").json()
    pune = _catalog(client, cast["farmer"], district="Pune").json()
    both = _catalog(client, cast["farmer"]).json()
    assert [p["name"] for p in nashik["items"]] == ["Nashik hoe"]
    assert [p["name"] for p in pune["items"]] == ["Pune hoe"]
    assert both["total"] == 2


def test_catalog_rejects_an_unknown_district(client: TestClient, cast: dict) -> None:
    assert _catalog(client, cast["farmer"], district="Atlantis").status_code == 422


def test_catalog_shows_the_shop_name(client: TestClient, cast: dict, shop: dict) -> None:
    _product(client, cast["retailer"])
    item = _catalog(client, cast["farmer"]).json()["items"][0]
    assert item["shop_name"] == "Nashik Tools"


def test_catalog_requires_signing_in(client: TestClient, shop: dict) -> None:
    assert client.get(CATALOG).status_code == 401


def test_catalog_is_read_only_for_farmers(client: TestClient, cast: dict, shop: dict) -> None:
    """Browsing is open to a signed-in user, but only the owner may write."""
    _product(client, cast["retailer"])
    # A farmer can read...
    assert _catalog(client, cast["farmer"]).status_code == 200
    # ...but every write path needs the retailer role.
    assert _product(client, cast["farmer"]).status_code == 403


def test_catalog_pagination(client: TestClient, cast: dict, shop: dict) -> None:
    for i in range(3):
        _product(client, cast["retailer"], name=f"Tool {i}")
    page = _catalog(client, cast["farmer"], limit=2, offset=0).json()
    assert page["total"] == 3
    assert len(page["items"]) == 2
    rest = _catalog(client, cast["farmer"], limit=2, offset=2).json()
    assert len(rest["items"]) == 1


# --- pausing ----------------------------------------------------------------


def test_pausing_hides_from_catalog_but_keeps_it_for_the_owner(
    client: TestClient, cast: dict, shop: dict
) -> None:
    product = _product(client, cast["retailer"], name="Hoe").json()
    assert _catalog(client, cast["farmer"]).json()["total"] == 1

    r = client.post(f"{SHOP_PRODUCTS}/{product['id']}/pause", headers=_auth(cast["retailer"]))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "paused"
    # Gone from the farmer's catalog...
    assert _catalog(client, cast["farmer"]).json()["total"] == 0
    # ...but still listed for its owner, with its stock untouched.
    owned = client.get(SHOP_PRODUCTS, headers=_auth(cast["retailer"])).json()
    assert owned["total"] == 1
    assert owned["items"][0]["status"] == "paused"
    assert owned["items"][0]["stock_units"] == 12


def test_owner_can_filter_by_status(client: TestClient, cast: dict, shop: dict) -> None:
    a = _product(client, cast["retailer"], name="Hoe").json()
    _product(client, cast["retailer"], name="Spade")
    client.post(f"{SHOP_PRODUCTS}/{a['id']}/pause", headers=_auth(cast["retailer"]))
    paused = client.get(
        SHOP_PRODUCTS, params={"status": "paused"}, headers=_auth(cast["retailer"])
    ).json()
    published = client.get(
        SHOP_PRODUCTS, params={"status": "published"}, headers=_auth(cast["retailer"])
    ).json()
    assert [p["name"] for p in paused["items"]] == ["Hoe"]
    assert [p["name"] for p in published["items"]] == ["Spade"]


def test_republishing_restores_it(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"]).json()
    client.post(f"{SHOP_PRODUCTS}/{product['id']}/pause", headers=_auth(cast["retailer"]))
    assert _catalog(client, cast["farmer"]).json()["total"] == 0
    r = client.post(f"{SHOP_PRODUCTS}/{product['id']}/publish", headers=_auth(cast["retailer"]))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "published"
    assert _catalog(client, cast["farmer"]).json()["total"] == 1
    # Publishing twice is harmless.
    assert client.post(
        f"{SHOP_PRODUCTS}/{product['id']}/publish", headers=_auth(cast["retailer"])
    ).status_code == 200


def test_status_endpoint_sets_either_state(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"]).json()
    r = client.post(
        f"{SHOP_PRODUCTS}/{product['id']}/status",
        json={"status": "paused"},
        headers=_auth(cast["retailer"]),
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "paused"
    bad = client.post(
        f"{SHOP_PRODUCTS}/{product['id']}/status",
        json={"status": "deleted"},
        headers=_auth(cast["retailer"]),
    )
    assert bad.status_code == 422


def test_editing_a_product_keeps_its_paused_state(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"]).json()
    client.post(f"{SHOP_PRODUCTS}/{product['id']}/pause", headers=_auth(cast["retailer"]))
    r = client.patch(
        f"{SHOP_PRODUCTS}/{product['id']}",
        json={"name": "Hoe v2", "price_per_unit": "500.00", "unit_label": "piece", "stock_units": 5},
        headers=_auth(cast["retailer"]),
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "paused", "an edit must not silently republish"
    assert r.json()["price_per_unit"] == "500.00"
    assert _catalog(client, cast["farmer"]).json()["total"] == 0
