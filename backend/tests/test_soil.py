"""Phase 16 tests: soil health records — ownership, pH validation, partial reports.

A Farmer adds and views **multiple** soil tests for **their own** farm. Every measurement is
optional (a partial report is valid), and nutrient values keep the unit printed on the
report.
"""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
FARMS = "/api/v1/farms"
SOIL = "/api/v1/soil-tests"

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


def _farm(client: TestClient, token: str, name: str = "Bhosari farm") -> dict:
    r = client.post(
        FARMS,
        json={"name": name, "village": "Bhosari", "district": "Nashik", "area": "5"},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _body(farm_id: int, **overrides) -> dict:
    data = {
        "farm_id": farm_id,
        "sample_date": str(TODAY),
        "lab_name": "Nashik Soil Lab",
        "reference": "SHC-2026-0042",
        "ph": "6.8",
        "nitrogen": "280",
        "nitrogen_unit": "kg/ha",
        "phosphorus": "24.5",
        "phosphorus_unit": "kg/ha",
        "potassium": "310",
        "potassium_unit": "kg/ha",
        "notes": "Slightly acidic, add lime",
    }
    data.update(overrides)
    return data


def _add(client: TestClient, token: str, farm_id: int, **overrides) -> dict:
    r = client.post(SOIL, json=_body(farm_id, **overrides), headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "farmer": _token(client, _register(client, "soil-farmer@example.com", ["farmer"], "F")),
        "other": _token(client, _register(client, "soil-other@example.com", ["farmer"], "O")),
        "buyer": _token(client, _register(client, "soil-buyer@example.com", ["buyer"], "B")),
    }


# --- recording a full report ------------------------------------------------


def test_farmer_records_full_soil_test(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    test = _add(client, cast["farmer"], farm["id"])

    assert test["farm_id"] == farm["id"]
    assert test["sample_date"] == str(TODAY)
    assert test["lab_name"] == "Nashik Soil Lab"
    assert test["reference"] == "SHC-2026-0042"
    assert test["ph"] == "6.80"
    assert test["nitrogen"] == "280.0000"
    assert test["nitrogen_unit"] == "kg/ha"
    assert test["phosphorus"] == "24.5000"
    assert test["potassium"] == "310.0000"
    assert test["notes"] == "Slightly acidic, add lime"
    assert test["latest"] is True


def test_nutrient_units_are_preserved_verbatim(client: TestClient, cast: dict) -> None:
    """The unit printed on the report is stored, not converted."""
    farm = _farm(client, cast["farmer"])
    test = _add(
        client,
        cast["farmer"],
        farm["id"],
        nitrogen="120", nitrogen_unit="ppm",
        phosphorus="14", phosphorus_unit="%",
        potassium=None, potassium_unit=None,
    )
    assert test["nitrogen_unit"] == "ppm"
    assert test["phosphorus_unit"] == "%"
    assert test["potassium"] is None


def test_multiple_tests_per_farm_latest_is_newest(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    old = _add(client, cast["farmer"], farm["id"], sample_date=str(TODAY - timedelta(days=400)), ph="5.5")
    mid = _add(client, cast["farmer"], farm["id"], sample_date=str(TODAY - timedelta(days=200)), ph="6.0")
    new = _add(client, cast["farmer"], farm["id"], sample_date=str(TODAY), ph="6.8")

    body = client.get(f"{FARMS}/{farm['id']}/soil-tests", headers=_auth(cast["farmer"])).json()
    assert body["total"] == 3
    # Newest sample first, and only that one is marked latest.
    assert [i["id"] for i in body["items"]] == [new["id"], mid["id"], old["id"]]
    assert [i["latest"] for i in body["items"]] == [True, False, False]


def test_latest_is_per_farm(client: TestClient, cast: dict) -> None:
    farm_a = _farm(client, cast["farmer"], name="Farm A")
    farm_b = _farm(client, cast["farmer"], name="Farm B")
    _add(client, cast["farmer"], farm_a["id"])
    b = _add(client, cast["farmer"], farm_b["id"])

    body = client.get(SOIL, headers=_auth(cast["farmer"])).json()
    assert body["total"] == 2
    assert all(i["latest"] for i in body["items"])
    assert {i["farm_id"] for i in body["items"]} == {farm_a["id"], b["farm_id"]}


# --- partial reports --------------------------------------------------------


def test_partial_report_ph_only(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    r = client.post(
        SOIL,
        json={"farm_id": farm["id"], "sample_date": str(TODAY), "ph": "7.2"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["ph"] == "7.20"
    assert body["nitrogen"] is None and body["nitrogen_unit"] is None
    assert body["phosphorus"] is None and body["potassium"] is None
    assert body["lab_name"] is None and body["reference"] is None


def test_partial_report_notes_only(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    r = client.post(
        SOIL,
        json={"farm_id": farm["id"], "sample_date": str(TODAY), "notes": "Card says no nitrogen needed"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 201, r.text
    assert r.json()["notes"] == "Card says no nitrogen needed"


def test_empty_report_rejected(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    r = client.post(SOIL, json={"farm_id": farm["id"], "sample_date": str(TODAY)}, headers=_auth(cast["farmer"]))
    assert r.status_code == 422


def test_nutrient_without_unit_rejected(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    r = client.post(
        SOIL,
        json={"farm_id": farm["id"], "sample_date": str(TODAY), "nitrogen": "280"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


def test_unit_without_nutrient_rejected(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    r = client.post(
        SOIL,
        json={"farm_id": farm["id"], "sample_date": str(TODAY), "nitrogen_unit": "kg/ha"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


# --- pH validation ----------------------------------------------------------


@pytest.mark.parametrize("ph", ["-0.1", "14.1", "20", "-5"])
def test_ph_out_of_range_rejected(client: TestClient, cast: dict, ph: str) -> None:
    farm = _farm(client, cast["farmer"])
    r = client.post(SOIL, json=_body(farm["id"], ph=ph), headers=_auth(cast["farmer"]))
    assert r.status_code == 422


@pytest.mark.parametrize("ph", ["0", "7", "14", "6.85"])
def test_ph_in_range_accepted(client: TestClient, cast: dict, ph: str) -> None:
    farm = _farm(client, cast["farmer"])
    r = client.post(SOIL, json=_body(farm["id"], ph=ph), headers=_auth(cast["farmer"]))
    assert r.status_code == 201, r.text


def test_ph_more_than_two_decimals_rejected(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    r = client.post(SOIL, json=_body(farm["id"], ph="6.855"), headers=_auth(cast["farmer"]))
    assert r.status_code == 422


def test_negative_nutrient_rejected(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    r = client.post(SOIL, json=_body(farm["id"], nitrogen="-1"), headers=_auth(cast["farmer"]))
    assert r.status_code == 422


def test_future_sample_date_rejected(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    r = client.post(
        SOIL, json=_body(farm["id"], sample_date=str(TODAY + timedelta(days=1))), headers=_auth(cast["farmer"])
    )
    assert r.status_code == 422
    assert "future" in r.json()["detail"]


def test_db_rejects_out_of_range_ph(client: TestClient, cast: dict, db_session) -> None:
    """The CHECK is the last line of defence, independent of the API."""
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    farm = _farm(client, cast["farmer"])
    farmer_id = client.get("/api/v1/users/me", headers=_auth(cast["farmer"])).json()["id"]
    # Savepoint so the failed insert is contained and the outer test transaction stays usable.
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.execute(
                text(
                    "insert into soil_health_records (farm_id, farmer_id, sample_date, ph) "
                    "values (:f, :u, :d, 15)"
                ),
                {"f": farm["id"], "u": farmer_id, "d": TODAY},
            )


# --- ownership --------------------------------------------------------------


def test_cannot_add_to_another_farmers_farm(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    r = client.post(SOIL, json=_body(farm["id"]), headers=_auth(cast["other"]))
    assert r.status_code == 404  # never confirms the farm id exists
    assert client.get(f"{FARMS}/{farm['id']}/soil-tests", headers=_auth(cast["farmer"])).json()["total"] == 0


def test_other_farmer_cannot_read_test(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    test = _add(client, cast["farmer"], farm["id"])
    assert client.get(f"{SOIL}/{test['id']}", headers=_auth(cast["other"])).status_code == 404
    assert client.get(f"{SOIL}/{test['id']}", headers=_auth(cast["farmer"])).status_code == 200


def test_other_farmer_cannot_list_farm_tests(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    _add(client, cast["farmer"], farm["id"])
    assert client.get(f"{FARMS}/{farm['id']}/soil-tests", headers=_auth(cast["other"])).status_code == 404


def test_list_scoped_to_caller(client: TestClient, cast: dict) -> None:
    mine = _farm(client, cast["farmer"])
    theirs = _farm(client, cast["other"])
    _add(client, cast["farmer"], mine["id"])
    _add(client, cast["other"], theirs["id"])

    body = client.get(SOIL, headers=_auth(cast["farmer"])).json()
    assert body["total"] == 1
    assert body["items"][0]["farm_id"] == mine["id"]


def test_list_farm_filter_must_be_own(client: TestClient, cast: dict) -> None:
    theirs = _farm(client, cast["other"])
    r = client.get(f"{SOIL}?farm_id={theirs['id']}", headers=_auth(cast["farmer"]))
    assert r.status_code == 404


def test_buyer_cannot_use_soil_tests(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    assert client.post(SOIL, json=_body(farm["id"]), headers=_auth(cast["buyer"])).status_code == 403
    assert client.get(SOIL, headers=_auth(cast["buyer"])).status_code == 403


def test_anonymous_rejected(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    assert client.post(SOIL, json=_body(farm["id"])).status_code == 401


def test_cascade_delete_with_farm(client: TestClient, cast: dict, db_session) -> None:
    from sqlalchemy import text

    farm = _farm(client, cast["farmer"])
    _add(client, cast["farmer"], farm["id"])
    db_session.execute(text("delete from farms where id = :f"), {"f": farm["id"]})
    left = db_session.execute(
        text("select count(*) from soil_health_records where farm_id = :f"), {"f": farm["id"]}
    ).scalar()
    assert left == 0
