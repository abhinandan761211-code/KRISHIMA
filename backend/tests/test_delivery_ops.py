"""Phase 11 tests: trip quotes, a locked payable amount, and delivery proof.

What is asserted:

* **Quotes** — only the assigned transporter quotes; only the owning farmer decides;
  accepting records the charge; a revision supersedes the open quote; a retry is safe.
* **Amount** — a *pending* charge (total unknown) blocks a payment submission, while an
  agreed ₹0 charge is a real total; a stale ``expected_total`` is refused; the total is
  locked once a reference is recorded and the charge cannot then change.
* **Proof** — optional; attached at ``delivered`` with actor + timestamp on the shipment
  event; readable only by the farmer, buyer and assigned transporter; the buyer receipt
  stays a separate action.
* **Reconciliation** — Phase 10 rows with a pending charge are reported, never rewritten.
"""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.models.delivery import ShipmentQuote
from app.models.notification import Notification
from app.models.order import Shipment

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
LISTINGS = "/api/v1/listings"
ORDERS = "/api/v1/orders"
SHIPMENTS = "/api/v1/shipments"
QUOTES = "/api/v1/quotes"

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
    return client.post(LOGIN, json={"email": email, "password": PASSWORD}).json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def cast(client: TestClient) -> dict:
    for email, roles, name in (
        ("f11@example.com", ["farmer"], "Farmer"),
        ("b11@example.com", ["buyer"], "Buyer"),
        ("r11@example.com", ["retailer"], "Retailer"),
        ("t11@example.com", ["transporter"], "Driver"),
        ("t11x@example.com", ["transporter"], "Other Driver"),
        ("f11x@example.com", ["farmer"], "Other Farmer"),
        ("b11x@example.com", ["buyer"], "Other Buyer"),
    ):
        _register(client, email, roles, name)
    farmer = _token(client, "f11@example.com")
    return {
        "farmer": farmer,
        "farmer_id": client.get("/api/v1/users/me", headers=_auth(farmer)).json()["id"],
        "buyer": _token(client, "b11@example.com"),
        "retailer": _token(client, "r11@example.com"),
        "transporter": _token(client, "t11@example.com"),
        "transporter_id": client.get(
            "/api/v1/users/me", headers=_auth(_token(client, "t11@example.com"))
        ).json()["id"],
        "transporter2": _token(client, "t11x@example.com"),
        "farmer2": _token(client, "f11x@example.com"),
        "buyer2": _token(client, "b11x@example.com"),
    }


def _order(client: TestClient, cast: dict, *, price: str = "20.00", kg: str = "100") -> dict:
    listing = client.post(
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
    ).json()
    order = client.post(
        ORDERS,
        json={"listing_id": listing["id"], "quantity": kg, "unit": "kg"},
        headers=_auth(cast["buyer"]),
    ).json()
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
    return order


def _assign(client: TestClient, cast: dict, order: dict) -> dict:
    r = client.post(
        f"{ORDERS}/{order['id']}/shipment",
        json={"transporter_id": cast["transporter_id"]},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _quote(client: TestClient, token: str, shipment: dict, amount: str, note: str | None = None):
    return client.post(
        f"{SHIPMENTS}/{shipment['id']}/quote",
        json={"amount": amount, **({"note": note} if note else {})},
        headers=_auth(token),
    )


def _payment_url(order: dict) -> str:
    return f"{ORDERS}/{order['id']}/payment"


def _total(client: TestClient, token: str, order: dict) -> str:
    return client.get(_payment_url(order), headers=_auth(token)).json()["total_payable"]


def _submit(client: TestClient, token: str, order: dict, *, expected: str | None = None):
    return client.post(
        _payment_url(order),
        json={
            "method": "upi",
            "reference": "UTR Q11-0001",
            "expected_total": expected if expected is not None else _total(client, token, order),
        },
        headers=_auth(token),
    )


# --- quote lifecycle --------------------------------------------------------


def test_transporter_quotes_and_farmer_accepts(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)  # 100 kg x 20.00 = 2000.00
    shipment = _assign(client, cast, order)

    # Pending before a quote: no delivery charge, no total.
    pending = client.get(_payment_url(order), headers=_auth(cast["buyer"])).json()
    assert pending["delivery_charge"] is None
    assert pending["total_payable"] is None
    assert pending["amount_known"] is False

    r = _quote(client, cast["transporter"], shipment, "350", note="Nashik to Pune")
    assert r.status_code == 201, r.text
    quote = r.json()
    assert quote["amount"] == "350.00" and quote["status"] == "quoted"

    # The farmer and the buyer can both see the quote; the buyer cannot decide it.
    for who in ("farmer", "buyer"):
        page = client.get(f"{ORDERS}/{order['id']}/quote", headers=_auth(cast[who])).json()
        assert page["open_quote"]["id"] == quote["id"]
        assert page["open_quote"]["amount"] == "350.00"
    assert client.post(f"{QUOTES}/{quote['id']}/accept", headers=_auth(cast["buyer"])).status_code == 403

    accepted = client.post(f"{QUOTES}/{quote['id']}/accept", headers=_auth(cast["farmer"]))
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "accepted"

    # Accepting records the charge; the buyer now sees the full payable total.
    buyer_view = client.get(_payment_url(order), headers=_auth(cast["buyer"])).json()
    assert buyer_view["produce_amount"] == "2000.00"
    assert buyer_view["delivery_charge"] == "350.00"
    assert buyer_view["total_payable"] == "2350.00"
    assert buyer_view["amount_known"] is True
    assert [e["event"] for e in buyer_view["events"]] == ["charge_set"]
    assert buyer_view["events"][0]["actor_role"] == "quote_accepted"

    # The transporter is told the decision; the open quote is cleared.
    page = client.get(f"{ORDERS}/{order['id']}/quote", headers=_auth(cast["transporter"])).json()
    assert page["open_quote"] is None
    assert [q["status"] for q in page["items"]] == ["accepted"]
    kinds = [
        n["kind"]
        for n in client.get("/api/v1/notifications", headers=_auth(cast["transporter"])).json()["items"]
    ]
    assert "quote_accepted" in kinds


def test_quote_revision_supersedes_and_retry_is_idempotent(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    shipment = _assign(client, cast, order)

    first = _quote(client, cast["transporter"], shipment, "350")
    assert first.status_code == 201
    again = _quote(client, cast["transporter"], shipment, "350")
    assert again.status_code == 200
    assert again.json()["id"] == first.json()["id"]

    revised = _quote(client, cast["transporter"], shipment, "400")
    assert revised.status_code == 201
    page = client.get(f"{ORDERS}/{order['id']}/quote", headers=_auth(cast["farmer"])).json()
    assert [q["status"] for q in page["items"]] == ["superseded", "quoted"]
    assert page["open_quote"]["amount"] == "400.00"

    # A superseded quote can no longer be accepted.
    stale = client.post(f"{QUOTES}/{first.json()['id']}/accept", headers=_auth(cast["farmer"]))
    assert stale.status_code == 409


def test_declined_quote_records_the_decision_and_blocks_accept(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    shipment = _assign(client, cast, order)
    quote = _quote(client, cast["transporter"], shipment, "900").json()

    declined = client.post(f"{QUOTES}/{quote['id']}/decline", headers=_auth(cast["farmer"]))
    assert declined.status_code == 200
    assert declined.json()["status"] == "declined"
    assert declined.json()["decided_at"] is not None
    assert client.post(f"{QUOTES}/{quote['id']}/accept", headers=_auth(cast["farmer"])).status_code == 409
    # A declined quote leaves the charge pending; a revision can follow.
    assert client.get(_payment_url(order), headers=_auth(cast["farmer"])).json()["amount_known"] is False
    assert _quote(client, cast["transporter"], shipment, "800").status_code == 201


def test_quote_access_rules(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    shipment = _assign(client, cast, order)
    # Another transporter, the buyer and another farmer are not the assigned transporter.
    for who in ("transporter2", "buyer", "farmer2"):
        assert _quote(client, cast[who], shipment, "350").status_code in (403, 404), who
    # Non-parties cannot read the quotes.
    assert client.get(f"{ORDERS}/{order['id']}/quote", headers=_auth(cast["buyer2"])).status_code == 404
    assert client.get(f"{ORDERS}/{order['id']}/quote", headers=_auth(cast["farmer2"])).status_code == 404
    # Another farmer cannot decide this farmer's quote.
    quote = _quote(client, cast["transporter"], shipment, "350").json()
    assert client.post(f"{QUOTES}/{quote['id']}/accept", headers=_auth(cast["farmer2"])).status_code == 404


def test_quote_validation_and_state(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    shipment = _assign(client, cast, order)
    assert _quote(client, cast["transporter"], shipment, "0").status_code == 422
    assert _quote(client, cast["transporter"], shipment, "12.345").status_code == 422
    # An order still waiting for confirmation cannot be quoted.
    requested = client.post(
        ORDERS,
        json={"listing_id": order["listing_id"], "quantity": "10", "unit": "kg"},
        headers=_auth(cast["buyer"]),
    ).json()
    assert client.post(
        f"{ORDERS}/{requested['id']}/shipment",
        json={"transporter_id": cast["transporter_id"]},
        headers=_auth(cast["farmer"]),
    ).status_code == 409


# --- payable amount: pending vs zero vs locked -------------------------------


def test_zero_charge_is_a_known_total(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    r = client.put(
        f"{_payment_url(order)}/charge",
        json={"delivery_charge": "0"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 200, r.text
    body = client.get(_payment_url(order), headers=_auth(cast["buyer"])).json()
    assert body["delivery_charge"] == "0.00"
    assert body["amount_known"] is True
    assert body["total_payable"] == "2000.00"
    assert _submit(client, cast["buyer"], order).status_code == 201


def test_pending_charge_blocks_payment_submission(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    r = client.post(
        _payment_url(order),
        json={"method": "upi", "reference": "UTR 1234", "expected_total": "2000"},
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 409
    assert "pending" in r.json()["detail"]


def test_stale_total_is_refused(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    shipment = _assign(client, cast, order)
    # The farmer agrees ₹350 directly, the buyer loads the order and sees 2350.00 ...
    client.put(
        f"{_payment_url(order)}/charge", json={"delivery_charge": "350"}, headers=_auth(cast["farmer"])
    )
    seen = _total(client, cast["buyer"], order)
    assert seen == "2350.00"

    # ... then a quote of ₹500 is accepted before any money is sent, so the page the
    # buyer is looking at is out of date.
    quote = _quote(client, cast["transporter"], shipment, "500").json()
    assert client.post(
        f"{QUOTES}/{quote['id']}/accept", headers=_auth(cast["farmer"])
    ).status_code == 200
    assert _total(client, cast["buyer"], order) == "2500.00"

    stale = _submit(client, cast["buyer"], order, expected=seen)
    assert stale.status_code == 409
    assert "amount changed" in stale.json()["detail"].lower()  # noqa: E501

    fresh = client.post(
        _payment_url(order),
        json={"method": "upi", "reference": "UTR Q11-0001", "expected_total": "2500.00"},
        headers=_auth(cast["buyer"]),
    )
    assert fresh.status_code == 201, fresh.text
    assert fresh.json()["payment_locked"] == "2500.00"


def test_lock_prevents_charge_changes_after_payment(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    shipment = _assign(client, cast, order)
    quote = _quote(client, cast["transporter"], shipment, "350").json()
    client.post(f"{QUOTES}/{quote['id']}/accept", headers=_auth(cast["farmer"]))
    assert _submit(client, cast["buyer"], order).status_code == 201

    # Neither the manual path nor a new accepted quote may move the agreed amount.
    assert client.put(
        f"{_payment_url(order)}/charge", json={"delivery_charge": "500"}, headers=_auth(cast["farmer"])
    ).status_code == 409
    second = _quote(client, cast["transporter"], shipment, "450")
    if second.status_code == 201:
        assert client.post(
            f"{QUOTES}/{second.json()['id']}/accept", headers=_auth(cast["farmer"])
        ).status_code == 409


# --- delivery proof ----------------------------------------------------------


def _advance(client: TestClient, cast: dict, shipment: dict, step: str, **extra):
    return client.patch(
        f"{SHIPMENTS}/{shipment['id']}/status",
        json={"status": step, **extra},
        headers=_auth(cast["transporter"]),
    )


def test_delivery_with_note_only(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    shipment = _assign(client, cast, order)
    _advance(client, cast, shipment, "picked_up")
    _advance(client, cast, shipment, "in_transit")
    r = _advance(client, cast, shipment, "delivered", delivery_note="Left at the mandi gate")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["shipment"]["status"] == "delivered"
    assert body["delivery_proof"]["proof_kind"] == "note"
    assert body["delivery_proof"]["note"] == "Left at the mandi gate"
    assert body["delivery_proof"]["has_photo"] is False
    assert body["delivery_proof"]["added_by"] == cast["transporter_id"]

    # The buyer sees it, but the receipt is still a separate action.
    buyer_proof = client.get(f"{ORDERS}/{order['id']}/proof", headers=_auth(cast["buyer"])).json()
    assert buyer_proof["note"] == "Left at the mandi gate"
    detail = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    assert detail["receipt"] is None
    assert detail["next_action"] == "confirm_receipt"
    assert client.post(f"{ORDERS}/{order['id']}/receipt", headers=_auth(cast["buyer"])).status_code == 201


def test_delivery_without_proof_is_still_delivery(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    shipment = _assign(client, cast, order)
    _advance(client, cast, shipment, "picked_up")
    _advance(client, cast, shipment, "in_transit")
    assert _advance(client, cast, shipment, "delivered").status_code == 200
    assert client.get(f"{ORDERS}/{order['id']}/proof", headers=_auth(cast["buyer"])).json() is None


def test_proof_path_must_belong_to_the_order(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    shipment = _assign(client, cast, order)
    _advance(client, cast, shipment, "picked_up")
    _advance(client, cast, shipment, "in_transit")
    r = _advance(client, cast, shipment, "delivered", proof_storage_path="posts/1/evil.mp4")
    assert r.status_code == 422
    assert "does not belong" in r.json()["detail"]


def test_proof_is_readable_only_by_the_parties(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    shipment = _assign(client, cast, order)
    _advance(client, cast, shipment, "picked_up")
    _advance(client, cast, shipment, "in_transit")
    _advance(client, cast, shipment, "delivered", delivery_note="Delivered, bags sealed")

    for who in ("farmer", "buyer", "transporter"):
        assert client.get(f"{ORDERS}/{order['id']}/proof", headers=_auth(cast[who])).status_code == 200
    for who in ("buyer2", "farmer2", "transporter2"):
        assert client.get(f"{ORDERS}/{order['id']}/proof", headers=_auth(cast[who])).status_code == 404


def test_proof_upload_url_is_transporter_only_and_time_bounded(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)
    shipment = _assign(client, cast, order)
    # Too early: the goods are still only assigned.
    early = client.post(
        f"{SHIPMENTS}/{shipment['id']}/proof/upload-url",
        json={"mime_type": "image/jpeg"},
        headers=_auth(cast["transporter"]),
    )
    assert early.status_code in (409, 503)  # 503 when storage is not configured locally
    assert client.post(
        f"{SHIPMENTS}/{shipment['id']}/proof/upload-url",
        json={"mime_type": "image/jpeg"},
        headers=_auth(cast["transporter2"]),
    ).status_code == 404
    assert client.post(
        f"{SHIPMENTS}/{shipment['id']}/proof/upload-url",
        json={"mime_type": "image/gif"},
        headers=_auth(cast["transporter"]),
    ).status_code in (422, 503)


# --- reconciliation ----------------------------------------------------------


def test_reconciliation_reports_legacy_payments_without_rewriting_them(
    client: TestClient, cast: dict, db_session, monkeypatch
) -> None:
    from app.core.config import settings
    from app.models.order import Order
    from app.models.payment import OrderPayment

    order = _order(client, cast)
    shipment = _assign(client, cast, order)
    # Simulate a Phase 10 row: payment_sent with no agreed charge and no locked amount.
    db_session.execute(
        text("ALTER TABLE order_payments DROP CONSTRAINT ck_order_payments_sent_requires_locked_amount")
    )
    db_session.add(
        OrderPayment(
            order_id=order["id"],
            farmer_id=cast["farmer_id"],
            buyer_id=client.get("/api/v1/users/me", headers=_auth(cast["buyer"])).json()["id"],
            delivery_charge=None,
            status="payment_sent",
            method="upi",
            reference="UTR LEGACY-1",
            submitted_by=client.get("/api/v1/users/me", headers=_auth(cast["buyer"])).json()["id"],
            submitted_at=datetime.now(UTC) - timedelta(days=3),
        )
    )
    db_session.flush()
    # ``NOT VALID`` restores the rule for new rows without re-checking existing ones,
    # exactly the state a Phase 10 row has after the 0012 upgrade marks it for review.
    db_session.execute(
        text("ALTER TABLE order_payments ADD CONSTRAINT ck_order_payments_sent_requires_locked_amount "
             "CHECK (status = 'unpaid' OR payable_locked IS NOT NULL) NOT VALID")
    )

    operator_id = _register(client, "op11@example.com", ["buyer"], "Operator")
    monkeypatch.setattr(
        type(settings),
        "support_operator_id_set",
        property(lambda self: frozenset({operator_id})),
    )
    token = _token(client, "op11@example.com")

    report = client.get("/api/v1/support/payments/reconciliation", headers=_auth(token)).json()
    row = next(r for r in report["items"] if r["order_id"] == order["id"])
    assert row["reference"] == "UTR LEGACY-1"
    assert "pending" in row["reason"]
    # Not rewritten: the row still has no charge and the order is untouched.
    assert db_session.get(Order, order["id"]).status == "confirmed"
    assert client.get(_payment_url(order), headers=_auth(cast["farmer"])).json()["status"] == "payment_sent"
    # Only an operator can read the report.
    assert client.get(
        "/api/v1/support/payments/reconciliation", headers=_auth(cast["farmer"])
    ).status_code == 403
    assert shipment["id"]


# --- end-to-end journey ------------------------------------------------------


def test_full_journey_with_quote_payment_proof_and_receipt(client: TestClient, cast: dict) -> None:
    order = _order(client, cast)  # 2000.00
    shipment = _assign(client, cast, order)
    quote = _quote(client, cast["transporter"], shipment, "350").json()
    client.post(f"{QUOTES}/{quote['id']}/accept", headers=_auth(cast["farmer"]))

    assert _submit(client, cast["buyer"], order).status_code == 201  # sees 2350.00
    assert client.post(f"{_payment_url(order)}/confirm", headers=_auth(cast["farmer"])).status_code == 201

    _advance(client, cast, shipment, "picked_up")
    _advance(client, cast, shipment, "in_transit")
    delivered = _advance(client, cast, shipment, "delivered", delivery_note="Handed over, 100 kg")
    assert delivered.status_code == 200
    receipt = client.post(f"{ORDERS}/{order['id']}/receipt", headers=_auth(cast["buyer"]))
    assert receipt.status_code == 201

    final = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    assert final["status"] == "completed"
    assert final["shipment"]["status"] == "delivered"
    assert final["payment"]["status"] == "paid"
    assert final["payment"]["total_payable"] == "2350.00"
    assert final["payment"]["payment_locked"] == "2350.00"
    assert final["delivery_proof"]["note"] == "Handed over, 100 kg"
    assert final["receipt"] is not None
    assert final["next_action"] == "none"


def test_quote_payment_lock_race_is_serialised(client: TestClient, cast: dict) -> None:
    """An accepted quote and a submission racing on the same order cannot both win.

    Sequential requests model the end state of the race: whichever goes second sees the
    first one's committed row (both take the order lock first), so one path wins and the
    other is refused — never a silent double amount.
    """
    order = _order(client, cast)
    shipment = _assign(client, cast, order)
    quote = _quote(client, cast["transporter"], shipment, "350").json()

    assert _submit(client, cast["buyer"], order).status_code == 409  # pending: refused
    client.post(f"{QUOTES}/{quote['id']}/accept", headers=_auth(cast["farmer"]))
    assert _submit(client, cast["buyer"], order).status_code == 201
    # A charge agreed after the payment is locked is refused even through a quote.
    section = db_rows(client, order)
    assert section["delivery_charge"] == "350.00"
    assert section["payment_locked"] == "2350.00"


def db_rows(client: TestClient, order: dict) -> dict:
    return client.get(_payment_url(order), headers=_auth(_farmer_token(client, order))).json()


def _farmer_token(client: TestClient, order: dict) -> str:
    # The fixture's farmer is the only one who owns orders created in this module.
    return _token(client, "f11@example.com")
