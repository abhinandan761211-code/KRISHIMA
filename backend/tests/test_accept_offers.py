"""Phase 21 tests: accepting a farmer offer creates a confirmed order.

Focused groups: partial fulfilment, concurrent acceptance, repeated acceptance, cancellation.
Stock reservation and order history reuse the normal order logic, so these tests also assert
the inventory effects directly.
"""

import threading
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
REQUESTS = "/api/v1/purchase-requests"
LISTINGS = "/api/v1/listings"
ORDERS = "/api/v1/orders"
OFFERS = "/api/v1/offers"

PASSWORD = "S3cure-Passw0rd"
TODAY = date.today()
PICKUP = (TODAY + timedelta(days=7)).isoformat()
REQUIRED_BY = (TODAY + timedelta(days=10)).isoformat()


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


def _listing(client: TestClient, token: str, *, kg: str = "5000", price: str = "20.00") -> dict:
    r = client.post(
        LISTINGS,
        json={"crop": "onion", "grade": "A", "quantity": kg, "unit": "kg",
              "price_per_kg": price, "district": "Nashik", "pickup_date": PICKUP},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _request(client: TestClient, token: str, *, quantity: str = "2000", price: str = "18.50") -> dict:
    r = client.post(
        REQUESTS,
        json={"crop": "onion", "quantity": quantity, "unit": "kg", "district": "Nashik",
              "max_price_per_kg": price, "required_by": REQUIRED_BY},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _offer(
    client: TestClient, token: str, request_id: int, listing_id: int,
    *, quantity: str = "1000", price: str = "18.00",
) -> dict:
    r = client.post(
        f"{REQUESTS}/{request_id}/offers",
        json={"listing_id": listing_id, "quantity": quantity, "unit": "kg", "price_per_kg": price},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _accept(client: TestClient, token: str, offer_id: int):
    return client.post(f"{OFFERS}/{offer_id}/accept", headers=_auth(token))


def _stock(client: TestClient, token: str, listing_id: int) -> str:
    return client.get(f"{LISTINGS}/{listing_id}", headers=_auth(token)).json()["available_kg"]


def _remaining(client: TestClient, token: str, request_id: int) -> str:
    items = client.get(f"{REQUESTS}/mine", headers=_auth(token)).json()["items"]
    return next(i for i in items if i["id"] == request_id)["remaining_kg"]


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "buyer": _token(client, _register(client, "ac-buyer@example.com", ["buyer"], "B")),
        "buyer2": _token(client, _register(client, "ac-buyer2@example.com", ["retailer"], "B2")),
        "farmer": _token(client, _register(client, "ac-farmer@example.com", ["farmer"], "F")),
        "farmer2": _token(client, _register(client, "ac-farmer2@example.com", ["farmer"], "F2")),
    }


# --- the happy path ---------------------------------------------------------


def test_accept_creates_confirmed_order_with_agreed_price(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"], kg="5000", price="20.00")
    req = _request(client, cast["buyer"], quantity="2000", price="18.50")
    offer = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="1000", price="18.00")

    r = _accept(client, cast["buyer"], offer["id"])
    assert r.status_code == 201, r.text
    body = r.json()
    order = body["order"]

    assert order["status"] == "confirmed", "accepting must produce a confirmed order"
    assert order["quantity_kg"] == "1000.000"
    # The agreed price is the offer's, not the listing's current 20.00.
    assert order["price_per_kg"] == "18.00"
    assert order["total_amount"] == "18000.00"
    assert body["offer"]["status"] == "accepted"

    # Stock is reserved: 5000 - 1000.
    assert _stock(client, cast["farmer"], listing["id"]) == "4000.000"


def test_order_history_records_requested_then_confirmed(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    offer = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="500")

    order = _accept(client, cast["buyer"], offer["id"]).json()["order"]
    detail = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    assert [h["to_status"] for h in detail["history"]] == ["requested", "confirmed"]


def test_partial_fulfilment_reduces_remaining(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"], kg="5000")
    req = _request(client, cast["buyer"], quantity="2000")
    offer = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="1500")

    assert _remaining(client, cast["buyer"], req["id"]) == "2000.000"
    _accept(client, cast["buyer"], offer["id"])
    assert _remaining(client, cast["buyer"], req["id"]) == "500.000"


def test_two_partial_accepts_fill_the_request(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"], kg="5000")
    listing2 = _listing(client, cast["farmer2"], kg="5000")
    req = _request(client, cast["buyer"], quantity="2000")
    o1 = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="1200")
    _accept(client, cast["buyer"], o1["id"])
    o2 = _offer(client, cast["farmer2"], req["id"], listing2["id"], quantity="800")

    r = _accept(client, cast["buyer"], o2["id"])
    assert r.status_code == 201, r.text
    assert _remaining(client, cast["buyer"], req["id"]) == "0.000"


def test_fully_filled_request_hidden_from_farmer_search(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"], kg="5000")
    req = _request(client, cast["buyer"], quantity="1000")
    offer = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="1000")

    # Visible while it still needs something.
    assert client.get(REQUESTS, headers=_auth(cast["farmer2"])).json()["total"] == 1

    _accept(client, cast["buyer"], offer["id"])

    # Fully filled: gone from farmer search, still in the buyer's own history.
    assert client.get(REQUESTS, headers=_auth(cast["farmer2"])).json()["total"] == 0
    mine = client.get(f"{REQUESTS}/mine", headers=_auth(cast["buyer"])).json()
    assert mine["total"] == 1
    assert mine["items"][0]["remaining_kg"] == "0.000"


# --- checks made inside the transaction ------------------------------------


def test_accept_rejected_when_offer_exceeds_remaining(client: TestClient, cast: dict) -> None:
    l1 = _listing(client, cast["farmer"], kg="5000")
    l2 = _listing(client, cast["farmer2"], kg="5000")
    req = _request(client, cast["buyer"], quantity="1000")
    first = _offer(client, cast["farmer"], req["id"], l1["id"], quantity="800")
    # A second offer that no longer fits what is left.
    second = _offer(client, cast["farmer2"], req["id"], l2["id"], quantity="800")

    assert _accept(client, cast["buyer"], first["id"]).status_code == 201
    r = _accept(client, cast["buyer"], second["id"])
    assert r.status_code == 409
    assert "still needed" in r.json()["detail"]
    # The second listing was never touched.
    assert _stock(client, cast["farmer2"], l2["id"]) == "5000.000"


def test_accept_rejected_when_stock_ran_out(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"], kg="5000")
    req = _request(client, cast["buyer"], quantity="2000")
    offer = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="1500")

    # The farmer sells the stock elsewhere before the buyer accepts.
    other_req = _request(client, cast["buyer2"], quantity="5000", price="25.00")
    other_offer = _offer(client, cast["farmer"], other_req["id"], listing["id"], quantity="4000")
    assert _accept(client, cast["buyer2"], other_offer["id"]).status_code == 201

    r = _accept(client, cast["buyer"], offer["id"])
    assert r.status_code == 409
    assert "Insufficient stock" in r.json()["detail"]


def test_accept_rejected_when_price_now_over_budget(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"], price="25.00")
    req = _request(client, cast["buyer"], quantity="2000", price="20.00")
    offer = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="1000", price="19.00")

    # The buyer lowers the budget after the offer was made.
    r = client.patch(f"{REQUESTS}/{req['id']}", json={"max_price_per_kg": "18.00"}, headers=_auth(cast["buyer"]))
    assert r.status_code == 200, r.text

    acc = _accept(client, cast["buyer"], offer["id"])
    assert acc.status_code == 409
    assert "maximum" in acc.json()["detail"]
    assert _stock(client, cast["farmer"], listing["id"]) == "5000.000"


def test_accept_rejected_when_request_closed(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    offer = _offer(client, cast["farmer"], req["id"], listing["id"])

    client.post(f"{REQUESTS}/{req['id']}/close", headers=_auth(cast["buyer"]))

    r = _accept(client, cast["buyer"], offer["id"])
    assert r.status_code == 409
    assert "closed" in r.json()["detail"].lower()
    assert _stock(client, cast["farmer"], listing["id"]) == "5000.000"


def test_manually_closed_request_stays_closed_after_cancellation(client: TestClient, cast: dict) -> None:
    """A cancellation restores quantity, but never reopens a request the owner closed."""
    listing = _listing(client, cast["farmer"], kg="5000")
    req = _request(client, cast["buyer"], quantity="2000")
    offer = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="1000")
    order = _accept(client, cast["buyer"], offer["id"]).json()["order"]

    client.post(f"{REQUESTS}/{req['id']}/close", headers=_auth(cast["buyer"]))
    # Cancel the order that came from the (now closed) request.
    assert client.post(f"{ORDERS}/{order['id']}/cancel", headers=_auth(cast["buyer"])).status_code == 200

    mine = client.get(f"{REQUESTS}/mine", headers=_auth(cast["buyer"])).json()["items"][0]
    assert mine["status"] == "closed", "the owner's close must win"
    assert mine["remaining_kg"] == "2000.000", "the cancelled order stops counting"


# --- ownership --------------------------------------------------------------


def test_non_owner_cannot_accept(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    offer = _offer(client, cast["farmer"], req["id"], listing["id"])

    r = _accept(client, cast["buyer2"], offer["id"])
    assert r.status_code == 404
    # Nothing moved.
    assert _stock(client, cast["farmer"], listing["id"]) == "5000.000"
    assert client.get(f"{REQUESTS}/mine", headers=_auth(cast["buyer"])).json()["items"][0]["remaining_kg"] == "2000.000"


def test_farmer_cannot_accept_own_offer(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    offer = _offer(client, cast["farmer"], req["id"], listing["id"])
    # A farmer lacks the buyer/retailer role entirely.
    assert _accept(client, cast["farmer"], offer["id"]).status_code == 403


def test_anonymous_cannot_accept(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    offer = _offer(client, cast["farmer"], req["id"], listing["id"])
    assert client.post(f"{OFFERS}/{offer['id']}/accept").status_code == 401


# --- repeated acceptance ----------------------------------------------------


def test_repeated_acceptance_returns_same_order(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"], kg="5000")
    req = _request(client, cast["buyer"], quantity="2000")
    offer = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="1000")

    first = _accept(client, cast["buyer"], offer["id"])
    assert first.status_code == 201
    for _ in range(3):
        again = _accept(client, cast["buyer"], offer["id"])
        assert again.status_code == 200, "a retry is not a new resource"
        assert again.json()["order"]["id"] == first.json()["order"]["id"]

    # Reserved exactly once.
    assert _stock(client, cast["farmer"], listing["id"]) == "4000.000"
    assert _remaining(client, cast["buyer"], req["id"]) == "1000.000"

    # And exactly one order exists for the offer.
    mine = client.get(f"{ORDERS}/mine", headers=_auth(cast["buyer"])).json()
    assert mine["total"] == 1


def test_accepting_a_withdrawn_offer_is_rejected(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    offer = _offer(client, cast["farmer"], req["id"], listing["id"])
    client.post(f"{OFFERS}/{offer['id']}/withdraw", headers=_auth(cast["farmer"]))

    r = _accept(client, cast["buyer"], offer["id"])
    assert r.status_code == 409
    assert _stock(client, cast["farmer"], listing["id"]) == "5000.000"


# --- cancellation -----------------------------------------------------------


def test_cancelling_linked_order_releases_stock_and_restores_remaining(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"], kg="5000")
    req = _request(client, cast["buyer"], quantity="2000")
    offer = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="1200")
    order = _accept(client, cast["buyer"], offer["id"]).json()["order"]

    assert _stock(client, cast["farmer"], listing["id"]) == "3800.000"
    assert _remaining(client, cast["buyer"], req["id"]) == "800.000"

    r = client.post(f"{ORDERS}/{order['id']}/cancel", headers=_auth(cast["buyer"]))
    assert r.status_code == 200, r.text

    assert _stock(client, cast["farmer"], listing["id"]) == "5000.000"
    assert _remaining(client, cast["buyer"], req["id"]) == "2000.000"


def test_cancellation_restores_quantity_exactly_once(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"], kg="5000")
    req = _request(client, cast["buyer"], quantity="2000")
    offer = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="1000")
    order = _accept(client, cast["buyer"], offer["id"]).json()["order"]

    assert client.post(f"{ORDERS}/{order['id']}/cancel", headers=_auth(cast["buyer"])).status_code == 200
    # A second cancel is refused and changes nothing.
    assert client.post(f"{ORDERS}/{order['id']}/cancel", headers=_auth(cast["buyer"])).status_code == 409

    assert _stock(client, cast["farmer"], listing["id"]) == "5000.000"
    assert _remaining(client, cast["buyer"], req["id"]) == "2000.000"


def test_cancelled_order_reappears_in_farmer_search_when_unfilled(client: TestClient, cast: dict) -> None:
    """Filling a request hides it; cancelling the filling order brings it back."""
    listing = _listing(client, cast["farmer"], kg="5000")
    req = _request(client, cast["buyer"], quantity="1000")
    offer = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="1000")
    order = _accept(client, cast["buyer"], offer["id"]).json()["order"]

    assert client.get(REQUESTS, headers=_auth(cast["farmer2"])).json()["total"] == 0

    client.post(f"{ORDERS}/{order['id']}/cancel", headers=_auth(cast["buyer"]))
    assert client.get(REQUESTS, headers=_auth(cast["farmer2"])).json()["total"] == 1


# --- concurrency ------------------------------------------------------------


def test_concurrent_acceptance_of_two_offers_only_one_fits(
    isolated_client: TestClient, monkeypatch
) -> None:
    """Two offers that cannot both fit a 2,000 kg request, accepted at the same moment.

    Exactly one may create an order; the other is refused because the request is no longer
    big enough. Real pooled connections, so ``SELECT ... FOR UPDATE`` on the request row
    genuinely contends.

    The window between *reading* the remaining quantity and *writing* the order is widened
    on purpose. Without it the endpoint is fast enough that the two transactions rarely
    overlap, and the test would pass even if the lock were removed — verified by hand: with
    the lock gone and this delay present, both accepts behave as though the request were
    empty and both succeed (``[201, 201]``).
    """
    import time as _time

    from app.services import offer as offer_service

    real_remaining = offer_service.remaining_kg

    def slow_remaining(db, req):
        value = real_remaining(db, req)
        _time.sleep(0.3)  # hold the read window open
        return value

    monkeypatch.setattr(offer_service, "remaining_kg", slow_remaining)

    c = isolated_client
    buyer = _token(c, _register(c, "cc-buyer@example.com", ["buyer"], "B"))
    f1 = _token(c, _register(c, "cc-f1@example.com", ["farmer"], "F1"))
    f2 = _token(c, _register(c, "cc-f2@example.com", ["farmer"], "F2"))

    l1 = _listing(c, f1, kg="5000")
    l2 = _listing(c, f2, kg="5000")
    req = _request(c, buyer, quantity="2000")
    o1 = _offer(c, f1, req["id"], l1["id"], quantity="1500")
    o2 = _offer(c, f2, req["id"], l2["id"], quantity="1500")

    results: dict[str, int] = {}
    barrier = threading.Barrier(2)

    def attempt(name: str, offer_id: int) -> None:
        barrier.wait(timeout=10)
        results[name] = c.post(f"{OFFERS}/{offer_id}/accept", headers=_auth(buyer)).status_code

    threads = [
        threading.Thread(target=attempt, args=("a", o1["id"])),
        threading.Thread(target=attempt, args=("b", o2["id"])),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "acceptance deadlocked"

    assert sorted(results.values()) == [201, 409], f"one must win, one must conflict: {results}"
    assert _remaining(c, buyer, req["id"]) == "500.000"

    # Only the winning listing lost stock; the loser was never touched.
    stocks = sorted([_stock(c, f1, l1["id"]), _stock(c, f2, l2["id"])])
    assert stocks == ["3500.000", "5000.000"], stocks


def test_request_row_lock_serialises_two_readers(isolated_client: TestClient) -> None:
    """The accept transaction locks the request row, so a second acceptance cannot read the
    same *remaining* while the first is mid-flight.

    Tested at the SQL level on the same database the API uses: without ``FOR UPDATE`` both
    sessions acquire immediately and see the same value (the lost-update window that would
    let two offers both fit); with it the second blocks until the first commits.
    """
    import time

    from sqlalchemy import text

    from tests.conftest import _get_engine

    # Same engine the fixtures use (TEST_DATABASE_URL), not the app's own DATABASE_URL.
    engine = _get_engine()
    buyer = _token(isolated_client, _register(isolated_client, "lk-buyer@example.com", ["buyer"], "B"))
    req = _request(isolated_client, buyer, quantity="2000")

    def run(use_lock: bool) -> list[tuple[str, float]]:
        log: list[tuple[str, float]] = []
        barrier = threading.Barrier(2)
        sql = "select quantity_kg from purchase_requests where id = :i" + (
            " for update" if use_lock else ""
        )

        def one(name: str) -> None:
            with engine.connect() as conn:
                tx = conn.begin()
                t0 = time.time()
                conn.execute(text(sql), {"i": req["id"]}).scalar()
                log.append((name, time.time() - t0))
                try:
                    barrier.wait(timeout=3)
                except threading.BrokenBarrierError:
                    pass
                time.sleep(0.4)
                conn.execute(
                    text("update purchase_requests set notes = :n where id = :i"),
                    {"n": name, "i": req["id"]},
                )
                tx.commit()

        threads = [threading.Thread(target=one, args=(n,)) for n in ("a", "b")]
        for t in threads:
            t.start()
        for t in threads:
            t.join(20)
        return log

    unlocking = run(use_lock=False)
    # Both acquire while the other holds an *unlocked* read: the window is real.
    assert max(t for _, t in unlocking) < 0.3, unlocking

    locked = run(use_lock=True)
    # One of them had to wait for the other's transaction to commit.
    assert max(t for _, t in locked) > 0.3, locked


@pytest.mark.usefixtures("isolated_client")
def test_concurrent_accept_and_cancel_never_double_counts(isolated_client: TestClient) -> None:
    """An accept racing a cancel of the same order must leave a consistent state."""
    c = isolated_client
    buyer = _token(c, _register(c, "cx-buyer@example.com", ["buyer"], "B"))
    farmer = _token(c, _register(c, "cx-farmer@example.com", ["farmer"], "F"))

    listing = _listing(c, farmer, kg="5000")
    req = _request(c, buyer, quantity="2000")
    offer = _offer(c, farmer, req["id"], listing["id"], quantity="1000")
    order = _accept(c, buyer, offer["id"]).json()["order"]

    results: dict[str, int] = {}
    barrier = threading.Barrier(2)

    def cancel() -> None:
        barrier.wait(timeout=10)
        results["cancel"] = c.post(f"{ORDERS}/{order['id']}/cancel", headers=_auth(buyer)).status_code

    def reaccept() -> None:
        barrier.wait(timeout=10)
        results["reaccept"] = c.post(f"{OFFERS}/{offer['id']}/accept", headers=_auth(buyer)).status_code

    threads = [threading.Thread(target=cancel), threading.Thread(target=reaccept)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "accept/cancel deadlocked"

    # Whichever order they landed in, the invariants must hold.
    remaining = _remaining(c, buyer, req["id"])
    stock = _stock(c, farmer, listing["id"])
    final = c.get(f"{ORDERS}/{order['id']}", headers=_auth(buyer)).json()["status"]
    if final == "cancelled":
        assert remaining == "2000.000" and stock == "5000.000", (remaining, stock)
    else:
        assert remaining == "1000.000" and stock == "4000.000", (remaining, stock)
