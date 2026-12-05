"""Phase 8A tests: pickup details, buyer receipt, and order issues.

Every journey is walked with real HTTP calls against the disposable test database, so
the access rules, the state machine and the notification fan-out are checked together.
The double-tap and cross-connection tests use ``isolated_client`` so requests really
commit and contend on the unique constraints, rather than sharing one rolled-back
transaction.
"""

import threading
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
LISTINGS = "/api/v1/listings"
ORDERS = "/api/v1/orders"
SHIPMENTS = "/api/v1/shipments"
NOTIFICATIONS = "/api/v1/notifications"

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


def _new_listing(client: TestClient, token: str, kg: str = "500") -> dict:
    r = client.post(
        LISTINGS,
        json={
            "crop": "onion",
            "grade": "A",
            "quantity": kg,
            "unit": "kg",
            "price_per_kg": "18.50",
            "district": "Nashik",
            "pickup_date": PICKUP,
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _request(client: TestClient, token: str, listing_id: int, kg: str = "100") -> dict:
    r = client.post(
        ORDERS,
        json={"listing_id": listing_id, "quantity": kg, "unit": "kg"},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _confirmed_order_with_shipment(client: TestClient, cast: dict) -> tuple[dict, dict]:
    """A confirmed order with an assigned shipment, ready for pickup details."""
    listing = _new_listing(client, cast["farmer"])
    order = _request(client, cast["buyer"], listing["id"])
    assert client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"])).status_code == 200
    tid = client.get("/api/v1/users/me", headers=_auth(cast["transporter"])).json()["id"]
    shipment = client.post(
        f"{ORDERS}/{order['id']}/shipment",
        json={"transporter_id": tid},
        headers=_auth(cast["farmer"]),
    )
    assert shipment.status_code == 201, shipment.text
    return order, shipment.json()


def _deliver(client: TestClient, cast: dict, shipment_id: int) -> None:
    for step in ("picked_up", "in_transit", "delivered"):
        r = client.patch(
            f"{SHIPMENTS}/{shipment_id}/status",
            json={"status": step},
            headers=_auth(cast["transporter"]),
        )
        assert r.status_code == 200, r.text


def _window(hours_from_now: int = 24) -> tuple[str, str]:
    start = datetime.now(UTC) + timedelta(hours=hours_from_now)
    end = start + timedelta(hours=3)
    return start.isoformat(), end.isoformat()


def _pickup_payload(**overrides) -> dict:
    start, end = _window()
    payload = {
        "pickup_from": start,
        "pickup_to": end,
        "address": "Gate 2, Bhosari mandi, Nashik",
        "contact_note": "Call on arrival",
    }
    payload.update(overrides)
    return payload


def _notifications(client: TestClient, token: str) -> dict:
    r = client.get(NOTIFICATIONS, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _kinds(client: TestClient, token: str) -> list[str]:
    return [n["kind"] for n in _notifications(client, token)["items"]]


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "farmer": _token(client, _register(client, "f8@example.com", ["farmer"], "Farmer")),
        "farmer2": _token(client, _register(client, "f9@example.com", ["farmer"], "Other Farmer")),
        "buyer": _token(client, _register(client, "b8@example.com", ["buyer"], "Buyer")),
        "buyer2": _token(client, _register(client, "b9@example.com", ["buyer"], "Other Buyer")),
        "transporter": _token(
            client, _register(client, "t9@example.com", ["transporter"], "Transporter")
        ),
        "transporter2": _token(
            client, _register(client, "t10@example.com", ["transporter"], "Other Transporter")
        ),
    }


# --- pickup details ---------------------------------------------------------


def test_farmer_sets_pickup_details_and_transporter_reads_them(
    client: TestClient, cast: dict
) -> None:
    order, shipment = _confirmed_order_with_shipment(client, cast)
    payload = _pickup_payload()

    r = client.put(f"{ORDERS}/{order['id']}/pickup-details", json=payload, headers=_auth(cast["farmer"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["order_id"] == order["id"]
    assert body["address"] == payload["address"]
    assert body["contact_note"] == payload["contact_note"]

    # The assigned transporter sees the full details, on the shipment view too.
    t = client.get(f"{ORDERS}/{order['id']}/pickup-details", headers=_auth(cast["transporter"]))
    assert t.status_code == 200, t.text
    assert t.json()["address"] == payload["address"]
    detail = client.get(f"{SHIPMENTS}/{shipment['id']}", headers=_auth(cast["transporter"])).json()
    assert detail["pickup_details"]["address"] == payload["address"]
    assert detail["pickup_details"]["contact_note"] == "Call on arrival"

    # The buyer sees the scheduled window as well.
    b = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    assert b["pickup_details"]["pickup_from"] == body["pickup_from"]


def test_pickup_details_are_editable_until_pickup(client: TestClient, cast: dict) -> None:
    order, shipment = _confirmed_order_with_shipment(client, cast)
    first = _pickup_payload()
    assert client.put(
        f"{ORDERS}/{order['id']}/pickup-details", json=first, headers=_auth(cast["farmer"])
    ).status_code == 200

    second = _pickup_payload(address="New gate, behind the sugar mill", contact_note=None)
    r = client.put(f"{ORDERS}/{order['id']}/pickup-details", json=second, headers=_auth(cast["farmer"]))
    assert r.status_code == 200, r.text
    assert r.json()["address"] == "New gate, behind the sugar mill"
    assert r.json()["contact_note"] is None

    # Picked up: the arrangement is frozen.
    client.patch(
        f"{SHIPMENTS}/{shipment['id']}/status", json={"status": "picked_up"}, headers=_auth(cast["transporter"])
    )
    late = client.put(
        f"{ORDERS}/{order['id']}/pickup-details", json=_pickup_payload(), headers=_auth(cast["farmer"])
    )
    assert late.status_code == 409, late.text


def test_pickup_details_access_is_order_level(client: TestClient, cast: dict) -> None:
    order, _ = _confirmed_order_with_shipment(client, cast)
    payload = _pickup_payload()

    # Another farmer cannot set them (404, not 403: the order is not theirs).
    assert client.put(
        f"{ORDERS}/{order['id']}/pickup-details", json=payload, headers=_auth(cast["farmer2"])
    ).status_code == 404
    # The buyer cannot set them.
    assert client.put(
        f"{ORDERS}/{order['id']}/pickup-details", json=payload, headers=_auth(cast["buyer"])
    ).status_code == 403
    # The transporter cannot set them.
    assert client.put(
        f"{ORDERS}/{order['id']}/pickup-details", json=payload, headers=_auth(cast["transporter"])
    ).status_code == 403

    client.put(f"{ORDERS}/{order['id']}/pickup-details", json=payload, headers=_auth(cast["farmer"]))
    # Another buyer, and a transporter who is not assigned, get 404 on read.
    assert client.get(
        f"{ORDERS}/{order['id']}/pickup-details", headers=_auth(cast["buyer2"])
    ).status_code == 404
    assert client.get(
        f"{ORDERS}/{order['id']}/pickup-details", headers=_auth(cast["transporter2"])
    ).status_code == 404


@pytest.mark.parametrize(
    "overrides",
    [
        {"address": "ab"},
        {"pickup_to": None},
        {"pickup_from": "2030-01-01T10:00:00+00:00", "pickup_to": "2030-01-01T09:00:00+00:00"},
    ],
)
def test_pickup_details_validation(client: TestClient, cast: dict, overrides: dict) -> None:
    order, _ = _confirmed_order_with_shipment(client, cast)
    payload = _pickup_payload(**overrides)
    if payload.get("pickup_to") is None:
        payload.pop("pickup_to")
    r = client.put(f"{ORDERS}/{order['id']}/pickup-details", json=payload, headers=_auth(cast["farmer"]))
    assert r.status_code == 422, r.text


def test_pickup_details_notify_the_transporter_and_buyer(client: TestClient, cast: dict) -> None:
    order, _ = _confirmed_order_with_shipment(client, cast)
    client.put(f"{ORDERS}/{order['id']}/pickup-details", json=_pickup_payload(), headers=_auth(cast["farmer"]))

    assert "pickup_details" in _kinds(client, cast["transporter"])
    assert "pickup_details" in _kinds(client, cast["buyer"])

    # An edit notifies again (a distinct event), not swallowed by the duplicate check.
    client.put(
        f"{ORDERS}/{order['id']}/pickup-details",
        json=_pickup_payload(address="Moved to the cold store"),
        headers=_auth(cast["farmer"]),
    )
    pickup_notes = [n for n in _notifications(client, cast["transporter"])["items"]
                    if n["kind"] == "pickup_details"]
    assert len(pickup_notes) == 2
    assert pickup_notes[0]["payload"]["pickup_changed"] is True


# --- buyer receipt ----------------------------------------------------------


def test_buyer_confirms_receipt_after_delivery(client: TestClient, cast: dict) -> None:
    order, shipment = _confirmed_order_with_shipment(client, cast)
    _deliver(client, cast, shipment["id"])

    before = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    assert before["receipt"] is None
    assert before["next_action"] == "confirm_receipt"

    r = client.post(f"{ORDERS}/{order['id']}/receipt", headers=_auth(cast["buyer"]))
    assert r.status_code == 201, r.text
    receipt = r.json()
    assert receipt["order_id"] == order["id"]
    assert receipt["confirmed_at"]

    after = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    # Phase 10: with delivery done and the receipt given, the buyer's remaining step is
    # recording the payment (the payment is unpaid on this order).
    assert after["next_action"] == "submit_payment"
    assert after["receipt"]["order_id"] == order["id"]

    # The transporter's delivery event and the buyer's receipt stay separate.
    detail = client.get(f"{SHIPMENTS}/{shipment['id']}", headers=_auth(cast["transporter"])).json()
    events = [e["to_status"] for e in detail["history"]]
    assert events[-1] == "delivered"
    assert detail["receipt_confirmed_at"] is not None


def test_repeated_receipt_taps_create_one_receipt(client: TestClient, cast: dict) -> None:
    order, shipment = _confirmed_order_with_shipment(client, cast)
    _deliver(client, cast, shipment["id"])

    first = client.post(f"{ORDERS}/{order['id']}/receipt", headers=_auth(cast["buyer"]))
    assert first.status_code == 201
    for _ in range(3):
        again = client.post(f"{ORDERS}/{order['id']}/receipt", headers=_auth(cast["buyer"]))
        assert again.status_code == 200, again.text
        assert again.json()["confirmed_at"] == first.json()["confirmed_at"]

    # One row, and one notification to the farmer.
    assert len([n for n in _notifications(client, cast["farmer"])["items"]
                if n["kind"] == "receipt_confirmed"]) == 1


def test_receipt_requires_delivery(client: TestClient, cast: dict) -> None:
    order, _ = _confirmed_order_with_shipment(client, cast)
    r = client.post(f"{ORDERS}/{order['id']}/receipt", headers=_auth(cast["buyer"]))
    assert r.status_code == 409, r.text


def test_receipt_is_buyer_only_and_order_scoped(client: TestClient, cast: dict) -> None:
    order, shipment = _confirmed_order_with_shipment(client, cast)
    _deliver(client, cast, shipment["id"])

    # Farmer and transporter cannot confirm on the buyer's behalf.
    assert client.post(f"{ORDERS}/{order['id']}/receipt", headers=_auth(cast["farmer"])).status_code == 403
    assert client.post(
        f"{ORDERS}/{order['id']}/receipt", headers=_auth(cast["transporter"])
    ).status_code == 403
    # A different buyer sees nothing of this order.
    assert client.post(f"{ORDERS}/{order['id']}/receipt", headers=_auth(cast["buyer2"])).status_code == 404
    assert client.get(f"{ORDERS}/{order['id']}/receipt", headers=_auth(cast["buyer2"])).status_code == 404


def test_concurrent_receipt_taps_create_one_receipt(isolated_client: TestClient) -> None:
    """Two taps on two connections must still produce a single receipt."""
    c = isolated_client
    farmer = _token(c, _register(c, "rf@example.com", ["farmer"], "F"))
    buyer = _token(c, _register(c, "rb@example.com", ["buyer"], "B"))
    transporter = _token(c, _register(c, "rt@example.com", ["transporter"], "T"))
    cast = {"farmer": farmer, "buyer": buyer, "transporter": transporter}

    order, shipment = _confirmed_order_with_shipment(c, cast)
    _deliver(c, cast, shipment["id"])

    results: list[tuple[int, str | None]] = []
    barrier = threading.Barrier(2)

    def tap() -> None:
        barrier.wait(timeout=10)
        r = c.post(f"{ORDERS}/{order['id']}/receipt", headers=_auth(buyer))
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        results.append((r.status_code, body.get("confirmed_at")))

    threads = [threading.Thread(target=tap) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "receipt confirmation deadlocked"

    codes = sorted(code for code, _ in results)
    assert codes.count(201) == 1, results
    assert set(codes) <= {200, 201}, results
    # Both callers see the same receipt instant — there is only one row.
    instants = {stamp for _, stamp in results}
    assert len(instants) == 1, results


# --- order issues -----------------------------------------------------------


def _order_in_delivery(client: TestClient, cast: dict) -> tuple[dict, dict]:
    order, shipment = _confirmed_order_with_shipment(client, cast)
    return order, shipment


def test_buyer_reports_short_quantity_farmer_responds_buyer_closes(
    client: TestClient, cast: dict
) -> None:
    order, _ = _order_in_delivery(client, cast)

    r = client.post(
        f"{ORDERS}/{order['id']}/issues",
        json={
            "category": "short_quantity",
            "description": "Only 90 kg arrived, 10 kg short.",
            "quantity_short_kg": "10",
        },
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 201, r.text
    issue = r.json()
    assert issue["status"] == "open"
    assert issue["quantity_short_kg"] == "10.000"
    assert issue["category"] == "short_quantity"

    # The farmer is notified and can respond once.
    farmer_kinds = _kinds(client, cast["farmer"])
    assert "issue_reported" in farmer_kinds
    note = next(n for n in _notifications(client, cast["farmer"])["items"]
                if n["kind"] == "issue_reported")
    assert note["payload"]["issue_id"] == issue["id"]

    resp = client.post(
        f"/api/v1/issues/{issue['id']}/respond",
        json={"response": "Sorry — I will deliver the missing 10 kg tomorrow."},
        headers=_auth(cast["farmer"]),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "responded"
    assert resp.json()["response"].startswith("Sorry")
    assert "issue_responded" in _kinds(client, cast["buyer"])

    # The response shows on the order for the buyer.
    detail = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    assert detail["issues"][0]["response"].startswith("Sorry")

    closed = client.post(f"/api/v1/issues/{issue['id']}/close", headers=_auth(cast["buyer"]))
    assert closed.status_code == 200, closed.text
    assert closed.json()["status"] == "closed"
    assert "issue_closed" in _kinds(client, cast["farmer"])

    # Closing is idempotent.
    again = client.post(f"/api/v1/issues/{issue['id']}/close", headers=_auth(cast["buyer"]))
    assert again.status_code == 200
    assert again.json()["closed_at"] == closed.json()["closed_at"]


def test_issue_categories_and_validation(client: TestClient, cast: dict) -> None:
    order, _ = _order_in_delivery(client, cast)

    # A shortfall needs a short-quantity category.
    r = client.post(
        f"{ORDERS}/{order['id']}/issues",
        json={"category": "quality", "description": "Rotten onions", "quantity_short_kg": "5"},
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 422, r.text

    # A short-quantity report without a shortfall is rejected.
    r = client.post(
        f"{ORDERS}/{order['id']}/issues",
        json={"category": "short_quantity", "description": "Too little arrived"},
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 422, r.text

    # The shortfall must be less than the ordered quantity (100 kg here).
    r = client.post(
        f"{ORDERS}/{order['id']}/issues",
        json={
            "category": "short_quantity",
            "description": "Nothing arrived at all",
            "quantity_short_kg": "100",
        },
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 422, r.text

    # An unknown category is a schema error.
    r = client.post(
        f"{ORDERS}/{order['id']}/issues",
        json={"category": "pest", "description": "Something else"},
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 422, r.text

    # Delay and quality are valid without a shortfall.
    for category in ("delay", "quality", "other"):
        ok = client.post(
            f"{ORDERS}/{order['id']}/issues",
            json={"category": category, "description": f"A {category} problem here"},
            headers=_auth(cast["buyer"]),
        )
        assert ok.status_code in (201, 409), ok.text
        if ok.status_code == 201:
            client.post(f"/api/v1/issues/{ok.json()['id']}/close", headers=_auth(cast["buyer"]))


def test_only_one_live_issue_per_order(client: TestClient, cast: dict) -> None:
    order, _ = _order_in_delivery(client, cast)
    body = {"category": "quality", "description": "Some bags were damp"}

    first = client.post(f"{ORDERS}/{order['id']}/issues", json=body, headers=_auth(cast["buyer"]))
    assert first.status_code == 201

    # An identical retry resolves to the same issue (harmless double tap).
    same = client.post(f"{ORDERS}/{order['id']}/issues", json=body, headers=_auth(cast["buyer"]))
    assert same.status_code == 200
    assert same.json()["id"] == first.json()["id"]

    # A different issue while one is live is a 409 naming the open issue.
    other = client.post(
        f"{ORDERS}/{order['id']}/issues",
        json={"category": "delay", "description": "Also it arrived a day late"},
        headers=_auth(cast["buyer"]),
    )
    assert other.status_code == 409, other.text
    assert str(first.json()["id"]) in other.json()["detail"]

    # After closing, a follow-up issue is allowed.
    client.post(f"/api/v1/issues/{first.json()['id']}/close", headers=_auth(cast["buyer"]))
    follow = client.post(
        f"{ORDERS}/{order['id']}/issues",
        json={"category": "delay", "description": "Follow-up about the delay"},
        headers=_auth(cast["buyer"]),
    )
    assert follow.status_code == 201, follow.text


def test_issue_access_is_order_level(client: TestClient, cast: dict) -> None:
    order, _ = _order_in_delivery(client, cast)
    issue = client.post(
        f"{ORDERS}/{order['id']}/issues",
        json={"category": "quality", "description": "Bags were damp"},
        headers=_auth(cast["buyer"]),
    ).json()

    # A different buyer cannot report, read, respond or close.
    assert client.post(
        f"{ORDERS}/{order['id']}/issues",
        json={"category": "delay", "description": "Not my order at all"},
        headers=_auth(cast["buyer2"]),
    ).status_code == 404
    assert client.get(f"/api/v1/issues/{issue['id']}", headers=_auth(cast["buyer2"])).status_code == 404
    assert client.post(f"/api/v1/issues/{issue['id']}/close", headers=_auth(cast["buyer2"])).status_code == 404

    # A different farmer cannot respond; the buyer cannot respond to their own issue.
    assert client.post(
        f"/api/v1/issues/{issue['id']}/respond",
        json={"response": "Not mine"},
        headers=_auth(cast["farmer2"]),
    ).status_code == 404
    assert client.post(
        f"/api/v1/issues/{issue['id']}/respond",
        json={"response": "Trying to answer myself"},
        headers=_auth(cast["buyer"]),
    ).status_code == 403

    # The farmer cannot close the buyer's issue.
    assert client.post(f"/api/v1/issues/{issue['id']}/close", headers=_auth(cast["farmer"])).status_code == 404

    # A transporter never sees the issue thread.
    assert client.get(f"{ORDERS}/{order['id']}/issues", headers=_auth(cast["transporter"])).status_code == 404


def test_issue_only_for_confirmed_or_completed_orders(client: TestClient, cast: dict) -> None:
    listing = _new_listing(client, cast["farmer"])
    order = _request(client, cast["buyer"], listing["id"])  # still 'requested'

    r = client.post(
        f"{ORDERS}/{order['id']}/issues",
        json={"category": "delay", "description": "Where is my produce?"},
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 409, r.text


def test_respond_requires_open_issue_and_is_idempotent(client: TestClient, cast: dict) -> None:
    order, _ = _order_in_delivery(client, cast)
    issue = client.post(
        f"{ORDERS}/{order['id']}/issues",
        json={"category": "quality", "description": "Bags were damp"},
        headers=_auth(cast["buyer"]),
    ).json()

    first = client.post(
        f"/api/v1/issues/{issue['id']}/respond",
        json={"response": "We will replace them."},
        headers=_auth(cast["farmer"]),
    )
    assert first.status_code == 200
    # Re-sending the same text is idempotent; different text is a conflict.
    same = client.post(
        f"/api/v1/issues/{issue['id']}/respond",
        json={"response": "We will replace them."},
        headers=_auth(cast["farmer"]),
    )
    assert same.status_code == 200
    assert same.json()["responded_at"] == first.json()["responded_at"]

    different = client.post(
        f"/api/v1/issues/{issue['id']}/respond",
        json={"response": "Actually, no."},
        headers=_auth(cast["farmer"]),
    )
    assert different.status_code == 409


def test_issue_counts_appear_on_the_order_list(client: TestClient, cast: dict) -> None:
    order, _ = _order_in_delivery(client, cast)
    client.post(
        f"{ORDERS}/{order['id']}/issues",
        json={"category": "delay", "description": "Running a day late"},
        headers=_auth(cast["buyer"]),
    )

    page = client.get(f"{ORDERS}/mine", headers=_auth(cast["buyer"])).json()
    assert page["issue_counts"][str(order["id"])] == 1
    farmer_page = client.get(f"{ORDERS}/received", headers=_auth(cast["farmer"])).json()
    assert farmer_page["issue_counts"][str(order["id"])] == 1


# --- the two journeys the brief asks for ------------------------------------


def test_journey_pickup_then_delivery_then_receipt(client: TestClient, cast: dict) -> None:
    order, shipment = _confirmed_order_with_shipment(client, cast)

    # 1. Farmer sets the pickup details.
    set_details = client.put(
        f"{ORDERS}/{order['id']}/pickup-details", json=_pickup_payload(), headers=_auth(cast["farmer"])
    )
    assert set_details.status_code == 200

    # 2. The assigned transporter sees them.
    seen = client.get(f"{ORDERS}/{order['id']}/pickup-details", headers=_auth(cast["transporter"]))
    assert seen.status_code == 200 and seen.json()["address"]

    # 3. The transporter delivers.
    _deliver(client, cast, shipment["id"])

    # 4. The buyer confirms receipt.
    receipt = client.post(f"{ORDERS}/{order['id']}/receipt", headers=_auth(cast["buyer"]))
    assert receipt.status_code == 201

    final = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    assert final["status"] == "completed"
    # Phase 10: nothing was paid on this order, so the buyer's next step is the payment.
    assert final["next_action"] == "submit_payment"
    assert final["receipt"]["order_id"] == order["id"]
    assert final["pickup_details"]["address"]


def test_journey_short_quantity_report_and_close(client: TestClient, cast: dict) -> None:
    order, _ = _order_in_delivery(client, cast)

    issue = client.post(
        f"{ORDERS}/{order['id']}/issues",
        json={
            "category": "short_quantity",
            "description": "Only 85 kg arrived instead of 100 kg.",
            "quantity_short_kg": "15",
        },
        headers=_auth(cast["buyer"]),
    ).json()

    # The farmer receives a notification and responds.
    assert "issue_reported" in _kinds(client, cast["farmer"])
    assert client.post(
        f"/api/v1/issues/{issue['id']}/respond",
        json={"response": "I will send the missing 15 kg with the next truck."},
        headers=_auth(cast["farmer"]),
    ).status_code == 200

    # The buyer sees the response and closes the issue.
    detail = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    assert detail["issues"][0]["status"] == "responded"
    assert client.post(f"/api/v1/issues/{issue['id']}/close",
                       headers=_auth(cast["buyer"])).status_code == 200
    assert client.get(f"/api/v1/issues/{issue['id']}",
                      headers=_auth(cast["farmer"])).json()["status"] == "closed"


def test_unrelated_order_ids_are_never_confirmed(client: TestClient, cast: dict) -> None:
    """Every new endpoint answers 404 for an order id that does not exist."""
    missing = 999_999
    for method, path, payload in [
        ("put", f"{ORDERS}/{missing}/pickup-details", _pickup_payload()),
        ("get", f"{ORDERS}/{missing}/pickup-details", None),
        ("post", f"{ORDERS}/{missing}/receipt", None),
        ("get", f"{ORDERS}/{missing}/receipt", None),
        ("get", f"{ORDERS}/{missing}/issues", None),
        ("post", f"{ORDERS}/{missing}/issues", {"category": "delay", "description": "no order"}),
    ]:
        kwargs = {"headers": _auth(cast["farmer"])}
        if payload is not None:
            kwargs["json"] = payload
        r = getattr(client, method)(path, **kwargs)
        assert r.status_code == 404, (method, path, r.status_code, r.text)
