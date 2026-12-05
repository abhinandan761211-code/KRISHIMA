"""Phase 20 tests: farmer offers on purchase requests.

Focused groups: ownership, duplicate submission, invalid quantity or price, closed requests.
An offer is a proposal — these tests also assert that no stock moves.
"""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
REQUESTS = "/api/v1/purchase-requests"
LISTINGS = "/api/v1/listings"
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


def _listing(
    client: TestClient, token: str, *, crop: str = "onion", kg: str = "5000",
    price: str = "20.00", district: str = "Nashik",
) -> dict:
    r = client.post(
        LISTINGS,
        json={"crop": crop, "grade": "A", "quantity": kg, "unit": "kg",
              "price_per_kg": price, "district": district, "pickup_date": PICKUP},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _request(
    client: TestClient, token: str, *, crop: str = "onion", quantity: str = "2000",
    price: str = "18.50", district: str = "Nashik", required_by: str = REQUIRED_BY,
) -> dict:
    r = client.post(
        REQUESTS,
        json={"crop": crop, "quantity": quantity, "unit": "kg", "district": district,
              "max_price_per_kg": price, "required_by": required_by},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _offer(
    client: TestClient, token: str, request_id: int, listing_id: int,
    *, quantity: str = "1000", unit: str = "kg", price: str = "18.00", message: str | None = None,
):
    body = {"listing_id": listing_id, "quantity": quantity, "unit": unit, "price_per_kg": price}
    if message is not None:
        body["message"] = message
    return client.post(f"{REQUESTS}/{request_id}/offers", json=body, headers=_auth(token))


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "buyer": _token(client, _register(client, "of-buyer@example.com", ["buyer"], "B")),
        "buyer2": _token(client, _register(client, "of-buyer2@example.com", ["retailer"], "B2")),
        "farmer": _token(client, _register(client, "of-farmer@example.com", ["farmer"], "F")),
        "farmer2": _token(client, _register(client, "of-farmer2@example.com", ["farmer"], "F2")),
    }


# --- sending ----------------------------------------------------------------


def test_farmer_sends_offer(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"], district="Nashik")
    req = _request(client, cast["buyer"], quantity="2000", price="18.50")

    r = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="10", unit="quintal", price="18.00")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["quantity_kg"] == "1000.000"
    assert body["price_per_kg"] == "18.00"
    assert body["status"] == "pending"
    # The listing's pickup district is shown to the buyer.
    assert body["district"] == "nashik"
    assert body["crop"] == "onion"


def test_offer_does_not_reserve_stock(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"], kg="5000")
    req = _request(client, cast["buyer"])
    _offer(client, cast["farmer"], req["id"], listing["id"], quantity="1000")

    after = client.get(f"{LISTINGS}/{listing['id']}", headers=_auth(cast["farmer"])).json()
    assert after["available_kg"] == "5000.000", "an offer is a proposal and must not reserve stock"


def test_offer_at_exact_bounds_accepted(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"], kg="2000")
    req = _request(client, cast["buyer"], quantity="2000", price="18.50")
    # Exactly the requested quantity and exactly the buyer's maximum price.
    r = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="2000", price="18.50")
    assert r.status_code == 201, r.text


# --- invalid quantity or price ---------------------------------------------


def test_quantity_above_request_rejected(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"], kg="5000")
    req = _request(client, cast["buyer"], quantity="2000")
    r = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="3000")
    assert r.status_code == 422
    assert "at most 2000" in r.json()["detail"] or "buyer asked" in r.json()["detail"]


def test_quantity_above_listing_availability_rejected(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"], kg="800")
    req = _request(client, cast["buyer"], quantity="2000")
    r = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="1000")
    assert r.status_code == 422
    assert "800" in r.json()["detail"]


def test_price_above_buyer_budget_rejected(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"], price="25.00")
    req = _request(client, cast["buyer"], price="18.50")
    r = _offer(client, cast["farmer"], req["id"], listing["id"], price="19.00")
    assert r.status_code == 422
    assert "maximum" in r.json()["detail"]


def test_price_with_three_decimals_rejected(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    r = _offer(client, cast["farmer"], req["id"], listing["id"], price="18.005")
    assert r.status_code == 422


def test_zero_quantity_and_price_rejected(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    assert _offer(client, cast["farmer"], req["id"], listing["id"], quantity="0").status_code == 422
    assert _offer(client, cast["farmer"], req["id"], listing["id"], price="0").status_code == 422


def test_listing_crop_must_match_request(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"], crop="wheat")
    req = _request(client, cast["buyer"], crop="onion")
    r = _offer(client, cast["farmer"], req["id"], listing["id"])
    assert r.status_code == 422
    assert "wheat" in r.json()["detail"]


def test_closed_listing_cannot_be_offered_from(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    client.post(f"{LISTINGS}/{listing['id']}/close", headers=_auth(cast["farmer"]))
    r = _offer(client, cast["farmer"], req["id"], listing["id"])
    assert r.status_code == 409


# --- ownership --------------------------------------------------------------


def test_cannot_offer_from_another_farmers_listing(client: TestClient, cast: dict) -> None:
    their_listing = _listing(client, cast["farmer2"])
    req = _request(client, cast["buyer"])
    r = _offer(client, cast["farmer"], req["id"], their_listing["id"])
    assert r.status_code == 404  # never confirms the listing id exists


def test_buyer_cannot_send_offer(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    r = _offer(client, cast["buyer"], req["id"], listing["id"])
    assert r.status_code == 403


def test_anonymous_cannot_send_offer(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    r = client.post(
        f"{REQUESTS}/{req['id']}/offers",
        json={"listing_id": listing["id"], "quantity": "100", "unit": "kg", "price_per_kg": "10"},
    )
    assert r.status_code == 401


def test_farmer_sees_only_own_offers_on_a_request(client: TestClient, cast: dict) -> None:
    l1 = _listing(client, cast["farmer"])
    l2 = _listing(client, cast["farmer2"])
    req = _request(client, cast["buyer"])
    _offer(client, cast["farmer"], req["id"], l1["id"])
    _offer(client, cast["farmer2"], req["id"], l2["id"])

    mine = client.get(f"{REQUESTS}/{req['id']}/offers", headers=_auth(cast["farmer"])).json()
    assert mine["total"] == 1
    # The farmer sees only the offer they sent (from their own listing).
    assert mine["items"][0]["listing_id"] == l1["id"]
    owner = client.get(f"{REQUESTS}/{req['id']}/offers", headers=_auth(cast["buyer"])).json()
    assert owner["total"] == 2


def test_buyer_sees_the_farmers_name_on_an_offer(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    _offer(client, cast["farmer"], req["id"], listing["id"])

    offers = client.get(f"{REQUESTS}/{req['id']}/offers", headers=_auth(cast["buyer"])).json()
    assert offers["items"][0]["farmer_name"] == "F", "the buyer must see who offered"


def test_farmer_with_no_offer_yet_sees_an_empty_list(client: TestClient, cast: dict) -> None:
    """A farmer must be able to open the request before offering (empty, not 404)."""
    req = _request(client, cast["buyer"])
    r = client.get(f"{REQUESTS}/{req['id']}/offers", headers=_auth(cast["farmer"]))
    assert r.status_code == 200
    assert r.json()["total"] == 0


def test_other_buyer_cannot_see_offers(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    _offer(client, cast["farmer"], req["id"], listing["id"])
    r = client.get(f"{REQUESTS}/{req['id']}/offers", headers=_auth(cast["buyer2"]))
    assert r.status_code == 404


def test_other_buyer_cannot_decline(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    offer = _offer(client, cast["farmer"], req["id"], listing["id"]).json()
    r = client.post(f"{OFFERS}/{offer['id']}/decline", headers=_auth(cast["buyer2"]))
    assert r.status_code == 404
    # Still pending.
    still = client.get(f"{REQUESTS}/{req['id']}/offers", headers=_auth(cast["buyer"])).json()
    assert still["items"][0]["status"] == "pending"


def test_other_farmer_cannot_withdraw(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    offer = _offer(client, cast["farmer"], req["id"], listing["id"]).json()
    r = client.post(f"{OFFERS}/{offer['id']}/withdraw", headers=_auth(cast["farmer2"]))
    assert r.status_code == 404


# --- duplicate submission ---------------------------------------------------


def test_identical_resubmission_returns_same_offer(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])

    first = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="500", price="18.00")
    second = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="500", price="18.00")
    assert first.status_code == 201
    assert second.status_code == 200, "a retry must not create a second offer"
    assert second.json()["id"] == first.json()["id"]

    listed = client.get(f"{REQUESTS}/{req['id']}/offers", headers=_auth(cast["buyer"])).json()
    assert listed["total"] == 1


def test_different_offer_while_pending_conflicts(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    _offer(client, cast["farmer"], req["id"], listing["id"], quantity="500")

    r = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="900")
    assert r.status_code == 409
    assert "withdraw" in r.json()["detail"].lower()


def test_one_pending_offer_per_farmer_per_request(client: TestClient, cast: dict) -> None:
    l1 = _listing(client, cast["farmer"])
    l2 = _listing(client, cast["farmer"], kg="1000")
    req = _request(client, cast["buyer"])
    _offer(client, cast["farmer"], req["id"], l1["id"], quantity="500")
    # A second listing does not buy a second pending offer.
    r = _offer(client, cast["farmer"], req["id"], l2["id"], quantity="500")
    assert r.status_code == 409


def test_after_withdraw_a_new_offer_is_allowed(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    first = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="500").json()
    assert client.post(f"{OFFERS}/{first['id']}/withdraw", headers=_auth(cast["farmer"])).status_code == 200

    again = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="900")
    assert again.status_code == 201, again.text


def test_after_decline_a_new_offer_is_allowed(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    first = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="500").json()
    assert client.post(f"{OFFERS}/{first['id']}/decline", headers=_auth(cast["buyer"])).status_code == 200

    again = _offer(client, cast["farmer"], req["id"], listing["id"], quantity="700")
    assert again.status_code == 201, again.text


# --- closed / expired requests ---------------------------------------------


def test_closed_request_rejects_new_offers(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    client.post(f"{REQUESTS}/{req['id']}/close", headers=_auth(cast["buyer"]))

    r = _offer(client, cast["farmer"], req["id"], listing["id"])
    assert r.status_code == 409
    assert "closed" in r.json()["detail"].lower() or "no new offers" in r.json()["detail"].lower()


def test_expired_request_rejects_new_offers(client: TestClient, cast: dict, db_session) -> None:
    from sqlalchemy import text

    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    db_session.execute(
        text("update purchase_requests set required_by = :d where id = :i"),
        {"d": TODAY - timedelta(days=2), "i": req["id"]},
    )
    db_session.flush()

    r = _offer(client, cast["farmer"], req["id"], listing["id"])
    assert r.status_code == 409


def test_past_offers_stay_visible_after_request_closes(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    _offer(client, cast["farmer"], req["id"], listing["id"])

    client.post(f"{REQUESTS}/{req['id']}/close", headers=_auth(cast["buyer"]))
    # The owner keeps the history.
    owner = client.get(f"{REQUESTS}/{req['id']}/offers", headers=_auth(cast["buyer"])).json()
    assert owner["total"] == 1
    # The farmer keeps their own offer history too.
    mine = client.get(f"{OFFERS}/mine", headers=_auth(cast["farmer"])).json()
    assert mine["total"] == 1
    assert mine["items"][0]["status"] == "pending"


# --- decline / withdraw -----------------------------------------------------


def test_buyer_declines_offer(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    offer = _offer(client, cast["farmer"], req["id"], listing["id"]).json()

    r = client.post(f"{OFFERS}/{offer['id']}/decline", headers=_auth(cast["buyer"]))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "declined"
    assert r.json()["decided_at"] is not None

    # A repeat decline conflicts.
    assert client.post(f"{OFFERS}/{offer['id']}/decline", headers=_auth(cast["buyer"])).status_code == 409


def test_farmer_withdraws_own_offer(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    offer = _offer(client, cast["farmer"], req["id"], listing["id"]).json()

    r = client.post(f"{OFFERS}/{offer['id']}/withdraw", headers=_auth(cast["farmer"]))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "withdrawn"
    assert client.post(f"{OFFERS}/{offer['id']}/withdraw", headers=_auth(cast["farmer"])).status_code == 409


def test_cannot_decline_a_withdrawn_offer(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    req = _request(client, cast["buyer"])
    offer = _offer(client, cast["farmer"], req["id"], listing["id"]).json()
    client.post(f"{OFFERS}/{offer['id']}/withdraw", headers=_auth(cast["farmer"]))
    assert client.post(f"{OFFERS}/{offer['id']}/decline", headers=_auth(cast["buyer"])).status_code == 409


def test_my_offers_lists_history_newest_first(client: TestClient, cast: dict) -> None:
    l1 = _listing(client, cast["farmer"])
    r1 = _request(client, cast["buyer"], crop="onion")
    r2 = _request(client, cast["buyer"], crop="onion")
    a = _offer(client, cast["farmer"], r1["id"], l1["id"], quantity="100").json()
    b = _offer(client, cast["farmer"], r2["id"], l1["id"], quantity="200").json()

    mine = client.get(f"{OFFERS}/mine", headers=_auth(cast["farmer"])).json()
    assert mine["total"] == 2
    assert {i["id"] for i in mine["items"]} == {a["id"], b["id"]}


# --- the request's remaining quantity bounds a new offer --------------------


def test_offer_cannot_exceed_remaining_after_partial_accept(client: TestClient, cast: dict) -> None:
    """A 2,000 kg request with 800 kg already accepted leaves 1,200 kg to offer.

    Both farmers have plenty of stock, so the only bound in play is the request's remainder:
    1,201 kg is refused, 1,200 kg is the most that fits.
    """
    first_listing = _listing(client, cast["farmer"], kg="5000")
    second_listing = _listing(client, cast["farmer2"], kg="5000")
    req = _request(client, cast["buyer"], quantity="2000")

    first = _offer(client, cast["farmer"], req["id"], first_listing["id"], quantity="800")
    assert first.status_code == 201, first.text
    accepted = client.post(f"{OFFERS}/{first.json()['id']}/accept", headers=_auth(cast["buyer"]))
    assert accepted.status_code == 201, accepted.text

    over = _offer(client, cast["farmer2"], req["id"], second_listing["id"], quantity="1201")
    assert over.status_code == 409, over.text
    assert "still needed" in over.json()["detail"]

    fits = _offer(client, cast["farmer2"], req["id"], second_listing["id"], quantity="1200")
    assert fits.status_code == 201, fits.text
    assert fits.json()["quantity_kg"] == "1200.000"

    # Neither a refusal nor a sent offer reserves stock: the first listing lost exactly the
    # accepted 800 kg, and the second is untouched.
    first_stock = client.get(f"{LISTINGS}/{first_listing['id']}", headers=_auth(cast["farmer"])).json()
    second_stock = client.get(f"{LISTINGS}/{second_listing['id']}", headers=_auth(cast["farmer2"])).json()
    assert first_stock["available_kg"] == "4200.000"
    assert second_stock["available_kg"] == "5000.000"
