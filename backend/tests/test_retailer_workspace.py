"""Retailer Workspace: shop profile, batches, expiry, fulfilment, reports.

Covers the Phase 1/2 gaps on top of the Phase 24/25 shop workspace:

* **shop profile** — location, opening hours, payment instruction, owner scoping;
* **batches** — batch number / dates, expired stock kept out of selling, existing unbatched
  stock still sellable, stock totals and low-stock agreeing on one sellable quantity;
* **orders** — farmer checkout, batch allocation, concurrent confirmation, cancellation
  restoring the *same* batch, pickup and delivery transitions;
* **agreed pricing** — stored on the order, owner corrections never rewrite history;
* **reports** — order value and recorded payments counted separately, scoped to one shop.

Money is asserted as strings, exactly as the API serialises it.
"""

from __future__ import annotations

import threading
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
SHOPS = "/api/v1/shops"
PRODUCTS = "/api/v1/shop/products"
CATALOG = "/api/v1/catalog/products"
ORDERS = "/api/v1/shop-orders"
RETAILER = "/api/v1/retailer"

PASSWORD = "S3cure-Passw0rd"


# --- helpers -------------------------------------------------------------------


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


def _shop(client: TestClient, token: str, **over) -> dict:
    body = {"name": "Nashik Agri", "district": "Nashik"}
    body.update(over)
    r = client.post(SHOPS, json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _product(client: TestClient, token: str, **over) -> dict:
    body: dict = {
        "name": "DAP 50 kg",
        "price_per_unit": "1350.00",
        "unit_label": "bag",
        "stock_units": 0,
        "category": "fertilizer",
    }
    body.update(over)
    r = client.post(PRODUCTS, json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _batch(client: TestClient, token: str, product_id: int, **over):
    body = {"batch_number": "LOT-1", "units": 10}
    body.update(over)
    return client.post(
        f"{PRODUCTS}/{product_id}/batches", json=body, headers=_auth(token)
    )


def _order(client: TestClient, token: str, product_id: int, **over):
    body = {"quantity_units": 2}
    body.update(over)
    return client.post(f"{ORDERS}/{product_id}/request", json=body, headers=_auth(token))


def _act(client: TestClient, token: str, order_id: int, action: str, **kw):
    return client.post(f"{ORDERS}/{order_id}/{action}", headers=_auth(token), **kw)


def _product_row(client: TestClient, token: str, product_id: int) -> dict:
    r = client.get(f"{PRODUCTS}/{product_id}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "retailer": _token(client, _register(client, "rw-r@example.com", ["retailer"], "Owner")),
        "retailer2": _token(
            client, _register(client, "rw-r2@example.com", ["retailer"], "Other")
        ),
        "farmer": _token(client, _register(client, "rw-f@example.com", ["farmer"], "Farmer")),
        "farmer2": _token(client, _register(client, "rw-f2@example.com", ["farmer"], "Farmer2")),
    }


@pytest.fixture
def shop(client: TestClient, cast: dict) -> dict:
    return _shop(client, cast["retailer"])


# --- 1. shop profile -------------------------------------------------------------


def test_shop_profile_round_trips(client: TestClient, cast: dict) -> None:
    body = _shop(
        client,
        cast["retailer"],
        address="Shop 4, APMC Market",
        latitude="19.997500",
        longitude="73.789800",
        contact_phone="+91 98765 43210",
        opening_hours={
            "mon": {"open": "09:00", "close": "18:00"},
            "sun": {"closed": True},
        },
        opening_hours_note="Closed on public holidays",
        payment_mode="upi",
        payment_reference="nashikagri@upi",
    )
    assert body["address"] == "Shop 4, APMC Market"
    assert body["contact_phone"] == "+919876543210", "phone is stored digits-and-plus"
    assert body["opening_hours"]["mon"] == {"open": "09:00", "close": "18:00"}
    assert body["opening_hours"]["sun"] == {"closed": True}
    assert body["opening_hours_note"] == "Closed on public holidays"
    assert body["payment_mode"] == "upi"
    assert body["payment_reference"] == "nashikagri@upi"
    assert body["verification_status"] == "unverified", "Phase 1 has no reviewer"


def test_shop_edits_profile_without_losing_required_fields(
    client: TestClient, cast: dict, shop: dict
) -> None:
    r = client.patch(
        f"{SHOPS}/{shop['id']}",
        json={
            "name": "Nashik Agri Tools",
            "district": "Pune",
            "opening_hours": {"tue": {"open": "08:30", "close": "20:00"}},
        },
        headers=_auth(cast["retailer"]),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "Nashik Agri Tools"
    assert body["district"] == "pune"
    assert body["opening_hours"] == {"tue": {"open": "08:30", "close": "20:00"}}
    assert body["address"] is None, "an omitted profile field is cleared, as before"


@pytest.mark.parametrize(
    "hours",
    [
        {"funday": {"open": "09:00", "close": "17:00"}},
        {"mon": {"open": "18:00", "close": "09:00"}},
        {"mon": {"open": "9am", "close": "6pm"}},
        {"mon": {"open": "09:00"}},
    ],
)
def test_bad_opening_hours_rejected(client: TestClient, cast: dict, hours: dict) -> None:
    r = client.post(
        SHOPS,
        json={"name": "X", "district": "Nashik", "opening_hours": hours},
        headers=_auth(cast["retailer"]),
    )
    assert r.status_code == 422, r.text


@pytest.mark.parametrize(
    "pin",
    [{"latitude": "19.99"}, {"latitude": "99.0", "longitude": "73.0"},
     {"latitude": "19.0", "longitude": "200.0"}],
)
def test_bad_location_rejected(client: TestClient, cast: dict, pin: dict) -> None:
    r = client.post(
        SHOPS, json={"name": "X", "district": "Nashik", **pin}, headers=_auth(cast["retailer"])
    )
    assert r.status_code == 422, r.text


def test_payment_reference_needs_a_mode(client: TestClient, cast: dict) -> None:
    r = client.post(
        SHOPS,
        json={"name": "X", "district": "Nashik", "payment_reference": "abc@upi"},
        headers=_auth(cast["retailer"]),
    )
    assert r.status_code == 422


def test_other_retailer_cannot_edit_your_profile(
    client: TestClient, cast: dict, shop: dict
) -> None:
    r = client.patch(
        f"{SHOPS}/{shop['id']}",
        json={"name": "Hijack", "district": "Nashik", "address": "Elsewhere"},
        headers=_auth(cast["retailer2"]),
    )
    assert r.status_code == 404
    mine = client.get(f"{SHOPS}/mine", headers=_auth(cast["retailer"])).json()
    assert mine["name"] == "Nashik Agri"
    assert mine["address"] is None


def test_payment_instruction_is_snapshotted_on_the_order(
    client: TestClient, cast: dict
) -> None:
    _shop(client, cast["retailer"], payment_mode="upi", payment_reference="shop@upi")
    product = _product(client, cast["retailer"], stock_units=5)
    order = _order(client, cast["farmer"], product["id"]).json()
    assert order["payment_instruction"] == "upi: shop@upi"


# --- 2. batches and expiry -------------------------------------------------------


def test_unbatched_stock_stays_sellable_and_orderable(
    client: TestClient, cast: dict, shop: dict
) -> None:
    """The Phase-24 path — a product created with stock and no batches — is untouched."""
    product = _product(client, cast["retailer"], stock_units=7)
    row = _product_row(client, cast["retailer"], product["id"])
    assert row["batch_count"] == 0
    assert row["sellable_units"] == 7
    assert row["stock_units"] == 7

    order = _order(client, cast["farmer"], product["id"], quantity_units=3).json()
    assert _act(client, cast["retailer"], order["id"], "confirm").status_code == 200
    after = _product_row(client, cast["retailer"], product["id"])
    assert after["stock_units"] == 4, "confirmed units come out of the untracked pool"


def test_batch_units_add_to_sellable_stock(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock_units=4)
    r = _batch(
        client,
        cast["retailer"],
        product["id"],
        batch_number="LOT-A",
        units=6,
        manufactured_on="2026-01-01",
        expiry_date="2030-01-01",
    )
    assert r.status_code == 201, r.text
    batch = r.json()
    assert batch["received_units"] == 6
    assert batch["units"] == 6
    assert batch["expired"] is False
    assert batch["sellable"] == 6

    row = _product_row(client, cast["retailer"], product["id"])
    assert row["stock_units"] == 4, "the pool is untouched by a receipt"
    assert row["batch_units"] == 6
    assert row["sellable_units"] == 10
    assert row["batch_count"] == 1
    assert row["next_expiry_date"] == "2030-01-01"


def test_duplicate_batch_number_is_conflict(
    client: TestClient, cast: dict, shop: dict
) -> None:
    product = _product(client, cast["retailer"], stock_units=1)
    assert _batch(client, cast["retailer"], product["id"], batch_number="DUP").status_code == 201
    again = _batch(client, cast["retailer"], product["id"], batch_number="DUP")
    assert again.status_code == 409


@pytest.mark.parametrize(
    "over",
    [
        {"units": 0},
        {"units": -5},
        {"units": 5, "manufactured_on": "2026-06-01", "expiry_date": "2026-01-01"},
    ],
)
def test_bad_batch_rejected(client: TestClient, cast: dict, shop: dict, over: dict) -> None:
    product = _product(client, cast["retailer"])
    assert _batch(client, cast["retailer"], product["id"], **over).status_code == 422


def test_expired_batch_is_not_sellable(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock_units=0)
    expired = _batch(
        client,
        cast["retailer"],
        product["id"],
        batch_number="OLD",
        units=5,
        manufactured_on="2020-01-01",
        expiry_date="2021-01-01",
    ).json()
    assert expired["expired"] is True
    assert expired["sellable"] == 0
    assert expired["units"] == 5, "the stock is still physically on the shelf"

    row = _product_row(client, cast["retailer"], product["id"])
    assert row["sellable_units"] == 0
    assert row["expired_units"] == 5
    assert row["in_stock"] is False

    # Nothing sellable, so nothing can be ordered.
    r = _order(client, cast["farmer"], product["id"], quantity_units=1)
    assert r.status_code == 409
    assert "in stock" in r.json()["detail"].lower()


def test_allocation_skips_expired_batches(
    client: TestClient, cast: dict, shop: dict
) -> None:
    """Now-valid stock sells; the expired lot stays where it is and is never drawn from."""
    product = _product(client, cast["retailer"], stock_units=0)
    _batch(
        client, cast["retailer"], product["id"], batch_number="EXPIRED", units=50,
        manufactured_on="2019-01-01", expiry_date="2020-01-01",
    )
    _batch(
        client, cast["retailer"], product["id"], batch_number="FRESH", units=3,
        manufactured_on="2026-01-01", expiry_date="2030-01-01",
    )

    order = _order(client, cast["farmer"], product["id"], quantity_units=3).json()
    assert _act(client, cast["retailer"], order["id"], "confirm").status_code == 200

    batches = client.get(
        f"{PRODUCTS}/{product['id']}/batches", params={"include_expired": "true"},
        headers=_auth(cast["retailer"]),
    ).json()["items"]
    by_number = {b["batch_number"]: b for b in batches}
    assert by_number["EXPIRED"]["units"] == 50, "expired stock is untouched"
    assert by_number["FRESH"]["units"] == 0

    # And no more can be confirmed from what is left.
    product2_order = _order(client, cast["farmer"], product["id"], quantity_units=1)
    assert product2_order.status_code == 409


def test_allocation_is_first_expired_first_out(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock_units=0)
    _batch(client, cast["retailer"], product["id"], batch_number="LATE", units=5,
           expiry_date="2031-01-01")
    _batch(client, cast["retailer"], product["id"], batch_number="SOON", units=2,
           expiry_date="2027-01-01")

    order = _order(client, cast["farmer"], product["id"], quantity_units=3).json()
    _act(client, cast["retailer"], order["id"], "confirm")
    batches = {
        b["batch_number"]: b
        for b in client.get(
            f"{PRODUCTS}/{product['id']}/batches", headers=_auth(cast["retailer"])
        ).json()["items"]
    }
    assert batches["SOON"]["units"] == 0, "earliest expiry leaves first"
    assert batches["LATE"]["units"] == 4


def test_allocation_falls_back_to_the_pool_after_batches(
    client: TestClient, cast: dict, shop: dict
) -> None:
    """Batches leave first; the untracked pool covers any remainder, and cancel returns each
    part to where it came from."""
    product = _product(client, cast["retailer"], stock_units=7)
    _batch(client, cast["retailer"], product["id"], units=2, expiry_date="2030-01-01")

    order = _order(client, cast["farmer"], product["id"], quantity_units=5).json()
    assert _act(client, cast["retailer"], order["id"], "confirm").status_code == 200

    row = _product_row(client, cast["retailer"], product["id"])
    assert row["batch_units"] == 0, "the dated lot was used first"
    assert row["stock_units"] == 4, "the remainder came out of the pool"
    assert row["sellable_units"] == 4

    assert _act(client, cast["farmer"], order["id"], "cancel").status_code == 200
    row = _product_row(client, cast["retailer"], product["id"])
    assert row["batch_units"] == 2, "the batch got its units back"
    assert row["stock_units"] == 7, "and so did the pool"


@pytest.mark.parametrize("action", ["collect", "deliver"])
def test_terminal_orders_release_nothing(
    client: TestClient, cast: dict, shop: dict, action: str
) -> None:
    method = "pickup" if action == "collect" else "delivery"
    product = _product(client, cast["retailer"], stock_units=5)
    order = _order(
        client, cast["farmer"], product["id"], quantity_units=2, fulfilment=method
    ).json()
    _act(client, cast["retailer"], order["id"], "confirm")
    final = _act(client, cast["retailer"], order["id"], action)
    assert final.status_code in (200, 201), final.text

    # A completed order keeps its stock committed; cancelling is refused and moves nothing.
    assert _act(client, cast["farmer"], order["id"], "cancel").status_code == 409
    assert _product_row(client, cast["retailer"], product["id"])["sellable_units"] == 3


def test_confirmation_across_a_batch_threshold_alerts_once(
    client: TestClient, cast: dict, shop: dict
) -> None:
    """The low-stock alert fires on sellable stock, so batch units count towards it."""
    product = _product(
        client, cast["retailer"], stock_units=0, low_stock_threshold=2
    )
    _batch(client, cast["retailer"], product["id"], units=5, expiry_date="2030-01-01")
    order = _order(client, cast["farmer"], product["id"], quantity_units=3).json()
    assert _act(client, cast["retailer"], order["id"], "confirm").status_code == 200

    alerts = [
        n
        for n in client.get("/api/v1/notifications", headers=_auth(cast["retailer"])).json()[
            "items"
        ]
        if n["kind"] == "low_stock"
    ]
    assert len(alerts) == 1
    assert alerts[0]["payload"]["stock_units"] == 2, "sellable = 0 pool + 2 batch"


def test_cancel_restores_the_same_batch(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock_units=0)
    _batch(client, cast["retailer"], product["id"], batch_number="B1", units=5,
           expiry_date="2030-01-01")
    order = _order(client, cast["farmer"], product["id"], quantity_units=2).json()
    _act(client, cast["retailer"], order["id"], "confirm")

    row = _product_row(client, cast["retailer"], product["id"])
    assert row["sellable_units"] == 3

    cancel = _act(client, cast["farmer"], order["id"], "cancel")
    assert cancel.status_code == 200, cancel.text
    assert cancel.json()["inventory_released_at"] is not None
    assert _product_row(client, cast["retailer"], product["id"])["sellable_units"] == 5

    # Cancelling again does not double-restore.
    assert _act(client, cast["farmer"], order["id"], "cancel").status_code == 409
    assert _product_row(client, cast["retailer"], product["id"])["sellable_units"] == 5


def test_low_stock_uses_sellable_units_including_batches(
    client: TestClient, cast: dict, shop: dict
) -> None:
    """One number for stock totals and alerts: pool + non-expired batch units."""
    # 2 in batches + 0 in the pool, threshold 2 → low.
    low = _product(
        client, cast["retailer"], name="Low", stock_units=0, low_stock_threshold=2
    )
    _batch(client, cast["retailer"], low["id"], units=2, expiry_date="2030-01-01")
    # 0 in batches + 5 in the pool, threshold 2 → not low.
    _product(
        client, cast["retailer"], name="Fine", stock_units=5, low_stock_threshold=2
    )

    listed = client.get(
        PRODUCTS, params={"low_stock": "true"}, headers=_auth(cast["retailer"])
    ).json()["items"]
    assert [p["name"] for p in listed] == ["Low"]
    assert listed[0]["sellable_units"] == 2

    # An expired batch does not rescue a product from low stock either.
    expiring = _product(
        client, cast["retailer"], name="Expiring", stock_units=0, low_stock_threshold=2
    )
    _batch(client, cast["retailer"], expiring["id"], units=9,
           manufactured_on="2019-01-01", expiry_date="2020-01-01")
    listed = {
        p["name"]
        for p in client.get(
            PRODUCTS, params={"low_stock": "true"}, headers=_auth(cast["retailer"])
        ).json()["items"]
    }
    assert listed == {"Low", "Expiring"}

    dashboard = client.get(f"{RETAILER}/dashboard", headers=_auth(cast["retailer"])).json()
    assert dashboard["counts"]["sellable_units"] == 2 + 5 + 0
    assert dashboard["counts"]["expired_units"] == 9


def test_stale_product_edit_cannot_erase_a_batch(client: TestClient, cast: dict, shop: dict) -> None:
    """The owner's product form sends ``stock_units`` back unchanged; batches are separate."""
    product = _product(client, cast["retailer"], stock_units=1)
    _batch(client, cast["retailer"], product["id"], units=9, expiry_date="2030-01-01")

    r = client.patch(
        f"{PRODUCTS}/{product['id']}",
        json={
            "name": "DAP 50 kg",
            "price_per_unit": "1350.00",
            "unit_label": "bag",
            "stock_units": 1,
            "category": "fertilizer",
        },
        headers=_auth(cast["retailer"]),
    )
    assert r.status_code == 200, r.text
    assert _product_row(client, cast["retailer"], product["id"])["sellable_units"] == 10


def test_historical_order_survives_product_deactivation(
    client: TestClient, cast: dict, shop: dict
) -> None:
    """Pausing (deactivating) a product must not hide or rewrite orders already placed."""
    product = _product(client, cast["retailer"], price_per_unit="450.00", stock_units=5)
    order = _order(client, cast["farmer"], product["id"], quantity_units=2).json()
    _act(client, cast["retailer"], order["id"], "confirm")

    assert client.post(
        f"{PRODUCTS}/{product['id']}/pause", headers=_auth(cast["retailer"])
    ).status_code == 200

    # Gone from the catalog...
    assert client.get(CATALOG, headers=_auth(cast["farmer"])).json()["total"] == 0
    # ...but both parties can still read the order they agreed on, unchanged.
    for token in (cast["farmer"], cast["retailer"]):
        seen = client.get(f"{ORDERS}/{order['id']}", headers=_auth(token)).json()
        assert seen["product_name"] == "DAP 50 kg"
        assert seen["price_per_unit"] == "450.00"
        assert seen["total_amount"] == "900.00"
        assert seen["status"] == "confirmed"
    # And it can still be fulfilled.
    assert _act(client, cast["retailer"], order["id"], "collect").status_code == 200


def test_batches_are_owner_scoped(client: TestClient, cast: dict, shop: dict) -> None:
    _shop(client, cast["retailer2"], name="Other shop")
    product = _product(client, cast["retailer"], stock_units=1)
    assert _batch(client, cast["retailer2"], product["id"], units=2).status_code == 404
    assert (
        client.get(
            f"{PRODUCTS}/{product['id']}/batches", headers=_auth(cast["retailer2"])
        ).status_code
        == 404
    )
    assert _batch(client, cast["farmer"], product["id"], units=2).status_code == 403


# --- 3. checkout, concurrency and transitions -------------------------------------


def test_seeded_order_snapshots_the_agreement(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], price_per_unit="450.00", stock_units=5)
    order = _order(client, cast["farmer"], product["id"], quantity_units=2).json()
    assert order["fulfilment"] == "pickup"
    assert order["quantity_units"] == 2
    assert order["price_per_unit"] == "450.00"
    assert order["total_amount"] == "900.00"
    assert order["allowed_actions"] == ["cancel", "confirm", "decline"]


def test_competing_confirmations_over_batches_only_one_wins(
    isolated_client: TestClient,
) -> None:
    """Two 2-unit orders against 3 batch units, confirmed at once: one wins, stock ≥ 0."""
    c = isolated_client
    retailer = _token(c, _register(c, "bw-race-r@example.com", ["retailer"], "R"))
    f1 = _token(c, _register(c, "bw-race-f1@example.com", ["farmer"], "F1"))
    f2 = _token(c, _register(c, "bw-race-f2@example.com", ["farmer"], "F2"))
    _shop(c, retailer)
    product = _product(c, retailer, stock_units=0)
    assert _batch(c, retailer, product["id"], units=3, expiry_date="2030-01-01").status_code == 201

    o1 = _order(c, f1, product["id"], quantity_units=2).json()
    o2 = _order(c, f2, product["id"], quantity_units=2).json()

    results: dict[str, int] = {}
    barrier = threading.Barrier(2)

    def confirm(name: str, order_id: int) -> None:
        barrier.wait(timeout=10)
        results[name] = c.post(
            f"{ORDERS}/{order_id}/confirm", headers=_auth(retailer)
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
    row = _product_row(c, retailer, product["id"])
    assert row["sellable_units"] == 1, "exactly one 2-unit order was taken from 3"
    assert row["sellable_units"] >= 0
    batch = c.get(
        f"{PRODUCTS}/{product['id']}/batches", headers=_auth(retailer)
    ).json()["items"][0]
    assert batch["units"] == 1, "stock deducted exactly once"


def test_pickup_transitions(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock_units=5)
    order = _order(client, cast["farmer"], product["id"], quantity_units=2).json()

    # Cannot collect or deliver before confirming.
    assert _act(client, cast["retailer"], order["id"], "collect").status_code == 409
    assert _act(client, cast["retailer"], order["id"], "deliver").status_code == 409

    confirmed = _act(client, cast["retailer"], order["id"], "confirm")
    assert confirmed.status_code == 200
    assert confirmed.json()["allowed_actions"] == ["cancel", "collect"]

    # A pickup order can never be delivered.
    assert _act(client, cast["retailer"], order["id"], "deliver").status_code == 409

    collected = _act(client, cast["retailer"], order["id"], "collect")
    assert collected.status_code == 200
    assert collected.json()["status"] == "collected"
    assert collected.json()["allowed_actions"] == []
    assert _act(client, cast["farmer"], order["id"], "cancel").status_code == 409


def test_delivery_transitions(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock_units=5)
    order = _order(
        client, cast["farmer"], product["id"], quantity_units=2, fulfilment="delivery"
    ).json()
    assert order["fulfilment"] == "delivery"
    assert order["delivery_status"] == "pending"
    assert "deliver" not in order["allowed_actions"], "nothing to deliver before confirming"

    confirmed = _act(client, cast["retailer"], order["id"], "confirm").json()
    assert confirmed["allowed_actions"] == ["cancel", "deliver"]

    # A delivery order can never be collected.
    assert _act(client, cast["retailer"], order["id"], "collect").status_code == 409

    delivered = _act(client, cast["retailer"], order["id"], "deliver")
    assert delivered.status_code == 201, delivered.text
    body = delivered.json()
    assert body["delivery_status"] == "delivered"
    assert body["fully_delivered"] is True
    assert body["status"] == "collected", "delivery completes the order, like pickup"
    assert body["delivered_at"] is not None
    assert body["allowed_actions"] == []

    # Idempotent.
    again = _act(client, cast["retailer"], order["id"], "deliver")
    assert again.status_code == 200
    assert again.json()["status"] == "collected"

    # The farmer sees it as fulfilled.
    seen = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["farmer"])).json()
    assert seen["status"] == "collected"
    assert seen["fully_delivered"] is True


def test_legacy_delivery_boolean_still_means_delivery(
    client: TestClient, cast: dict, shop: dict
) -> None:
    product = _product(client, cast["retailer"], stock_units=5)
    order = _order(
        client, cast["farmer"], product["id"], delivery_requested=True
    ).json()
    assert order["fulfilment"] == "delivery"
    assert order["delivery_status"] == "pending"


def test_conflicting_fulfilment_fields_rejected(
    client: TestClient, cast: dict, shop: dict
) -> None:
    product = _product(client, cast["retailer"], stock_units=5)
    r = _order(
        client,
        cast["farmer"],
        product["id"],
        fulfilment="pickup",
        delivery_requested=True,
    )
    assert r.status_code == 422


def test_cancelled_delivery_order_cannot_be_delivered(
    client: TestClient, cast: dict, shop: dict
) -> None:
    product = _product(client, cast["retailer"], stock_units=5)
    order = _order(client, cast["farmer"], product["id"], fulfilment="delivery").json()
    _act(client, cast["retailer"], order["id"], "confirm")
    _act(client, cast["retailer"], order["id"], "cancel")
    assert _act(client, cast["retailer"], order["id"], "deliver").status_code == 409
    assert _product_row(client, cast["retailer"], product["id"])["sellable_units"] == 5


def test_decline_with_reason(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock_units=5)
    order = _order(client, cast["farmer"], product["id"]).json()
    r = _act(
        client, cast["retailer"], order["id"], "decline", json={"reason": "Shop closed"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "declined"
    assert r.json()["declined_reason"] == "Shop closed"
    assert _act(client, cast["retailer"], order["id"], "confirm").status_code == 409


def test_decline_without_a_body_still_works(client: TestClient, cast: dict, shop: dict) -> None:
    """The Phase-25 call — a bare POST with no payload — keeps working."""
    product = _product(client, cast["retailer"], stock_units=5)
    order = _order(client, cast["farmer"], product["id"]).json()
    r = client.post(f"{ORDERS}/{order['id']}/decline", headers=_auth(cast["retailer"]))
    assert r.status_code == 200
    assert r.json()["declined_reason"] is None


def test_cancellation_restores_stock_under_existing_rules(
    client: TestClient, cast: dict, shop: dict
) -> None:
    product = _product(client, cast["retailer"], stock_units=5)
    order = _order(client, cast["farmer"], product["id"], quantity_units=2).json()
    _act(client, cast["retailer"], order["id"], "confirm")
    assert _product_row(client, cast["retailer"], product["id"])["stock_units"] == 3
    cancel = _act(client, cast["retailer"], order["id"], "cancel")
    assert cancel.status_code == 200
    assert cancel.json()["cancelled_by"] == "retailer"
    assert _product_row(client, cast["retailer"], product["id"])["stock_units"] == 5


# --- 4. agreed pricing and history ------------------------------------------------


def test_price_correction_changes_only_that_order(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], price_per_unit="450.00", stock_units=10)
    first = _order(client, cast["farmer"], product["id"], quantity_units=2).json()
    second = _order(client, cast["farmer2"], product["id"], quantity_units=3).json()

    r = client.post(
        f"{ORDERS}/{first['id']}/price",
        json={"price_per_unit": "500.00", "reason": "Rate updated this morning"},
        headers=_auth(cast["retailer"]),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["price_per_unit"] == "500.00"
    assert body["total_amount"] == "1000.00", "2 × 500, recomputed on the server"
    assert body["price_revision"] == 1
    assert len(body["history"]) == 1
    assert body["history"][0]["price_per_unit"] == "450.00"
    assert body["history"][0]["total_amount"] == "900.00"
    assert body["history"][0]["reason"] == "Rate updated this morning"

    # The other order and the product are untouched.
    other = client.get(f"{ORDERS}/{second['id']}", headers=_auth(cast["farmer2"])).json()
    assert other["price_per_unit"] == "450.00"
    assert other["total_amount"] == "1350.00"
    assert other["price_revision"] == 0
    assert other["history"] == []
    assert _product_row(client, cast["retailer"], product["id"])["price_per_unit"] == "450.00"


def test_quantity_correction_deduces_the_new_quantity_at_confirmation(
    client: TestClient, cast: dict, shop: dict
) -> None:
    product = _product(client, cast["retailer"], stock_units=10)
    order = _order(client, cast["farmer"], product["id"], quantity_units=5).json()
    r = client.post(
        f"{ORDERS}/{order['id']}/price",
        json={"quantity_units": 2},
        headers=_auth(cast["retailer"]),
    )
    assert r.status_code == 200, r.text
    assert r.json()["quantity_units"] == 2
    assert r.json()["total_amount"] == "2700.00"
    _act(client, cast["retailer"], order["id"], "confirm")
    assert _product_row(client, cast["retailer"], product["id"])["sellable_units"] == 8


def test_confirmed_order_cannot_be_revised(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock_units=10)
    order = _order(client, cast["farmer"], product["id"]).json()
    _act(client, cast["retailer"], order["id"], "confirm")
    r = client.post(
        f"{ORDERS}/{order['id']}/price",
        json={"price_per_unit": "1.00"},
        headers=_auth(cast["retailer"]),
    )
    assert r.status_code == 409


def test_farmer_cannot_revise_and_other_retailer_gets_404(
    client: TestClient, cast: dict, shop: dict
) -> None:
    _shop(client, cast["retailer2"], name="Other")
    product = _product(client, cast["retailer"], stock_units=10)
    order = _order(client, cast["farmer"], product["id"]).json()
    assert client.post(
        f"{ORDERS}/{order['id']}/price",
        json={"price_per_unit": "1.00"},
        headers=_auth(cast["farmer"]),
    ).status_code == 403
    assert client.post(
        f"{ORDERS}/{order['id']}/price",
        json={"price_per_unit": "1.00"},
        headers=_auth(cast["retailer2"]),
    ).status_code == 404


def test_revision_requires_a_change(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], stock_units=10)
    order = _order(client, cast["farmer"], product["id"]).json()
    assert client.post(
        f"{ORDERS}/{order['id']}/price", json={}, headers=_auth(cast["retailer"])
    ).status_code == 422


def test_farmer_sees_the_history(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], price_per_unit="450.00", stock_units=10)
    order = _order(client, cast["farmer"], product["id"], quantity_units=2).json()
    assert order["price_per_unit"] == "450.00"
    client.post(
        f"{ORDERS}/{order['id']}/price",
        json={"price_per_unit": "475.00"},
        headers=_auth(cast["retailer"]),
    )
    seen = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["farmer"])).json()
    assert len(seen["history"]) == 1
    assert seen["history"][0]["price_per_unit"] == "450.00"


# --- 5. dashboard, customers and reports -------------------------------------------


def _sales_setup(client: TestClient, cast: dict) -> tuple[dict, dict, dict, dict]:
    """One product, and one order in each of: collected, confirmed, cancelled, requested."""
    shop = client.get(f"{SHOPS}/mine", headers=_auth(cast["retailer"])).json()
    assert shop
    product = _product(client, cast["retailer"], price_per_unit="100.00", stock_units=50,
                       low_stock_threshold=5)

    done = _order(client, cast["farmer"], product["id"], quantity_units=2).json()
    _act(client, cast["retailer"], done["id"], "confirm")
    _act(client, cast["retailer"], done["id"], "collect")  # ₹200 sale

    confirmed = _order(client, cast["farmer"], product["id"], quantity_units=3).json()
    _act(client, cast["retailer"], confirmed["id"], "confirm")  # ₹300 sale

    cancelled = _order(client, cast["farmer2"], product["id"], quantity_units=4).json()
    _act(client, cast["retailer"], cancelled["id"], "confirm")
    _act(client, cast["retailer"], cancelled["id"], "cancel")  # ₹400 not a sale

    requested = _order(client, cast["farmer2"], product["id"], quantity_units=1).json()
    return product, done, confirmed, {"cancelled": cancelled, "requested": requested}


def test_dashboard_is_actionable_and_scoped(client: TestClient, cast: dict, shop: dict) -> None:
    product, done, confirmed, rest = _sales_setup(client, cast)

    d = client.get(f"{RETAILER}/dashboard", headers=_auth(cast["retailer"]))
    assert d.status_code == 200, d.text
    body = d.json()
    assert body["shop_id"] == shop["id"]
    counts = body["counts"]
    assert counts["awaiting_action"] == 1, "only the request waits on the shop"
    assert [o["id"] for o in body["awaiting_action"]] == [rest["requested"]["id"]]
    assert counts["today_orders"] == 2, "two sales confirmed today"
    assert counts["today_order_value"] == "500.00", "₹200 + ₹300 — the cancelled one excluded"
    assert counts["low_stock_count"] == 0
    assert counts["sellable_units"] == 50 - 2 - 3, "the cancelled 4 units came back"

    # Another retailer with their own shop sees nothing of this.
    _shop(client, cast["retailer2"], name="Other")
    other = client.get(f"{RETAILER}/dashboard", headers=_auth(cast["retailer2"])).json()
    assert other["counts"]["today_orders"] == 0
    assert other["counts"]["sellable_units"] == 0

    # A retailer without a shop is a 404, and a farmer is a 403.
    assert client.get(f"{RETAILER}/dashboard", headers=_auth(cast["farmer"])).status_code == 403


def test_sales_report_separates_value_and_payments(
    client: TestClient, cast: dict, shop: dict
) -> None:
    product, done, confirmed, rest = _sales_setup(client, cast)

    # Record a payment on the collected ₹200 order only.
    pay = client.post(
        f"{RETAILER}/orders/{done['id']}/payments",
        json={"amount": "200.00", "method": "cash"},
        headers=_auth(cast["retailer"]),
    )
    assert pay.status_code == 201, pay.text

    today = date.today().isoformat()
    r = client.get(
        f"{RETAILER}/reports/sales",
        params={"start": today, "end": (date.today() + timedelta(days=1)).isoformat(),
                "granularity": "day"},
        headers=_auth(cast["retailer"]),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["order_value"] == "500.00", "confirmed sales only, by confirm date"
    assert body["payments_received"] == "200.00", "separate number, not added in"
    assert body["orders"] == 2
    assert body["units"] == 5, "2 collected + 3 confirmed"
    assert body["average_order_value"] == "250.00"
    assert body["cancelled_orders"] == 1
    assert body["requested_orders"] == 1, "the open request is placed today but is not a sale"
    bucket = body["buckets"][0]
    assert bucket["order_value"] == "500.00"
    assert bucket["payments_received"] == "200.00"


def test_reports_shortcuts_month_and_year(client: TestClient, cast: dict, shop: dict) -> None:
    _sales_setup(client, cast)
    month = client.get(
        f"{RETAILER}/reports/sales",
        params={"period": "this_month", "granularity": "month"},
        headers=_auth(cast["retailer"]),
    ).json()
    assert month["order_value"] == "500.00"
    assert len(month["buckets"]) == 1
    assert month["buckets"][0]["key"] == date.today().strftime("%Y-%m")

    year = client.get(
        f"{RETAILER}/reports/sales",
        params={"period": "this_year", "granularity": "year"},
        headers=_auth(cast["retailer"]),
    ).json()
    assert year["order_value"] == "500.00"

    daily = client.get(
        f"{RETAILER}/reports/sales",
        params={"period": "this_month", "granularity": "day"},
        headers=_auth(cast["retailer"]),
    ).json()
    assert sum(Decimal(b["order_value"]) for b in daily["buckets"]) == Decimal("500.00")


def test_report_range_is_validated(client: TestClient, cast: dict, shop: dict) -> None:
    today = date.today()
    bad = client.get(
        f"{RETAILER}/reports/sales",
        params={"start": today.isoformat(), "end": today.isoformat()},
        headers=_auth(cast["retailer"]),
    )
    assert bad.status_code == 422
    too_long = client.get(
        f"{RETAILER}/reports/sales",
        params={"start": "2015-01-01", "end": today.isoformat()},
        headers=_auth(cast["retailer"]),
    )
    assert too_long.status_code == 422


def test_report_excludes_sales_confirmed_outside_the_range(
    client: TestClient, cast: dict, shop: dict
) -> None:
    _sales_setup(client, cast)
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    r = client.get(
        f"{RETAILER}/reports/sales",
        params={"start": yesterday, "end": date.today().isoformat(), "granularity": "day"},
        headers=_auth(cast["retailer"]),
    ).json()
    assert r["order_value"] == "0.00"
    # Those sales were placed *and* confirmed today, outside this yesterday-only window.
    assert r["sales_confirmed_outside_range"] == 0
    assert r["orders"] == 0


def test_customers_are_scoped_to_the_shop(client: TestClient, cast: dict, shop: dict) -> None:
    product, done, confirmed, rest = _sales_setup(client, cast)
    _shop(client, cast["retailer2"], name="Other shop")
    other_product = _product(client, cast["retailer2"], name="Other item", stock_units=5)
    other_order = _order(client, cast["farmer"], other_product["id"], quantity_units=1).json()
    assert other_order

    page = client.get(f"{RETAILER}/customers", headers=_auth(cast["retailer"]))
    assert page.status_code == 200, page.text
    body = page.json()
    by_name = {c["name"]: c for c in body["items"]}
    assert set(by_name) == {"Farmer", "Farmer2"}
    # Farmer: ₹200 collected + ₹300 confirmed.
    assert by_name["Farmer"]["sales_orders"] == 2
    assert by_name["Farmer"]["total_value"] == "500.00"
    # Farmer2: only a cancelled order → no sales, no value.
    assert by_name["Farmer2"]["sales_orders"] == 0
    assert by_name["Farmer2"]["total_value"] == "0.00"

    # The other shop's customer list has only the order at *that* shop.
    other = client.get(f"{RETAILER}/customers", headers=_auth(cast["retailer2"])).json()
    assert len(other["items"]) == 1
    assert other["items"][0]["total_value"] == "0.00", "a request is not a sale"


def test_customer_history_shows_only_this_shops_orders(
    client: TestClient, cast: dict, shop: dict
) -> None:
    product, done, confirmed, rest = _sales_setup(client, cast)
    farmer_id = done["farmer_id"]
    r = client.get(f"{RETAILER}/customers/{farmer_id}", headers=_auth(cast["retailer"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert {o["id"] for o in body["orders"]} == {done["id"], confirmed["id"]}
    assert body["summary"]["total_value"] == "500.00"

    with_requests = client.get(
        f"{RETAILER}/customers/{farmer_id}",
        params={"include_requests": "true"},
        headers=_auth(cast["retailer"]),
    ).json()
    assert len(with_requests["orders"]) >= 2

    # A farmer who never ordered here is a 404 for this shop.
    stranger = _token(client, _register(client, "rw-stranger@example.com", ["farmer"], "S"))
    sid = client.get(f"{ORDERS}", headers=_auth(stranger)).json()
    assert sid["total"] == 0
    assert client.get(
        f"{RETAILER}/customers/999999", headers=_auth(cast["retailer"])
    ).status_code == 404


def test_recorded_payments_scope_and_rules(client: TestClient, cast: dict, shop: dict) -> None:
    product = _product(client, cast["retailer"], price_per_unit="100.00", stock_units=10)
    order = _order(client, cast["farmer"], product["id"], quantity_units=2).json()

    # A request cannot take a payment.
    assert client.post(
        f"{RETAILER}/orders/{order['id']}/payments",
        json={"amount": "100.00"},
        headers=_auth(cast["retailer"]),
    ).status_code == 409

    _act(client, cast["retailer"], order["id"], "confirm")
    first = client.post(
        f"{RETAILER}/orders/{order['id']}/payments",
        json={"amount": "50.00", "method": "upi", "reference": "TXN1"},
        headers=_auth(cast["retailer"]),
    )
    assert first.status_code == 201, first.text
    second = client.post(
        f"{RETAILER}/orders/{order['id']}/payments",
        json={"amount": "150.00", "method": "cash"},
        headers=_auth(cast["retailer"]),
    )
    assert second.status_code == 201

    summary = client.get(
        f"{RETAILER}/orders/{order['id']}/payments", headers=_auth(cast["retailer"])
    ).json()
    assert summary["order_total"] == "200.00"
    assert summary["received"] == "200.00"
    assert summary["outstanding"] == "0.00"
    assert len(summary["payments"]) == 2

    # Another shop cannot touch or read this order's payments.
    _shop(client, cast["retailer2"], name="Other")
    assert client.get(
        f"{RETAILER}/orders/{order['id']}/payments", headers=_auth(cast["retailer2"])
    ).status_code == 404
    assert client.post(
        f"{RETAILER}/orders/{order['id']}/payments",
        json={"amount": "1.00"},
        headers=_auth(cast["retailer2"]),
    ).status_code == 404
