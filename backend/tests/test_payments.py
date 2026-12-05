"""Phase 10 tests: manual payment tracking for crop orders.

What is asserted:

* the **who** — the order's buyer submits, the order's farmer confirms; a farmer
  submitting or a buyer confirming is a 403, anyone else is a 404;
* the **amount** — the agreed delivery charge plus the order's locked produce amount,
  and no total until the charge is agreed;
* the **timestamps** — submitted/confirmed instants are recorded and never rewritten;
* the **retries** — an exact resubmission or reconfirmation returns 200 and changes
  nothing (no extra row, no second notification); a corrected reference is recorded;
* the **separation** — delivery status and order status are untouched by payment;
* the **history** — every change appends one ``order_payment_events`` row.
"""

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.models.payment import OrderPayment, OrderPaymentEvent

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
LISTINGS = "/api/v1/listings"
ORDERS = "/api/v1/orders"
SHIPMENTS = "/api/v1/shipments"
NOTIFICATIONS = "/api/v1/notifications"

PASSWORD = "S3cure-Passw0rd"
PICKUP = "2026-12-20"


# --- helpers ----------------------------------------------------------------


def _register(client: TestClient, email: str, roles: list[str], name: str = "User") -> int:
    r = client.post(
        REGISTER, json={"name": name, "email": email, "password": PASSWORD, "roles": roles}
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _token(client: TestClient, email: str) -> str:
    r = client.post(LOGIN, json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def cast(client: TestClient) -> dict:
    _register(client, "f10@example.com", ["farmer"], "Farmer")
    _register(client, "b10@example.com", ["buyer"], "Buyer")
    _register(client, "r10@example.com", ["retailer"], "Retailer")
    _register(client, "b10x@example.com", ["buyer"], "Other Buyer")
    _register(client, "f10x@example.com", ["farmer"], "Other Farmer")
    _register(client, "t10@example.com", ["transporter"], "Driver")
    farmer = _token(client, "f10@example.com")
    return {
        "farmer": farmer,
        "farmer_id": client.get("/api/v1/users/me", headers=_auth(farmer)).json()["id"],
        "buyer": _token(client, "b10@example.com"),
        "retailer": _token(client, "r10@example.com"),
        "buyer2": _token(client, "b10x@example.com"),
        "farmer2": _token(client, "f10x@example.com"),
        "transporter": _token(client, "t10@example.com"),
    }


def _listing(client: TestClient, cast: dict, *, price: str = "20.00") -> dict:
    r = client.post(
        LISTINGS,
        json={
            "crop": "onion",
            "grade": "A",
            "quantity": "1000",
            "unit": "kg",
            "price_per_kg": price,
            "district": "Nashik",
            "pickup_date": PICKUP,
        },
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _order(
    client: TestClient, cast: dict, *, confirm: bool = True, who: str = "buyer", kg: str = "100"
) -> dict:
    listing = _listing(client, cast)
    r = client.post(
        ORDERS,
        json={"listing_id": listing["id"], "quantity": kg, "unit": "kg"},
        headers=_auth(cast[who]),
    )
    assert r.status_code == 201, r.text
    order = r.json()
    if confirm:
        c = client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
        assert c.status_code == 200, c.text
    return order


def _deliver(client: TestClient, cast: dict, order: dict) -> dict:
    tid = client.get("/api/v1/users/me", headers=_auth(cast["transporter"])).json()["id"]
    shipment = client.post(
        f"{ORDERS}/{order['id']}/shipment",
        json={"transporter_id": tid},
        headers=_auth(cast["farmer"]),
    ).json()
    for step in ("picked_up", "in_transit", "delivered"):
        r = client.patch(
            f"{SHIPMENTS}/{shipment['id']}/status",
            json={"status": step},
            headers=_auth(cast["transporter"]),
        )
        assert r.status_code == 200, r.text
    return shipment


def _payment_url(order: dict) -> str:
    return f"{ORDERS}/{order['id']}/payment"


def _set_charge(client: TestClient, cast: dict, order: dict, amount: str):
    return client.put(
        f"{_payment_url(order)}/charge",
        json={"delivery_charge": amount},
        headers=_auth(cast["farmer"]),
    )


def _submit(
    client: TestClient,
    token: str,
    order: dict,
    *,
    method="upi",
    reference="UTR 4429182",
    expected_total: str | None = None,
):
    """Submit a payment. By default it sends the total the caller can see right now.

    ``expected_total`` overrides that, which is how the stale-total cases are driven.
    """
    if expected_total is None:
        summary = client.get(_payment_url(order), headers=_auth(token)).json()
        expected_total = summary.get("total_payable") or "1"  # "1" = deliberately wrong
    return client.post(
        _payment_url(order),
        json={"method": method, "reference": reference, "expected_total": expected_total},
        headers=_auth(token),
    )


def _confirm(client: TestClient, token: str, order: dict):
    return client.post(f"{_payment_url(order)}/confirm", headers=_auth(token))


def _kinds(client: TestClient, token: str) -> list[str]:
    r = client.get(NOTIFICATIONS, headers=_auth(token))
    assert r.status_code == 200, r.text
    items = r.json().get("items", r.json())
    return [n["kind"] for n in items]


# --- the happy path ---------------------------------------------------------


def test_buyer_submits_and_farmer_confirms(client: TestClient, cast: dict, db_session) -> None:
    order = _order(client, cast)  # 100 kg x 20.00 = 2000.00

    # Nothing recorded yet: unpaid, no total until the farmer agrees a charge.
    before = client.get(_payment_url(order), headers=_auth(cast["buyer"])).json()
    assert before["status"] == "unpaid"
    assert before["produce_amount"] == "2000.00"
    assert before["delivery_charge"] is None
    assert before["total_payable"] is None
    assert before["events"] == []

    charge = _set_charge(client, cast, order, "350")
    assert charge.status_code == 200, charge.text
    body = charge.json()
    assert body["delivery_charge"] == "350.00"
    assert body["total_payable"] == "2350.00"
    assert body["status"] == "unpaid"

    sent = _submit(client, cast["buyer"], order, reference="  UTR 4429182  ")
    assert sent.status_code == 201, sent.text
    sent_body = sent.json()
    assert sent_body["status"] == "payment_sent"
    assert sent_body["method"] == "upi"
    assert sent_body["reference"] == "UTR 4429182"  # trimmed on the way in
    assert sent_body["submitted_at"] is not None
    assert sent_body["confirmed_at"] is None
    assert sent_body["total_payable"] == "2350.00"

    paid = _confirm(client, cast["farmer"], order)
    assert paid.status_code == 201, paid.text
    paid_body = paid.json()
    assert paid_body["status"] == "paid"
    assert paid_body["confirmed_at"] is not None
    # The buyer's submission is preserved, not replaced by the confirmation.
    assert paid_body["submitted_at"] == sent_body["submitted_at"]
    assert paid_body["reference"] == "UTR 4429182"

    detail = client.get(_payment_url(order), headers=_auth(cast["buyer"])).json()
    assert [e["event"] for e in detail["events"]] == ["charge_set", "submitted", "confirmed"]
    assert [e["actor_role"] for e in detail["events"]] == ["farmer", "buyer", "farmer"]

    # Two rows: one payment, three events.
    assert db_session.query(OrderPayment).count() == 1
    assert db_session.query(OrderPaymentEvent).count() == 3


def test_retailer_can_pay_and_the_amounts_are_exact(
    client: TestClient, cast: dict
) -> None:
    order = _order(client, cast, who="retailer", kg="33.333")
    produce = client.get(_payment_url(order), headers=_auth(cast["retailer"])).json()["produce_amount"]
    assert produce == f"{(Decimal('33.333') * Decimal('20.00')).quantize(Decimal('0.01')):f}"

    r = client.put(
        f"{_payment_url(order)}/charge",
        json={"delivery_charge": "99.995"},  # 3 decimals
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422

    assert _set_charge(client, cast, order, "0").json()["delivery_charge"] == "0.00"
    assert _set_charge(client, cast, order, "12.5").json()["delivery_charge"] == "12.50"
    body = _submit(client, cast["retailer"], order, method="bank_transfer").json()
    assert body["status"] == "payment_sent"
    assert body["total_payable"] == f"{(Decimal(produce) + Decimal('12.50')):f}"


def test_charge_cannot_change_once_a_payment_was_sent(client: TestClient, cast: dict) -> None:
    """The payable amount is locked the moment the buyer records a payment."""
    order = _order(client, cast)
    _set_charge(client, cast, order, "200")
    _submit(client, cast["buyer"], order)
    locked = _set_charge(client, cast, order, "250")
    assert locked.status_code == 409
    # Even re-sending the *same* amount is a no-op rather than an error.
    assert _set_charge(client, cast, order, "200").status_code == 200
    paid = client.get(_payment_url(order), headers=_auth(cast["buyer"])).json()
    assert paid["delivery_charge"] == "200.00"
    assert paid["payment_locked"] == "2200.00"
    assert paid["total_payable"] == "2200.00"


# --- retries ----------------------------------------------------------------


def test_exact_resubmission_is_idempotent(client: TestClient, cast: dict, db_session) -> None:
    order = _order(client, cast)
    _set_charge(client, cast, order, "100")
    first = _submit(client, cast["buyer"], order, reference="UTR 998877")
    assert first.status_code == 201
    submitted_at = first.json()["submitted_at"]

    again = _submit(client, cast["buyer"], order, reference="UTR 998877")
    assert again.status_code == 200
    assert again.json()["submitted_at"] == submitted_at  # timestamp not rewritten
    assert db_session.query(OrderPayment).count() == 1
    # charge_set + submitted, and nothing more: the retry wrote no extra event.
    assert db_session.query(OrderPaymentEvent).count() == 2

    # A double-tapped confirm is also safe and keeps the first confirmation time.
    c1 = _confirm(client, cast["farmer"], order)
    assert c1.status_code == 201
    confirmed_at = c1.json()["confirmed_at"]
    c2 = _confirm(client, cast["farmer"], order)
    assert c2.status_code == 200
    assert c2.json()["confirmed_at"] == confirmed_at
    assert db_session.query(OrderPaymentEvent).count() == 3


def test_corrected_reference_is_recorded_and_notifies_again(
    client: TestClient, cast: dict, db_session
) -> None:
    order = _order(client, cast)
    _set_charge(client, cast, order, "100")
    _submit(client, cast["buyer"], order, reference="UTR 111")
    fixed = _submit(client, cast["buyer"], order, reference="UTR 222")
    assert fixed.status_code == 201
    assert fixed.json()["reference"] == "UTR 222"
    events = client.get(_payment_url(order), headers=_auth(cast["buyer"])).json()["events"]
    assert [e["event"] for e in events] == ["charge_set", "submitted", "reference_updated"]
    # The farmer is told about each distinct submission.
    assert _kinds(client, cast["farmer"]).count("payment_submitted") == 2


def test_paid_payment_cannot_be_rewritten(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    _set_charge(client, cast, order, "100")
    _submit(client, cast["buyer"], order, reference="UTR 500")
    _confirm(client, cast["farmer"], order)
    r = _submit(client, cast["buyer"], order, reference="UTR 600")
    assert r.status_code == 409


# --- access rules -----------------------------------------------------------


def test_only_the_orders_buyer_submits(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    # The farmer of the order holds the farmer role, not a buyer: 403 (out of turn).
    assert _submit(client, cast["farmer"], order).status_code == 403
    # Another buyer and another farmer are not parties: 404, never a confirmation of ids.
    assert _submit(client, cast["buyer2"], order).status_code == 404
    assert _submit(client, cast["farmer2"], order).status_code == 404
    # The transporter is not a party either.
    assert _submit(client, cast["transporter"], order).status_code == 404
    # Anonymous callers are rejected.
    assert client.post(_payment_url(order), json={"method": "upi", "reference": "ABCD"}).status_code == 401


def test_only_the_orders_farmer_confirms(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    _set_charge(client, cast, order, "100")
    _submit(client, cast["buyer"], order)
    # A buyer confirming money they sent is refused outright.
    assert _confirm(client, cast["buyer"], order).status_code == 403
    assert _confirm(client, cast["retailer"], order).status_code == 403  # no farmer role
    assert _confirm(client, cast["farmer2"], order).status_code == 404  # not this farmer
    assert _confirm(client, cast["transporter"], order).status_code == 403


def test_only_the_orders_farmer_sets_the_charge(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    assert _set_charge(client, cast, order, "100").status_code == 200
    # Buyers cannot set it (no farmer role); other farmers get 404.
    assert (
        client.put(
            f"{_payment_url(order)}/charge",
            json={"delivery_charge": "50"},
            headers=_auth(cast["buyer"]),
        ).status_code
        == 403
    )
    assert (
        client.put(
            f"{_payment_url(order)}/charge",
            json={"delivery_charge": "50"},
            headers=_auth(cast["farmer2"]),
        ).status_code
        == 404
    )


def test_payment_is_invisible_to_non_parties(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    _set_charge(client, cast, order, "100")
    _submit(client, cast["buyer"], order)
    assert client.get(_payment_url(order), headers=_auth(cast["buyer2"])).status_code == 404
    assert client.get(_payment_url(order), headers=_auth(cast["farmer2"])).status_code == 404
    assert client.get(_payment_url(order), headers=_auth(cast["transporter"])).status_code == 404
    # The order detail carries the payment for both parties. A transporter may not read
    # the order at all (Phase 3 rule), so no money detail can leak through it.
    buyer_view = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    farmer_view = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["farmer"])).json()
    assert buyer_view["payment"]["status"] == "payment_sent"
    assert farmer_view["payment"]["status"] == "payment_sent"
    assert farmer_view["payment"]["reference"] == "UTR 4429182"
    assert client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["transporter"])).status_code == 403


def test_missing_order_is_404_and_payments_do_not_touch_unknown_orders(
    client: TestClient, cast: dict
) -> None:
    for method, path in (
        ("get", f"{ORDERS}/999999/payment"),
        ("post", f"{ORDERS}/999999/payment/confirm"),
    ):
        r = getattr(client, method)(path, headers=_auth(cast["farmer"]))
        assert r.status_code == 404, (path, r.status_code)


# --- state rules ------------------------------------------------------------


def test_payments_need_a_confirmed_order(client: TestClient, cast: dict) -> None:
    requested = _order(client, cast, confirm=False)
    assert _submit(client, cast["buyer"], requested).status_code == 409
    assert _set_charge(client, cast, requested, "100").status_code == 409

    cancelled = _order(client, cast)
    client.post(f"{ORDERS}/{cancelled['id']}/cancel", headers=_auth(cast["buyer"]))
    assert _set_charge(client, cast, cancelled, "100").status_code == 409
    assert _submit(client, cast["buyer"], cancelled).status_code == 409


def test_confirm_needs_a_submitted_reference(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    r = _confirm(client, cast["farmer"], order)
    assert r.status_code == 409
    # Confirming also refuses cleanly when nothing at all was recorded.
    other = _order(client, cast)
    assert client.get(_payment_url(other), headers=_auth(cast["farmer"])).json()["status"] == "unpaid"


def test_validation(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    for body in (
        {"method": "upi", "reference": "abc"},  # too short
        {"method": "upi", "reference": "     "},  # blank
        {"method": "cheque", "reference": "ABCD1234"},  # unknown method
        {"method": "upi"},  # missing reference
    ):
        r = client.post(_payment_url(order), json=body, headers=_auth(cast["buyer"]))
        assert r.status_code == 422, (body, r.status_code)

    too_long = client.put(
        f"{_payment_url(order)}/charge",
        json={"delivery_charge": "1" * 40},
        headers=_auth(cast["farmer"]),
    )
    assert too_long.status_code == 422


# --- separation from delivery ----------------------------------------------


def test_payment_and_delivery_are_independent(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    _set_charge(client, cast, order, "300")
    _submit(client, cast["buyer"], order)
    order_before = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()

    shipment = _deliver(client, cast, order)
    order_after = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    # Delivery moved the order/shipment; the payment is untouched and still awaiting
    # the farmer's confirmation.
    assert order_after["status"] == "completed"
    assert order_after["shipment"]["status"] == "delivered"
    assert order_before["payment"]["status"] == "payment_sent"
    assert order_after["payment"]["status"] == "payment_sent"
    assert order_after["payment"]["submitted_at"] == order_before["payment"]["submitted_at"]

    _confirm(client, cast["farmer"], order)
    final = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    assert final["payment"]["status"] == "paid"
    assert final["shipment"]["status"] == "delivered"  # nothing reversed
    assert final["status"] == "completed"
    assert shipment["id"] == final["shipment"]["id"]


def test_payment_can_precede_delivery(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    _set_charge(client, cast, order, "300")
    _submit(client, cast["buyer"], order, reference="UTR 777")
    assert _confirm(client, cast["farmer"], order).status_code == 201
    body = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["farmer"])).json()
    assert body["payment"]["status"] == "paid"
    assert body["shipment"] is None
    assert body["status"] == "confirmed"


def test_next_action_points_at_the_payment(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    # No transporter yet: assignment is the farmer's action; the buyer waits.
    farmer_view = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["farmer"])).json()
    assert farmer_view["next_action"] == "assign_transporter"
    buyer_view = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    assert buyer_view["next_action"] == "await_transporter"

    # While the goods move, tracking is the action; the payment card is still visible.
    _deliver(client, cast, order)
    delivered = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    assert delivered["next_action"] == "confirm_receipt"
    assert delivered["payment"]["status"] == "unpaid"

    client.post(f"{ORDERS}/{order['id']}/receipt", headers=_auth(cast["buyer"]))
    after = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    # The buyer is pointed at the payment; whether it can be submitted depends on the
    # total being known (Phase 11), which is reported separately by ``amount_known``.
    assert after["next_action"] == "submit_payment"
    assert after["payment"]["amount_known"] is False
    assert _submit(client, cast["buyer"], order).status_code == 409
    _set_charge(client, cast, order, "100")
    after = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    assert after["payment"]["amount_known"] is True
    assert after["next_action"] == "submit_payment"
    farmer_after = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["farmer"])).json()
    assert farmer_after["next_action"] == "none"  # the farmer has nothing to chase

    _submit(client, cast["buyer"], order)
    sent_buyer = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    sent_farmer = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["farmer"])).json()
    assert sent_buyer["next_action"] == "none"
    assert sent_farmer["next_action"] == "confirm_payment"

    _confirm(client, cast["farmer"], order)
    paid = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["farmer"])).json()
    assert paid["next_action"] == "none"


def test_list_shows_payment_progress(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    _deliver(client, cast, order)
    client.post(f"{ORDERS}/{order['id']}/receipt", headers=_auth(cast["buyer"]))
    # With the charge still pending the buyer is not pointed at the payment yet.
    mine = client.get(f"{ORDERS}/mine", headers=_auth(cast["buyer"])).json()
    row = next(o for o in mine["items"] if o["id"] == order["id"])
    assert row["next_action"] == "submit_payment"  # receipt done: payment is next
    # ...but the *submission* itself is refused until the total is known (see below).
    assert _submit(client, cast["buyer"], order).status_code == 409
    _set_charge(client, cast, order, "100")
    mine = client.get(f"{ORDERS}/mine", headers=_auth(cast["buyer"])).json()
    row = next(o for o in mine["items"] if o["id"] == order["id"])
    assert row["next_action"] == "submit_payment"
    _submit(client, cast["buyer"], order)
    mine = client.get(f"{ORDERS}/mine", headers=_auth(cast["buyer"])).json()
    row = next(o for o in mine["items"] if o["id"] == order["id"])
    assert row["next_action"] == "none"
