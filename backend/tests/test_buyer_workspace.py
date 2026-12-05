"""Buyer Workspace: dashboard/spend, supplier view, quality records, mandi gate, summaries.

Covers the gaps implemented on top of the existing order/payment/issue APIs. The direct-order,
offer, negotiation and concurrency lifecycles are exercised by ``test_orders.py``,
``test_listing_offers.py`` and ``test_offers.py``; here we assert the buyer-facing workspace
reads and the new order-linked quality records.
"""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
LISTINGS = "/api/v1/listings"
ORDERS = "/api/v1/orders"
PASSWORD = "S3cure-Passw0rd"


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


def _listing(client: TestClient, token: str, **over) -> dict:
    body = {
        "crop": "onion",
        "grade": "A",
        "quantity": 50,
        "unit": "quintal",
        "price_per_kg": "20.00",
        "district": "Nashik",
        "pickup_date": (date.today() + timedelta(days=7)).isoformat(),
    }
    body.update(over)
    r = client.post(LISTINGS, json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _order(client: TestClient, cast: dict, listing: dict, *, kg: str = "100", confirm: bool = True) -> dict:
    r = client.post(
        ORDERS,
        json={"listing_id": listing["id"], "quantity": kg, "unit": "kg"},
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 201, r.text
    order = r.json()
    if confirm:
        c = client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
        assert c.status_code == 200, c.text
    return order


def _paid_order(client: TestClient, cast: dict, listing: dict, *, kg: str = "100") -> dict:
    """Confirmed order with a confirmed manual payment — the basis of 'recorded spend'."""
    order = _order(client, cast, listing, kg=kg)
    client.put(
        f"{ORDERS}/{order['id']}/payment/charge",
        json={"delivery_charge": "100.00"},
        headers=_auth(cast["farmer"]),
    )
    summary = client.get(f"{ORDERS}/{order['id']}/payment", headers=_auth(cast["buyer"])).json()
    r = client.post(
        f"{ORDERS}/{order['id']}/payment",
        json={"method": "upi", "reference": "UTR 1234567", "expected_total": summary["total_payable"]},
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 201, r.text
    c = client.post(f"{ORDERS}/{order['id']}/payment/confirm", headers=_auth(cast["farmer"]))
    assert c.status_code == 201, c.text
    return order


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "farmer": _token(client, _register(client, "bwf@example.com", ["farmer"], "Farmer")),
        "buyer": _token(client, _register(client, "bwb@example.com", ["buyer"], "Buyer")),
        "buyer2": _token(client, _register(client, "bwb2@example.com", ["buyer"], "Buyer2")),
        "retailer": _token(client, _register(client, "bwr@example.com", ["retailer"], "Ret")),
    }


# --- module 1: comparison + buyer purchases ----------------------------------


def test_listing_search_normalises_price_per_kg(client: TestClient, cast: dict) -> None:
    """A listing entered in quintals still compares on INR/kg, with available stock."""
    _listing(client, cast["farmer"], quantity=2, unit="quintal", price_per_kg="21.00")
    body = client.get(
        LISTINGS, params={"crop": "onion", "district": "Nashik"}, headers=_auth(cast["buyer"])
    ).json()
    assert body["total"] == 1
    item = body["items"][0]
    assert item["price_per_kg"] == "21.00"
    assert item["available_kg"] == "200.000"  # 2 quintal normalised to kg
    assert item["grade"] == "A"


def test_buyer_purchases_active_and_completed(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    order = _order(client, cast, listing)  # confirmed = active
    active = client.get("/api/v1/buyer/purchases", params={"state": "active"}, headers=_auth(cast["buyer"])).json()
    assert active["total"] == 1
    assert active["items"][0]["order_id"] == order["id"]
    assert active["items"][0]["shipment_status"] is None
    assert active["items"][0]["payment_status"] == "unpaid"

    completed = client.get("/api/v1/buyer/purchases", params={"state": "completed"}, headers=_auth(cast["buyer"])).json()
    assert completed["total"] == 0


def test_purchases_are_buyer_scoped(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    _order(client, cast, listing)
    other = client.get("/api/v1/buyer/purchases", headers=_auth(cast["buyer2"])).json()
    assert other["total"] == 0


# --- module 2: dashboard + spend + supplier profile --------------------------


def test_dashboard_counts_and_spend(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    _order(client, cast, listing, kg="100")  # active, unpaid
    paid = _paid_order(client, cast, listing, kg="100")

    dash = client.get("/api/v1/buyer/dashboard", headers=_auth(cast["buyer"])).json()
    assert dash["counts"]["active"] == 2
    assert dash["counts"]["requested"] == 0
    assert dash["counts"]["confirmed"] == 2
    # Only the confirmed payment counts: produce 100kg * 20 = 2000 + delivery 100 = 2100.
    assert dash["spend"]["recorded_spend"] == "2100.00"
    assert dash["spend"]["orders_paid"] == 1
    assert dash["spend"]["payments_awaiting_farmer_confirmation"] == 0
    # An action is needed on both (awaiting transport / record payment).
    assert dash["counts"]["needs_action"] >= 1
    _ = paid


def test_spend_does_not_double_count(client: TestClient, cast: dict) -> None:
    """One payment row per order; re-reading the dashboard never inflates the total."""
    listing = _listing(client, cast["farmer"])
    _paid_order(client, cast, listing, kg="100")
    first = client.get("/api/v1/buyer/spend", headers=_auth(cast["buyer"])).json()
    second = client.get("/api/v1/buyer/spend", headers=_auth(cast["buyer"])).json()
    assert first["recorded_spend"] == second["recorded_spend"] == "2100.00"
    assert first["orders_paid"] == 1


def test_spend_date_filter(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    _paid_order(client, cast, listing)
    today = date.today().isoformat()
    inside = client.get(
        "/api/v1/buyer/spend", params={"date_from": today, "date_to": today}, headers=_auth(cast["buyer"])
    ).json()
    assert inside["orders_paid"] == 1
    # A window that ends before today excludes the order placed today.
    past = (date.today() - timedelta(days=5)).isoformat()
    outside = client.get(
        "/api/v1/buyer/spend", params={"date_to": past}, headers=_auth(cast["buyer"])
    ).json()
    assert outside["orders_paid"] == 0
    assert outside["recorded_spend"] == "0.00"


def test_public_farmer_profile_fields(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    farmer_id = listing["farmer_id"]
    profile = client.get(f"/api/v1/farmers/{farmer_id}/public-profile", headers=_auth(cast["buyer"])).json()
    assert profile["farmer_id"] == farmer_id
    assert profile["name"] == "Farmer"
    assert profile["active_listing_count"] == 1
    assert "nashik" in profile["districts"]
    # No verification process exists, so the badge is null rather than fabricated.
    assert profile["verified"] is None
    # Public fields only — never email or password.
    assert "email" not in profile and "password" not in profile


def test_saved_suppliers_ownership(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    fid = listing["farmer_id"]
    save = client.post("/api/v1/saved-suppliers", json={"supplier_id": fid}, headers=_auth(cast["buyer"]))
    assert save.status_code == 201, save.text
    mine = client.get("/api/v1/saved-suppliers", headers=_auth(cast["buyer"])).json()
    assert len(mine) == 1
    other = client.get("/api/v1/saved-suppliers", headers=_auth(cast["buyer2"])).json()
    assert other == []


# --- module 3: quality records ----------------------------------------------


def test_inspection_lifecycle_party_only(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    order = _order(client, cast, listing)
    r = client.post(
        f"{ORDERS}/{order['id']}/inspections",
        json={"inspector_name": "Agri Lab", "result": "passed", "grade": "A", "notes": "Clean lot"},
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["result"] == "passed" and body["grade"] == "A"

    # Farmer (the other party) can read it; a stranger cannot.
    got = client.get(f"{ORDERS}/{order['id']}/inspections", headers=_auth(cast["farmer"])).json()
    assert len(got) == 1
    stranger = client.get(f"{ORDERS}/{order['id']}/inspections", headers=_auth(cast["buyer2"]))
    assert stranger.status_code == 404


def test_inspection_requires_confirmed_order(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    order = _order(client, cast, listing, confirm=False)  # still requested
    r = client.post(
        f"{ORDERS}/{order['id']}/inspections",
        json={"inspector_name": "X", "result": "pending"},
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 409


def test_certificate_lifecycle_and_validation(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    order = _order(client, cast, listing)
    ok = client.post(
        f"{ORDERS}/{order['id']}/certificates",
        json={"kind": "organic", "issuer": "Soil Association", "valid_from": "2026-01-01", "valid_until": "2026-12-31"},
        headers=_auth(cast["farmer"]),
    )
    assert ok.status_code == 201, ok.text
    bad_window = client.post(
        f"{ORDERS}/{order['id']}/certificates",
        json={"kind": "lab_test", "issuer": "Lab", "valid_from": "2026-12-31", "valid_until": "2026-01-01"},
        headers=_auth(cast["farmer"]),
    )
    assert bad_window.status_code == 422
    bad_kind = client.post(
        f"{ORDERS}/{order['id']}/certificates",
        json={"kind": "nonsense", "issuer": "Lab"},
        headers=_auth(cast["farmer"]),
    )
    assert bad_kind.status_code == 422


def test_attachment_requires_mime_and_proofs_prefix(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    order = _order(client, cast, listing)
    no_mime = client.post(
        f"{ORDERS}/{order['id']}/inspections",
        json={"inspector_name": "X", "result": "passed", "storage_path": "proofs/1/2/a.jpg"},
        headers=_auth(cast["buyer"]),
    )
    assert no_mime.status_code == 422
    wrong_prefix = client.post(
        f"{ORDERS}/{order['id']}/inspections",
        json={"inspector_name": "X", "result": "passed", "storage_path": "elsewhere/a.jpg", "mime_type": "image/jpeg"},
        headers=_auth(cast["buyer"]),
    )
    assert wrong_prefix.status_code == 422


# --- module 4: mandi gate + issue categories --------------------------------


def test_mandi_prices_reports_blocked_not_fake(client: TestClient, cast: dict) -> None:
    body = client.get(
        "/api/v1/buyer/mandi-prices", params={"crop": "onion", "district": "Nashik"},
        headers=_auth(cast["buyer"]),
    ).json()
    assert body["available"] is False
    assert body["items"] == []
    assert "official" in body["blocked_reason"].lower()


def test_buyer_can_file_quality_issue_on_own_order(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    order = _order(client, cast, listing)
    r = client.post(
        f"{ORDERS}/{order['id']}/issues",
        json={"category": "quality", "description": "Some bulbs were soft."},
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 201, r.text
    # A stranger cannot file on this order (fresh order, so no duplicate-active shortcut).
    order2 = _order(client, cast, _listing(client, cast["farmer"]))
    other = client.post(
        f"{ORDERS}/{order2['id']}/issues",
        json={"category": "quality", "description": "Not my order at all"},
        headers=_auth(cast["buyer2"]),
    )
    assert other.status_code == 404


def test_buyer_cannot_read_another_buyers_dashboard_data(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    _paid_order(client, cast, listing)
    dash = client.get("/api/v1/buyer/dashboard", headers=_auth(cast["buyer2"])).json()
    assert dash["spend"]["recorded_spend"] == "0.00"
    assert dash["counts"]["active"] == 0
