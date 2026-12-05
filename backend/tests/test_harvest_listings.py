"""Phase 15 tests: listings linked to harvest lots.

Run against a real PostgreSQL database (the concurrency test needs independent
connections). Allocations are serialised by ``SELECT ... FOR UPDATE`` on the lot row, and
the conditional ``UPDATE`` makes the stock check and the deduction one statement.

The scenario the feature was specified around: a 1,000 kg lot, two concurrent attempts to
list 600 kg — exactly one succeeds and the lot keeps exactly one allocation.
"""

import threading
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
FARMS = "/api/v1/farms"
LISTINGS = "/api/v1/listings"
ORDERS = "/api/v1/orders"
SHIPMENTS = "/api/v1/shipments"
LOTS = "/api/v1/harvest-lots"

TODAY = date.today()
PICKUP = (TODAY + timedelta(days=7)).isoformat()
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


def _cycle(client: TestClient, token: str, *, crop: str = "onion") -> dict:
    farm = client.post(
        FARMS,
        json={"name": f"{crop} farm", "village": "Bhosari", "district": "Nashik", "area": "5"},
        headers=_auth(token),
    )
    assert farm.status_code == 201, farm.text
    r = client.post(
        f"{FARMS}/{farm.json()['id']}/cycles",
        json={
            "crop": crop,
            "sowing_date": str(TODAY - timedelta(days=90)),
            "status": "growing",
            "area": "2",
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _lot(client: TestClient, token: str, cycle_id: int, kg: str = "1000") -> dict:
    r = client.post(
        LOTS,
        json={
            "cycle_id": cycle_id,
            "grade": "A",
            "quantity": kg,
            "unit": "kg",
            "harvest_date": str(TODAY),
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _listing_body(**overrides) -> dict:
    data = {
        "crop": "onion",
        "grade": "A",
        "quantity": "600",
        "unit": "kg",
        "price_per_kg": "18.50",
        "district": "Nashik",
        "pickup_date": PICKUP,
    }
    data.update(overrides)
    return data


def _list(client: TestClient, token: str, lot_id: int | None = None, **overrides) -> dict:
    body = _listing_body(**overrides)
    if lot_id is not None:
        body["harvest_lot_id"] = lot_id
    r = client.post(LISTINGS, json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _lot_stock(client: TestClient, token: str, lot_id: int) -> tuple[str, str, str]:
    """(quantity_kg, allocated_kg, available_kg) of a lot, read as its owner."""
    lot = client.get(f"{LOTS}/{lot_id}", headers=_auth(token)).json()
    return lot["quantity_kg"], lot["allocated_kg"], lot["available_kg"]


def _request(client: TestClient, token: str, listing_id: int, kg: str) -> dict:
    r = client.post(
        ORDERS, json={"listing_id": listing_id, "quantity": kg, "unit": "kg"}, headers=_auth(token)
    )
    assert r.status_code == 201, r.text
    return r.json()


def _deliver(client: TestClient, farmer: str, transporter: str, order_id: int) -> None:
    transporter_id = client.get("/api/v1/users/me", headers=_auth(transporter)).json()["id"]
    shipment = client.post(
        f"{ORDERS}/{order_id}/shipment",
        json={"transporter_id": transporter_id},
        headers=_auth(farmer),
    )
    assert shipment.status_code == 201, shipment.text
    for step in ("picked_up", "in_transit", "delivered"):
        r = client.patch(
            f"{SHIPMENTS}/{shipment.json()['id']}/status",
            json={"status": step},
            headers=_auth(transporter),
        )
        assert r.status_code == 200, r.text


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "farmer": _token(client, _register(client, "lf@example.com", ["farmer"], "F")),
        "other": _token(client, _register(client, "lo@example.com", ["farmer"], "O")),
        "buyer": _token(client, _register(client, "lb@example.com", ["buyer"], "B")),
        "transporter": _token(client, _register(client, "lt@example.com", ["transporter"], "T")),
    }


# --- allocation on create ---------------------------------------------------


def test_linked_listing_draws_from_lot(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    lot = _lot(client, cast["farmer"], cycle["id"], kg="1000")
    listing = _list(client, cast["farmer"], lot["id"], quantity="600")

    assert listing["harvest_lot_id"] == lot["id"]
    assert listing["allocated_kg"] == "600.000"
    assert _lot_stock(client, cast["farmer"], lot["id"]) == ("1000.000", "600.000", "400.000")


def test_cannot_list_more_than_lot_holds(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    lot = _lot(client, cast["farmer"], cycle["id"], kg="1000")
    r = client.post(
        LISTINGS, json=_listing_body(harvest_lot_id=lot["id"], quantity="1200"), headers=_auth(cast["farmer"])
    )
    assert r.status_code == 409
    assert "400.000 kg" in r.json()["detail"] or "1000" in r.json()["detail"]
    # Nothing was allocated by the failed attempt.
    assert _lot_stock(client, cast["farmer"], lot["id"]) == ("1000.000", "0.000", "1000.000")


def test_second_listing_gets_remaining_stock(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    lot = _lot(client, cast["farmer"], cycle["id"], kg="1000")
    _list(client, cast["farmer"], lot["id"], quantity="600")
    _list(client, cast["farmer"], lot["id"], quantity="400")
    assert _lot_stock(client, cast["farmer"], lot["id"]) == ("1000.000", "1000.000", "0.000")


def test_cannot_list_from_another_farmers_lot(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    lot = _lot(client, cast["farmer"], cycle["id"], kg="1000")
    r = client.post(
        LISTINGS, json=_listing_body(harvest_lot_id=lot["id"]), headers=_auth(cast["other"])
    )
    assert r.status_code == 404
    assert _lot_stock(client, cast["farmer"], lot["id"]) == ("1000.000", "0.000", "1000.000")


def test_lot_crop_must_match_listing(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"], crop="onion")
    lot = _lot(client, cast["farmer"], cycle["id"])
    r = client.post(
        LISTINGS,
        json=_listing_body(crop="wheat", harvest_lot_id=lot["id"]),
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


def test_unlinked_listing_leaves_lots_untouched(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    lot = _lot(client, cast["farmer"], cycle["id"], kg="1000")
    listing = _list(client, cast["farmer"], None, quantity="250")  # quotes off inventory
    assert listing["harvest_lot_id"] is None
    assert listing["allocated_kg"] == "0.000"
    assert _lot_stock(client, cast["farmer"], lot["id"]) == ("1000.000", "0.000", "1000.000")


# --- edits ------------------------------------------------------------------


def test_growing_listing_draws_more_from_lot(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    lot = _lot(client, cast["farmer"], cycle["id"], kg="1000")
    listing = _list(client, cast["farmer"], lot["id"], quantity="300")

    r = client.patch(f"{LISTINGS}/{listing['id']}", json={"quantity": "600", "unit": "kg"}, headers=_auth(cast["farmer"]))
    assert r.status_code == 200, r.text
    assert r.json()["allocated_kg"] == "600.000"
    assert _lot_stock(client, cast["farmer"], lot["id"]) == ("1000.000", "600.000", "400.000")


def test_growing_beyond_lot_is_refused(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    lot = _lot(client, cast["farmer"], cycle["id"], kg="1000")
    listing = _list(client, cast["farmer"], lot["id"], quantity="300")

    r = client.patch(f"{LISTINGS}/{listing['id']}", json={"quantity": "1500", "unit": "kg"}, headers=_auth(cast["farmer"]))
    assert r.status_code == 409
    # Unchanged on both sides.
    assert _lot_stock(client, cast["farmer"], lot["id"]) == ("1000.000", "300.000", "700.000")
    assert client.get(f"{LISTINGS}/{listing['id']}", headers=_auth(cast["farmer"])).json()["quantity_kg"] == "300.000"


def test_shrinking_listing_returns_stock(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    lot = _lot(client, cast["farmer"], cycle["id"], kg="1000")
    listing = _list(client, cast["farmer"], lot["id"], quantity="600")
    r = client.patch(f"{LISTINGS}/{listing['id']}", json={"quantity": "200", "unit": "kg"}, headers=_auth(cast["farmer"]))
    assert r.status_code == 200, r.text
    assert _lot_stock(client, cast["farmer"], lot["id"]) == ("1000.000", "200.000", "800.000")


def test_price_edit_does_not_touch_allocation(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    lot = _lot(client, cast["farmer"], cycle["id"], kg="1000")
    listing = _list(client, cast["farmer"], lot["id"], quantity="600")
    r = client.patch(f"{LISTINGS}/{listing['id']}", json={"price_per_kg": "21.00"}, headers=_auth(cast["farmer"]))
    assert r.status_code == 200, r.text
    assert _lot_stock(client, cast["farmer"], lot["id"]) == ("1000.000", "600.000", "400.000")


def test_quantity_edit_below_committed_still_refused(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    lot = _lot(client, cast["farmer"], cycle["id"], kg="1000")
    listing = _list(client, cast["farmer"], lot["id"], quantity="600")
    order = _request(client, cast["buyer"], listing["id"], "300")
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))

    r = client.patch(f"{LISTINGS}/{listing['id']}", json={"quantity": "200", "unit": "kg"}, headers=_auth(cast["farmer"]))
    assert r.status_code == 409
    assert "committed" in r.json()["detail"]
    assert _lot_stock(client, cast["farmer"], lot["id"]) == ("1000.000", "600.000", "400.000")


# --- closing ----------------------------------------------------------------


def test_closing_releases_unsold_stock(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    lot = _lot(client, cast["farmer"], cycle["id"], kg="1000")
    listing = _list(client, cast["farmer"], lot["id"], quantity="600")

    r = client.post(f"{LISTINGS}/{listing['id']}/close", headers=_auth(cast["farmer"]))
    assert r.status_code == 200, r.text
    # All 600 kg was unsold and unreserved, so the lot is free again.
    assert _lot_stock(client, cast["farmer"], lot["id"]) == ("1000.000", "0.000", "1000.000")
    # A closed listing holds nothing from the lot any more.
    assert client.get(f"{LISTINGS}/{listing['id']}", headers=_auth(cast["farmer"])).json()["allocated_kg"] == "0.000"


def test_closing_keeps_confirmed_stock_accounted(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    lot = _lot(client, cast["farmer"], cycle["id"], kg="1000")
    listing = _list(client, cast["farmer"], lot["id"], quantity="600")
    order = _request(client, cast["buyer"], listing["id"], "200")
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))

    client.post(f"{LISTINGS}/{listing['id']}/close", headers=_auth(cast["farmer"]))
    # 200 kg confirmed stays accounted for; the other 400 kg returns to the lot.
    assert _lot_stock(client, cast["farmer"], lot["id"]) == ("1000.000", "200.000", "800.000")


def test_double_close_does_not_release_twice(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    lot = _lot(client, cast["farmer"], cycle["id"], kg="1000")
    listing = _list(client, cast["farmer"], lot["id"], quantity="600")
    assert client.post(f"{LISTINGS}/{listing['id']}/close", headers=_auth(cast["farmer"])).status_code == 200
    again = client.post(f"{LISTINGS}/{listing['id']}/close", headers=_auth(cast["farmer"]))
    assert again.status_code == 409
    assert _lot_stock(client, cast["farmer"], lot["id"]) == ("1000.000", "0.000", "1000.000")


# --- cancellation keeps the lot in step -------------------------------------


def test_confirmed_cancel_releases_listing_stock_only(client: TestClient, cast: dict) -> None:
    """Cancelling a confirmed order restores the listing's *available* stock, not the lot.

    The lot's allocation is the listing's full quantity and stays that way while the
    listing is live; cancelling just makes that quantity sellable again on the listing.
    """
    cycle = _cycle(client, cast["farmer"])
    lot = _lot(client, cast["farmer"], cycle["id"], kg="1000")
    listing = _list(client, cast["farmer"], lot["id"], quantity="600")
    order = _request(client, cast["buyer"], listing["id"], "200")
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))

    assert client.get(f"{LISTINGS}/{listing['id']}", headers=_auth(cast["farmer"])).json()["available_kg"] == "400.000"

    r = client.post(f"{ORDERS}/{order['id']}/cancel", headers=_auth(cast["farmer"]))
    assert r.status_code == 200, r.text
    assert client.get(f"{LISTINGS}/{listing['id']}", headers=_auth(cast["farmer"])).json()["available_kg"] == "600.000"
    # The lot still holds the listing's 600 kg — nothing leaked back while live.
    assert _lot_stock(client, cast["farmer"], lot["id"]) == ("1000.000", "600.000", "400.000")


def test_close_after_cancel_releases_everything_once(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    lot = _lot(client, cast["farmer"], cycle["id"], kg="1000")
    listing = _list(client, cast["farmer"], lot["id"], quantity="600")
    order = _request(client, cast["buyer"], listing["id"], "200")
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
    client.post(f"{ORDERS}/{order['id']}/cancel", headers=_auth(cast["farmer"]))

    client.post(f"{LISTINGS}/{listing['id']}/close", headers=_auth(cast["farmer"]))
    assert _lot_stock(client, cast["farmer"], lot["id"]) == ("1000.000", "0.000", "1000.000")


# --- the specified lifecycle: record 1000, list 600, deliver 200, close => 800 -


def test_record_list_deliver_close_leaves_800_available(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    lot = _lot(client, cast["farmer"], cycle["id"], kg="1000")
    listing = _list(client, cast["farmer"], lot["id"], quantity="600")

    order = _request(client, cast["buyer"], listing["id"], "200")
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
    _deliver(client, cast["farmer"], cast["transporter"], order["id"])

    client.post(f"{LISTINGS}/{listing['id']}/close", headers=_auth(cast["farmer"]))

    quantity, allocated, available = _lot_stock(client, cast["farmer"], lot["id"])
    assert (quantity, allocated, available) == ("1000.000", "200.000", "800.000")
    # The summary the UI shows agrees.
    assert client.get(f"{LOTS}/summary", headers=_auth(cast["farmer"])).json()["available_kg"] == "800.000"


# --- concurrency ------------------------------------------------------------


def test_concurrent_listings_only_one_fits(isolated_client: TestClient) -> None:
    """1,000 kg lot, two concurrent attempts to list 600 kg: exactly one succeeds."""
    c = isolated_client
    farmer = _token(c, _register(c, "cf15@example.com", ["farmer"], "F"))
    cycle = _cycle(c, farmer)
    lot = _lot(c, farmer, cycle["id"], kg="1000")

    results: dict[str, int] = {}
    barrier = threading.Barrier(2)

    def attempt(name: str) -> None:
        barrier.wait(timeout=10)
        r = c.post(
            LISTINGS,
            json=_listing_body(harvest_lot_id=lot["id"], quantity="600"),
            headers=_auth(farmer),
        )
        results[name] = r.status_code

    threads = [threading.Thread(target=attempt, args=(n,)) for n in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "listing allocation deadlocked"

    assert sorted(results.values()) == [201, 409], f"expected one success, one conflict: {results}"
    assert _lot_stock(c, farmer, lot["id"]) == ("1000.000", "600.000", "400.000")

    # Only one listing exists against the lot, and it holds exactly 600 kg.
    mine = c.get(f"{LISTINGS}/mine", headers=_auth(farmer)).json()["items"]
    assert len(mine) == 1
    assert mine[0]["allocated_kg"] == "600.000"


# --- close-then-cancel: a cancelled order returns to the lot (Phase 15 fix) ---


def test_close_then_cancel_returns_order_stock_to_lot(client: TestClient, cast: dict) -> None:
    """The specified case: 1,000 kg lot, list 600, confirm 200, close, then cancel.

    After closing, the lot shows 800 kg available (the 200 kg confirmed is still
    accounted for). Cancelling that order before pickup returns its 200 kg to the lot,
    so the lot shows the full 1,000 kg again. A retried cancellation releases nothing.
    """
    cycle = _cycle(client, cast["farmer"])
    lot = _lot(client, cast["farmer"], cycle["id"], kg="1000")
    listing = _list(client, cast["farmer"], lot["id"], quantity="600")
    order = _request(client, cast["buyer"], listing["id"], "200")
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))

    client.post(f"{LISTINGS}/{listing['id']}/close", headers=_auth(cast["farmer"]))
    assert _lot_stock(client, cast["farmer"], lot["id"]) == ("1000.000", "200.000", "800.000")

    r = client.post(f"{ORDERS}/{order['id']}/cancel", headers=_auth(cast["farmer"]))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelled"
    assert _lot_stock(client, cast["farmer"], lot["id"]) == ("1000.000", "0.000", "1000.000")
    # The summary the Harvest card shows agrees.
    assert client.get(f"{LOTS}/summary", headers=_auth(cast["farmer"])).json()["available_kg"] == "1000.000"


def test_retried_cancellation_after_close_releases_once(client: TestClient, cast: dict) -> None:
    """A retried cancellation of a closed-listing order must not release stock twice."""
    cycle = _cycle(client, cast["farmer"])
    lot = _lot(client, cast["farmer"], cycle["id"], kg="1000")
    listing = _list(client, cast["farmer"], lot["id"], quantity="600")
    order = _request(client, cast["buyer"], listing["id"], "200")
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
    client.post(f"{LISTINGS}/{listing['id']}/close", headers=_auth(cast["farmer"]))

    first = client.post(f"{ORDERS}/{order['id']}/cancel", headers=_auth(cast["farmer"]))
    assert first.status_code == 200, first.text
    assert _lot_stock(client, cast["farmer"], lot["id"]) == ("1000.000", "0.000", "1000.000")

    again = client.post(f"{ORDERS}/{order['id']}/cancel", headers=_auth(cast["farmer"]))
    assert again.status_code == 409
    # Still exactly 1,000 kg: the second attempt released nothing.
    assert _lot_stock(client, cast["farmer"], lot["id"]) == ("1000.000", "0.000", "1000.000")


def test_delivered_order_still_leaves_800_after_close(client: TestClient, cast: dict) -> None:
    """A delivered order is not cancellable, so closing must keep leaving 800 kg.

    This is the regression guard for the closed-listing cancellation fix: only a live
    (cancellable) order returns stock to the lot; delivered goods stay accounted for.
    """
    cycle = _cycle(client, cast["farmer"])
    lot = _lot(client, cast["farmer"], cycle["id"], kg="1000")
    listing = _list(client, cast["farmer"], lot["id"], quantity="600")
    order = _request(client, cast["buyer"], listing["id"], "200")
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
    _deliver(client, cast["farmer"], cast["transporter"], order["id"])

    client.post(f"{LISTINGS}/{listing['id']}/close", headers=_auth(cast["farmer"]))
    assert _lot_stock(client, cast["farmer"], lot["id"]) == ("1000.000", "200.000", "800.000")

    # A delivered order can no longer be cancelled, so nothing returns to the lot.
    r = client.post(f"{ORDERS}/{order['id']}/cancel", headers=_auth(cast["farmer"]))
    assert r.status_code == 409
    assert _lot_stock(client, cast["farmer"], lot["id"]) == ("1000.000", "200.000", "800.000")


def test_cancel_on_active_listing_does_not_move_lot_allocation(client: TestClient, cast: dict) -> None:
    """An active listing keeps its lot allocation; cancelling only frees its stock to sell."""
    cycle = _cycle(client, cast["farmer"])
    lot = _lot(client, cast["farmer"], cycle["id"], kg="1000")
    listing = _list(client, cast["farmer"], lot["id"], quantity="600")
    order = _request(client, cast["buyer"], listing["id"], "200")
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))

    r = client.post(f"{ORDERS}/{order['id']}/cancel", headers=_auth(cast["farmer"]))
    assert r.status_code == 200, r.text
    assert _lot_stock(client, cast["farmer"], lot["id"]) == ("1000.000", "600.000", "400.000")
    open_listing = client.get(f"{LISTINGS}/{listing['id']}", headers=_auth(cast["farmer"])).json()
    assert open_listing["available_kg"] == "600.000"
