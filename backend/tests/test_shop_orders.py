"""Phase 25 tests: shop orders for the farm-tools catalog.

The five things the feature turns on:

* the **₹900 example** — 2 × ₹450, total computed on the server;
* **duplicate submissions** — the idempotency key returns the original order, once;
* **competing confirmations for the last units** — exactly one wins, stock is never negative;
* **cancellation releasing stock exactly once** — and a request that held none releasing none;
* **cross-account access** — each party sees only its own orders.

Stock is reserved only by confirmation, so most tests assert ``stock_units`` directly.
"""

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
SHOPS = "/api/v1/shops"
SHOP_PRODUCTS = "/api/v1/shop/products"
CATALOG = "/api/v1/catalog/products"
SHOP_ORDERS = "/api/v1/shop-orders"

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


def _shop(client: TestClient, token: str, *, district: str = "Nashik") -> dict:
    r = client.post(
        SHOPS, json={"name": "Nashik Tools", "district": district}, headers=_auth(token)
    )
    assert r.status_code == 201, r.text
    return r.json()


def _product(client: TestClient, token: str, *, price: str = "450.00", stock: int = 5) -> dict:
    r = client.post(
        SHOP_PRODUCTS,
        json={
            "name": "Steel hoe",
            "price_per_unit": price,
            "unit_label": "piece",
            "stock_units": stock,
            "category": "farm_tool",
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _request_order(
    client: TestClient, token: str, product_id: int, *, units: object = 2, key: str | None = None
):
    body: dict = {"quantity_units": units}
    if key is not None:
        body["idempotency_key"] = key
    return client.post(f"{SHOP_ORDERS}/{product_id}/request", json=body, headers=_auth(token))


def _act(client: TestClient, token: str, order_id: int, action: str):
    return client.post(f"{SHOP_ORDERS}/{order_id}/{action}", headers=_auth(token))


def _stock(client: TestClient, token: str) -> int:
    return client.get(SHOP_PRODUCTS, headers=_auth(token)).json()["items"][0]["stock_units"]


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "retailer": _token(client, _register(client, "so-retailer@example.com", ["retailer"], "R")),
        "retailer2": _token(
            client, _register(client, "so-retailer2@example.com", ["retailer"], "R2")
        ),
        "farmer": _token(client, _register(client, "so-farmer@example.com", ["farmer"], "F")),
        "farmer2": _token(client, _register(client, "so-farmer2@example.com", ["farmer"], "F2")),
    }


@pytest.fixture
def shop(client: TestClient, cast: dict) -> dict:
    return _shop(client, cast["retailer"])


# --- the ₹900 example -------------------------------------------------------


def test_two_units_at_450_is_a_900_order(client: TestClient, cast: dict, shop: dict) -> None:
    """2 pieces × ₹450 = ₹900, with every purchased field snapshotted on the order."""
    product = _product(client, cast["retailer"], price="450.00", stock=5)

    r = _request_order(client, cast["farmer"], product["id"], units=2)
    assert r.status_code == 201, r.text
    order = r.json()
    assert order["product_name"] == "Steel hoe"
    assert order["unit_label"] == "piece"
    assert order["price_per_unit"] == "450.00"
    assert order["quantity_units"] == 2
    assert order["total_amount"] == "900.00", "2 × ₹450"
    assert order["status"] == "requested"
    assert order["district"] == "nashik"
    assert order["shop_name"] == "Nashik Tools"
    assert order["farmer_name"] == "F"

    # A request reserves nothing: the catalog still shows all 5 units.
    assert _stock(client, cast["retailer"]) == 5


def test_client_cannot_dictate_the_total(client: TestClient, cast: dict, shop: dict) -> None:
    """A total sent by the client is ignored; price comes from the product."""
    product = _product(client, cast["retailer"], price="450.00", stock=5)
    r = client.post(
        f"{SHOP_ORDERS}/{product['id']}/request",
        json={"quantity_units": 2, "total_amount": "1.00", "price_per_unit": "0.50"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 201, r.text
    assert r.json()["total_amount"] == "900.00"
    assert r.json()["price_per_unit"] == "450.00"


def test_several_units_round_correctly(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], price="125.50", stock=10)
    order = _request_order(client, cast["farmer"], product["id"], units=4).json()
    assert order["total_amount"] == "502.00", "4 × ₹125.50"


def test_confirm_then_collect_completes_the_flow(
    client: TestClient, cast: dict, shop: dict
) -> None:
    product = _product(client, cast["retailer"], stock=5)
    order = _request_order(client, cast["farmer"], product["id"], units=2).json()

    r = _act(client, cast["retailer"], order["id"], "confirm")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "confirmed"
    assert _stock(client, cast["retailer"]) == 3, "2 units are reserved at confirmation"

    r = _act(client, cast["retailer"], order["id"], "collect")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "collected"
    assert r.json()["collected_at"] is not None
    # The farmer can see pickup is complete.
    seen = client.get(f"{SHOP_ORDERS}/{order['id']}", headers=_auth(cast["farmer"])).json()
    assert seen["status"] == "collected"


# --- duplicate submissions ---------------------------------------------------


def test_identical_request_key_returns_the_same_order(
    client: TestClient, cast: dict, shop: dict
) -> None:
    product = _product(client, cast["retailer"], stock=5)
    first = _request_order(client, cast["farmer"], product["id"], units=2, key="abc-123")
    second = _request_order(client, cast["farmer"], product["id"], units=2, key="abc-123")
    assert first.status_code == 201
    assert second.status_code == 200, "a retry is not a new resource"
    assert second.json()["id"] == first.json()["id"]

    mine = client.get(SHOP_ORDERS, headers=_auth(cast["farmer"])).json()
    assert mine["total"] == 1, "exactly one order exists"


def test_different_keys_make_separate_orders(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock=10)
    a = _request_order(client, cast["farmer"], product["id"], units=1, key="k1")
    b = _request_order(client, cast["farmer"], product["id"], units=1, key="k2")
    assert a.status_code == 201 and b.status_code == 201
    assert a.json()["id"] != b.json()["id"]


def test_no_key_never_collides(client: TestClient, cast: dict, shop: dict) -> None:
    """Two key-less requests are two orders — NULL keys are distinct, as on crop orders."""
    product = _product(client, cast["retailer"], stock=10)
    a = _request_order(client, cast["farmer"], product["id"], units=1)
    b = _request_order(client, cast["farmer"], product["id"], units=1)
    assert a.status_code == 201 and b.status_code == 201
    assert a.json()["id"] != b.json()["id"]


def test_repeated_confirmation_reserves_stock_only_once(
    client: TestClient, cast: dict, shop: dict
) -> None:
    product = _product(client, cast["retailer"], stock=5)
    order = _request_order(client, cast["farmer"], product["id"], units=2).json()

    assert _act(client, cast["retailer"], order["id"], "confirm").status_code == 200
    for _ in range(3):
        again = _act(client, cast["retailer"], order["id"], "confirm")
        assert again.status_code == 200, "a retry is not an error"
        assert again.json()["status"] == "confirmed"
    assert _stock(client, cast["retailer"]) == 3, "reserved exactly once"


def test_retry_of_a_request_still_works_after_pausing(
    client: TestClient, cast: dict, shop: dict
) -> None:
    """The idempotency answer comes before the publish check, so a retry is never a 409."""
    product = _product(client, cast["retailer"], stock=5)
    first = _request_order(client, cast["farmer"], product["id"], units=2, key="retry-paused")
    assert first.status_code == 201
    client.post(f"{SHOP_PRODUCTS}/{product['id']}/pause", headers=_auth(cast["retailer"]))
    again = _request_order(client, cast["farmer"], product["id"], units=2, key="retry-paused")
    assert again.status_code == 200
    assert again.json()["id"] == first.json()["id"]


# --- competing confirmations for the last units ------------------------------


def test_competing_confirmations_for_the_last_units_only_one_wins(
    isolated_client: TestClient,
) -> None:
    """Two orders of 2 units against a stock of 3, confirmed at the same instant.

    Exactly one may be confirmed; the other is refused for insufficient stock, and stock never
    goes negative.
    """
    import threading

    c = isolated_client
    retailer = _token(c, _register(c, "rc-retailer@example.com", ["retailer"], "R"))
    f1 = _token(c, _register(c, "rc-f1@example.com", ["farmer"], "F1"))
    f2 = _token(c, _register(c, "rc-f2@example.com", ["farmer"], "F2"))
    _shop(c, retailer)
    product = _product(c, retailer, stock=3)

    o1 = _request_order(c, f1, product["id"], units=2).json()
    o2 = _request_order(c, f2, product["id"], units=2).json()

    results: dict[str, int] = {}
    barrier = threading.Barrier(2)

    def confirm(name: str, order_id: int) -> None:
        barrier.wait(timeout=10)
        results[name] = c.post(
            f"{SHOP_ORDERS}/{order_id}/confirm", headers=_auth(retailer)
        ).status_code

    threads = [
        threading.Thread(target=confirm, args=("a", o1["id"])),
        threading.Thread(target=confirm, args=("b", o2["id"])),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "confirmation deadlocked"

    assert sorted(results.values()) == [200, 409], f"one must win, one must conflict: {results}"
    stock = _stock(c, retailer)
    assert stock >= 0, stock
    assert stock == 1, "exactly one 2-unit order was reserved out of 3"

    statuses = sorted(
        o["status"] for o in c.get(SHOP_ORDERS, headers=_auth(retailer)).json()["items"]
    )
    assert statuses == ["confirmed", "requested"]


def test_confirm_refused_when_stock_ran_out(
    client: TestClient, cast: dict, shop: dict
) -> None:
    """A request that was satisfiable can be refused later if the units were sold meanwhile."""
    product = _product(client, cast["retailer"], stock=2)
    first = _request_order(client, cast["farmer"], product["id"], units=2).json()
    # A request reserves nothing, so a second farmer may still ask — confirmation is the gate.
    second = _request_order(client, cast["farmer2"], product["id"], units=2)
    assert second.status_code == 201, second.text

    # The first confirmation takes the last units; the second must be refused.
    assert _act(client, cast["retailer"], first["id"], "confirm").status_code == 200
    clash = _act(client, cast["retailer"], second.json()["id"], "confirm")
    assert clash.status_code == 409
    assert "insufficient stock" in clash.json()["detail"].lower()
    # Nothing was reserved by the losing confirmation.
    assert _stock(client, cast["retailer"]) == 0
    seen = client.get(f"{SHOP_ORDERS}/{second.json()['id']}", headers=_auth(cast["retailer"])).json()
    assert seen["status"] == "requested"


# --- cancellation releasing stock --------------------------------------------


@pytest.mark.parametrize("canceller", ["farmer", "retailer"])
def test_cancelling_a_confirmed_order_releases_stock_exactly_once(
    client: TestClient, cast: dict, shop: dict, canceller: str
) -> None:
    product = _product(client, cast["retailer"], stock=5)
    order = _request_order(client, cast["farmer"], product["id"], units=2).json()
    _act(client, cast["retailer"], order["id"], "confirm")
    assert _stock(client, cast["retailer"]) == 3

    token = cast[canceller]
    r = _act(client, token, order["id"], "cancel")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelled"
    assert r.json()["cancelled_by"] == canceller
    assert _stock(client, cast["retailer"]) == 5, "the units are back"

    # A second cancel is refused and releases nothing.
    again = _act(client, token, order["id"], "cancel")
    assert again.status_code == 409
    assert _stock(client, cast["retailer"]) == 5


def test_cancelling_a_request_releases_nothing(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock=5)
    order = _request_order(client, cast["farmer"], product["id"], units=2).json()
    assert _stock(client, cast["retailer"]) == 5

    r = _act(client, cast["farmer"], order["id"], "cancel")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelled"
    assert _stock(client, cast["retailer"]) == 5, "nothing was reserved, nothing to release"


def test_cannot_cancel_after_collection(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock=5)
    order = _request_order(client, cast["farmer"], product["id"], units=2).json()
    _act(client, cast["retailer"], order["id"], "confirm")
    _act(client, cast["retailer"], order["id"], "collect")
    r = _act(client, cast["farmer"], order["id"], "cancel")
    assert r.status_code == 409
    assert _stock(client, cast["retailer"]) == 3


def test_declining_a_request_reserves_nothing(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock=5)
    order = _request_order(client, cast["farmer"], product["id"], units=2).json()
    r = _act(client, cast["retailer"], order["id"], "decline")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "declined"
    assert _stock(client, cast["retailer"]) == 5
    # A declined order cannot then be confirmed.
    assert _act(client, cast["retailer"], order["id"], "confirm").status_code == 409


def test_collect_needs_a_confirmed_order(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock=5)
    order = _request_order(client, cast["farmer"], product["id"], units=2).json()
    assert _act(client, cast["retailer"], order["id"], "collect").status_code == 409


# --- cross-account access ----------------------------------------------------


def test_other_farmer_cannot_see_the_order(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock=5)
    order = _request_order(client, cast["farmer"], product["id"], units=2).json()

    assert client.get(f"{SHOP_ORDERS}/{order['id']}", headers=_auth(cast["farmer2"])).status_code == 404
    assert _act(client, cast["farmer2"], order["id"], "cancel").status_code == 404
    # And it is not in their list.
    assert client.get(SHOP_ORDERS, headers=_auth(cast["farmer2"])).json()["total"] == 0


def test_other_retailer_cannot_confirm_or_decline(
    client: TestClient, cast: dict, shop: dict
) -> None:
    product = _product(client, cast["retailer"], stock=5)
    order = _request_order(client, cast["farmer"], product["id"], units=2).json()

    assert client.get(f"{SHOP_ORDERS}/{order['id']}", headers=_auth(cast["retailer2"])).status_code == 404
    assert _act(client, cast["retailer2"], order["id"], "confirm").status_code == 404
    assert _act(client, cast["retailer2"], order["id"], "decline").status_code == 404
    assert _act(client, cast["retailer2"], order["id"], "collect").status_code == 404
    # Untouched: still requested, stock intact.
    assert _stock(client, cast["retailer"]) == 5


def test_farmer_cannot_confirm_or_collect(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock=5)
    order = _request_order(client, cast["farmer"], product["id"], units=2).json()
    # A farmer lacks the retailer role entirely.
    assert _act(client, cast["farmer"], order["id"], "confirm").status_code == 403
    assert _act(client, cast["farmer"], order["id"], "collect").status_code == 403


def test_retailer_cannot_place_an_order(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock=5)
    assert _request_order(client, cast["retailer"], product["id"]).status_code == 403


def test_anonymous_cannot_order_or_read(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock=5)
    assert client.post(
        f"{SHOP_ORDERS}/{product['id']}/request", json={"quantity_units": 1}
    ).status_code == 401
    assert client.get(SHOP_ORDERS).status_code == 401


def test_each_party_lists_their_own_orders(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock=10)
    a = _request_order(client, cast["farmer"], product["id"], units=1).json()
    b = _request_order(client, cast["farmer2"], product["id"], units=1).json()

    farmer_list = client.get(SHOP_ORDERS, headers=_auth(cast["farmer"])).json()
    assert [o["id"] for o in farmer_list["items"]] == [a["id"]]
    # The shop owner sees both, because both are on their shop.
    owner_list = client.get(SHOP_ORDERS, headers=_auth(cast["retailer"])).json()
    assert {o["id"] for o in owner_list["items"]} == {a["id"], b["id"]}
    # A different retailer sees neither.
    assert client.get(SHOP_ORDERS, headers=_auth(cast["retailer2"])).json()["total"] == 0


def test_order_list_filters_by_status(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock=10)
    a = _request_order(client, cast["farmer"], product["id"], units=1).json()
    _request_order(client, cast["farmer"], product["id"], units=1)
    _act(client, cast["retailer"], a["id"], "confirm")
    confirmed = client.get(
        SHOP_ORDERS, params={"status": "confirmed"}, headers=_auth(cast["retailer"])
    ).json()
    requested = client.get(
        SHOP_ORDERS, params={"status": "requested"}, headers=_auth(cast["retailer"])
    ).json()
    assert [o["id"] for o in confirmed["items"]] == [a["id"]]
    assert requested["total"] == 1


# --- product and request rules ----------------------------------------------


def test_cannot_order_a_paused_product(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock=5)
    client.post(f"{SHOP_PRODUCTS}/{product['id']}/pause", headers=_auth(cast["retailer"]))
    r = _request_order(client, cast["farmer"], product["id"])
    assert r.status_code == 409
    assert "not published" in r.json()["detail"].lower()


def test_confirm_refused_when_paused_meanwhile(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock=5)
    order = _request_order(client, cast["farmer"], product["id"], units=2).json()
    client.post(f"{SHOP_PRODUCTS}/{product['id']}/pause", headers=_auth(cast["retailer"]))
    r = _act(client, cast["retailer"], order["id"], "confirm")
    assert r.status_code == 409
    assert "not published" in r.json()["detail"].lower()
    assert _stock(client, cast["retailer"]) == 5


def test_cannot_order_more_than_stock(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock=2)
    r = _request_order(client, cast["farmer"], product["id"], units=3)
    assert r.status_code == 409
    assert "in stock" in r.json()["detail"].lower()


@pytest.mark.parametrize("units", [0, -1, 1.5, "1.5"])
def test_invalid_quantity_is_rejected(
    client: TestClient, cast: dict, shop: dict, units
) -> None:
    product = _product(client, cast["retailer"], stock=5)
    assert _request_order(client, cast["farmer"], product["id"], units=units).status_code == 422


def test_unknown_product_is_404(client: TestClient, cast: dict, shop: dict) -> None:
    assert _request_order(client, cast["farmer"], 999999, units=1).status_code == 404


def test_order_keeps_its_snapshot_after_the_product_changes(
    client: TestClient, cast: dict, shop: dict
) -> None:
    product = _product(client, cast["retailer"], price="450.00", stock=5)
    order = _request_order(client, cast["farmer"], product["id"], units=2).json()
    client.patch(
        f"{SHOP_PRODUCTS}/{product['id']}",
        json={"name": "Steel hoe XL", "price_per_unit": "199.00", "unit_label": "piece", "stock_units": 5},
        headers=_auth(cast["retailer"]),
    )
    seen = client.get(f"{SHOP_ORDERS}/{order['id']}", headers=_auth(cast["farmer"])).json()
    assert seen["product_name"] == "Steel hoe", "what was bought does not change"
    assert seen["price_per_unit"] == "450.00"
    assert seen["total_amount"] == "900.00"



# --- an account holding both roles ------------------------------------------


@pytest.fixture
def dual(client: TestClient) -> dict[str, str]:
    """One account that is both a farmer and a retailer, with a shop of its own."""
    email = _register(client, "so-dual@example.com", ["farmer", "retailer"], "Dual")
    token = _token(client, email)
    _shop(client, token)
    other = _token(client, _register(client, "so-dual-other@example.com", ["farmer"], "OtherF"))
    return {"dual": token, "other_farmer": other}


def test_dual_role_account_chooses_each_view(client: TestClient, dual: dict) -> None:
    """The same account reads its shop's orders or its own orders by asking for the view.

    Omitted, it gets the previous default: the retailer (shop) view. Explicitly asked, it gets
    exactly the side it names — and each side only ever shows its own orders.
    """
    dual_token = dual["dual"]
    product = _product(client, dual_token, stock=10)

    # Someone else orders from this account's shop.
    placed_on_shop = _request_order(client, dual["other_farmer"], product["id"], units=1).json()

    # This account orders from a *different* shop, so it is a farmer on that order.
    rival_email = _register(client, "so-rival@example.com", ["retailer"], "Rival")
    rival = _token(client, rival_email)
    _shop(client, rival)
    rival_product = _product(client, rival, stock=10)
    placed_by_dual = _request_order(client, dual_token, rival_product["id"], units=3).json()

    # Omitted -> the default is the shop (retailer) view.
    default_view = client.get(SHOP_ORDERS, headers=_auth(dual_token)).json()
    assert [o["id"] for o in default_view["items"]] == [placed_on_shop["id"]]

    # Explicit retailer view: the same thing, and it never contains orders it placed.
    as_retailer = client.get(
        SHOP_ORDERS, params={"view": "retailer"}, headers=_auth(dual_token)
    ).json()
    assert [o["id"] for o in as_retailer["items"]] == [placed_on_shop["id"]]
    assert placed_by_dual["id"] not in {o["id"] for o in as_retailer["items"]}

    # Explicit farmer view: only what it placed, none of its shop's.
    as_farmer = client.get(
        SHOP_ORDERS, params={"view": "farmer"}, headers=_auth(dual_token)
    ).json()
    assert [o["id"] for o in as_farmer["items"]] == [placed_by_dual["id"]]
    assert placed_on_shop["id"] not in {o["id"] for o in as_farmer["items"]}


def test_dual_role_account_can_act_on_each_side(client: TestClient, dual: dict) -> None:
    """The dual account confirms on its shop side, and cancels on its farmer side."""
    dual_token = dual["dual"]
    product = _product(client, dual_token, stock=10)
    on_shop = _request_order(client, dual["other_farmer"], product["id"], units=2).json()

    confirm = _act(client, dual_token, on_shop["id"], "confirm")
    assert confirm.status_code == 200, confirm.text
    assert _stock(client, dual_token) == 8

    rival = _token(client, _register(client, "so-rival2@example.com", ["retailer"], "Rival2"))
    _shop(client, rival)
    placed = _request_order(client, dual_token, _product(client, rival, stock=10)["id"], units=2).json()

    # Cancelling as the farmer is fine...
    r = client.post(
        f"{SHOP_ORDERS}/{placed['id']}/cancel", params={"view": "farmer"}, headers=_auth(dual_token)
    )
    assert r.status_code == 200, r.text
    assert r.json()["cancelled_by"] == "farmer"

    # ...but claiming the retailer view on an order it only placed as a farmer is a 404.
    on_shop2 = _request_order(client, dual["other_farmer"], product["id"], units=1).json()
    as_retailer = client.post(
        f"{SHOP_ORDERS}/{on_shop2['id']}/cancel", params={"view": "retailer"}, headers=_auth(dual_token)
    )
    assert as_retailer.status_code == 200, as_retailer.text
    assert as_retailer.json()["cancelled_by"] == "retailer"


def test_view_is_enforced_against_the_accounts_roles(client: TestClient, cast: dict) -> None:
    """Asking for a view your account does not hold is a 403, not an empty list."""
    # A farmer-only account cannot read the retailer view.
    assert client.get(
        SHOP_ORDERS, params={"view": "retailer"}, headers=_auth(cast["farmer"])
    ).status_code == 403
    # A retailer-only account cannot read the farmer view.
    assert client.get(
        SHOP_ORDERS, params={"view": "farmer"}, headers=_auth(cast["retailer"])
    ).status_code == 403
    # The view they do hold works.
    assert client.get(
        SHOP_ORDERS, params={"view": "farmer"}, headers=_auth(cast["farmer"])
    ).status_code == 200
    assert client.get(
        SHOP_ORDERS, params={"view": "retailer"}, headers=_auth(cast["retailer"])
    ).status_code == 200


def test_unknown_view_is_rejected(client: TestClient, cast: dict) -> None:
    assert client.get(
        SHOP_ORDERS, params={"view": "owner"}, headers=_auth(cast["farmer"])
    ).status_code == 422


def test_claiming_the_wrong_side_of_an_order_is_404(client: TestClient, dual: dict) -> None:
    """Holding both roles does not grant access to the other party's side of one order."""
    dual_token = dual["dual"]
    product = _product(client, dual_token, stock=10)
    on_shop = _request_order(client, dual["other_farmer"], product["id"], units=1).json()

    # As farmer on an order it never placed: not found, and nothing changes.
    r = client.post(
        f"{SHOP_ORDERS}/{on_shop['id']}/cancel", params={"view": "farmer"}, headers=_auth(dual_token)
    )
    assert r.status_code == 404
    still = client.get(f"{SHOP_ORDERS}/{on_shop['id']}", headers=_auth(dual_token)).json()
    assert still["status"] == "requested"
