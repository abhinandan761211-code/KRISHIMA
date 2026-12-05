"""In-app low-stock notifications for shop products (migration 0036).

When a **published** product with a threshold moves from *above* it to *at or below* it, its
shop owner gets one ``low_stock`` notification, written in the same transaction as the stock
change and detected from the **locked** product state — the level the row had before the move
versus after it.

The three behaviours worth proving:

* **one alert per fall** — stock 5 → 2 sends exactly one;
* **no duplicates while already low** — a confirm retry and a further drop (2 → 1) send none;
* **a new low period alerts again** — restock to 5, then drop again;
* **scoped to the owner** — another retailer cannot see it.
"""

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
SHOPS = "/api/v1/shops"
SHOP_PRODUCTS = "/api/v1/shop/products"
SHOP_ORDERS = "/api/v1/shop-orders"
NOTIFICATIONS = "/api/v1/notifications"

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


def _shop(client: TestClient, token: str, *, name: str = "Nashik Tools") -> dict:
    r = client.post(
        SHOPS, json={"name": name, "district": "Nashik"}, headers=_auth(token)
    )
    assert r.status_code == 201, r.text
    return r.json()


def _product(
    client: TestClient, token: str, *, stock: int = 5, threshold: int | None = 2
) -> dict:
    r = client.post(
        SHOP_PRODUCTS,
        json={
            "name": "Steel hoe",
            "price_per_unit": "450.00",
            "unit_label": "piece",
            "stock_units": stock,
            "category": "farm_tool",
            "low_stock_threshold": threshold,
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _edit_stock(client: TestClient, token: str, product_id: int, stock: int, threshold: int = 2):
    r = client.patch(
        f"{SHOP_PRODUCTS}/{product_id}",
        json={
            "name": "Steel hoe",
            "price_per_unit": "450.00",
            "unit_label": "piece",
            "stock_units": stock,
            "category": "farm_tool",
            "low_stock_threshold": threshold,
        },
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    return r.json()


def _order(client: TestClient, farmer: str, product_id: int, units: int) -> dict:
    r = client.post(
        f"{SHOP_ORDERS}/{product_id}/request",
        json={"quantity_units": units},
        headers=_auth(farmer),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _confirm(client: TestClient, retailer: str, order_id: int):
    return client.post(f"{SHOP_ORDERS}/{order_id}/confirm", headers=_auth(retailer))


def _low_stock_notifications(client: TestClient, token: str) -> list[dict]:
    """This account's low-stock notifications, newest first."""
    r = client.get(NOTIFICATIONS, headers=_auth(token))
    assert r.status_code == 200, r.text
    return [n for n in r.json()["items"] if n["kind"] == "low_stock"]


def _stock(client: TestClient, token: str) -> int:
    return client.get(SHOP_PRODUCTS, headers=_auth(token)).json()["items"][0]["stock_units"]


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "retailer": _token(client, _register(client, "lsn-retailer@example.com", ["retailer"], "R")),
        "retailer2": _token(
            client, _register(client, "lsn-retailer2@example.com", ["retailer"], "R2")
        ),
        "farmer": _token(client, _register(client, "lsn-farmer@example.com", ["farmer"], "F")),
    }


@pytest.fixture
def shop(client: TestClient, cast: dict) -> dict:
    return _shop(client, cast["retailer"])


# --- confirmation path -------------------------------------------------------


def test_confirmation_crossing_the_threshold_sends_one_alert(
    client: TestClient, cast: dict, shop: dict
) -> None:
    """stock 5 → 2 (threshold 2) is a real above → at/below fall: exactly one alert, at 2."""
    product = _product(client, cast["retailer"], stock=5, threshold=2)
    order = _order(client, cast["farmer"], product["id"], units=3)

    assert _confirm(client, cast["retailer"], order["id"]).status_code == 200
    assert _stock(client, cast["retailer"]) == 2

    alerts = _low_stock_notifications(client, cast["retailer"])
    assert len(alerts) == 1
    alert = alerts[0]
    assert alert["product_id"] == product["id"]
    assert alert["order_id"] is None, "a shop order is not a crop order"
    assert alert["payload"]["shop_order_id"] == order["id"], (
        "the confirmation that caused it is recorded"
    )
    assert alert["payload"]["stock_units"] == 2
    assert alert["payload"]["low_stock_threshold"] == 2
    assert alert["payload"]["product_name"] == "Steel hoe"
    assert alert["read_at"] is None, "it starts unread"


def test_confirmation_that_stays_above_does_not_alert(
    client: TestClient, cast: dict, shop: dict
) -> None:
    """5 → 4 keeps the product above a threshold of 2, so nothing is sent."""
    product = _product(client, cast["retailer"], stock=5, threshold=2)
    order = _order(client, cast["farmer"], product["id"], units=1)
    assert _confirm(client, cast["retailer"], order["id"]).status_code == 200
    assert _stock(client, cast["retailer"]) == 4
    assert _low_stock_notifications(client, cast["retailer"]) == []


def test_confirmation_retry_sends_no_duplicate(
    client: TestClient, cast: dict, shop: dict
) -> None:
    """The first confirm alerts once; retrying the same order reserves nothing and alerts none."""
    product = _product(client, cast["retailer"], stock=5, threshold=2)
    order = _order(client, cast["farmer"], product["id"], units=3)

    assert _confirm(client, cast["retailer"], order["id"]).status_code == 200
    assert len(_low_stock_notifications(client, cast["retailer"])) == 1

    for _ in range(3):
        retry = _confirm(client, cast["retailer"], order["id"])
        assert retry.status_code == 200, "a retry is not an error"
        assert retry.json()["status"] == "confirmed"
    assert _stock(client, cast["retailer"]) == 2, "reserved exactly once"
    assert len(_low_stock_notifications(client, cast["retailer"])) == 1, "and alerted once"


def test_further_drop_while_already_low_sends_no_duplicate(
    client: TestClient, cast: dict, shop: dict
) -> None:
    """After the first fall (5 → 2), a manual 2 → 1 stays low and must not alert again."""
    product = _product(client, cast["retailer"], stock=5, threshold=2)
    order = _order(client, cast["farmer"], product["id"], units=3)
    assert _confirm(client, cast["retailer"], order["id"]).status_code == 200

    _edit_stock(client, cast["retailer"], product["id"], stock=1, threshold=2)
    assert _stock(client, cast["retailer"]) == 1
    assert len(_low_stock_notifications(client, cast["retailer"])) == 1, "still one alert"


# --- manual edit path --------------------------------------------------------


def test_manual_edit_crossing_the_threshold_sends_one_alert(
    client: TestClient, cast: dict, shop: dict
) -> None:
    product = _product(client, cast["retailer"], stock=5, threshold=2)
    _edit_stock(client, cast["retailer"], product["id"], stock=2, threshold=2)

    alerts = _low_stock_notifications(client, cast["retailer"])
    assert len(alerts) == 1
    assert alerts[0]["payload"]["stock_units"] == 2
    assert alerts[0]["payload"]["shop_order_id"] is None, "a manual edit has no order behind it"


def test_manual_edit_while_already_low_does_not_alert(
    client: TestClient, cast: dict, shop: dict
) -> None:
    """Create it already low (5 > 2 rule does not fire on create), then drop 2 → 0."""
    product = _product(client, cast["retailer"], stock=2, threshold=2)  # already low
    # Creating a product at or below its threshold does not raise an alert on its own; a
    # subsequent drop is not a crossing either.
    _edit_stock(client, cast["retailer"], product["id"], stock=0, threshold=2)
    assert _stock(client, cast["retailer"]) == 0
    assert _low_stock_notifications(client, cast["retailer"]) == []


# --- a second low period -----------------------------------------------------


def test_restock_then_fall_alerts_again(
    client: TestClient, cast: dict, shop: dict
) -> None:
    """Drop to low (1 alert), restock above (none), drop again (a second alert)."""
    product = _product(client, cast["retailer"], stock=5, threshold=2)

    _edit_stock(client, cast["retailer"], product["id"], stock=2, threshold=2)  # 5 → 2
    assert len(_low_stock_notifications(client, cast["retailer"])) == 1

    _edit_stock(client, cast["retailer"], product["id"], stock=5, threshold=2)  # restock 2 → 5
    assert len(_low_stock_notifications(client, cast["retailer"])) == 1, "restocking is not an alert"

    _edit_stock(client, cast["retailer"], product["id"], stock=2, threshold=2)  # 5 → 2 again
    assert len(_low_stock_notifications(client, cast["retailer"])) == 2, "a new low period alerts"


def test_restock_via_cancellation_then_fall_alerts_again(
    client: TestClient, cast: dict, shop: dict
) -> None:
    """A cancelled confirmation puts units back (a restock); the next fall alerts anew."""
    product = _product(client, cast["retailer"], stock=5, threshold=2)
    order = _order(client, cast["farmer"], product["id"], units=3)
    assert _confirm(client, cast["retailer"], order["id"]).status_code == 200  # 5 → 2, alert 1
    assert len(_low_stock_notifications(client, cast["retailer"])) == 1

    # Cancel returns the 3 units (2 → 5): a restock, no new alert.
    assert (
        client.post(f"{SHOP_ORDERS}/{order['id']}/cancel", headers=_auth(cast["retailer"])).status_code
        == 200
    )
    assert _stock(client, cast["retailer"]) == 5
    assert len(_low_stock_notifications(client, cast["retailer"])) == 1

    # A fresh order that falls to the threshold again is a new low period.
    second = _order(client, cast["farmer"], product["id"], units=3)
    assert _confirm(client, cast["retailer"], second["id"]).status_code == 200
    assert len(_low_stock_notifications(client, cast["retailer"])) == 2


# --- only published products with a threshold -------------------------------


def test_paused_product_never_alerts(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock=5, threshold=2)
    client.post(f"{SHOP_PRODUCTS}/{product['id']}/pause", headers=_auth(cast["retailer"]))
    _edit_stock(client, cast["retailer"], product["id"], stock=1, threshold=2)
    assert _low_stock_notifications(client, cast["retailer"]) == []


def test_product_without_a_threshold_never_alerts(
    client: TestClient, cast: dict, shop: dict
) -> None:
    product = _product(client, cast["retailer"], stock=5, threshold=None)
    # Drop to zero with no threshold configured: out of stock, but never a low-stock alert.
    r = client.patch(
        f"{SHOP_PRODUCTS}/{product['id']}",
        json={
            "name": "Steel hoe",
            "price_per_unit": "450.00",
            "unit_label": "piece",
            "stock_units": 0,
            "category": "farm_tool",
            "low_stock_threshold": None,
        },
        headers=_auth(cast["retailer"]),
    )
    assert r.status_code == 200, r.text
    assert _low_stock_notifications(client, cast["retailer"]) == []


# --- ownership ---------------------------------------------------------------


def test_other_retailer_cannot_see_the_notification(
    client: TestClient, cast: dict, shop: dict
) -> None:
    """The alert belongs to the shop owner; another retailer's list and reads are empty/404."""
    _shop(client, cast["retailer2"], name="Other Tools")
    product = _product(client, cast["retailer"], stock=5, threshold=2)
    _edit_stock(client, cast["retailer"], product["id"], stock=2, threshold=2)

    alerts = _low_stock_notifications(client, cast["retailer"])
    assert len(alerts) == 1
    owner_alert_id = alerts[0]["id"]

    # The other retailer sees no low-stock notification...
    assert _low_stock_notifications(client, cast["retailer2"]) == []
    # ...and cannot read or mark read the owner's by id.
    assert (
        client.get(f"{NOTIFICATIONS}/{owner_alert_id}", headers=_auth(cast["retailer2"])).status_code
        == 404
    )
    assert (
        client.post(
            f"{NOTIFICATIONS}/{owner_alert_id}/read", headers=_auth(cast["retailer2"])
        ).status_code
        == 404
    )
    # The farmer who ordered nothing of it should not see it either.
    assert _low_stock_notifications(client, cast["farmer"]) == []



# --- concurrency: the last units, confirmed at once --------------------------


def test_racing_confirmations_alert_only_the_winner(isolated_client: TestClient) -> None:
    """Two 2-unit orders on a stock of 3 (threshold 2), confirmed concurrently.

    One confirmation takes the units and drops the product 3 → 1 (a fall: one alert); the other
    is refused and moves no stock, so it alerts nothing. Exactly one alert, for the real change.
    """
    import threading

    c = isolated_client
    retailer = _token(c, _register(c, "lsn-race-r@example.com", ["retailer"], "R"))
    f1 = _token(c, _register(c, "lsn-race-f1@example.com", ["farmer"], "F1"))
    f2 = _token(c, _register(c, "lsn-race-f2@example.com", ["farmer"], "F2"))
    _shop(c, retailer)
    product = _product(c, retailer, stock=3, threshold=2)

    o1 = _order(c, f1, product["id"], units=2)
    o2 = _order(c, f2, product["id"], units=2)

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

    assert sorted(results.values()) == [200, 409], results
    alerts = _low_stock_notifications(c, retailer)
    assert len(alerts) == 1, "the winning fall alerted once; the refused one alerted none"
    assert alerts[0]["payload"]["stock_units"] == 1
