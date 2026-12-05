"""Phase 19 tests: buyer purchase requests.

A Buyer/Retailer posts, edits and closes their own request; a Farmer browses open requests.
Focused groups: quantity conversion, date validation, filters, ownership, closing.
"""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
REQUESTS = "/api/v1/purchase-requests"

PASSWORD = "S3cure-Passw0rd"
TODAY = date.today()
FUTURE = (TODAY + timedelta(days=10)).isoformat()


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


def _body(**overrides) -> dict:
    data = {
        "crop": "onion",
        "quantity": "20",
        "unit": "quintal",
        "district": "Nashik",
        "max_price_per_kg": "18.50",
        "required_by": FUTURE,
    }
    data.update(overrides)
    return data


def _post(client: TestClient, token: str, **overrides) -> dict:
    r = client.post(REQUESTS, json=_body(**overrides), headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "buyer": _token(client, _register(client, "pr-buyer@example.com", ["buyer"], "B")),
        "buyer2": _token(client, _register(client, "pr-buyer2@example.com", ["retailer"], "R")),
        "farmer": _token(client, _register(client, "pr-farmer@example.com", ["farmer"], "F")),
        "farmer2": _token(client, _register(client, "pr-farmer2@example.com", ["farmer"], "F2")),
    }


# --- quantity conversion ----------------------------------------------------


def test_quintals_converted_to_kg(client: TestClient, cast: dict) -> None:
    req = _post(client, cast["buyer"], quantity="20", unit="quintal")
    assert req["quantity_kg"] == "2000.000"
    assert req["input_quantity"] == "20.000"
    assert req["input_unit"] == "quintal"


def test_kg_stored_as_is(client: TestClient, cast: dict) -> None:
    req = _post(client, cast["buyer"], quantity="750.5", unit="kg")
    assert req["quantity_kg"] == "750.500"
    assert req["input_unit"] == "kg"


@pytest.mark.parametrize("alias", ["quintal", "quintals", "QTL", "q"])
def test_unit_aliases(client: TestClient, cast: dict, alias: str) -> None:
    req = _post(client, cast["buyer"], quantity="1", unit=alias)
    assert req["quantity_kg"] == "100.000"
    assert req["input_unit"] == "quintal"


def test_crop_and_district_normalised(client: TestClient, cast: dict) -> None:
    req = _post(client, cast["buyer"], crop="  Onion ", district="  Nashik ")
    assert req["crop"] == "onion"
    assert req["district"] == "nashik"


def test_price_serialised_as_decimal_string(client: TestClient, cast: dict) -> None:
    req = _post(client, cast["buyer"], max_price_per_kg="18.50")
    assert req["max_price_per_kg"] == "18.50"
    assert isinstance(req["max_price_per_kg"], str)


def test_zero_quantity_rejected(client: TestClient, cast: dict) -> None:
    r = client.post(REQUESTS, json=_body(quantity="0"), headers=_auth(cast["buyer"]))
    assert r.status_code == 422


def test_price_with_three_decimals_rejected(client: TestClient, cast: dict) -> None:
    r = client.post(REQUESTS, json=_body(max_price_per_kg="18.555"), headers=_auth(cast["buyer"]))
    assert r.status_code == 422


def test_unknown_crop_and_district_rejected(client: TestClient, cast: dict) -> None:
    assert client.post(REQUESTS, json=_body(crop="unobtainium"), headers=_auth(cast["buyer"])).status_code == 422
    assert client.post(REQUESTS, json=_body(district="Atlantis"), headers=_auth(cast["buyer"])).status_code == 422


# --- date validation --------------------------------------------------------


def test_past_required_by_rejected(client: TestClient, cast: dict) -> None:
    r = client.post(
        REQUESTS,
        json=_body(required_by=(TODAY - timedelta(days=1)).isoformat()),
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 422


def test_today_required_by_rejected(client: TestClient, cast: dict) -> None:
    r = client.post(REQUESTS, json=_body(required_by=TODAY.isoformat()), headers=_auth(cast["buyer"]))
    assert r.status_code == 422


def test_too_far_ahead_rejected(client: TestClient, cast: dict) -> None:
    r = client.post(
        REQUESTS,
        json=_body(required_by=(TODAY + timedelta(days=400)).isoformat()),
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 422


def test_future_required_by_accepted(client: TestClient, cast: dict) -> None:
    req = _post(client, cast["buyer"], required_by=FUTURE)
    assert req["required_by"] == FUTURE


def test_edit_to_past_date_rejected(client: TestClient, cast: dict) -> None:
    req = _post(client, cast["buyer"])
    r = client.patch(
        f"{REQUESTS}/{req['id']}",
        json={"required_by": (TODAY - timedelta(days=2)).isoformat()},
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 422


# --- roles and ownership ----------------------------------------------------


def test_farmer_cannot_post(client: TestClient, cast: dict) -> None:
    r = client.post(REQUESTS, json=_body(), headers=_auth(cast["farmer"]))
    assert r.status_code == 403


def test_anonymous_cannot_post(client: TestClient) -> None:
    assert client.post(REQUESTS, json=_body()).status_code == 401


def test_retailer_can_post(client: TestClient, cast: dict) -> None:
    req = _post(client, cast["buyer2"])
    assert req["status"] == "open"


def test_other_buyer_cannot_edit_or_close(client: TestClient, cast: dict) -> None:
    req = _post(client, cast["buyer"])
    r = client.patch(f"{REQUESTS}/{req['id']}", json={"max_price_per_kg": "1.00"}, headers=_auth(cast["buyer2"]))
    assert r.status_code == 404
    assert client.post(f"{REQUESTS}/{req['id']}/close", headers=_auth(cast["buyer2"])).status_code == 404
    # Unchanged for the owner.
    mine = client.get(f"{REQUESTS}/{req['id']}", headers=_auth(cast["buyer"])).json()
    assert mine["max_price_per_kg"] == "18.50"


def test_buyer_cannot_browse_marketplace(client: TestClient, cast: dict) -> None:
    assert client.get(REQUESTS, headers=_auth(cast["buyer"])).status_code == 403


def test_own_history_scoped_to_caller(client: TestClient, cast: dict) -> None:
    _post(client, cast["buyer"], crop="onion")
    _post(client, cast["buyer2"], crop="tomato")
    body = client.get(f"{REQUESTS}/mine", headers=_auth(cast["buyer"])).json()
    assert body["total"] == 1
    assert body["items"][0]["crop"] == "onion"


# --- farmer browse: filters and exclusion ----------------------------------


def test_farmer_sees_open_request(client: TestClient, cast: dict) -> None:
    req = _post(client, cast["buyer"])
    body = client.get(REQUESTS, headers=_auth(cast["farmer"])).json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == req["id"]
    assert body["items"][0]["requester_name"] == "B"


def test_farmer_reads_one_request(client: TestClient, cast: dict) -> None:
    req = _post(client, cast["buyer"])
    assert client.get(f"{REQUESTS}/{req['id']}", headers=_auth(cast["farmer"])).status_code == 200


def test_filter_by_crop_and_district(client: TestClient, cast: dict) -> None:
    _post(client, cast["buyer"], crop="onion", district="Nashik")
    _post(client, cast["buyer"], crop="tomato", district="Nashik")
    _post(client, cast["buyer"], crop="onion", district="Pune")

    by_crop = client.get(REQUESTS, params={"crop": "onion"}, headers=_auth(cast["farmer"])).json()
    assert by_crop["total"] == 2

    by_both = client.get(
        REQUESTS, params={"crop": "onion", "district": "Pune"}, headers=_auth(cast["farmer"])
    ).json()
    assert by_both["total"] == 1
    assert by_both["items"][0]["district"] == "pune"


def test_expired_request_hidden_from_farmers_but_kept_for_owner(
    client: TestClient, cast: dict, db_session
) -> None:
    """A request whose required-by day has passed disappears for farmers, not its owner."""
    from sqlalchemy import text

    req = _post(client, cast["buyer"])
    # Move required_by into the past (the API refuses this, so it is done directly).
    db_session.execute(
        text("update purchase_requests set required_by = :d where id = :i"),
        {"d": TODAY - timedelta(days=3), "i": req["id"]},
    )
    db_session.flush()

    assert client.get(REQUESTS, headers=_auth(cast["farmer"])).json()["total"] == 0
    assert client.get(f"{REQUESTS}/{req['id']}", headers=_auth(cast["farmer"])).status_code == 404

    mine = client.get(f"{REQUESTS}/mine", headers=_auth(cast["buyer"])).json()
    assert mine["total"] == 1
    assert mine["items"][0]["expired"] is True


def test_request_needed_today_is_still_live(client: TestClient, cast: dict, db_session) -> None:
    from sqlalchemy import text

    req = _post(client, cast["buyer"])
    db_session.execute(
        text("update purchase_requests set required_by = :d where id = :i"),
        {"d": TODAY, "i": req["id"]},
    )
    db_session.flush()
    assert client.get(REQUESTS, headers=_auth(cast["farmer"])).json()["total"] == 1


# --- closing ----------------------------------------------------------------


def test_closing_hides_from_farmers(client: TestClient, cast: dict) -> None:
    req = _post(client, cast["buyer"])
    assert client.get(REQUESTS, headers=_auth(cast["farmer"])).json()["total"] == 1

    r = client.post(f"{REQUESTS}/{req['id']}/close", headers=_auth(cast["buyer"]))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "closed"
    assert r.json()["closed_at"] is not None

    assert client.get(REQUESTS, headers=_auth(cast["farmer"])).json()["total"] == 0
    assert client.get(f"{REQUESTS}/{req['id']}", headers=_auth(cast["farmer"])).status_code == 404


def test_closed_request_visible_in_own_history(client: TestClient, cast: dict) -> None:
    req = _post(client, cast["buyer"])
    client.post(f"{REQUESTS}/{req['id']}/close", headers=_auth(cast["buyer"]))

    with_closed = client.get(f"{REQUESTS}/mine", headers=_auth(cast["buyer"])).json()
    assert with_closed["total"] == 1
    assert with_closed["items"][0]["status"] == "closed"

    open_only = client.get(
        f"{REQUESTS}/mine", params={"include_closed": "false"}, headers=_auth(cast["buyer"])
    ).json()
    assert open_only["total"] == 0


def test_double_close_conflicts(client: TestClient, cast: dict) -> None:
    req = _post(client, cast["buyer"])
    assert client.post(f"{REQUESTS}/{req['id']}/close", headers=_auth(cast["buyer"])).status_code == 200
    assert client.post(f"{REQUESTS}/{req['id']}/close", headers=_auth(cast["buyer"])).status_code == 409


def test_cannot_edit_closed_request(client: TestClient, cast: dict) -> None:
    req = _post(client, cast["buyer"])
    client.post(f"{REQUESTS}/{req['id']}/close", headers=_auth(cast["buyer"]))
    r = client.patch(f"{REQUESTS}/{req['id']}", json={"max_price_per_kg": "5.00"}, headers=_auth(cast["buyer"]))
    assert r.status_code == 409


# --- editing ----------------------------------------------------------------


def test_edit_updates_fields(client: TestClient, cast: dict) -> None:
    req = _post(client, cast["buyer"])
    r = client.patch(
        f"{REQUESTS}/{req['id']}",
        json={"quantity": "5", "unit": "kg", "max_price_per_kg": "22.75", "district": "Pune"},
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["quantity_kg"] == "5.000"
    assert body["max_price_per_kg"] == "22.75"
    assert body["district"] == "pune"


def test_quantity_edit_requires_unit(client: TestClient, cast: dict) -> None:
    req = _post(client, cast["buyer"])
    r = client.patch(f"{REQUESTS}/{req['id']}", json={"quantity": "5"}, headers=_auth(cast["buyer"]))
    assert r.status_code == 422


def test_empty_edit_rejected(client: TestClient, cast: dict) -> None:
    req = _post(client, cast["buyer"])
    assert client.patch(f"{REQUESTS}/{req['id']}", json={}, headers=_auth(cast["buyer"])).status_code == 422
