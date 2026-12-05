"""Phase 15 tests: harvest lots — recording, ownership, and quantity conversion.

A farmer records harvest lots for their **own** crop cycle with a date, quantity, grade
and notes. Quantities may be entered in kg or quintals and are always stored in kg;
``available_kg`` is ``quantity_kg - allocated_kg`` (nothing is allocated yet here — the
listing-linkage tests live in ``test_harvest_listings.py``).
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
FARMS = "/api/v1/farms"
CYCLES = "/api/v1/crop-cycles"
LOTS = "/api/v1/harvest-lots"

TODAY = date.today()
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


def _lot_body(cycle_id: int, **overrides) -> dict:
    data = {
        "cycle_id": cycle_id,
        "grade": "A",
        "quantity": "1000",
        "unit": "kg",
        "harvest_date": str(TODAY),
        "notes": "First pick",
    }
    data.update(overrides)
    return data


def _record(client: TestClient, token: str, cycle_id: int, **overrides) -> dict:
    r = client.post(LOTS, json=_lot_body(cycle_id, **overrides), headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "farmer": _token(client, _register(client, "hfarmer@example.com", ["farmer"], "Farmer")),
        "other": _token(client, _register(client, "hother@example.com", ["farmer"], "Other")),
        "buyer": _token(client, _register(client, "hbuyer@example.com", ["buyer"], "Buyer")),
    }


# --- recording --------------------------------------------------------------


def test_farmer_records_harvest_lot(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    lot = _record(client, cast["farmer"], cycle["id"], quantity="1000", unit="kg", grade="A")

    assert lot["cycle_id"] == cycle["id"]
    assert lot["crop"] == "onion"
    assert lot["grade"] == "A"
    assert lot["harvest_date"] == str(TODAY)
    assert lot["quantity_kg"] == "1000.000"
    assert lot["available_kg"] == "1000.000"
    assert lot["allocated_kg"] == "0.000"
    assert lot["notes"] == "First pick"
    assert lot["farm_name"] == "onion farm"


def test_harvest_date_may_be_in_the_past(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    lot = _record(client, cast["farmer"], cycle["id"], harvest_date=str(TODAY - timedelta(days=3)))
    assert lot["harvest_date"] == str(TODAY - timedelta(days=3))


def test_future_harvest_date_rejected(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    r = client.post(
        LOTS,
        json=_lot_body(cycle["id"], harvest_date=str(TODAY + timedelta(days=1))),
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422
    assert "future" in r.json()["detail"]


# --- quantity conversion ----------------------------------------------------


def test_quintals_are_converted_to_kg(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    lot = _record(client, cast["farmer"], cycle["id"], quantity="20", unit="quintal")
    assert lot["quantity_kg"] == "2000.000"
    assert lot["available_kg"] == "2000.000"
    # The farmer's own entry is preserved for display.
    assert lot["input_quantity"] == "20.000"
    assert lot["input_unit"] == "quintal"


def test_kg_input_is_stored_as_is(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    lot = _record(client, cast["farmer"], cycle["id"], quantity="750.5", unit="kg")
    assert lot["quantity_kg"] == "750.500"
    assert lot["input_quantity"] == "750.500"
    assert lot["input_unit"] == "kg"


@pytest.mark.parametrize("alias", ["quintal", "quintals", "QTL", "q"])
def test_unit_aliases(client: TestClient, cast: dict, alias: str) -> None:
    cycle = _cycle(client, cast["farmer"])
    lot = _record(client, cast["farmer"], cycle["id"], quantity="1", unit=alias)
    assert lot["quantity_kg"] == "100.000"
    assert lot["input_unit"] == "quintal"


def test_quantity_stored_as_numeric_not_float(client: TestClient, cast: dict, db_session) -> None:
    from sqlalchemy import text

    cycle = _cycle(client, cast["farmer"])
    lot = _record(client, cast["farmer"], cycle["id"], quantity="20", unit="quintal")
    row = db_session.execute(
        text("select quantity_kg, pg_typeof(quantity_kg)::text from harvest_lots where id = :id"),
        {"id": lot["id"]},
    ).one()
    assert row[0] == Decimal("2000.000")
    assert row[1] == "numeric"


def test_zero_quantity_rejected(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    r = client.post(
        LOTS, json=_lot_body(cycle["id"], quantity="0"), headers=_auth(cast["farmer"])
    )
    assert r.status_code == 422


def test_more_than_grams_rejected(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    r = client.post(
        LOTS,
        json=_lot_body(cycle["id"], quantity="1.0001", unit="kg"),
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


def test_unknown_grade_rejected(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    r = client.post(
        LOTS, json=_lot_body(cycle["id"], grade="Z"), headers=_auth(cast["farmer"])
    )
    assert r.status_code == 422


# --- ownership --------------------------------------------------------------


def test_cannot_record_on_another_farmers_cycle(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    r = client.post(LOTS, json=_lot_body(cycle["id"]), headers=_auth(cast["other"]))
    assert r.status_code == 404  # never confirms the cycle id exists


def test_other_farmer_cannot_read_lot(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    lot = _record(client, cast["farmer"], cycle["id"])
    assert client.get(f"{LOTS}/{lot['id']}", headers=_auth(cast["other"])).status_code == 404
    assert client.get(f"{LOTS}/{lot['id']}", headers=_auth(cast["farmer"])).status_code == 200


def test_other_farmer_cannot_list_cycle_lots(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    _record(client, cast["farmer"], cycle["id"])
    r = client.get(f"{CYCLES}/{cycle['id']}/lots", headers=_auth(cast["other"]))
    assert r.status_code == 404


def test_farmer_lists_only_own_lots(client: TestClient, cast: dict) -> None:
    mine = _cycle(client, cast["farmer"], crop="onion")
    theirs = _cycle(client, cast["other"], crop="wheat")
    _record(client, cast["farmer"], mine["id"])
    _record(client, cast["other"], theirs["id"])

    body = client.get(LOTS, headers=_auth(cast["farmer"])).json()
    assert body["total"] == 1
    assert body["items"][0]["cycle_id"] == mine["id"]


def test_nested_cycle_lots(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    a = _record(client, cast["farmer"], cycle["id"], quantity="500")
    b = _record(client, cast["farmer"], cycle["id"], quantity="300")
    body = client.get(f"{CYCLES}/{cycle['id']}/lots", headers=_auth(cast["farmer"])).json()
    assert body["total"] == 2
    assert {i["id"] for i in body["items"]} == {a["id"], b["id"]}


def test_buyer_cannot_record(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    r = client.post(LOTS, json=_lot_body(cycle["id"]), headers=_auth(cast["buyer"]))
    assert r.status_code == 403


def test_anonymous_cannot_record(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    assert client.post(LOTS, json=_lot_body(cycle["id"])).status_code == 401


# --- summary ----------------------------------------------------------------


def test_summary_sums_available_to_list(client: TestClient, cast: dict) -> None:
    cycle = _cycle(client, cast["farmer"])
    _record(client, cast["farmer"], cycle["id"], quantity="10", unit="quintal")  # 1000 kg
    _record(client, cast["farmer"], cycle["id"], quantity="500", unit="kg")
    body = client.get(f"{LOTS}/summary", headers=_auth(cast["farmer"])).json()
    assert body["available_kg"] == "1500.000"
