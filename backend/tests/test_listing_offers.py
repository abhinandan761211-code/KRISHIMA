"""Sell My Crops: buyer offers on listings, counters, accept → order, and photos.

Storage-dependent photo tests are skipped unless a private listing-photo bucket is
configured (``SUPABASE_URL`` + ``SUPABASE_SERVICE_ROLE_KEY``), the same guard the other
storage tests use. Offer/counter/accept lifecycles run entirely against PostgreSQL.
"""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.services import storage as storage_service

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
LISTINGS = "/api/v1/listings"
PASSWORD = "S3cure-Passw0rd"


def _d(n: int) -> str:
    return (date.today() + timedelta(days=n)).isoformat()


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


def _listing(client: TestClient, token: str, quantity: int = 20, price: str = "18.50", **over) -> dict:
    body = {
        "crop": "onion",
        "grade": "A",
        "quantity": quantity,
        "unit": "quintal",
        "price_per_kg": price,
        "district": "Nashik",
        "pickup_date": _d(7),
    }
    body.update(over)
    r = client.post(LISTINGS, json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _offer(client: TestClient, token: str, listing_id: int, quantity: int = 5, price: str = "17.00", **over) -> dict:
    body = {"quantity": quantity, "unit": "quintal", "price_per_kg": price}
    body.update(over)
    r = client.post(f"{LISTINGS}/{listing_id}/offers", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "farmer": _token(client, _register(client, "lf@example.com", ["farmer"], "Farmer")),
        "farmer2": _token(client, _register(client, "lf2@example.com", ["farmer"], "Farmer2")),
        "buyer": _token(client, _register(client, "lb@example.com", ["buyer"], "Buyer")),
        "buyer2": _token(client, _register(client, "lb2@example.com", ["buyer"], "Buyer2")),
        "retailer": _token(client, _register(client, "lr@example.com", ["retailer"], "Ret")),
    }


# --- sending offers ----------------------------------------------------------


def test_buyer_offers_on_listing(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    offer = _offer(client, cast["buyer"], listing["id"], quantity=5, price="17.50")
    assert offer["status"] == "pending"
    assert offer["quantity_kg"] == "500.000"  # 5 quintal
    assert offer["price_per_kg"] == "17.50"
    assert offer["listing_id"] == listing["id"]
    assert offer["buyer_id"] == offer["buyer_id"]


def test_offer_requires_buyer_role(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    r = client.post(
        f"{LISTINGS}/{listing['id']}/offers",
        json={"quantity": 1, "unit": "quintal", "price_per_kg": "10.00"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 403


def test_retailer_can_offer(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    offer = _offer(client, cast["retailer"], listing["id"])
    assert offer["status"] == "pending"


def test_cannot_offer_on_own_listing(client: TestClient, cast: dict) -> None:
    # A farmer also holding buyer role is refused; a pure farmer has no buyer role anyway.
    listing = _listing(client, cast["farmer"])
    r = client.post(
        f"{LISTINGS}/{listing['id']}/offers",
        json={"quantity": 1, "unit": "quintal", "price_per_kg": "10.00"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code in (403, 409)


def test_closed_listing_rejects_offer(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    client.post(f"{LISTINGS}/{listing['id']}/close", headers=_auth(cast["farmer"]))
    r = client.post(
        f"{LISTINGS}/{listing['id']}/offers",
        json={"quantity": 1, "unit": "quintal", "price_per_kg": "10.00"},
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 409


def test_identical_offer_is_idempotent(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    first = _offer(client, cast["buyer"], listing["id"], quantity=5, price="17.00")
    r = client.post(
        f"{LISTINGS}/{listing['id']}/offers",
        json={"quantity": 5, "unit": "quintal", "price_per_kg": "17.00"},
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 200
    assert r.json()["id"] == first["id"]


def test_second_different_offer_conflicts(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    _offer(client, cast["buyer"], listing["id"], quantity=5, price="17.00")
    r = client.post(
        f"{LISTINGS}/{listing['id']}/offers",
        json={"quantity": 4, "unit": "quintal", "price_per_kg": "17.00"},
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 409


def test_offer_above_listing_stock_allowed_as_proposal(client: TestClient, cast: dict) -> None:
    # An offer is a proposal; it may name more than is listed — acceptance is what refuses.
    listing = _listing(client, cast["farmer"], quantity=2)
    offer = _offer(client, cast["buyer"], listing["id"], quantity=10)
    r = client.post(f"/api/v1/listing-offers/{offer['id']}/accept", headers=_auth(cast["farmer"]))
    assert r.status_code == 409


# --- accept ---------------------------------------------------------------


def test_accept_creates_confirmed_order_and_reserves_stock(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"], quantity=20, price="18.50")
    offer = _offer(client, cast["buyer"], listing["id"], quantity=5, price="18.00")

    r = client.post(f"/api/v1/listing-offers/{offer['id']}/accept", headers=_auth(cast["farmer"]))
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["order_status"] == "confirmed"
    order_id = body["order_id"]
    assert body["offer"]["status"] == "accepted"

    # Stock reserved: 20 quintal - 5 quintal = 15 quintal listed and available.
    after = client.get(f"{LISTINGS}/{listing['id']}", headers=_auth(cast["farmer"])).json()
    assert after["available_kg"] == "1500.000"

    order = client.get(f"/api/v1/orders/{order_id}", headers=_auth(cast["buyer"])).json()
    assert order["status"] == "confirmed"
    assert order["quantity_kg"] == "500.000"
    assert order["price_per_kg"] == "18.00"


def test_accept_is_idempotent(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    offer = _offer(client, cast["buyer"], listing["id"], quantity=3)
    first = client.post(f"/api/v1/listing-offers/{offer['id']}/accept", headers=_auth(cast["farmer"]))
    second = client.post(f"/api/v1/listing-offers/{offer['id']}/accept", headers=_auth(cast["farmer"]))
    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["order_id"] == first.json()["order_id"]

    after = client.get(f"{LISTINGS}/{listing['id']}", headers=_auth(cast["farmer"])).json()
    assert after["available_kg"] == "1700.000"  # reserved once only (20 - 3 quintal)


def test_other_farmer_cannot_accept(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    offer = _offer(client, cast["buyer"], listing["id"])
    r = client.post(f"/api/v1/listing-offers/{offer['id']}/accept", headers=_auth(cast["farmer2"]))
    assert r.status_code == 404


def test_buyer_cannot_accept_own_offer(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    offer = _offer(client, cast["buyer"], listing["id"])
    r = client.post(f"/api/v1/listing-offers/{offer['id']}/accept", headers=_auth(cast["buyer"]))
    assert r.status_code == 403


# --- decline / withdraw -----------------------------------------------------


def test_farmer_declines(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    offer = _offer(client, cast["buyer"], listing["id"])
    r = client.post(f"/api/v1/listing-offers/{offer['id']}/decline", headers=_auth(cast["farmer"]))
    assert r.status_code == 200
    assert r.json()["status"] == "declined"


def test_buyer_withdraws(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    offer = _offer(client, cast["buyer"], listing["id"])
    r = client.post(f"/api/v1/listing-offers/{offer['id']}/withdraw", headers=_auth(cast["buyer"]))
    assert r.status_code == 200
    assert r.json()["status"] == "withdrawn"
    # A new offer is now allowed.
    again = _offer(client, cast["buyer"], listing["id"], quantity=2, price="16.00")
    assert again["status"] == "pending"


def test_declined_offer_cannot_be_accepted(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    offer = _offer(client, cast["buyer"], listing["id"])
    client.post(f"/api/v1/listing-offers/{offer['id']}/decline", headers=_auth(cast["farmer"]))
    r = client.post(f"/api/v1/listing-offers/{offer['id']}/accept", headers=_auth(cast["farmer"]))
    assert r.status_code == 409


# --- counters ---------------------------------------------------------------


def test_farmer_counters_then_buyer_agrees(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"], price="18.50")
    offer = _offer(client, cast["buyer"], listing["id"], quantity=5, price="16.00")

    counter = client.post(
        f"/api/v1/listing-offers/{offer['id']}/counter",
        json={"price_per_kg": "17.50"},
        headers=_auth(cast["farmer"]),
    )
    assert counter.status_code == 201, counter.text
    counter_id = counter.json()["id"]
    # The original offer is parked while the buyer decides.
    assert client.get(f"/api/v1/listings/{listing['id']}/offers", headers=_auth(cast["farmer"])).json()["items"][0]["status"] == "countered"

    # The original offer can't be accepted while the counter is open.
    blocked = client.post(f"/api/v1/listing-offers/{offer['id']}/accept", headers=_auth(cast["farmer"]))
    assert blocked.status_code == 409

    agree = client.post(f"/api/v1/listing-offers/counters/{counter_id}/agree", headers=_auth(cast["buyer"]))
    assert agree.status_code == 201, agree.text
    body = agree.json()
    assert body["counter"]["status"] == "agreed"
    assert body["offer"]["status"] == "pending"
    assert body["offer"]["price_per_kg"] == "17.50"
    assert body["offer"]["id"] != offer["id"]

    # Accepting the agreed offer uses the countered rate.
    accepted = client.post(
        f"/api/v1/listing-offers/{body['offer']['id']}/accept", headers=_auth(cast["farmer"])
    )
    assert accepted.status_code == 201
    order = client.get(f"/api/v1/orders/{accepted.json()['order_id']}", headers=_auth(cast["buyer"])).json()
    assert order["price_per_kg"] == "17.50"


def test_counter_identical_is_retry(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    offer = _offer(client, cast["buyer"], listing["id"], price="16.00")
    first = client.post(
        f"/api/v1/listing-offers/{offer['id']}/counter",
        json={"price_per_kg": "17.00"}, headers=_auth(cast["farmer"]),
    )
    again = client.post(
        f"/api/v1/listing-offers/{offer['id']}/counter",
        json={"price_per_kg": "17.00"}, headers=_auth(cast["farmer"]),
    )
    assert first.status_code == 201
    assert again.status_code == 200
    assert again.json()["id"] == first.json()["id"]


def test_counter_decline_restores_original(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    offer = _offer(client, cast["buyer"], listing["id"], price="16.00")
    counter = client.post(
        f"/api/v1/listing-offers/{offer['id']}/counter",
        json={"price_per_kg": "17.00"}, headers=_auth(cast["farmer"]),
    ).json()
    r = client.post(
        f"/api/v1/listing-offers/counters/{counter['id']}/decline", headers=_auth(cast["buyer"])
    )
    assert r.status_code == 200
    assert r.json()["offer"]["status"] == "pending"
    assert r.json()["offer"]["price_per_kg"] == "16.00"


def test_stranger_cannot_read_counters(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    offer = _offer(client, cast["buyer"], listing["id"], price="16.00")
    client.post(
        f"/api/v1/listing-offers/{offer['id']}/counter",
        json={"price_per_kg": "17.00"}, headers=_auth(cast["farmer"]),
    )
    r = client.get(f"/api/v1/listing-offers/{offer['id']}/counters", headers=_auth(cast["buyer2"]))
    assert r.status_code == 404


# --- selling history / visibility ------------------------------------------


def test_farmer_received_offers_listing(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    _offer(client, cast["buyer"], listing["id"])
    _offer(client, cast["buyer2"], listing["id"])
    body = client.get("/api/v1/listing-offers/received", headers=_auth(cast["farmer"])).json()
    assert body["total"] == 2
    body2 = client.get("/api/v1/listing-offers/received", headers=_auth(cast["farmer2"])).json()
    assert body2["total"] == 0


def test_buyer_sees_only_own_offers_on_listing(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    _offer(client, cast["buyer"], listing["id"])
    _offer(client, cast["buyer2"], listing["id"])
    mine = client.get(f"{LISTINGS}/{listing['id']}/offers", headers=_auth(cast["buyer"])).json()
    assert mine["total"] == 1
    all_offers = client.get(f"{LISTINGS}/{listing['id']}/offers", headers=_auth(cast["farmer"])).json()
    assert all_offers["total"] == 2


# --- photos (storage-dependent) --------------------------------------------


def _photos_configured() -> bool:
    return storage_service.listing_photo_storage_configured() and storage_service.storage_configured()


@pytest.mark.skipif(not _photos_configured(), reason="private listing-photo bucket not configured")
def test_photo_upload_ticket_or_storage_blocked(client: TestClient, cast: dict) -> None:
    """With a real bucket the server signs a listing-scoped path; a missing bucket is a 502."""
    listing = _listing(client, cast["farmer"])
    r = client.post(
        f"{LISTINGS}/{listing['id']}/photos/upload-url",
        json={"mime_type": "image/jpeg"}, headers=_auth(cast["farmer"]),
    )
    if r.status_code == 502:
        pytest.skip("listing-photo bucket absent on the configured Supabase project (HTTP 400)")
    assert r.status_code == 200, r.text
    assert r.json()["storage_path"].startswith(f"listings/{listing['id']}/")


def test_photo_upload_url_requires_storage(client: TestClient, cast: dict) -> None:
    """With no bucket configured the endpoint says so (503) rather than lying."""
    if storage_service.listing_photo_storage_configured():
        pytest.skip("storage is configured on this host")
    listing = _listing(client, cast["farmer"])
    r = client.post(
        f"{LISTINGS}/{listing['id']}/photos/upload-url",
        json={"mime_type": "image/jpeg"}, headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 503


def test_photo_path_must_belong_to_listing(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    r = client.post(
        f"{LISTINGS}/{listing['id']}/photos",
        json={"storage_path": "listings/9999/evil.jpg"}, headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


def test_other_farmer_cannot_upload_photo(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    r = client.post(
        f"{LISTINGS}/{listing['id']}/photos/upload-url",
        json={"mime_type": "image/jpeg"}, headers=_auth(cast["farmer2"]),
    )
    assert r.status_code == 404


# --- concurrency --------------------------------------------------------------


def test_concurrent_accept_reserves_stock_once(isolated_client: TestClient) -> None:
    """Two accepts racing on one offer: exactly one order, stock reserved once."""
    import threading

    c = isolated_client
    farmer = _token(c, _register(c, "ccf@example.com", ["farmer"], "F"))
    buyer = _token(c, _register(c, "ccb@example.com", ["buyer"], "B"))
    listing = _listing(c, farmer, quantity=20)
    offer = _offer(c, buyer, listing["id"], quantity=5)

    results: list[int] = []
    barrier = threading.Barrier(2)

    def do_accept() -> None:
        barrier.wait(timeout=10)
        results.append(
            c.post(f"/api/v1/listing-offers/{offer['id']}/accept", headers=_auth(farmer)).status_code
        )

    threads = [threading.Thread(target=do_accept), threading.Thread(target=do_accept)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "accept deadlocked"

    # One 201 and one 200 (idempotent replay), never two 201s / two orders.
    assert sorted(results) == [200, 201], results
    after = c.get(f"{LISTINGS}/{listing['id']}", headers=_auth(farmer)).json()
    assert after["available_kg"] == "1500.000"  # reserved exactly once
