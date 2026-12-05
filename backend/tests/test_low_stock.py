"""Low-stock threshold on a shop product (migration 0035).

The feature turns on three exact rules:

* the threshold is **optional** and counted in **whole selling units** (``NULL`` = disabled);
* only a **published** product with a threshold can be ``low_stock``;
* it is low when available units are **at or below** the threshold — so a threshold of ``2``
  with ``stock 5`` is not low, with ``stock 2`` it is, and a threshold of ``0`` alerts only at
  zero stock.

The filter is the owner's list: ``GET /shop/products?low_stock=true``.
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


def _shop(client: TestClient, token: str, *, name="Nashik Tools", district="Nashik") -> dict:
    r = client.post(
        SHOPS,
        json={"name": name, "district": district, "description": "Tools"},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _product(
    client: TestClient,
    token: str,
    *,
    name: str = "Steel hoe",
    price: str = "450.00",
    unit: str = "piece",
    stock: object = 12,
    low_stock_threshold: object = None,
    include_threshold: bool = False,
):
    body = {
        "name": name,
        "price_per_unit": price,
        "unit_label": unit,
        "stock_units": stock,
        "category": "farm_tool",
    }
    if include_threshold:
        body["low_stock_threshold"] = low_stock_threshold
    return client.post(SHOP_PRODUCTS, json=body, headers=_auth(token))


def _edit(
    client: TestClient,
    token: str,
    product_id: int,
    *,
    stock: int,
    low_stock_threshold: int | None,
    name: str = "Steel hoe",
):
    return client.patch(
        f"{SHOP_PRODUCTS}/{product_id}",
        json={
            "name": name,
            "price_per_unit": "450.00",
            "unit_label": "piece",
            "stock_units": stock,
            "category": "farm_tool",
            "low_stock_threshold": low_stock_threshold,
        },
        headers=_auth(token),
    )


def _low_stock(client: TestClient, token: str) -> list[str]:
    r = client.get(SHOP_PRODUCTS, params={"low_stock": "true"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    return [p["name"] for p in r.json()["items"]]


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "retailer": _token(client, _register(client, "ls-retailer@example.com", ["retailer"], "R")),
        "retailer2": _token(
            client, _register(client, "ls-retailer2@example.com", ["retailer"], "R2")
        ),
        "farmer": _token(client, _register(client, "ls-farmer@example.com", ["farmer"], "F")),
    }


@pytest.fixture
def shop(client: TestClient, cast: dict) -> dict:
    return _shop(client, cast["retailer"])


# --- the field ---------------------------------------------------------------


def test_threshold_is_optional_and_round_trips(
    client: TestClient, cast: dict, shop: dict
) -> None:
    """Unset means no threshold (``null``), not zero, and it is not low in stock."""
    body = _product(client, cast["retailer"], stock=3).json()
    assert body["low_stock_threshold"] is None
    assert body["low_stock"] is False

    with_threshold = _product(
        client, cast["retailer"], name="Spade", stock=3,
        low_stock_threshold=5, include_threshold=True,
    ).json()
    assert with_threshold["low_stock_threshold"] == 5
    assert with_threshold["low_stock"] is True


def test_threshold_is_whole_units(client: TestClient, cast: dict, shop: dict) -> None:
    for bad in [-1, 1.5, "1.5"]:
        r = _product(
            client, cast["retailer"], low_stock_threshold=bad, include_threshold=True
        )
        assert r.status_code == 422, (bad, r.text)
    # Nothing was created.
    assert client.get(SHOP_PRODUCTS, headers=_auth(cast["retailer"])).json()["total"] == 0


def test_threshold_can_be_edited_and_cleared(
    client: TestClient, cast: dict, shop: dict
) -> None:
    product = _product(client, cast["retailer"], stock=4, low_stock_threshold=10,
                       include_threshold=True).json()
    assert product["low_stock"] is True

    edited = _edit(client, cast["retailer"], product["id"], stock=4, low_stock_threshold=2)
    assert edited.status_code == 200, edited.text
    assert edited.json()["low_stock_threshold"] == 2
    assert edited.json()["low_stock"] is False, "4 available is above a threshold of 2"

    cleared = _edit(client, cast["retailer"], product["id"], stock=1, low_stock_threshold=None)
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["low_stock_threshold"] is None
    assert cleared.json()["low_stock"] is False, "clearing the threshold disables the flag"


# --- boundary: threshold 2, stock 5 versus stock 2 ---------------------------


def test_threshold_2_with_stock_5_is_not_low(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(
        client, cast["retailer"], name="Hoe", stock=5,
        low_stock_threshold=2, include_threshold=True,
    ).json()
    assert product["low_stock"] is False
    assert _low_stock(client, cast["retailer"]) == []


def test_threshold_2_with_stock_2_is_low(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(
        client, cast["retailer"], name="Hoe", stock=2,
        low_stock_threshold=2, include_threshold=True,
    ).json()
    assert product["low_stock"] is True, "at the threshold counts as low, not only below it"
    assert _low_stock(client, cast["retailer"]) == ["Hoe"]


def test_threshold_2_stock_5_then_drops_to_2(
    client: TestClient, cast: dict, shop: dict
) -> None:
    """The same product crosses the boundary when its available units fall to the threshold."""
    product = _product(
        client, cast["retailer"], name="Hoe", stock=5,
        low_stock_threshold=2, include_threshold=True,
    ).json()
    assert _low_stock(client, cast["retailer"]) == []

    _edit(client, cast["retailer"], product["id"], stock=2, low_stock_threshold=2, name="Hoe")
    assert _low_stock(client, cast["retailer"]) == ["Hoe"]


# --- boundary: threshold 0 ---------------------------------------------------


def test_threshold_0_alerts_only_at_zero(client: TestClient, cast: dict, shop: dict) -> None:
    one = _product(
        client, cast["retailer"], name="One left", stock=1,
        low_stock_threshold=0, include_threshold=True,
    ).json()
    assert one["low_stock"] is False, "one unit is above a threshold of 0"

    zero = _product(
        client, cast["retailer"], name="Sold out", stock=0,
        low_stock_threshold=0, include_threshold=True,
    ).json()
    assert zero["low_stock"] is True
    assert zero["in_stock"] is False

    assert set(_low_stock(client, cast["retailer"])) == {"Sold out"}


def test_threshold_0_is_distinct_from_no_threshold(
    client: TestClient, cast: dict, shop: dict
) -> None:
    """Zero stock with no threshold is out of stock, but not low stock."""
    unset = _product(client, cast["retailer"], name="Untracked", stock=0).json()
    assert unset["low_stock_threshold"] is None
    assert unset["low_stock"] is False
    assert _low_stock(client, cast["retailer"]) == []


# --- only published products can be low --------------------------------------


def test_paused_product_is_never_low(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(
        client, cast["retailer"], name="Hoe", stock=1,
        low_stock_threshold=5, include_threshold=True,
    ).json()
    assert product["low_stock"] is True

    client.post(f"{SHOP_PRODUCTS}/{product['id']}/pause", headers=_auth(cast["retailer"]))
    owned = client.get(SHOP_PRODUCTS, headers=_auth(cast["retailer"])).json()["items"][0]
    assert owned["low_stock"] is False, "a paused product is not low in stock"
    assert _low_stock(client, cast["retailer"]) == [], "and it is excluded by the filter"

    client.post(f"{SHOP_PRODUCTS}/{product['id']}/publish", headers=_auth(cast["retailer"]))
    assert _low_stock(client, cast["retailer"]) == ["Hoe"]


# --- the filter --------------------------------------------------------------


def test_low_stock_filter_returns_only_low_products(
    client: TestClient, cast: dict, shop: dict
) -> None:
    _product(client, cast["retailer"], name="Above", stock=6,
             low_stock_threshold=2, include_threshold=True)  # 6 > 2
    _product(client, cast["retailer"], name="At", stock=2,
             low_stock_threshold=2, include_threshold=True)  # 2 <= 2
    _product(client, cast["retailer"], name="Below", stock=0,
             low_stock_threshold=2, include_threshold=True)  # 0 <= 2
    _product(client, cast["retailer"], name="No threshold", stock=0)  # disabled

    assert set(_low_stock(client, cast["retailer"])) == {"At", "Below"}
    # Without the filter, every product is still listed.
    all_products = client.get(SHOP_PRODUCTS, headers=_auth(cast["retailer"])).json()
    assert all_products["total"] == 4


def test_low_stock_filter_paginates(
    client: TestClient, cast: dict, shop: dict
) -> None:
    for i in range(3):
        _product(client, cast["retailer"], name=f"Low {i}", stock=0,
                 low_stock_threshold=0, include_threshold=True)
    page = client.get(
        SHOP_PRODUCTS, params={"low_stock": "true", "limit": 2}, headers=_auth(cast["retailer"])
    ).json()
    assert page["total"] == 3
    assert len(page["items"]) == 2


# --- ownership ---------------------------------------------------------------


def test_low_stock_filter_is_scoped_to_the_owner(
    client: TestClient, cast: dict, shop: dict
) -> None:
    """One owner's low products never leak into another owner's list."""
    _product(client, cast["retailer"], name="Mine", stock=1,
             low_stock_threshold=2, include_threshold=True)
    _shop(client, cast["retailer2"], name="Other")
    _product(client, cast["retailer2"], name="Theirs", stock=0,
             low_stock_threshold=0, include_threshold=True)

    assert _low_stock(client, cast["retailer"]) == ["Mine"]
    assert _low_stock(client, cast["retailer2"]) == ["Theirs"]


def test_low_stock_filter_needs_your_own_shop(client: TestClient, cast: dict) -> None:
    """A retailer with no shop gets 404, even with the filter set."""
    r = client.get(SHOP_PRODUCTS, params={"low_stock": "true"}, headers=_auth(cast["retailer"]))
    assert r.status_code == 404


def test_low_stock_filter_needs_the_retailer_role(
    client: TestClient, cast: dict, shop: dict
) -> None:
    r = client.get(SHOP_PRODUCTS, params={"low_stock": "true"}, headers=_auth(cast["farmer"]))
    assert r.status_code == 403


def test_other_retailer_cannot_set_the_threshold(
    client: TestClient, cast: dict, shop: dict
) -> None:
    product = _product(client, cast["retailer"], name="Mine", stock=10).json()
    r = _edit(client, cast["retailer2"], product["id"], stock=1, low_stock_threshold=5)
    assert r.status_code == 404, "someone else's product is never confirmed to exist"
    mine = client.get(SHOP_PRODUCTS, headers=_auth(cast["retailer"])).json()["items"][0]
    assert mine["low_stock_threshold"] is None, "unchanged by the stranger"


def test_catalog_exposes_low_stock_to_shoppers(
    client: TestClient, cast: dict, shop: dict
) -> None:
    """The farmer-facing catalog reports the same derived flag for published products."""
    _product(client, cast["retailer"], name="Hoe", stock=2,
             low_stock_threshold=2, include_threshold=True)
    item = client.get(CATALOG, headers=_auth(cast["farmer"])).json()["items"][0]
    assert item["low_stock"] is True
    assert item["low_stock_threshold"] == 2
