"""Phase 18 tests: read-only Confirmed Crop Payments view inside Farmer Finance.

One row per crop order whose payment the **farmer confirmed**. ``crop_amount`` is the agreed
crop money and never includes the delivery charge; a harvest-linked sale is attributed to
its farm, everything else is *No farm linked*; the revenue total is separate from recorded
cash flow. Date filtering uses the **India** confirmation date.

Focused groups: pending payments, repeated confirmation, farm and date filters,
cross-account access.
"""

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
FARMS = "/api/v1/farms"
LISTINGS = "/api/v1/listings"
ORDERS = "/api/v1/orders"
FINANCE = "/api/v1/finance"
CONFIRMED = f"{FINANCE}/confirmed-payments"

PASSWORD = "S3cure-Passw0rd"
TODAY = date.today()
PICKUP = (TODAY + timedelta(days=7)).isoformat()


# --- setup helpers ----------------------------------------------------------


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


def _farm(client: TestClient, token: str, name: str = "Bhosari farm") -> dict:
    r = client.post(
        FARMS,
        json={"name": name, "village": "Bhosari", "district": "Nashik", "area": "20"},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _harvest_lot(client: TestClient, token: str, farm_id: int, kg: str = "5000") -> dict:
    r = client.post(
        f"{FARMS}/{farm_id}/cycles",
        json={"crop": "onion", "sowing_date": str(TODAY - timedelta(days=90)), "status": "growing", "area": "2"},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    r = client.post(
        "/api/v1/harvest-lots",
        json={"cycle_id": r.json()["id"], "grade": "A", "quantity": kg, "unit": "kg",
              "harvest_date": str(TODAY)},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _listing(
    client: TestClient, token: str, *, kg: str = "1000", price: str = "20.00",
    lot_id: int | None = None,
) -> dict:
    body = {
        "crop": "onion", "grade": "A", "quantity": kg, "unit": "kg",
        "price_per_kg": price, "district": "Nashik", "pickup_date": PICKUP,
    }
    if lot_id is not None:
        body["harvest_lot_id"] = lot_id
    r = client.post(LISTINGS, json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _order(client: TestClient, farmer: str, buyer: str, listing_id: int, kg: str = "100") -> dict:
    r = client.post(
        ORDERS, json={"listing_id": listing_id, "quantity": kg, "unit": "kg"}, headers=_auth(buyer)
    )
    assert r.status_code == 201, r.text
    order = r.json()
    assert client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(farmer)).status_code == 200
    return order


def _set_charge(client: TestClient, farmer: str, order: dict, charge: str) -> None:
    r = client.put(
        f"{ORDERS}/{order['id']}/payment/charge",
        json={"delivery_charge": charge},
        headers=_auth(farmer),
    )
    assert r.status_code == 200, r.text


def _submit_payment(client: TestClient, buyer: str, order: dict) -> None:
    total = client.get(f"{ORDERS}/{order['id']}/payment", headers=_auth(buyer)).json()["total_payable"]
    r = client.post(
        f"{ORDERS}/{order['id']}/payment",
        json={"method": "upi", "reference": "UTR Q18-0001", "expected_total": total},
        headers=_auth(buyer),
    )
    assert r.status_code == 201, r.text


def _confirm_payment(client: TestClient, farmer: str, order: dict):
    return client.post(f"{ORDERS}/{order['id']}/payment/confirm", headers=_auth(farmer))


def _paid_order(
    client: TestClient, farmer: str, buyer: str, *, lot_id: int | None = None,
    kg: str = "100", price: str = "20.00", charge: str | None = "350.00",
) -> dict:
    """A confirmed order whose payment the farmer has confirmed (₹2,000 crop @ ₹20/kg)."""
    listing = _listing(client, farmer, kg="1000", price=price, lot_id=lot_id)
    order = _order(client, farmer, buyer, listing["id"], kg=kg)
    if charge is not None:
        _set_charge(client, farmer, order, charge)
    _submit_payment(client, buyer, order)
    r = _confirm_payment(client, farmer, order)
    assert r.status_code in (200, 201), r.text
    return order


def _view(client: TestClient, token: str, **params):
    return client.get(CONFIRMED, params=params, headers=_auth(token))


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "farmer": _token(client, _register(client, "cp-farmer@example.com", ["farmer"], "F")),
        "other": _token(client, _register(client, "cp-other@example.com", ["farmer"], "O")),
        "buyer": _token(client, _register(client, "cp-buyer@example.com", ["buyer"], "B")),
        "buyer2": _token(client, _register(client, "cp-buyer2@example.com", ["retailer"], "B2")),
    }


# --- the headline case: crop amount excludes delivery ----------------------


def test_crop_amount_excludes_delivery_charge(client: TestClient, cast: dict) -> None:
    """₹2,000 crop order with a ₹350 delivery charge counts ₹2,000 as crop revenue."""
    _paid_order(client, cast["farmer"], cast["buyer"], kg="100", price="20.00", charge="350.00")

    body = _view(client, cast["farmer"]).json()
    assert body["entry_count"] == 1
    row = body["items"][0]
    assert row["crop_amount"] == "2000.00"
    assert row["delivery_charge"] == "350.00"
    assert body["confirmed_crop_revenue"] == "2000.00"
    assert body["confirmed_delivery_total"] == "350.00"


def test_revenue_total_is_sum_of_crop_amounts_only(client: TestClient, cast: dict) -> None:
    _paid_order(client, cast["farmer"], cast["buyer"], price="20.00", charge="350.00")   # 2000 crop
    _paid_order(client, cast["farmer"], cast["buyer2"], kg="150", price="20.00", charge="100.00")  # 3000 crop
    body = _view(client, cast["farmer"]).json()
    assert body["confirmed_crop_revenue"] == "5000.00"
    assert body["confirmed_delivery_total"] == "450.00"
    assert body["entry_count"] == 2


def test_no_charge_recorded_still_counts_crop(client: TestClient, cast: dict) -> None:
    # An agreed charge of 0 is a real amount (free delivery); only NULL means "not agreed".
    _paid_order(client, cast["farmer"], cast["buyer"], charge="0.00")
    body = _view(client, cast["farmer"]).json()
    assert body["items"][0]["crop_amount"] == "2000.00"
    assert body["items"][0]["delivery_charge"] == "0.00"
    assert body["confirmed_crop_revenue"] == "2000.00"
    assert body["confirmed_delivery_total"] == "0.00"


def test_separate_from_recorded_cash_flow(client: TestClient, cast: dict) -> None:
    """A manual 'crop sale' entry never changes the confirmed revenue total."""
    farm = _farm(client, cast["farmer"])
    _paid_order(client, cast["farmer"], cast["buyer"], charge="350.00")
    client.post(
        f"{FARMS}/{farm['id']}/finance",
        json={"entry_date": str(TODAY), "kind": "income", "category": "crop_sale", "amount": "9999.00"},
        headers=_auth(cast["farmer"]),
    )
    cash = client.get(FINANCE, headers=_auth(cast["farmer"])).json()["totals"]
    confirmed = _view(client, cast["farmer"]).json()
    assert cash["income"] == "9999.00"
    assert confirmed["confirmed_crop_revenue"] == "2000.00"


# --- accounting correctness at the DB level --------------------------------


def test_crop_amount_equals_order_total_in_db(client: TestClient, cast: dict) -> None:
    order = _paid_order(client, cast["farmer"], cast["buyer"], charge="350.00")
    body = _view(client, cast["farmer"]).json()
    assert body["items"][0]["order_id"] == order["id"]
    assert body["items"][0]["crop_amount"] == order["total_amount"] == "2000.00"


# --- pending payments -------------------------------------------------------


def test_pending_payment_is_not_listed(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    order = _order(client, cast["farmer"], cast["buyer"], listing["id"])
    _set_charge(client, cast["farmer"], order, "350.00")
    _submit_payment(client, cast["buyer"], order)  # payment_sent, NOT confirmed

    payment = client.get(f"{ORDERS}/{order['id']}/payment", headers=_auth(cast["farmer"])).json()
    assert payment["status"] == "payment_sent"

    body = _view(client, cast["farmer"]).json()
    assert body["entry_count"] == 0
    assert body["confirmed_crop_revenue"] == "0.00"


def test_unpaid_order_is_not_listed(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    _order(client, cast["farmer"], cast["buyer"], listing["id"])
    body = _view(client, cast["farmer"]).json()
    assert body["entry_count"] == 0


def test_order_without_any_payment_row_is_not_listed(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    _order(client, cast["farmer"], cast["buyer"], listing["id"])
    # No payment row exists at all; the join must simply not produce a row.
    assert _view(client, cast["farmer"]).json()["entry_count"] == 0


# --- repeated confirmation --------------------------------------------------


def test_repeated_confirmation_counts_once(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    order = _order(client, cast["farmer"], cast["buyer"], listing["id"])
    _set_charge(client, cast["farmer"], order, "350.00")
    _submit_payment(client, cast["buyer"], order)

    first = _confirm_payment(client, cast["farmer"], order)
    second = _confirm_payment(client, cast["farmer"], order)
    assert first.status_code in (200, 201)
    assert second.status_code == 200  # idempotent

    body = _view(client, cast["farmer"]).json()
    assert body["entry_count"] == 1, "a repeated confirmation must not add a second row"
    assert body["confirmed_crop_revenue"] == "2000.00"


def test_one_row_per_order_despite_payment_events(client: TestClient, cast: dict) -> None:
    order = _paid_order(client, cast["farmer"], cast["buyer"], charge="350.00")
    # The charge + submission + confirmation each wrote an event row; the view is per order.
    body = _view(client, cast["farmer"]).json()
    ids = [r["order_id"] for r in body["items"]]
    assert ids.count(order["id"]) == 1


# --- farm attribution -------------------------------------------------------


def test_harvest_linked_sale_attributed_to_farm(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"], name="River field")
    lot = _harvest_lot(client, cast["farmer"], farm["id"])
    _paid_order(client, cast["farmer"], cast["buyer"], lot_id=lot["id"], charge="350.00")

    row = _view(client, cast["farmer"]).json()["items"][0]
    assert row["farm_id"] == farm["id"]
    assert row["farm_name"] == "River field"
    assert row["farm_linked"] is True


def test_unlinked_sale_shows_no_farm_linked(client: TestClient, cast: dict) -> None:
    _paid_order(client, cast["farmer"], cast["buyer"], charge="350.00")
    row = _view(client, cast["farmer"]).json()["items"][0]
    assert row["farm_id"] is None
    assert row["farm_name"] == "No farm linked"
    assert row["farm_linked"] is False


def test_farm_filter_keeps_linked_and_drops_unlinked(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"], name="River field")
    lot = _harvest_lot(client, cast["farmer"], farm["id"])
    _paid_order(client, cast["farmer"], cast["buyer"], lot_id=lot["id"], kg="100")      # 2000 -> farm
    _paid_order(client, cast["farmer"], cast["buyer2"], kg="50")                        # 1000 -> unlinked

    all_rows = _view(client, cast["farmer"]).json()
    assert all_rows["entry_count"] == 2
    assert all_rows["confirmed_crop_revenue"] == "3000.00"

    only_farm = _view(client, cast["farmer"], farm_id=farm["id"]).json()
    assert only_farm["entry_count"] == 1
    assert only_farm["confirmed_crop_revenue"] == "2000.00"


def test_farm_filter_for_other_farm_returns_nothing(client: TestClient, cast: dict) -> None:
    farm_a = _farm(client, cast["farmer"], name="Farm A")
    lot_a = _harvest_lot(client, cast["farmer"], farm_a["id"])
    _paid_order(client, cast["farmer"], cast["buyer"], lot_id=lot_a["id"])
    farm_b = _farm(client, cast["farmer"], name="Farm B")

    body = _view(client, cast["farmer"], farm_id=farm_b["id"]).json()
    assert body["entry_count"] == 0
    assert body["confirmed_crop_revenue"] == "0.00"


def test_other_farmers_linked_sale_is_never_attributed(client: TestClient, cast: dict) -> None:
    """A harvest lot must belong to the caller for its farm to be used as a filter target."""
    their_farm = _farm(client, cast["other"], name="Their farm")
    their_lot = _harvest_lot(client, cast["other"], their_farm["id"])
    # The other farmer sells from their own lot to a buyer; our farmer is not involved.
    their_listing = _listing(client, cast["other"], lot_id=their_lot["id"])
    their_order = _order(client, cast["other"], cast["buyer2"], their_listing["id"])
    _set_charge(client, cast["other"], their_order, "100.00")
    _submit_payment(client, cast["buyer2"], their_order)
    _confirm_payment(client, cast["other"], their_order)

    assert _view(client, cast["farmer"]).json()["entry_count"] == 0


# --- date filters (India confirmation date) --------------------------------


def test_filters_on_confirmation_date(client: TestClient, cast: dict, db_session) -> None:
    order = _paid_order(client, cast["farmer"], cast["buyer"], charge="350.00")

    # Move the confirmation far back, then check inclusive range boundaries.
    past = datetime(2025, 3, 10, 12, 0, tzinfo=UTC)
    db_session.execute(
        text("update order_payments set confirmed_at = :t where order_id = :o"),
        {"t": past, "o": order["id"]},
    )
    db_session.flush()

    inside = _view(client, cast["farmer"], start_date="2025-03-01", end_date="2025-03-31").json()
    assert inside["entry_count"] == 1 and inside["confirmed_crop_revenue"] == "2000.00"

    # Exact boundary days are inclusive.
    assert _view(client, cast["farmer"], start_date="2025-03-10", end_date="2025-03-10").json()["entry_count"] == 1
    assert _view(client, cast["farmer"], start_date="2025-03-11", end_date="2025-03-31").json()["entry_count"] == 0
    assert _view(client, cast["farmer"], start_date="2025-03-01", end_date="2025-03-09").json()["entry_count"] == 0


def test_india_midnight_boundary(client: TestClient, cast: dict, db_session) -> None:
    """A confirmation at 02:00 IST on 5 Mar (20:30 UTC on 4 Mar) belongs to 5 Mar in India."""
    order = _paid_order(client, cast["farmer"], cast["buyer"], charge="350.00")
    # 2025-03-04 20:30Z == 2025-03-05 02:00 IST
    instant = datetime(2025, 3, 4, 20, 30, tzinfo=UTC)
    db_session.execute(
        text("update order_payments set confirmed_at = :t where order_id = :o"),
        {"t": instant, "o": order["id"]},
    )
    db_session.flush()

    on_5th = _view(client, cast["farmer"], start_date="2025-03-05", end_date="2025-03-05").json()
    assert on_5th["entry_count"] == 1, "India date must be used, not the UTC date"
    on_4th = _view(client, cast["farmer"], start_date="2025-03-04", end_date="2025-03-04").json()
    assert on_4th["entry_count"] == 0


def test_end_before_start_rejected(client: TestClient, cast: dict) -> None:
    r = _view(client, cast["farmer"], start_date="2025-04-01", end_date="2025-03-01")
    assert r.status_code == 422


def test_defaults_to_current_india_month(client: TestClient, cast: dict) -> None:
    _paid_order(client, cast["farmer"], cast["buyer"], charge="350.00")
    body = _view(client, cast["farmer"]).json()
    start = date.fromisoformat(body["start_date"])
    end = date.fromisoformat(body["end_date"])
    assert start.day == 1 and start.month == end.month
    assert start <= TODAY <= end
    assert body["entry_count"] == 1


# --- cross-account access ---------------------------------------------------


def test_scope_is_the_callers_own_sales(client: TestClient, cast: dict) -> None:
    _paid_order(client, cast["farmer"], cast["buyer"], charge="350.00")
    _paid_order(client, cast["other"], cast["buyer2"], charge="350.00", kg="10")

    ours = _view(client, cast["farmer"]).json()
    theirs = _view(client, cast["other"]).json()
    assert ours["confirmed_crop_revenue"] == "2000.00"
    assert theirs["confirmed_crop_revenue"] == "200.00"


def test_other_farmers_farm_filter_is_404(client: TestClient, cast: dict) -> None:
    their_farm = _farm(client, cast["other"], name="Their farm")
    r = _view(client, cast["farmer"], farm_id=their_farm["id"])
    assert r.status_code == 404


def test_buyer_cannot_read_the_view(client: TestClient, cast: dict) -> None:
    assert _view(client, cast["buyer"]).status_code == 403


def test_anonymous_rejected(client: TestClient) -> None:
    assert client.get(CONFIRMED).status_code == 401
