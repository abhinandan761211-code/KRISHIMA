"""Phase 7A tests: idempotent order creation, notifications, notification links.

The delivery journey is also walked end to end (farmer → buyer → transporter) so
the notification fan-out is checked against the same state machine the mobile
pilot uses.
"""

import threading
import uuid
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
LISTINGS = "/api/v1/listings"
ORDERS = "/api/v1/orders"
SHIPMENTS = "/api/v1/shipments"
NOTIFICATIONS = "/api/v1/notifications"
ACCOUNTS = "/api/v1/users/accounts"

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


def _new_listing(
    client: TestClient, token: str, kg: str = "500", price: str = "18.50", grade: str = "A"
) -> dict:
    r = client.post(
        LISTINGS,
        json={
            "crop": "onion",
            "grade": grade,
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


def _request(client: TestClient, token: str, listing_id: int, kg: str, key: str | None = None):
    body: dict = {"listing_id": listing_id, "quantity": kg, "unit": "kg"}
    if key is not None:
        body["idempotency_key"] = key
    return client.post(ORDERS, json=body, headers=_auth(token))


def _order_count(client: TestClient, token: str) -> int:
    return client.get(f"{ORDERS}/mine", headers=_auth(token)).json()["total"]


def _notifications(client: TestClient, token: str, **params) -> dict:
    r = client.get(NOTIFICATIONS, headers=_auth(token), params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _kinds(body: dict) -> list[str]:
    return [n["kind"] for n in body["items"]]


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "farmer": _token(client, _register(client, "f7@example.com", ["farmer"], "Farmer")),
        "buyer": _token(client, _register(client, "b7@example.com", ["buyer"], "Buyer")),
        "retailer": _token(client, _register(client, "r7@example.com", ["retailer"], "Retailer")),
        "transporter": _token(
            client, _register(client, "t7@example.com", ["transporter"], "Transporter")
        ),
        "transporter2": _token(
            client, _register(client, "t8@example.com", ["transporter"], "Other Transporter")
        ),
        "stranger": _token(client, _register(client, "s7@example.com", ["buyer"], "Stranger")),
    }


# --- idempotent order creation ----------------------------------------------


def test_same_key_returns_the_same_order(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"])
    key = str(uuid.uuid4())

    first = _request(client, cast["buyer"], listing["id"], "100", key=key)
    assert first.status_code == 201, first.text
    second = _request(client, cast["buyer"], listing["id"], "100", key=key)
    assert second.status_code == 200, second.text

    assert first.json()["id"] == second.json()["id"]
    assert _order_count(client, cast["buyer"]) == 1


def test_replay_after_listing_closed_still_returns_the_order(
    client: TestClient, cast: dict
) -> None:
    """A retried request must resolve to its order even if the listing changed."""
    listing = _new_listing(client, cast["farmer"])
    key = str(uuid.uuid4())
    first = _request(client, cast["buyer"], listing["id"], "100", key=key)
    assert first.status_code == 201

    client.post(f"{LISTINGS}/{listing['id']}/close", headers=_auth(cast["farmer"]))
    replay = _request(client, cast["buyer"], listing["id"], "100", key=key)
    assert replay.status_code == 200
    assert replay.json()["id"] == first.json()["id"]
    assert replay.json()["price_per_kg"] == first.json()["price_per_kg"]


def test_different_keys_create_different_orders(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"])
    a = _request(client, cast["buyer"], listing["id"], "100", key=str(uuid.uuid4()))
    b = _request(client, cast["buyer"], listing["id"], "100", key=str(uuid.uuid4()))
    assert a.status_code == b.status_code == 201
    assert a.json()["id"] != b.json()["id"]
    assert _order_count(client, cast["buyer"]) == 2


def test_key_is_scoped_per_buyer(client: TestClient, cast: dict) -> None:
    """Two buyers may pick the same key; each gets their own order."""
    listing = _new_listing(client, cast["farmer"])
    key = "shared-key-1234"
    a = _request(client, cast["buyer"], listing["id"], "100", key=key)
    b = _request(client, cast["retailer"], listing["id"], "100", key=key)
    assert a.status_code == 201 and b.status_code == 201
    assert a.json()["id"] != b.json()["id"]


def test_request_without_key_is_not_deduplicated(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"])
    assert _request(client, cast["buyer"], listing["id"], "10").status_code == 201
    assert _request(client, cast["buyer"], listing["id"], "10").status_code == 201
    assert _order_count(client, cast["buyer"]) == 2


@pytest.mark.parametrize("key", ["short", "has space here", "x" * 65, "tab\tkey-123"])
def test_invalid_keys_rejected(client: TestClient, cast: dict, key: str) -> None:
    listing = _new_listing(client, cast["farmer"])
    r = _request(client, cast["buyer"], listing["id"], "10", key=key)
    assert r.status_code == 422, r.text
    assert _order_count(client, cast["buyer"]) == 0


def test_concurrent_double_tap_creates_one_order(isolated_client: TestClient) -> None:
    """Two identical requests fired at once (double tap) must yield one order."""
    c = isolated_client
    farmer = _token(c, _register(c, "df@example.com", ["farmer"], "F"))
    buyer = _token(c, _register(c, "db@example.com", ["buyer"], "B"))
    listing = _new_listing(c, farmer)
    key = str(uuid.uuid4())

    results: list[tuple[int, int | None]] = []
    barrier = threading.Barrier(2)

    def send() -> None:
        barrier.wait(timeout=10)
        r = _request(c, buyer, listing["id"], "100", key=key)
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        results.append((r.status_code, body.get("id")))

    threads = [threading.Thread(target=send) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "idempotent request deadlocked"

    codes = sorted(code for code, _ in results)
    # Exactly one request creates the order; the other is a replay (or, if both
    # raced to insert, loses the unique constraint and is retried by the client —
    # the database guarantees a single row either way).
    assert codes.count(201) == 1, results
    assert set(codes) <= {200, 201}, results
    ids = {order_id for code, order_id in results if code in (200, 201)}
    assert len(ids) == 1, results
    assert _order_count(c, buyer) == 1


# --- order clarity fields ---------------------------------------------------


def test_order_snapshots_grade_and_reports_stock(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500", grade="B")
    order = _request(client, cast["buyer"], listing["id"], "100").json()

    assert order["grade"] == "B"
    assert order["available_kg"] == "500.000"
    assert order["listing_quantity_kg"] == "500.000"
    assert order["viewer_role"] == "buyer"
    assert order["next_action"] == "await_confirmation"
    assert order["price_per_kg"] == "18.50"

    # The farmer sees the same order from the other side.
    received = client.get(f"{ORDERS}/received", headers=_auth(cast["farmer"])).json()
    item = received["items"][0]
    assert item["grade"] == "B"
    assert item["viewer_role"] == "farmer"
    assert item["next_action"] == "confirm"


def test_next_action_follows_the_state_machine(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], kg="500")
    order = _request(client, cast["buyer"], listing["id"], "100").json()

    def buyer_view() -> dict:
        return client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()

    def farmer_view() -> dict:
        return client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["farmer"])).json()

    assert farmer_view()["next_action"] == "confirm"
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
    assert farmer_view()["next_action"] == "assign_transporter"
    assert buyer_view()["next_action"] == "await_transporter"

    tid = client.get("/api/v1/users/me", headers=_auth(cast["transporter"])).json()["id"]
    shipment = client.post(
        f"{ORDERS}/{order['id']}/shipment",
        json={"transporter_id": tid},
        headers=_auth(cast["farmer"]),
    ).json()
    assert farmer_view()["next_action"] == "track_delivery"
    assert buyer_view()["next_action"] == "track_delivery"

    mine = client.get(f"{SHIPMENTS}/mine", headers=_auth(cast["transporter"])).json()
    assert mine["items"][0]["next_action"] == "await_pickup"
    assert mine["items"][0]["viewer_role"] == "transporter"

    detail = client.get(f"{SHIPMENTS}/{shipment['id']}", headers=_auth(cast["transporter"]))
    assert detail.json()["next_status"] == "picked_up"
    assert detail.json()["grade"] == "A"

    for step in ("picked_up", "in_transit", "delivered"):
        client.patch(
            f"{SHIPMENTS}/{shipment['id']}/status",
            json={"status": step},
            headers=_auth(cast["transporter"]),
        )
    assert farmer_view()["next_action"] == "none"
    # Phase 8A: after delivery the buyer's remaining step is confirming the goods
    # arrived — separate from the transporter's delivery event.
    assert buyer_view()["next_action"] == "confirm_receipt"
    assert client.post(f"{ORDERS}/{order['id']}/receipt",
                       headers=_auth(cast["buyer"])).status_code == 201
    # Phase 10: with nothing paid on this order, the buyer's next step is the payment.
    assert buyer_view()["next_action"] == "submit_payment"
    assert farmer_view()["status"] == "completed"


def test_order_grade_is_a_snapshot(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"], grade="A")
    order = _request(client, cast["buyer"], listing["id"], "10").json()
    client.patch(f"{LISTINGS}/{listing['id']}", json={"grade": "C"}, headers=_auth(cast["farmer"]))
    again = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    assert again["grade"] == "A"


# --- notifications ----------------------------------------------------------


def test_new_request_notifies_the_farmer_once(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"])
    key = str(uuid.uuid4())
    order = _request(client, cast["buyer"], listing["id"], "100", key=key).json()
    # Retry: same order, and no second notification.
    _request(client, cast["buyer"], listing["id"], "100", key=key)

    body = _notifications(client, cast["farmer"])
    assert _kinds(body) == ["order_requested"]
    assert body["unread"] == 1
    assert body["items"][0]["order_id"] == order["id"]
    assert body["items"][0]["payload"]["crop"] == "onion"
    assert body["items"][0]["payload"]["quantity_kg"] == "100.000"

    # The buyer's own list stays empty: they placed the request.
    assert _notifications(client, cast["buyer"])["total"] == 0


def test_confirmation_and_repeat_notify_buyer_once(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"])
    order = _request(client, cast["buyer"], listing["id"], "100").json()
    for _ in range(3):
        client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))

    body = _notifications(client, cast["buyer"])
    assert _kinds(body) == ["order_confirmed"]
    assert body["items"][0]["order_id"] == order["id"]
    assert body["items"][0]["order_id"] != 0


def test_cancel_notifies_the_other_party(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"])

    farmer_cancel = _request(client, cast["buyer"], listing["id"], "10").json()
    client.post(f"{ORDERS}/{farmer_cancel['id']}/cancel", headers=_auth(cast["farmer"]))

    buyer_cancel = _request(client, cast["buyer"], listing["id"], "20").json()
    client.post(f"{ORDERS}/{buyer_cancel['id']}/cancel", headers=_auth(cast["buyer"]))

    farmer_inbox = _notifications(client, cast["farmer"])
    cancelled = [n for n in farmer_inbox["items"] if n["kind"] == "order_cancelled"]
    assert [n["order_id"] for n in cancelled] == [buyer_cancel["id"]]

    buyer_inbox = _notifications(client, cast["buyer"])
    cancelled = [n for n in buyer_inbox["items"] if n["kind"] == "order_cancelled"]
    assert [n["order_id"] for n in cancelled] == [farmer_cancel["id"]]

    # A repeated cancel is a 409 and adds nothing.
    client.post(f"{ORDERS}/{farmer_cancel['id']}/cancel", headers=_auth(cast["farmer"]))
    assert len([n for n in _notifications(client, cast["buyer"])["items"]
                if n["kind"] == "order_cancelled"]) == 1


def test_assignment_and_delivery_notifications(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"])
    order = _request(client, cast["buyer"], listing["id"], "100").json()
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
    tid = client.get("/api/v1/users/me", headers=_auth(cast["transporter"])).json()["id"]
    shipment = client.post(
        f"{ORDERS}/{order['id']}/shipment",
        json={"transporter_id": tid},
        headers=_auth(cast["farmer"]),
    )
    assert shipment.status_code == 201

    transporter_body = _notifications(client, cast["transporter"])
    assert _kinds(transporter_body) == ["shipment_assigned"]
    item = transporter_body["items"][0]
    assert item["shipment_id"] == shipment.json()["id"]
    assert item["order_id"] == order["id"]

    other = _notifications(client, cast["transporter2"])
    assert other["total"] == 0

    for step in ("picked_up", "in_transit", "delivered"):
        client.patch(
            f"{SHIPMENTS}/{shipment.json()['id']}/status",
            json={"status": step},
            headers=_auth(cast["transporter"]),
        )

    for token, last in ((cast["buyer"], "order_confirmed"), (cast["farmer"], "order_requested")):
        body = _notifications(client, token)
        kinds = _kinds(body)
        # Newest first: completion at the top (delivery completes the order, so it
        # is one event, not a separate 'delivered' status notification), then the
        # two transit steps, then each party's original first event.
        assert kinds == ["order_completed", "shipment_status", "shipment_status", last], kinds
        steps = {n["payload"].get("shipment_status") for n in body["items"]}
        assert {"picked_up", "in_transit", None} <= steps


def test_repeated_status_update_does_not_duplicate(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"])
    order = _request(client, cast["buyer"], listing["id"], "100").json()
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
    tid = client.get("/api/v1/users/me", headers=_auth(cast["transporter"])).json()["id"]
    shipment_id = client.post(
        f"{ORDERS}/{order['id']}/shipment",
        json={"transporter_id": tid},
        headers=_auth(cast["farmer"]),
    ).json()["id"]

    # First update succeeds; the repeat is a 409 and must not add a notification.
    assert client.patch(
        f"{SHIPMENTS}/{shipment_id}/status",
        json={"status": "picked_up"},
        headers=_auth(cast["transporter"]),
    ).status_code == 200
    assert client.patch(
        f"{SHIPMENTS}/{shipment_id}/status",
        json={"status": "picked_up"},
        headers=_auth(cast["transporter"]),
    ).status_code == 409

    body = _notifications(client, cast["buyer"])
    assert _kinds(body) == ["shipment_status", "order_confirmed"]


def test_cancelled_shipment_notifies_the_transporter(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"])
    order = _request(client, cast["buyer"], listing["id"], "100").json()
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
    tid = client.get("/api/v1/users/me", headers=_auth(cast["transporter"])).json()["id"]
    client.post(
        f"{ORDERS}/{order['id']}/shipment",
        json={"transporter_id": tid},
        headers=_auth(cast["farmer"]),
    )
    client.post(f"{ORDERS}/{order['id']}/cancel", headers=_auth(cast["buyer"]))

    body = _notifications(client, cast["transporter"])
    assert _kinds(body) == ["order_cancelled", "shipment_assigned"]


# --- notification access and read state -------------------------------------


def test_notifications_are_recipient_only(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"])
    _request(client, cast["buyer"], listing["id"], "100")
    notif = _notifications(client, cast["farmer"])["items"][0]

    # A stranger sees nothing and cannot read or mark it.
    assert _notifications(client, cast["stranger"])["total"] == 0
    assert client.get(f"{NOTIFICATIONS}/{notif['id']}",
                      headers=_auth(cast["stranger"])).status_code == 404
    assert client.post(f"{NOTIFICATIONS}/{notif['id']}/read",
                       headers=_auth(cast["stranger"])).status_code == 404
    # Anonymous is rejected outright.
    assert client.get(NOTIFICATIONS).status_code == 401
    # And the stranger's read-all touches nothing.
    assert client.post(f"{NOTIFICATIONS}/read-all",
                       headers=_auth(cast["stranger"])).json()["marked"] == 0
    assert _notifications(client, cast["farmer"])["unread"] == 1


def test_mark_read_and_unread_count(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"])
    for _ in range(3):
        _request(client, cast["buyer"], listing["id"], "10")

    assert client.get(f"{NOTIFICATIONS}/unread-count",
                      headers=_auth(cast["farmer"])).json()["unread"] == 3
    body = _notifications(client, cast["farmer"])
    first = body["items"][0]

    r = client.post(f"{NOTIFICATIONS}/{first['id']}/read", headers=_auth(cast["farmer"]))
    assert r.status_code == 200
    assert r.json()["read_at"] is not None
    # Idempotent: repeating keeps the same instant (compared as instants, because
    # one response may serialise it in UTC and the next in the session timezone).
    again = client.post(f"{NOTIFICATIONS}/{first['id']}/read", headers=_auth(cast["farmer"]))
    assert datetime.fromisoformat(again.json()["read_at"]) == datetime.fromisoformat(
        r.json()["read_at"]
    )
    assert client.get(f"{NOTIFICATIONS}/unread-count",
                      headers=_auth(cast["farmer"])).json()["unread"] == 2

    assert client.post(f"{NOTIFICATIONS}/read-all",
                       headers=_auth(cast["farmer"])).json()["marked"] == 2
    assert client.get(f"{NOTIFICATIONS}/unread-count",
                      headers=_auth(cast["farmer"])).json()["unread"] == 0
    assert _notifications(client, cast["farmer"], unread_only=True)["total"] == 0


# --- account directory (transporter picker) ---------------------------------


def test_transporter_directory_for_farmers(client: TestClient, cast: dict) -> None:
    r = client.get(ACCOUNTS, params={"role": "transporter"}, headers=_auth(cast["farmer"]))
    assert r.status_code == 200, r.text
    names = {a["name"] for a in r.json()}
    assert names == {"Transporter", "Other Transporter"}
    assert all(set(a) == {"id", "name"} for a in r.json())

    filtered = client.get(
        ACCOUNTS, params={"role": "transporter", "q": "other"}, headers=_auth(cast["farmer"])
    ).json()
    assert [a["name"] for a in filtered] == ["Other Transporter"]

    # Buyers (and anyone without an employer role) cannot list accounts.
    assert client.get(ACCOUNTS, params={"role": "transporter"},
                      headers=_auth(cast["buyer"])).status_code == 403
    # A farmer never sees themselves, and the role is validated.
    assert client.get(ACCOUNTS, params={"role": "farmer"},
                      headers=_auth(cast["farmer"])).status_code == 200
    assert client.get(ACCOUNTS, params={"role": "wizard"},
                      headers=_auth(cast["farmer"])).status_code == 422


# --- full journey -----------------------------------------------------------


def test_farmer_buyer_transporter_journey(client: TestClient, cast: dict) -> None:
    """The pilot flow end to end, checking each role sees what it needs."""
    listing = _new_listing(client, cast["farmer"], kg="2000", price="24.00")
    order = _request(
        client, cast["buyer"], listing["id"], "5", key=str(uuid.uuid4())
    ).json()
    assert order["grade"] == "A"

    farmer_inbox = _notifications(client, cast["farmer"])
    assert _kinds(farmer_inbox) == ["order_requested"]

    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
    assert _notifications(client, cast["buyer"])["items"][0]["kind"] == "order_confirmed"

    tid = client.get("/api/v1/users/me", headers=_auth(cast["transporter"])).json()["id"]
    shipment = client.post(
        f"{ORDERS}/{order['id']}/shipment",
        json={"transporter_id": tid},
        headers=_auth(cast["farmer"]),
    ).json()
    assigned = _notifications(client, cast["transporter"])["items"][0]
    assert assigned["kind"] == "shipment_assigned"
    assert assigned["shipment_id"] == shipment["id"]

    for step in ("picked_up", "in_transit", "delivered"):
        r = client.patch(
            f"{SHIPMENTS}/{shipment['id']}/status",
            json={"status": step},
            headers=_auth(cast["transporter"]),
        )
        assert r.status_code == 200, r.text

    final = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    assert final["status"] == "completed"
    assert final["next_action"] == "confirm_receipt"
    assert final["receipt"] is None
    receipt = client.post(f"{ORDERS}/{order['id']}/receipt", headers=_auth(cast["buyer"]))
    assert receipt.status_code == 201, receipt.text
    done = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    # Phase 10: the receipt is done; the unpaid order leaves the payment as next step.
    assert done["next_action"] == "submit_payment"
    assert done["receipt"]["buyer_id"] == receipt.json()["buyer_id"]
    assert client.get(f"{ORDERS}/{order['id']}",
                      headers=_auth(cast["stranger"])).status_code == 404


# --- stale-state regression (lock wait must re-read) ------------------------


def test_pickup_after_cancel_is_refused(client: TestClient, cast: dict) -> None:
    """A transporter holding a stale view must not revive a cancelled shipment.

    ``advance_shipment`` re-reads the row after taking the lock. Without that, a
    pickup that waited on the cancel's lock kept its cached ``assigned`` status and
    moved a cancelled shipment forward (the concurrency test caught this as two
    ``200``s).
    """
    listing = _new_listing(client, cast["farmer"])
    order = _request(client, cast["buyer"], listing["id"], "100").json()
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
    tid = client.get("/api/v1/users/me", headers=_auth(cast["transporter"])).json()["id"]
    shipment_id = client.post(
        f"{ORDERS}/{order['id']}/shipment",
        json={"transporter_id": tid},
        headers=_auth(cast["farmer"]),
    ).json()["id"]

    assert client.post(
        f"{ORDERS}/{order['id']}/cancel", headers=_auth(cast["buyer"])
    ).status_code == 200
    r = client.patch(
        f"{SHIPMENTS}/{shipment_id}/status",
        json={"status": "picked_up"},
        headers=_auth(cast["transporter"]),
    )
    assert r.status_code == 409, r.text

    detail = client.get(f"{SHIPMENTS}/{shipment_id}", headers=_auth(cast["transporter"])).json()
    assert detail["shipment"]["status"] == "cancelled"


def test_cancel_after_delivery_is_refused(client: TestClient, cast: dict) -> None:
    """The mirror case: a cancel that waited on delivery must not overwrite it."""
    listing = _new_listing(client, cast["farmer"])
    order = _request(client, cast["buyer"], listing["id"], "100").json()
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
    tid = client.get("/api/v1/users/me", headers=_auth(cast["transporter"])).json()["id"]
    shipment_id = client.post(
        f"{ORDERS}/{order['id']}/shipment",
        json={"transporter_id": tid},
        headers=_auth(cast["farmer"]),
    ).json()["id"]
    for step in ("picked_up", "in_transit", "delivered"):
        client.patch(
            f"{SHIPMENTS}/{shipment_id}/status",
            json={"status": step},
            headers=_auth(cast["transporter"]),
        )

    r = client.post(f"{ORDERS}/{order['id']}/cancel", headers=_auth(cast["buyer"]))
    assert r.status_code == 409, r.text
    final = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    assert final["status"] == "completed"
