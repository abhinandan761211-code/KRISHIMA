"""Warehouse physical stock: inward receipts, outward dispatches, capacity, access.

The contract under test:

* an operator receives a lot against **their own confirmed booking**, recording crop,
  grade, quantity, actor and timestamp;
* the 250 kg → 100 kg → 150 kg example works end to end;
* an inward that breaks the booking's reservation or the warehouse's physical capacity is
  refused, and **stock left over from an earlier, now-ended booking still counts**;
* an outward above the lot's remaining stock is refused;
* capacity edits below stock already stored are refused;
* concurrent receipts cannot overfill the warehouse;
* a repeated submission with the same idempotency key stores one movement;
* a booking customer reads their own lots and movements, and nobody else's.
"""

import threading
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.warehouse import WarehouseBooking
from app.models.warehouse_stock import StockLot, StockMovement

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
WAREHOUSES = "/api/v1/warehouses"
BOOKINGS = "/api/v1/warehouse-bookings"
LOTS = "/api/v1/warehouse-stock-lots"
PASSWORD = "S3cure-Passw0rd"


# --- helpers ------------------------------------------------------------------


def _email(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}@example.com"


def _register(client: TestClient, roles: list[str], name: str) -> dict:
    payload = {"name": name, "email": _email("stk"), "password": PASSWORD, "roles": roles}
    r = client.post(REGISTER, json=payload)
    assert r.status_code == 201, r.text
    return r.json()


def _token(client: TestClient, email: str) -> str:
    r = client.post(LOGIN, json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _warehouse(client: TestClient, token: str, capacity: str = "1000") -> dict:
    body = {
        "name": f"Cold store {uuid.uuid4().hex[:6]}",
        "district": "nashik",
        "storage_type": "cold",
        "capacity_kg": capacity,
        "rate_per_kg_per_day": "0.50",
    }
    r = client.post(WAREHOUSES, json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _confirmed_booking(
    client: TestClient,
    operator: str,
    customer: str,
    warehouse_id: int,
    *,
    quantity: str = "500",
    start: date | None = None,
    days: int = 30,
    warehouse_token: str | None = None,
) -> dict:
    """Request and confirm a booking.

    ``start`` may be in the past only when ``warehouse_token`` is given: the API refuses a
    past start date, so a past-dated booking is inserted directly to model one that has
    already ended.
    """
    start = start or (date.today() + timedelta(days=1))
    end = start + timedelta(days=days)

    if start < date.today():
        assert warehouse_token is not None
        cust_id = client.get("/api/v1/users/me", headers=_auth(customer)).json()["id"]
        with SessionLocal() as db:
            booking = WarehouseBooking(
                warehouse_id=warehouse_id,
                requester_id=cust_id,
                warehouse_name="Historical store",
                quantity_kg=Decimal(quantity),
                rate_per_kg_per_day=Decimal("0.50"),
                total_amount=Decimal(quantity) * Decimal("0.50") * days,
                start_date=start,
                end_date=end,
                status="confirmed",
            )
            db.add(booking)
            db.commit()
            return {
                "id": booking.id,
                "quantity_kg": str(booking.quantity_kg),
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                "status": "confirmed",
            }

    r = client.post(
        BOOKINGS,
        json={
            "warehouse_id": warehouse_id,
            "quantity_kg": quantity,
            "start_date": start.isoformat(),
            "end_date": (start + timedelta(days=days)).isoformat(),
        },
        headers=_auth(customer),
    )
    assert r.status_code == 201, r.text
    booking = r.json()
    confirmed = client.post(f"{BOOKINGS}/{booking['id']}/confirm", headers=_auth(operator))
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()


def _receive(client: TestClient, token: str, booking_id: int, kg: str, **extra) -> dict:
    body = {"crop": "onion", "grade": "A", "quantity_kg": kg, **extra}
    return client.post(f"{BOOKINGS}/{booking_id}/stock", json=body, headers=_auth(token))


def _dispatch(client: TestClient, token: str, lot_id: int, kg: str, **extra) -> dict:
    body = {"quantity_kg": kg, **extra}
    return client.post(f"{LOTS}/{lot_id}/dispatch", json=body, headers=_auth(token))


@pytest.fixture
def setup(isolated_client: TestClient) -> dict:
    """Operator + a customer with a confirmed 500 kg booking on a 1000 kg warehouse."""
    client = isolated_client
    op = _register(client, ["warehouse_operator"], "Operator")
    cust = _register(client, ["farmer"], "Customer")
    op_token, cust_token = _token(client, op["email"]), _token(client, cust["email"])
    wh = _warehouse(client, op_token, capacity="1000")
    booking = _confirmed_booking(client, op_token, cust_token, wh["id"], quantity="500")
    return {
        "op": op_token,
        "op_id": op["id"],
        "cust": cust_token,
        "cust_id": cust["id"],
        "wh": wh,
        "booking": booking,
    }


# --- the headline example -----------------------------------------------------


def test_receive_250_dispatch_100_leaves_150(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client

    received = _receive(client, setup["op"], setup["booking"]["id"], "250")
    assert received.status_code == 201, received.text
    lot = received.json()
    assert lot["crop"] == "onion"
    assert lot["grade"] == "A"
    assert Decimal(lot["received_kg"]) == Decimal("250")
    assert Decimal(lot["remaining_kg"]) == Decimal("250")
    assert lot["received_by"] == setup["op_id"]
    assert lot["created_at"]

    dispatched = _dispatch(client, setup["op"], lot["id"], "100")
    assert dispatched.status_code == 201, dispatched.text
    assert Decimal(dispatched.json()["remaining_kg"]) == Decimal("150")

    # Re-read: the remainder is derived from the movements, not remembered.
    again = client.get(f"{LOTS}/{lot['id']}", headers=_auth(setup["op"]))
    assert Decimal(again.json()["remaining_kg"]) == Decimal("150")

    # Both movements are recorded, with actor and time.
    moves = client.get(f"{LOTS}/{lot['id']}/movements", headers=_auth(setup["op"])).json()
    assert moves["total"] == 2
    kinds = [(m["direction"], Decimal(m["quantity_kg"])) for m in moves["items"]]
    assert kinds == [("out", Decimal("100")), ("in", Decimal("250"))]
    assert all(m["actor_id"] == setup["op_id"] and m["created_at"] for m in moves["items"])


def test_dispatch_whole_lot_leaves_zero(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    lot = _receive(client, setup["op"], setup["booking"]["id"], "250").json()
    assert _dispatch(client, setup["op"], lot["id"], "250").status_code == 201
    after = client.get(f"{LOTS}/{lot['id']}", headers=_auth(setup["op"])).json()
    assert Decimal(after["remaining_kg"]) == Decimal("0")


# --- outward rejects over-dispatch -------------------------------------------


def test_dispatch_above_remaining_is_refused(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    lot = _receive(client, setup["op"], setup["booking"]["id"], "250").json()
    assert _dispatch(client, setup["op"], lot["id"], "100").status_code == 201

    too_much = _dispatch(client, setup["op"], lot["id"], "151")
    assert too_much.status_code == 409, too_much.text
    assert "150" in too_much.json()["detail"]

    # Nothing was recorded by the refusal.
    after = client.get(f"{LOTS}/{lot['id']}", headers=_auth(setup["op"])).json()
    assert Decimal(after["remaining_kg"]) == Decimal("150")
    moves = client.get(f"{LOTS}/{lot['id']}/movements", headers=_auth(setup["op"])).json()
    assert moves["total"] == 2


# --- inward capacity: the booking's reservation ------------------------------


def test_inward_cannot_exceed_the_bookings_reservation(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    assert _receive(client, setup["op"], setup["booking"]["id"], "400").status_code == 201

    over = _receive(client, setup["op"], setup["booking"]["id"], "150")  # 400 + 150 > 500
    assert over.status_code == 409, over.text
    assert "500" in over.json()["detail"]

    # Exactly the remainder is still allowed.
    assert _receive(client, setup["op"], setup["booking"]["id"], "100").status_code == 201


def test_inward_requires_a_confirmed_booking(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    start = date.today() + timedelta(days=1)
    r = client.post(
        BOOKINGS,
        json={
            "warehouse_id": setup["wh"]["id"],
            "quantity_kg": "100",
            "start_date": start.isoformat(),
            "end_date": (start + timedelta(days=5)).isoformat(),
        },
        headers=_auth(setup["cust"]),
    )
    requested = r.json()
    refused = _receive(client, setup["op"], requested["id"], "50")
    assert refused.status_code == 409
    assert "confirmed" in refused.json()["detail"].lower()


# --- inward capacity: the warehouse's physical space -------------------------


def test_inward_cannot_exceed_physical_capacity(isolated_client: TestClient, setup: dict) -> None:
    """Booked capacity can be free while the warehouse is physically full.

    Confirmed bookings are themselves capped by capacity, so the only way free booked
    space coexists with a full floor is stock that outlived its booking. That is exactly
    the case the physical check exists for.
    """
    client = isolated_client
    wh = _warehouse(client, setup["op"], capacity="1000")

    # Stock arrived under a booking that has since ended, and it is still on the floor.
    past = _confirmed_booking(
        client,
        setup["op"],
        setup["cust"],
        wh["id"],
        quantity="1000",
        start=date.today() - timedelta(days=20),
        days=5,
        warehouse_token=setup["op"],
    )
    assert _receive(client, setup["op"], past["id"], "1000").status_code == 201

    # A fresh 200 kg booking is free to reserve today (no live booking occupies capacity),
    # but the warehouse physically holds 1000 kg already.
    fresh = _confirmed_booking(client, setup["op"], setup["cust"], wh["id"], quantity="200")

    over = _receive(client, setup["op"], fresh["id"], "50")
    assert over.status_code == 409, over.text
    detail = over.json()["detail"]
    assert "1000" in detail  # the physical capacity that is exhausted
    assert str(fresh["id"]) not in detail


def test_overdue_stock_still_counts_toward_capacity(isolated_client: TestClient, setup: dict) -> None:
    """An earlier booking that has ended keeps its stock on the floor and in the sums."""
    client = isolated_client
    # An earlier booking that already finished (fully in the past).
    past = _confirmed_booking(
        client,
        setup["op"],
        setup["cust"],
        setup["wh"]["id"],
        quantity="1000",
        start=date.today() - timedelta(days=20),
        days=5,
        warehouse_token=setup["op"],
    )
    assert past["end_date"] < date.today().isoformat()

    # Fill the 1000 kg warehouse with stock received under that ended booking.
    assert _receive(client, setup["op"], past["id"], "900").status_code == 201

    # A fresh booking could reserve capacity, but only 100 kg of space is physically left.
    # 100 kg is all that fits the booking cap anyway, so assert the physical limit directly.
    fresh = _confirmed_booking(
        client, setup["op"], setup["cust"], setup["wh"]["id"], quantity="150"
    )
    over = _receive(client, setup["op"], fresh["id"], "150")
    assert over.status_code == 409, over.text
    assert "900" in over.json()["detail"]

    assert _receive(client, setup["op"], fresh["id"], "100").status_code == 201


def test_capacity_edit_below_stored_stock_is_refused(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    # A warehouse with no other confirmed bookings, so only stored stock constrains this.
    wh = _warehouse(client, setup["op"], capacity="1000")
    booking = _confirmed_booking(client, setup["op"], setup["cust"], wh["id"], quantity="250")
    assert _receive(client, setup["op"], booking["id"], "250").status_code == 201

    below = client.patch(
        f"{WAREHOUSES}/{wh['id']}",
        json={"capacity_kg": "200"},
        headers=_auth(setup["op"]),
    )
    assert below.status_code == 409, below.text
    assert "250" in below.json()["detail"]

    # Down to exactly the stored amount is allowed.
    exact = client.patch(
        f"{WAREHOUSES}/{wh['id']}",
        json={"capacity_kg": "250"},
        headers=_auth(setup["op"]),
    )
    assert exact.status_code == 200, exact.text


# --- concurrency and retries --------------------------------------------------


def test_concurrent_receipts_do_not_overfill(isolated_client: TestClient, setup: dict) -> None:
    """Two 600 kg receipts against a 1000 kg warehouse: exactly one may succeed."""
    client = isolated_client
    wh = _warehouse(client, setup["op"], capacity="1000")
    booking = _confirmed_booking(client, setup["op"], setup["cust"], wh["id"], quantity="1000")

    results: list[tuple[int, str]] = []
    barrier = threading.Barrier(2)

    def send() -> None:
        barrier.wait(timeout=10)
        r = _receive(client, setup["op"], booking["id"], "600")
        results.append((r.status_code, r.text[:200]))

    threads = [threading.Thread(target=send) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "concurrent receipt deadlocked"

    codes = sorted(code for code, _ in results)
    assert codes == [201, 409], results

    with SessionLocal() as db:
        stored = sum(
            Decimal(lot.received_kg)
            for lot in db.scalars(
                select(StockLot).where(StockLot.warehouse_id == wh["id"])
            ).all()
        )
    assert stored == Decimal("600")


def test_repeated_receipt_with_same_key_stores_once(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    key = str(uuid.uuid4())

    first = _receive(client, setup["op"], setup["booking"]["id"], "250", idempotency_key=key)
    assert first.status_code == 201, first.text
    lot_id = first.json()["id"]

    for _ in range(3):
        retry = _receive(client, setup["op"], setup["booking"]["id"], "250", idempotency_key=key)
        assert retry.status_code in (200, 201), retry.text
        assert retry.json()["id"] == lot_id

    with SessionLocal() as db:
        lots = db.scalars(
            select(StockLot).where(StockLot.booking_id == setup["booking"]["id"])
        ).all()
        moves = db.scalars(select(StockMovement)).all()
    assert len(lots) == 1
    assert len(moves) == 1
    assert Decimal(lots[0].received_kg) == Decimal("250")


def test_repeated_dispatch_with_same_key_dispatches_once(
    isolated_client: TestClient, setup: dict
) -> None:
    client = isolated_client
    lot = _receive(client, setup["op"], setup["booking"]["id"], "250").json()
    key = str(uuid.uuid4())

    assert _dispatch(client, setup["op"], lot["id"], "100", idempotency_key=key).status_code in (200, 201)
    for _ in range(2):
        assert _dispatch(client, setup["op"], lot["id"], "100", idempotency_key=key).status_code in (200, 201)

    after = client.get(f"{LOTS}/{lot['id']}", headers=_auth(setup["op"])).json()
    assert Decimal(after["remaining_kg"]) == Decimal("150")


# --- access -------------------------------------------------------------------


def test_customer_reads_their_own_movements(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    lot = _receive(client, setup["op"], setup["booking"]["id"], "250").json()
    _dispatch(client, setup["op"], lot["id"], "100")

    mine = client.get("/api/v1/warehouse-stock/mine", headers=_auth(setup["cust"]))
    assert mine.status_code == 200, mine.text
    assert mine.json()["total"] == 2

    per_lot = client.get(f"{LOTS}/{lot['id']}/movements", headers=_auth(setup["cust"]))
    assert per_lot.status_code == 200
    assert per_lot.json()["total"] == 2

    lots = client.get(LOTS, headers=_auth(setup["cust"])).json()
    assert lots["total"] == 1
    assert lots["items"][0]["remaining_kg"] == "150.000"


def test_another_customer_and_another_operator_are_denied(
    isolated_client: TestClient, setup: dict
) -> None:
    client = isolated_client
    lot = _receive(client, setup["op"], setup["booking"]["id"], "250").json()

    stranger = _register(client, ["farmer"], "Stranger")
    stranger_token = _token(client, stranger["email"])

    # 404, never 403: the id is not confirmed to exist.
    assert client.get(f"{LOTS}/{lot['id']}", headers=_auth(stranger_token)).status_code == 404
    assert client.get(f"{LOTS}/{lot['id']}/movements", headers=_auth(stranger_token)).status_code == 404
    assert client.get("/api/v1/warehouse-stock/mine", headers=_auth(stranger_token)).json()["total"] == 0
    assert client.get(LOTS, headers=_auth(stranger_token)).json()["total"] == 0

    # Another operator can neither see nor dispatch it.
    other_op = _register(client, ["warehouse_operator"], "Other Op")
    other_token = _token(client, other_op["email"])
    assert client.get(f"{LOTS}/{lot['id']}", headers=_auth(other_token)).status_code == 404
    assert _dispatch(client, other_token, lot["id"], "10").status_code == 404
    assert (
        _receive(client, other_token, setup["booking"]["id"], "10").status_code == 404
    )

    # And the customer cannot act as the operator.
    assert _receive(client, setup["cust"], setup["booking"]["id"], "10").status_code == 403
    assert _dispatch(client, setup["cust"], lot["id"], "10").status_code == 403


def test_warehouse_summary(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    lot = _receive(client, setup["op"], setup["booking"]["id"], "250").json()
    _dispatch(client, setup["op"], lot["id"], "100")

    summary = client.get(f"{WAREHOUSES}/{setup['wh']['id']}/stock", headers=_auth(setup["op"]))
    assert summary.status_code == 200, summary.text
    body = summary.json()
    assert Decimal(body["stored_kg"]) == Decimal("150")
    assert Decimal(body["free_kg"]) == Decimal("850")
    assert body["lot_count"] == 1
