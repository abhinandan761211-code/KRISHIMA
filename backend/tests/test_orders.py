"""Phase 3 tests: orders, stock reservation, cancellation, and delivery."""

import threading
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
LISTINGS = "/api/v1/listings"
ORDERS = "/api/v1/orders"
SHIPMENTS = "/api/v1/shipments"

PICKUP = (date.today() + timedelta(days=7)).isoformat()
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


def _new_listing(client: TestClient, token: str, kg: str = "500", price: str = "18.50") -> dict:
    r = client.post(
        LISTINGS,
        json={
            "crop": "onion",
            "grade": "A",
            "quantity": kg,
            "unit": "kg",
            "price_per_kg": price,
            "district": "Nashik",
            "pickup_date": PICKUP,
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _request(client: TestClient, token: str, listing_id: int, kg: str) -> dict:
    r = client.post(
        ORDERS,
        json={"listing_id": listing_id, "quantity": kg, "unit": "kg"},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _stock(client: TestClient, farmer_token: str, listing_id: int) -> str:
    r = client.get(f"{LISTINGS}/{listing_id}", headers=_auth(farmer_token))
    assert r.status_code == 200, r.text
    return r.json()["available_kg"]


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    """One farmer, two buyers, a transporter, and a stranger."""
    return {
        "farmer": _token(client, _register(client, "f@example.com", ["farmer"], "Farmer")),
        "farmer2": _token(client, _register(client, "f2@example.com", ["farmer"], "Farmer Two")),
        "buyer": _token(client, _register(client, "b@example.com", ["buyer"], "Buyer")),
        "buyer2": _token(client, _register(client, "b2@example.com", ["retailer"], "Retailer")),
        "transporter": _token(client, _register(client, "t@example.com", ["transporter"], "Trans")),
        "transporter2": _token(client, _register(client, "t2@example.com", ["transporter"], "Trans2")),
    }


# --- requesting -------------------------------------------------------------


def test_request_does_not_reserve_stock(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    order = _request(client, cast["buyer"], listing["id"], "300")

    assert order["status"] == "requested"
    assert order["quantity_kg"] == "300.000"
    # A request leaves available stock untouched.
    assert _stock(client, cast["farmer"], listing["id"]) == "500.000"


def test_order_snapshots_price(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500", price="18.50")
    order = _request(client, cast["buyer"], listing["id"], "300")
    assert order["price_per_kg"] == "18.50"
    assert order["total_amount"] == "5550.00"  # 300 kg * 18.50

    # Changing the listing price later must not change the order.
    client.patch(f"{LISTINGS}/{listing['id']}", json={"price_per_kg": "25.00"},
                 headers=_auth(cast["farmer"]))
    again = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"]))
    assert again.json()["price_per_kg"] == "18.50"


def test_quintal_request_is_normalised(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    r = client.post(
        ORDERS,
        json={"listing_id": listing["id"], "quantity": "2", "unit": "quintal"},
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 201, r.text
    assert r.json()["quantity_kg"] == "200.000"


def test_retailer_can_request(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    order = _request(client, cast["buyer2"], listing["id"], "10")
    assert order["status"] == "requested"


def test_farmer_cannot_request(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    r = client.post(
        ORDERS,
        json={"listing_id": listing["id"], "quantity": "10"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 403


def test_request_beyond_available_rejected(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    r = client.post(
        ORDERS,
        json={"listing_id": listing["id"], "quantity": "600"},
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 422


def test_request_on_closed_listing_rejected(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    client.post(f"{LISTINGS}/{listing['id']}/close", headers=_auth(cast["farmer"]))
    r = client.post(
        ORDERS,
        json={"listing_id": listing["id"], "quantity": "10"},
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 409


# --- confirming -------------------------------------------------------------


def test_confirm_deducts_stock(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    order = _request(client, cast["buyer"], listing["id"], "300")

    r = client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "confirmed"
    assert body["confirmed_at"] is not None
    assert [h["to_status"] for h in body["history"]] == ["requested", "confirmed"]
    assert _stock(client, cast["farmer"], listing["id"]) == "200.000"


def test_repeated_confirmation_deducts_once(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    order = _request(client, cast["buyer"], listing["id"], "300")

    for _ in range(3):
        r = client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
        assert r.status_code == 200, r.text

    assert _stock(client, cast["farmer"], listing["id"]) == "200.000"
    history = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["farmer"])).json()["history"]
    assert [h["to_status"] for h in history] == ["requested", "confirmed"]


def test_insufficient_stock_returns_409(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    first = _request(client, cast["buyer"], listing["id"], "300")
    second = _request(client, cast["buyer2"], listing["id"], "300")

    assert client.post(f"{ORDERS}/{first['id']}/confirm",
                       headers=_auth(cast["farmer"])).status_code == 200
    r = client.post(f"{ORDERS}/{second['id']}/confirm", headers=_auth(cast["farmer"]))
    assert r.status_code == 409
    assert "Insufficient stock" in r.json()["detail"]
    # The failed confirmation must not have moved any stock.
    assert _stock(client, cast["farmer"], listing["id"]) == "200.000"


def test_other_farmer_cannot_confirm(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    order = _request(client, cast["buyer"], listing["id"], "300")
    r = client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer2"]))
    assert r.status_code == 404
    assert _stock(client, cast["farmer"], listing["id"]) == "500.000"


def test_buyer_cannot_confirm(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    order = _request(client, cast["buyer"], listing["id"], "300")
    r = client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["buyer"]))
    assert r.status_code == 403


def test_confirm_after_close_rejected(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    order = _request(client, cast["buyer"], listing["id"], "300")
    client.post(f"{LISTINGS}/{listing['id']}/close", headers=_auth(cast["farmer"]))

    r = client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
    assert r.status_code == 409
    assert "closed" in r.json()["detail"].lower()


# --- listing quantity edits -------------------------------------------------


def test_quantity_edit_preserves_committed_stock(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    order = _request(client, cast["buyer"], listing["id"], "300")
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
    assert _stock(client, cast["farmer"], listing["id"]) == "200.000"

    # Grow the lot: committed 300 kg stays committed.
    r = client.patch(f"{LISTINGS}/{listing['id']}", json={"quantity": "800", "unit": "kg"},
                     headers=_auth(cast["farmer"]))
    assert r.status_code == 200, r.text
    assert r.json()["quantity_kg"] == "800.000"
    assert r.json()["available_kg"] == "500.000"  # 800 - 300 committed

    # Shrink back to exactly the committed amount: available becomes 0.
    r = client.patch(f"{LISTINGS}/{listing['id']}", json={"quantity": "300", "unit": "kg"},
                     headers=_auth(cast["farmer"]))
    assert r.status_code == 200, r.text
    assert r.json()["available_kg"] == "0.000"


def test_delivered_stock_counts_against_quantity_edits(client: TestClient, cast: dict) -> None:
    """Delivered stock still occupies the listing and blocks reductions below it.

    2000 kg listing, 500 kg confirmed and delivered, then the total is cut to 1800 kg:
    available must be 1300 kg, and totals below the delivered 500 kg must be refused.
    """
    listing = _new_listing(client, cast["farmer"], kg="2000")
    order = _request(client, cast["buyer"], listing["id"], "500")
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))

    tid = client.get("/api/v1/users/me", headers=_auth(cast["transporter"])).json()["id"]
    shipment = client.post(
        f"{ORDERS}/{order['id']}/shipment",
        json={"transporter_id": tid},
        headers=_auth(cast["farmer"]),
    ).json()
    for step in ("picked_up", "in_transit", "delivered"):
        client.patch(
            f"{SHIPMENTS}/{shipment['id']}/status",
            json={"status": step},
            headers=_auth(cast["transporter"]),
        )
    delivered = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["farmer"])).json()
    assert delivered["status"] == "completed"
    assert _stock(client, cast["farmer"], listing["id"]) == "1500.000"

    # 2000 -> 1800 leaves 1300 kg available (the delivered 500 kg stays deducted).
    r = client.patch(
        f"{LISTINGS}/{listing['id']}", json={"quantity": "1800", "unit": "kg"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 200, r.text
    assert r.json()["quantity_kg"] == "1800.000"
    assert r.json()["available_kg"] == "1300.000"

    # Below the delivered quantity is refused.
    r = client.patch(
        f"{LISTINGS}/{listing['id']}", json={"quantity": "400", "unit": "kg"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 409
    assert "500.000 kg" in r.json()["detail"]
    assert _stock(client, cast["farmer"], listing["id"]) == "1300.000"

    # Exactly the delivered amount is still allowed, leaving nothing to sell.
    r = client.patch(
        f"{LISTINGS}/{listing['id']}", json={"quantity": "500", "unit": "kg"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 200, r.text
    assert r.json()["available_kg"] == "0.000"


def test_quantity_below_committed_rejected(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    order = _request(client, cast["buyer"], listing["id"], "300")
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))

    r = client.patch(f"{LISTINGS}/{listing['id']}", json={"quantity": "200", "unit": "kg"},
                     headers=_auth(cast["farmer"]))
    assert r.status_code == 409
    assert "committed" in r.json()["detail"]
    # Unchanged.
    assert _stock(client, cast["farmer"], listing["id"]) == "200.000"


# --- cancelling -------------------------------------------------------------


def test_buyer_cancels_requested_order(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    order = _request(client, cast["buyer"], listing["id"], "300")

    r = client.post(f"{ORDERS}/{order['id']}/cancel", headers=_auth(cast["buyer"]))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelled"
    assert r.json()["cancelled_by"] == "buyer"
    assert _stock(client, cast["farmer"], listing["id"]) == "500.000"


def test_cancel_confirmed_releases_stock_once(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    order = _request(client, cast["buyer"], listing["id"], "300")
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
    assert _stock(client, cast["farmer"], listing["id"]) == "200.000"

    r = client.post(f"{ORDERS}/{order['id']}/cancel", headers=_auth(cast["farmer"]))
    assert r.status_code == 200
    assert r.json()["cancelled_by"] == "farmer"
    assert _stock(client, cast["farmer"], listing["id"]) == "500.000"

    # A second cancel must not release stock again.
    again = client.post(f"{ORDERS}/{order['id']}/cancel", headers=_auth(cast["farmer"]))
    assert again.status_code == 409
    assert _stock(client, cast["farmer"], listing["id"]) == "500.000"


def test_cannot_cancel_after_pickup(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    order = _request(client, cast["buyer"], listing["id"], "300")
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
    transporter_id = client.get("/api/v1/users/me", headers=_auth(cast["transporter"])).json()["id"]
    shipment = client.post(f"{ORDERS}/{order['id']}/shipment",
                           json={"transporter_id": transporter_id},
                           headers=_auth(cast["farmer"])).json()
    client.patch(f"{SHIPMENTS}/{shipment['id']}/status", json={"status": "picked_up"},
                 headers=_auth(cast["transporter"]))

    r = client.post(f"{ORDERS}/{order['id']}/cancel", headers=_auth(cast["buyer"]))
    assert r.status_code == 409
    assert "after pickup" in r.json()["detail"]
    # Stock stays deducted.
    assert _stock(client, cast["farmer"], listing["id"]) == "200.000"


def test_cancel_cancels_assigned_shipment(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    order = _request(client, cast["buyer"], listing["id"], "300")
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
    tid = client.get("/api/v1/users/me", headers=_auth(cast["transporter"])).json()["id"]
    shipment = client.post(f"{ORDERS}/{order['id']}/shipment", json={"transporter_id": tid},
                           headers=_auth(cast["farmer"])).json()

    r = client.post(f"{ORDERS}/{order['id']}/cancel", headers=_auth(cast["buyer"]))
    assert r.status_code == 200
    assert r.json()["shipment"]["status"] == "cancelled"
    # The transporter can no longer advance it.
    bad = client.patch(f"{SHIPMENTS}/{shipment['id']}/status", json={"status": "picked_up"},
                       headers=_auth(cast["transporter"]))
    assert bad.status_code == 409


def test_stranger_cannot_cancel(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    order = _request(client, cast["buyer"], listing["id"], "300")
    r = client.post(f"{ORDERS}/{order['id']}/cancel", headers=_auth(cast["buyer2"]))
    assert r.status_code == 404


# --- listing visibility of orders -------------------------------------------


def test_buyer_sees_own_orders_only(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    mine = _request(client, cast["buyer"], listing["id"], "100")
    _request(client, cast["buyer2"], listing["id"], "50")

    body = client.get(f"{ORDERS}/mine", headers=_auth(cast["buyer"])).json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == mine["id"]


def test_farmer_sees_received_orders_only(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    _request(client, cast["buyer"], listing["id"], "100")

    other_listing = _new_listing(client, cast["farmer2"], kg="500")
    _request(client, cast["buyer"], other_listing["id"], "70")

    body = client.get(f"{ORDERS}/received", headers=_auth(cast["farmer"])).json()
    assert body["total"] == 1
    assert body["items"][0]["listing_id"] == listing["id"]


def test_stranger_cannot_read_order(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    order = _request(client, cast["buyer"], listing["id"], "100")
    assert client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer2"])).status_code == 404


# --- delivery ---------------------------------------------------------------


def _confirmed_order_with_shipment(client: TestClient, cast: dict, kg: str = "300") -> tuple[dict, dict]:
    listing = _new_listing(client, cast["farmer"], kg="500")
    order = _request(client, cast["buyer"], listing["id"], kg)
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
    tid = client.get("/api/v1/users/me", headers=_auth(cast["transporter"])).json()["id"]
    shipment = client.post(f"{ORDERS}/{order['id']}/shipment", json={"transporter_id": tid},
                           headers=_auth(cast["farmer"]))
    assert shipment.status_code == 201, shipment.text
    return order, shipment.json()


def test_assign_transporter(client: TestClient, cast: dict) -> None:
    order, shipment = _confirmed_order_with_shipment(client, cast)
    assert shipment["status"] == "assigned"
    assert shipment["order_id"] == order["id"]


def test_assign_requires_confirmed_order(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    order = _request(client, cast["buyer"], listing["id"], "100")
    tid = client.get("/api/v1/users/me", headers=_auth(cast["transporter"])).json()["id"]
    r = client.post(f"{ORDERS}/{order['id']}/shipment", json={"transporter_id": tid},
                    headers=_auth(cast["farmer"]))
    assert r.status_code == 409


def test_assign_rejects_non_transporter(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    order = _request(client, cast["buyer"], listing["id"], "100")
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
    buyer_id = client.get("/api/v1/users/me", headers=_auth(cast["buyer"])).json()["id"]
    r = client.post(f"{ORDERS}/{order['id']}/shipment", json={"transporter_id": buyer_id},
                    headers=_auth(cast["farmer"]))
    assert r.status_code == 422


def test_one_shipment_per_order(client: TestClient, cast: dict) -> None:
    order, _ = _confirmed_order_with_shipment(client, cast)
    tid = client.get("/api/v1/users/me", headers=_auth(cast["transporter2"])).json()["id"]
    r = client.post(f"{ORDERS}/{order['id']}/shipment", json={"transporter_id": tid},
                    headers=_auth(cast["farmer"]))
    assert r.status_code == 409


def test_full_delivery_flow(client: TestClient, cast: dict) -> None:
    order, shipment = _confirmed_order_with_shipment(client, cast, kg="300")
    sid = shipment["id"]

    for step in ("picked_up", "in_transit", "delivered"):
        r = client.patch(f"{SHIPMENTS}/{sid}/status", json={"status": step},
                         headers=_auth(cast["transporter"]))
        assert r.status_code == 200, r.text
        assert r.json()["shipment"]["status"] == step

    detail = client.get(f"{SHIPMENTS}/{sid}", headers=_auth(cast["transporter"])).json()
    assert [e["to_status"] for e in detail["history"]] == [
        "assigned", "picked_up", "in_transit", "delivered"
    ]
    assert all(e["actor_role"] == "transporter" for e in detail["history"][1:])
    # The assignment itself is recorded against the farmer.
    assert detail["history"][0]["actor_role"] == "farmer"

    # Delivery completes the order, and stock stays deducted.
    order_body = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    assert order_body["status"] == "completed"
    assert order_body["completed_at"] is not None
    assert _stock(client, cast["farmer"], order_body["listing_id"]) == "200.000"


@pytest.mark.parametrize(
    ("from_state", "target"),
    [
        ("assigned", "in_transit"),
        ("assigned", "delivered"),
        ("picked_up", "delivered"),
        ("in_transit", "picked_up"),
    ],
)
def test_invalid_transitions_rejected(client: TestClient, cast: dict, from_state: str, target: str) -> None:
    _, shipment = _confirmed_order_with_shipment(client, cast)
    sid = shipment["id"]
    if from_state != "assigned":
        client.patch(f"{SHIPMENTS}/{sid}/status", json={"status": "picked_up"},
                     headers=_auth(cast["transporter"]))
    if from_state == "in_transit":
        client.patch(f"{SHIPMENTS}/{sid}/status", json={"status": "in_transit"},
                     headers=_auth(cast["transporter"]))

    r = client.patch(f"{SHIPMENTS}/{sid}/status", json={"status": target},
                     headers=_auth(cast["transporter"]))
    assert r.status_code == 409


def test_delivered_shipment_is_terminal(client: TestClient, cast: dict) -> None:
    _, shipment = _confirmed_order_with_shipment(client, cast)
    sid = shipment["id"]
    for step in ("picked_up", "in_transit", "delivered"):
        client.patch(f"{SHIPMENTS}/{sid}/status", json={"status": step},
                     headers=_auth(cast["transporter"]))
    r = client.patch(f"{SHIPMENTS}/{sid}/status", json={"status": "delivered"},
                     headers=_auth(cast["transporter"]))
    assert r.status_code == 409


def test_only_assigned_transporter_updates(client: TestClient, cast: dict) -> None:
    _, shipment = _confirmed_order_with_shipment(client, cast)
    r = client.patch(f"{SHIPMENTS}/{shipment['id']}/status", json={"status": "picked_up"},
                     headers=_auth(cast["transporter2"]))
    assert r.status_code == 404


def test_farmer_and_buyer_read_shipment_history(client: TestClient, cast: dict) -> None:
    _, shipment = _confirmed_order_with_shipment(client, cast)
    client.patch(f"{SHIPMENTS}/{shipment['id']}/status", json={"status": "picked_up"},
                 headers=_auth(cast["transporter"]))
    for token in (cast["farmer"], cast["buyer"]):
        r = client.get(f"{SHIPMENTS}/{shipment['id']}", headers=_auth(token))
        assert r.status_code == 200
        assert [e["to_status"] for e in r.json()["history"]] == ["assigned", "picked_up"]


def test_stranger_cannot_read_shipment(client: TestClient, cast: dict) -> None:
    _, shipment = _confirmed_order_with_shipment(client, cast)
    r = client.get(f"{SHIPMENTS}/{shipment['id']}", headers=_auth(cast["transporter2"]))
    assert r.status_code == 404


def test_transporter_lists_assigned_shipments(client: TestClient, cast: dict) -> None:
    _confirmed_order_with_shipment(client, cast)
    body = client.get(f"{SHIPMENTS}/mine", headers=_auth(cast["transporter"])).json()
    assert body["total"] == 1
    assert body["items"][0]["shipment"]["status"] == "assigned"


def test_cannot_cancel_completed_order(client: TestClient, cast: dict) -> None:
    order, shipment = _confirmed_order_with_shipment(client, cast)
    for step in ("picked_up", "in_transit", "delivered"):
        client.patch(f"{SHIPMENTS}/{shipment['id']}/status", json={"status": step},
                     headers=_auth(cast["transporter"]))
    r = client.post(f"{ORDERS}/{order['id']}/cancel", headers=_auth(cast["buyer"]))
    assert r.status_code == 409


# --- concurrency (real connections) -----------------------------------------


@pytest.mark.usefixtures("isolated_client")
def test_concurrent_confirmation_only_one_wins(isolated_client: TestClient) -> None:
    """500 kg available, two 300 kg requests confirmed in parallel.

    Exactly one confirmation may succeed; 200 kg must remain. Each thread issues a
    real HTTP request, so the API uses independent pooled connections and the
    ``SELECT ... FOR UPDATE`` / conditional ``UPDATE`` genuinely contend.
    """
    c = isolated_client
    farmer = _token(c, _register(c, "cf@example.com", ["farmer"], "F"))
    buyer_a = _token(c, _register(c, "cb1@example.com", ["buyer"], "B1"))
    buyer_b = _token(c, _register(c, "cb2@example.com", ["buyer"], "B2"))

    listing = _new_listing(c, farmer, kg="500")
    order_a = _request(c, buyer_a, listing["id"], "300")
    order_b = _request(c, buyer_b, listing["id"], "300")

    results: dict[str, int] = {}
    barrier = threading.Barrier(2)

    def confirm(name: str, order_id: int) -> None:
        barrier.wait(timeout=10)
        r = c.post(f"{ORDERS}/{order_id}/confirm", headers=_auth(farmer))
        results[name] = r.status_code

    threads = [
        threading.Thread(target=confirm, args=("a", order_a["id"])),
        threading.Thread(target=confirm, args=("b", order_b["id"])),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "confirmation deadlocked"

    codes = sorted(results.values())
    assert codes == [200, 409], f"expected one success and one conflict, got {results}"
    assert _stock(c, farmer, listing["id"]) == "200.000"

    # The losing order is still 'requested' and can never overdraw the listing.
    statuses = {
        c.get(f"{ORDERS}/{oid}", headers=_auth(farmer)).json()["status"]
        for oid in (order_a["id"], order_b["id"])
    }
    assert statuses == {"confirmed", "requested"}


def test_concurrent_cancel_and_pickup(isolated_client: TestClient) -> None:
    """Cancellation racing pickup: one wins, and stock is never double-released."""
    c = isolated_client
    farmer = _token(c, _register(c, "rf@example.com", ["farmer"], "F"))
    buyer = _token(c, _register(c, "rb@example.com", ["buyer"], "B"))
    transporter = _token(c, _register(c, "rt@example.com", ["transporter"], "T"))

    listing = _new_listing(c, farmer, kg="500")
    order = _request(c, buyer, listing["id"], "300")
    c.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(farmer))
    tid = c.get("/api/v1/users/me", headers=_auth(transporter)).json()["id"]
    shipment = c.post(f"{ORDERS}/{order['id']}/shipment", json={"transporter_id": tid},
                      headers=_auth(farmer)).json()

    results: dict[str, int] = {}
    barrier = threading.Barrier(2)

    def cancel() -> None:
        barrier.wait(timeout=10)
        results["cancel"] = c.post(f"{ORDERS}/{order['id']}/cancel",
                                   headers=_auth(buyer)).status_code

    def pickup() -> None:
        barrier.wait(timeout=10)
        results["pickup"] = c.patch(f"{SHIPMENTS}/{shipment['id']}/status",
                                    json={"status": "picked_up"},
                                    headers=_auth(transporter)).status_code

    threads = [threading.Thread(target=cancel), threading.Thread(target=pickup)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "cancel/pickup deadlocked"

    final_order = c.get(f"{ORDERS}/{order['id']}", headers=_auth(farmer)).json()
    final_shipment = c.get(f"{SHIPMENTS}/{shipment['id']}", headers=_auth(farmer)).json()
    stock = _stock(c, farmer, listing["id"])

    if final_order["status"] == "cancelled":
        # Cancel won: stock released once, shipment cancelled, pickup refused.
        assert results["cancel"] == 200
        assert results["pickup"] == 409
        assert final_shipment["shipment"]["status"] == "cancelled"
        assert stock == "500.000"
    else:
        # Pickup won: stock stays deducted, cancellation refused.
        assert results["pickup"] == 200
        assert results["cancel"] == 409
        assert final_shipment["shipment"]["status"] == "picked_up"
        assert stock == "200.000"
        assert final_order["status"] == "confirmed"


def test_stock_never_goes_negative_under_load(isolated_client: TestClient) -> None:
    """Five concurrent confirmations against a 500 kg lot must not oversell."""
    c = isolated_client
    farmer = _token(c, _register(c, "lf@example.com", ["farmer"], "F"))
    listing = _new_listing(c, farmer, kg="500")

    orders = []
    for i in range(5):
        buyer = _token(c, _register(c, f"lb{i}@example.com", ["buyer"], f"B{i}"))
        orders.append(_request(c, buyer, listing["id"], "200"))

    results: dict[int, int] = {}
    barrier = threading.Barrier(len(orders))

    def confirm(order_id: int) -> None:
        barrier.wait(timeout=15)
        results[order_id] = c.post(f"{ORDERS}/{order_id}/confirm",
                                   headers=_auth(farmer)).status_code

    threads = [threading.Thread(target=confirm, args=(o["id"],)) for o in orders]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=40)
        assert not t.is_alive(), "confirmation deadlocked"

    confirmed = [code for code in results.values() if code == 200]
    assert len(confirmed) == 2, f"expected exactly 2 confirmations to fit 500 kg, got {results}"
    assert _stock(c, farmer, listing["id"]) == "100.000"
