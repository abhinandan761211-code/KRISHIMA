"""Phase 23 tests: buyer counter-offers on an existing pending farmer offer.

A counter is **price-only** on an open proposal: the buyer proposes a revised INR/kg inside
the request's current budget. These tests cover the three things the feature turns on —
who may counter and who may answer (permissions), what a repeated submission does
(idempotency and the one-open-counter rule), and the full negotiation through to a single
confirmed order at the agreed rate.

Stock is only reserved by acceptance, so most tests also assert the listing's
``available_kg`` did not move while the negotiation was in progress.
"""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
REQUESTS = "/api/v1/purchase-requests"
LISTINGS = "/api/v1/listings"
ORDERS = "/api/v1/orders"
OFFERS = "/api/v1/offers"
COUNTERS = "/api/v1/counters"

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


def _listing(client: TestClient, token: str, *, kg: str = "5000", price: str = "22.00") -> dict:
    r = client.post(
        LISTINGS,
        json={"crop": "onion", "grade": "A", "quantity": kg, "unit": "kg",
              "price_per_kg": price, "district": "Nashik", "pickup_date": PICKUP},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _request(
    client: TestClient, token: str, *, quantity: str = "2000", price: str = "20.00"
) -> dict:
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
    *, quantity: str = "800", price: str = "18.00",
) -> dict:
    r = client.post(
        f"{REQUESTS}/{request_id}/offers",
        json={"listing_id": listing_id, "quantity": quantity, "unit": "kg", "price_per_kg": price},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _counter(client: TestClient, token: str, offer_id: int, *, price: str = "17.50", message=None):
    body: dict = {"price_per_kg": price}
    if message is not None:
        body["message"] = message
    return client.post(f"{OFFERS}/{offer_id}/counter", json=body, headers=_auth(token))


def _accept(client: TestClient, token: str, offer_id: int):
    return client.post(f"{OFFERS}/{offer_id}/accept", headers=_auth(token))


def _stock(client: TestClient, token: str, listing_id: int) -> str:
    return client.get(f"{LISTINGS}/{listing_id}", headers=_auth(token)).json()["available_kg"]


def _offers(client: TestClient, token: str, request_id: int) -> dict[int, dict]:
    items = client.get(f"{REQUESTS}/{request_id}/offers", headers=_auth(token)).json()["items"]
    return {i["id"]: i for i in items}


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "buyer": _token(client, _register(client, "co-buyer@example.com", ["buyer"], "B")),
        "buyer2": _token(client, _register(client, "co-buyer2@example.com", ["retailer"], "B2")),
        "farmer": _token(client, _register(client, "co-farmer@example.com", ["farmer"], "F")),
        "farmer2": _token(client, _register(client, "co-farmer2@example.com", ["farmer"], "F2")),
    }


@pytest.fixture
def deal(client: TestClient, cast: dict) -> dict:
    """The scenario from the brief: 800 kg offered at ₹18/kg on a ₹20/kg budget."""
    listing = _listing(client, cast["farmer"], kg="5000")
    req = _request(client, cast["buyer"], quantity="2000", price="20.00")
    offer = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="800", price="18.00")
    return {"listing": listing, "request": req, "offer": offer}


# --- the complete flow ------------------------------------------------------


def test_counter_flow_ends_in_one_confirmed_order_at_the_agreed_rate(
    client: TestClient, cast: dict, deal: dict
) -> None:
    """800 kg at ₹18/kg → buyer counters ₹17.50/kg → farmer agrees → buyer accepts.

    One confirmed order, 800 kg at ₹17.50, crop subtotal ₹14,000, and stock reserved once.
    """
    order_id = None

    # 1. Buyer counters the farmer's rate.
    r = _counter(client, cast["buyer"], deal["offer"]["id"], price="17.50")
    assert r.status_code == 201, r.text
    counter = r.json()
    assert counter["original_price_per_kg"] == "18.00", "the farmer's rate is kept"
    assert counter["proposed_price_per_kg"] == "17.50"
    assert counter["quantity_kg"] == "800.000", "a counter is price-only"
    assert counter["status"] == "open"
    assert counter["offer_id"] == deal["offer"]["id"]

    # While the counter is open the original offer cannot be accepted.
    blocked = _accept(client, cast["buyer"], deal["offer"]["id"])
    assert blocked.status_code == 409
    assert "counter" in blocked.json()["detail"].lower()
    assert _stock(client, cast["farmer"], deal["listing"]["id"]) == "5000.000"

    # 2. The farmer agrees: a NEW pending offer at the revised rate, original superseded.
    r = client.post(f"{COUNTERS}/{counter['id']}/agree", headers=_auth(cast["farmer"]))
    assert r.status_code == 201, r.text
    agreed = r.json()
    new_offer = agreed["offer"]
    assert new_offer["id"] != deal["offer"]["id"]
    assert new_offer["price_per_kg"] == "17.50"
    assert new_offer["quantity_kg"] == "800.000", "agreeing does not change the quantity"
    assert new_offer["status"] == "pending"
    assert agreed["counter"]["status"] == "agreed"
    assert agreed["counter"]["agreed_offer_id"] == new_offer["id"]
    # No stock moves on an agreement: an offer is still only a proposal.
    assert _stock(client, cast["farmer"], deal["listing"]["id"]) == "5000.000"

    history = _offers(client, cast["buyer"], deal["request"]["id"])
    assert history[deal["offer"]["id"]]["status"] == "superseded"
    assert history[deal["offer"]["id"]]["price_per_kg"] == "18.00", "the original rate stays"
    assert history[new_offer["id"]]["status"] == "pending"

    # 3. Buyer accepts the final offer: exactly one confirmed order.
    r = _accept(client, cast["buyer"], new_offer["id"])
    assert r.status_code == 201, r.text
    order = r.json()["order"]
    order_id = order["id"]
    assert order["status"] == "confirmed"
    assert order["quantity_kg"] == "800.000"
    assert order["price_per_kg"] == "17.50"
    assert order["total_amount"] == "14000.00", "800 kg × ₹17.50"
    assert r.json()["offer"]["status"] == "accepted"

    # Stock is reserved exactly once, and only now.
    assert _stock(client, cast["farmer"], deal["listing"]["id"]) == "4200.000"
    mine = client.get(f"{ORDERS}/mine", headers=_auth(cast["buyer"])).json()
    assert mine["total"] == 1, "one negotiation must produce one order"
    assert [o["id"] for o in mine["items"]] == [order_id]

    # A repeated acceptance is still a retry, not a second order.
    again = _accept(client, cast["buyer"], new_offer["id"])
    assert again.status_code == 200
    assert again.json()["order"]["id"] == order_id
    assert _stock(client, cast["farmer"], deal["listing"]["id"]) == "4200.000"


def test_history_keeps_every_rate_through_decline_then_agree(
    client: TestClient, cast: dict, deal: dict
) -> None:
    """A declined counter is kept, and a second negotiation still shows both rounds."""
    first = _counter(client, cast["buyer"], deal["offer"]["id"], price="17.50").json()
    r = client.post(f"{COUNTERS}/{first['id']}/decline", headers=_auth(cast["farmer"]))
    assert r.status_code == 200, r.text
    assert r.json()["counter"]["status"] == "declined"
    assert r.json()["offer"]["status"] == "pending"

    second = _counter(client, cast["buyer"], deal["offer"]["id"], price="17.75").json()
    assert second["original_price_per_kg"] == "18.00"
    client.post(f"{COUNTERS}/{second['id']}/agree", headers=_auth(cast["farmer"]))

    listed = client.get(
        f"{OFFERS}/{deal['offer']['id']}/counters", headers=_auth(cast["buyer"])
    ).json()
    assert [c["status"] for c in listed["items"]] == ["declined", "agreed"]
    assert [c["proposed_price_per_kg"] for c in listed["items"]] == ["17.50", "17.75"]
    assert all(c["original_price_per_kg"] == "18.00" for c in listed["items"])


# --- permissions ------------------------------------------------------------


def test_only_the_request_owner_can_counter(client: TestClient, cast: dict, deal: dict) -> None:
    r = _counter(client, cast["buyer2"], deal["offer"]["id"])
    assert r.status_code == 404, "another buyer's request is not confirmed to exist"
    # Nothing was opened: the offer is still plainly pending and acceptable.
    assert _offers(client, cast["buyer"], deal["request"]["id"])[deal["offer"]["id"]]["status"] == "pending"
    assert _accept(client, cast["buyer"], deal["offer"]["id"]).status_code == 201


def test_farmer_cannot_counter_own_offer(client: TestClient, cast: dict, deal: dict) -> None:
    # A farmer lacks the buyer/retailer role entirely.
    assert _counter(client, cast["farmer"], deal["offer"]["id"]).status_code == 403


def test_anonymous_cannot_counter(client: TestClient, deal: dict) -> None:
    r = client.post(f"{OFFERS}/{deal['offer']['id']}/counter", json={"price_per_kg": "17.50"})
    assert r.status_code == 401


def test_only_the_countered_farmer_can_agree_or_decline(
    client: TestClient, cast: dict, deal: dict
) -> None:
    counter = _counter(client, cast["buyer"], deal["offer"]["id"]).json()

    # Another farmer, and the buyer, cannot answer a counter that is not theirs.
    assert client.post(f"{COUNTERS}/{counter['id']}/agree", headers=_auth(cast["farmer2"])).status_code == 404
    assert client.post(f"{COUNTERS}/{counter['id']}/decline", headers=_auth(cast["farmer2"])).status_code == 404
    assert client.post(f"{COUNTERS}/{counter['id']}/agree", headers=_auth(cast["buyer"])).status_code == 403
    assert client.post(f"{COUNTERS}/{counter['id']}/decline", headers=_auth(cast["buyer"])).status_code == 403

    # Still open and unanswered, so the original offer is still blocked.
    assert _accept(client, cast["buyer"], deal["offer"]["id"]).status_code == 409
    listed = client.get(
        f"{OFFERS}/{deal['offer']['id']}/counters", headers=_auth(cast["farmer"])
    ).json()
    assert [c["status"] for c in listed["items"]] == ["open"]


def test_only_the_owner_can_withdraw_a_counter(client: TestClient, cast: dict, deal: dict) -> None:
    counter = _counter(client, cast["buyer"], deal["offer"]["id"]).json()
    assert client.post(f"{COUNTERS}/{counter['id']}/withdraw", headers=_auth(cast["buyer2"])).status_code == 404
    r = client.post(f"{COUNTERS}/{counter['id']}/withdraw", headers=_auth(cast["buyer"]))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "withdrawn"
    # Withdrawing hands the offer back.
    assert _offers(client, cast["buyer"], deal["request"]["id"])[deal["offer"]["id"]]["status"] == "pending"


# --- repeated requests ------------------------------------------------------


def test_identical_counter_is_a_retry(client: TestClient, cast: dict, deal: dict) -> None:
    first = _counter(client, cast["buyer"], deal["offer"]["id"], price="17.50")
    second = _counter(client, cast["buyer"], deal["offer"]["id"], price="17.50")
    assert first.status_code == 201
    assert second.status_code == 200, "a retry must not open a second counter"
    assert second.json()["id"] == first.json()["id"]

    listed = client.get(
        f"{OFFERS}/{deal['offer']['id']}/counters", headers=_auth(cast["buyer"])
    ).json()
    assert listed["total"] == 1


def test_different_counter_while_one_is_open_conflicts(
    client: TestClient, cast: dict, deal: dict
) -> None:
    _counter(client, cast["buyer"], deal["offer"]["id"], price="17.50")
    r = _counter(client, cast["buyer"], deal["offer"]["id"], price="17.00")
    assert r.status_code == 409
    assert "withdraw" in r.json()["detail"].lower()


def test_agreeing_twice_is_a_conflict(client: TestClient, cast: dict, deal: dict) -> None:
    counter = _counter(client, cast["buyer"], deal["offer"]["id"]).json()
    assert client.post(f"{COUNTERS}/{counter['id']}/agree", headers=_auth(cast["farmer"])).status_code == 201
    again = client.post(f"{COUNTERS}/{counter['id']}/agree", headers=_auth(cast["farmer"]))
    assert again.status_code == 409
    assert "already agreed" in again.json()["detail"].lower()
    # Only one replacement offer was ever written.
    statuses = sorted(o["status"] for o in _offers(client, cast["buyer"], deal["request"]["id"]).values())
    assert statuses == ["pending", "superseded"]


def test_counter_on_an_accepted_offer_is_a_conflict(
    client: TestClient, cast: dict, deal: dict
) -> None:
    assert _accept(client, cast["buyer"], deal["offer"]["id"]).status_code == 201
    r = _counter(client, cast["buyer"], deal["offer"]["id"], price="17.50")
    assert r.status_code == 409
    assert "already accepted" in r.json()["detail"]


def test_one_open_counter_per_offer_is_enforced_by_the_database(
    isolated_client: TestClient,
) -> None:
    """The service refuses a second open counter; the partial unique index backs it up.

    Uses real committed connections (``isolated_client``): the row must actually exist for
    the database to reject the duplicate, and a rolled-back transaction would not test it.
    """
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    from tests.conftest import _get_engine

    c = isolated_client
    buyer = _token(c, _register(c, "db-buyer@example.com", ["buyer"], "B"))
    farmer = _token(c, _register(c, "db-farmer@example.com", ["farmer"], "F"))
    listing = _listing(c, farmer)
    req = _request(c, buyer)
    offer = _offer(c, farmer, req["id"], listing["id"])
    assert _counter(c, buyer, offer["id"]).status_code == 201

    ids = c.get(f"{OFFERS}/{offer['id']}/counters", headers=_auth(buyer)).json()["items"][0]
    try:
        with pytest.raises(IntegrityError):
            with _get_engine().begin() as conn:
                conn.execute(
                    text(
                        "insert into offer_counters (offer_id, request_id, buyer_id, farmer_id, "
                        "original_price_per_kg, proposed_price_per_kg, quantity_kg, status) "
                        "values (:oid, :rid, 1, 1, 18.00, 17.00, 800, 'open')"
                    ),
                    {"oid": ids["offer_id"], "rid": ids["request_id"]},
                )
    finally:
        # ``isolated_client`` truncates on teardown, so nothing leaks into other tests.
        pass


# --- price rules and budget -------------------------------------------------


def test_counter_above_the_budget_is_rejected(client: TestClient, cast: dict, deal: dict) -> None:
    r = _counter(client, cast["buyer"], deal["offer"]["id"], price="20.01")
    assert r.status_code == 422
    assert "maximum" in r.json()["detail"]
    # A rejected counter must not park the offer.
    assert _offers(client, cast["buyer"], deal["request"]["id"])[deal["offer"]["id"]]["status"] == "pending"


def test_counter_at_exactly_the_budget_is_allowed(
    client: TestClient, cast: dict, deal: dict
) -> None:
    assert _counter(client, cast["buyer"], deal["offer"]["id"], price="20.00").status_code == 201


def test_counter_above_the_previously_agreed_budget_is_still_checked(
    client: TestClient, cast: dict, deal: dict
) -> None:
    """The budget is read at counter time, so lowering it closes countering."""
    r = client.patch(
        f"{REQUESTS}/{deal['request']['id']}",
        json={"max_price_per_kg": "17.00"},
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 200, r.text
    assert _counter(client, cast["buyer"], deal["offer"]["id"], price="17.50").status_code == 422


def test_lowered_budget_blocks_agreeing_buyers_old_rate(
    client: TestClient, cast: dict, deal: dict
) -> None:
    """A counter agreed after the budget drops cannot be accepted — the offer is the check."""
    counter = _counter(client, cast["buyer"], deal["offer"]["id"], price="19.00").json()
    # Budget drops below the agreed rate before the buyer accepts.
    client.patch(
        f"{REQUESTS}/{deal['request']['id']}",
        json={"max_price_per_kg": "18.00"},
        headers=_auth(cast["buyer"]),
    )
    agreed = client.post(f"{COUNTERS}/{counter['id']}/agree", headers=_auth(cast["farmer"]))
    assert agreed.status_code == 201, agreed.text
    r = _accept(client, cast["buyer"], agreed.json()["offer"]["id"])
    assert r.status_code == 409
    assert "maximum" in r.json()["detail"]
    assert _stock(client, cast["farmer"], deal["listing"]["id"]) == "5000.000"


def test_counter_same_as_offer_price_is_rejected(client: TestClient, cast: dict, deal: dict) -> None:
    r = _counter(client, cast["buyer"], deal["offer"]["id"], price="18.00")
    assert r.status_code == 422
    assert "different price" in r.json()["detail"]


def test_counter_price_with_three_decimals_is_rejected(
    client: TestClient, cast: dict, deal: dict
) -> None:
    assert _counter(client, cast["buyer"], deal["offer"]["id"], price="17.505").status_code == 422


# --- decline revives the original offer -------------------------------------


def test_declining_a_counter_makes_the_original_acceptable_again(
    client: TestClient, cast: dict, deal: dict
) -> None:
    counter = _counter(client, cast["buyer"], deal["offer"]["id"], price="17.50").json()
    assert _accept(client, cast["buyer"], deal["offer"]["id"]).status_code == 409

    r = client.post(f"{COUNTERS}/{counter['id']}/decline", headers=_auth(cast["farmer"]))
    assert r.status_code == 200, r.text
    assert r.json()["counter"]["status"] == "declined"
    assert r.json()["offer"]["id"] == deal["offer"]["id"]
    assert r.json()["offer"]["status"] == "pending"

    r = _accept(client, cast["buyer"], deal["offer"]["id"])
    assert r.status_code == 201, r.text
    assert r.json()["order"]["price_per_kg"] == "18.00", "the original rate is what was agreed"
    assert r.json()["order"]["total_amount"] == "14400.00"
    assert _stock(client, cast["farmer"], deal["listing"]["id"]) == "4200.000"


def test_declined_original_still_obeys_the_usual_acceptance_checks(
    client: TestClient, cast: dict, deal: dict
) -> None:
    """Declining re-opens the offer, but not the checks: a shrunk remainder still refuses."""
    counter = _counter(client, cast["buyer"], deal["offer"]["id"], price="17.50").json()
    # A second farmer fills most of the request while the counter is open.
    other_listing = _listing(client, cast["farmer2"], kg="5000")
    other = _offer(client, cast["farmer2"], deal["request"]["id"], other_listing["id"], quantity="1500")
    assert _accept(client, cast["buyer"], other["id"]).status_code == 201  # 500 kg left

    client.post(f"{COUNTERS}/{counter['id']}/decline", headers=_auth(cast["farmer"]))
    r = _accept(client, cast["buyer"], deal["offer"]["id"])
    assert r.status_code == 409
    assert "still needed" in r.json()["detail"]
    assert _stock(client, cast["farmer"], deal["listing"]["id"]) == "5000.000"


# --- interaction with the rest of the offer lifecycle -----------------------


def test_buyer_cannot_decline_or_withdraw_a_countered_offer(
    client: TestClient, cast: dict, deal: dict
) -> None:
    counter = _counter(client, cast["buyer"], deal["offer"]["id"]).json()
    decline = client.post(f"{OFFERS}/{deal['offer']['id']}/decline", headers=_auth(cast["buyer"]))
    assert decline.status_code == 409
    assert "counter" in decline.json()["detail"].lower()
    # The farmer may still withdraw the whole offer, which closes the open counter too.
    w = client.post(f"{OFFERS}/{deal['offer']['id']}/withdraw", headers=_auth(cast["farmer"]))
    assert w.status_code == 200, w.text
    listed = client.get(
        f"{OFFERS}/{deal['offer']['id']}/counters", headers=_auth(cast["buyer"])
    ).json()
    assert [c["status"] for c in listed["items"]] == ["withdrawn"]
    subsequent = client.post(f"{COUNTERS}/{counter['id']}/agree", headers=_auth(cast["farmer"]))
    assert subsequent.status_code == 409


def test_closed_request_blocks_countering(client: TestClient, cast: dict, deal: dict) -> None:
    client.post(f"{REQUESTS}/{deal['request']['id']}/close", headers=_auth(cast["buyer"]))
    r = _counter(client, cast["buyer"], deal["offer"]["id"], price="17.50")
    assert r.status_code == 409
    assert "closed" in r.json()["detail"].lower()


def test_closed_request_blocks_agreeing(client: TestClient, cast: dict, deal: dict) -> None:
    counter = _counter(client, cast["buyer"], deal["offer"]["id"]).json()
    client.post(f"{REQUESTS}/{deal['request']['id']}/close", headers=_auth(cast["buyer"]))
    r = client.post(f"{COUNTERS}/{counter['id']}/agree", headers=_auth(cast["farmer"]))
    assert r.status_code == 409
    assert "closed" in r.json()["detail"].lower()


def test_counter_visibility_is_limited_to_the_two_parties(
    client: TestClient, cast: dict, deal: dict
) -> None:
    assert _counter(client, cast["buyer"], deal["offer"]["id"]).status_code == 201
    url = f"{OFFERS}/{deal['offer']['id']}/counters"
    # Buyer (request owner) and the offered farmer can read it.
    assert client.get(url, headers=_auth(cast["buyer"])).status_code == 200
    assert client.get(url, headers=_auth(cast["farmer"])).status_code == 200
    # Anyone else cannot.
    assert client.get(url, headers=_auth(cast["buyer2"])).status_code == 404
    assert client.get(url, headers=_auth(cast["farmer2"])).status_code == 404
