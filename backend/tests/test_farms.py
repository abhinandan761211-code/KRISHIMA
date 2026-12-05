"""Phase 13 tests: farms and crop cycles for the Farmer workspace.

Covered:

* **Ownership** — a farmer reads, edits and adds cycles only on their own farms; another
  farmer gets 404 for every route (read, edit, cycles list, cycle add, cycle edit).
* **Roles** — a buyer account is 403 on every route.
* **Farms** — add, edit, area units (acres and hectares→acres), duplicate names, positive
  area, decimals.
* **Cycles** — date order, harvested requires an actual harvest date, status transitions
  (no going back from harvested), harvested issues no "fit" error but frees land.
* **Land fit** — a cycle cannot exceed a farm's free land; a farm cannot shrink below the
  land under live crops.
* **Grouping** — the overview returns farms with their cycles, harvested included.
"""

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
FARMS = "/api/v1/farms"
CYCLES = "/api/v1/crop-cycles"

PASSWORD = "S3cure-Passw0rd"
TODAY = date.today()

# 20:30 UTC on 3 Dec is 02:00 IST on 4 Dec — the window where the UTC date and the
# India calendar date disagree. Pinning the clock here is what makes the "defaults to
# today" assertion deterministic instead of only passing outside 00:00–05:30 IST.
FROZEN_UTC = datetime(2026, 12, 3, 20, 30, tzinfo=UTC)
FROZEN_IST_DATE = date(2026, 12, 4)


@pytest.fixture
def frozen_clock(monkeypatch) -> None:
    """Pin the clock to ``FROZEN_UTC`` for anything that reads ``datetime.now``.

    Both the endpoint and the India-date helper read ``datetime.now(UTC)``, so patching
    that single callable freezes the whole path without a new dependency.
    """

    class _FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):  # noqa: ANN001, ANN206
            return FROZEN_UTC if tz is None else FROZEN_UTC.astimezone(tz)

    monkeypatch.setattr("app.core.activity.datetime", _FrozenDateTime)
    monkeypatch.setattr("app.services.farms.datetime", _FrozenDateTime, raising=False)


def _register(client: TestClient, email: str, roles: list[str], name: str = "User") -> int:
    r = client.post(
        REGISTER, json={"name": name, "email": email, "password": PASSWORD, "roles": roles}
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _token(client: TestClient, email: str) -> str:
    return client.post(LOGIN, json={"email": email, "password": PASSWORD}).json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def cast(client: TestClient) -> dict:
    _register(client, "f13@example.com", ["farmer"], "Farmer")
    _register(client, "f13b@example.com", ["farmer"], "Other Farmer")
    _register(client, "b13@example.com", ["buyer"], "Buyer")
    return {
        "farmer": _token(client, "f13@example.com"),
        "farmer2": _token(client, "f13b@example.com"),
        "buyer": _token(client, "b13@example.com"),
    }


def _farm(client: TestClient, token: str, **overrides) -> dict:
    body = {
        "name": "Bhosari farm",
        "village": "Bhosari",
        "district": "Nashik",
        "area": "5",
        "area_unit": "acres",
    }
    body.update(overrides)
    r = client.post(FARMS, json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _cycle(client: TestClient, token: str, farm_id: int, **overrides):
    body = {
        "crop": "onion",
        "variety": "Nashik red",
        "sowing_date": str(TODAY - timedelta(days=30)),
        "expected_harvest_date": str(TODAY + timedelta(days=60)),
        "status": "growing",
        "area": "2",
    }
    body.update(overrides)
    return client.post(f"{FARMS}/{farm_id}/cycles", json=body, headers=_auth(token))


# --- farms ------------------------------------------------------------------


def test_farmer_adds_and_edits_farms(client: TestClient, cast: dict) -> None:
    first = _farm(client, cast["farmer"])
    assert first["name"] == "Bhosari farm"
    assert first["district"] == "nashik"  # normalised like listing districts
    assert first["area_unit"] == "acres"
    assert first["area_acres"] == "5.0000"
    assert first["used_acres"] == "0.0000"

    second = _farm(client, cast["farmer"], name="Second plot", village="Ozar", area="1.5", area_unit="hectares")
    assert second["area_acres"] == "3.7066"  # 1.5 x 2.47105, four decimals

    edited = client.patch(
        f"{FARMS}/{first['id']}",
        json={"name": "Bhosari north", "area": "7.25"},
        headers=_auth(cast["farmer"]),
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["name"] == "Bhosari north"
    assert edited.json()["area_acres"] == "7.2500"
    # Fields not sent are unchanged.
    assert edited.json()["village"] == "Bhosari"

    listed = client.get(FARMS, headers=_auth(cast["farmer"])).json()
    assert [f["id"] for f in listed] == [first["id"], second["id"]]


def test_farm_validation(client: TestClient, cast: dict) -> None:
    base = {"village": "Bhosari", "district": "Nashik", "area": "5", "area_unit": "acres"}
    # Duplicate name for the same farmer.
    _farm(client, cast["farmer"], name="Door one")
    dup = client.post(FARMS, json={**base, "name": "Door one"}, headers=_auth(cast["farmer"]))
    assert dup.status_code == 409
    # Different farmer may reuse the name.
    assert client.post(FARMS, json={**base, "name": "Door one"}, headers=_auth(cast["farmer2"])).status_code == 201
    for bad in (
        {"name": "x", "area": "5"},
        {"name": "Zero", "area": "0"},
        {"name": "Negative", "area": "-2"},
        {"name": "Decimals", "area": "1.2345"},
        {"name": "Unit", "area": "5", "area_unit": "bigha"},
        {"name": "  ", "area": "5"},
        {"name": "Blank village", "village": "  ", "area": "5"},
    ):
        r = client.post(FARMS, json={**base, **bad}, headers=_auth(cast["farmer"]))
        assert r.status_code == 422, (bad, r.status_code)


def test_role_and_ownership_on_farms(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    # A buyer account lacks the farmer role entirely.
    assert client.get(FARMS, headers=_auth(cast["buyer"])).status_code == 403
    assert client.post(FARMS, json={"name": "Mine", "village": "v", "district": "Nashik", "area": "1"}, headers=_auth(cast["buyer"])).status_code == 403
    # Another farmer cannot read, edit or list cycles on this farm.
    assert client.get(f"{FARMS}/{farm['id']}", headers=_auth(cast["farmer2"])).status_code == 404
    assert client.patch(f"{FARMS}/{farm['id']}", json={"name": "Hijacked"}, headers=_auth(cast["farmer2"])).status_code == 404
    assert client.get(f"{FARMS}/{farm['id']}/cycles", headers=_auth(cast["farmer2"])).status_code == 404
    assert _cycle(client, cast["farmer2"], farm["id"]).status_code == 404
    # Their own list is empty.
    assert client.get(FARMS, headers=_auth(cast["farmer2"])).json() == []
    # Anonymous is 401.
    assert client.get(FARMS).status_code == 401


# --- crop cycles ------------------------------------------------------------


def test_add_cycle_and_group_by_farm(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    other = _farm(client, cast["farmer"], name="Far plot", area="2")
    r = _cycle(client, cast["farmer"], farm["id"])
    assert r.status_code == 201, r.text
    cycle = r.json()
    assert cycle["crop"] == "onion"
    assert cycle["status"] == "growing"
    assert cycle["expected_harvest_date"] == str(TODAY + timedelta(days=60))
    assert cycle["actual_harvest_date"] is None
    assert cycle["area_acres"] == "2.0000"
    # A harvested cycle on the other farm, so grouping has both states.
    assert _cycle(
        client, cast["farmer"], other["id"],
        crop="wheat", sowing_date=str(TODAY - timedelta(days=120)),
        expected_harvest_date=str(TODAY - timedelta(days=10)),
        status="harvested", actual_harvest_date=str(TODAY - timedelta(days=5)),
    ).status_code == 201

    overview = client.get(f"{FARMS}/overview", headers=_auth(cast["farmer"])).json()
    assert [f["name"] for f in overview] == ["Bhosari farm", "Far plot"]
    first = overview[0]
    assert first["used_acres"] == "2.0000" and first["live_crop_count"] == 1
    assert [c["crop"] for c in first["cycles"]] == ["onion"]
    second = overview[1]
    assert second["used_acres"] == "0.0000" and second["live_crop_count"] == 0  # harvested frees land
    assert second["cycles"][0]["status"] == "harvested"

    by_farm = client.get(f"{FARMS}/{farm['id']}/cycles", headers=_auth(cast["farmer"])).json()
    assert by_farm["total"] == 1
    assert client.get(CYCLES, headers=_auth(cast["farmer"])).json()["total"] == 2


def test_cycle_validation(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    # Expected harvest before sowing.
    assert _cycle(client, cast["farmer"], farm["id"],
                  sowing_date="2026-03-10", expected_harvest_date="2026-02-01").status_code == 422
    # Harvested without a real harvest date.
    r = _cycle(client, cast["farmer"], farm["id"], status="harvested")
    assert r.status_code == 422
    # An actual date on a non-harvested cycle.
    assert _cycle(client, cast["farmer"], farm["id"], status="growing",
                  actual_harvest_date=str(TODAY)).status_code == 422
    # Actual harvest before sowing.
    assert _cycle(client, cast["farmer"], farm["id"], status="harvested",
                  actual_harvest_date=str(TODAY - timedelta(days=60))).status_code == 422
    # Positive area, known crop.
    assert _cycle(client, cast["farmer"], farm["id"], area="0").status_code == 422
    assert _cycle(client, cast["farmer"], farm["id"], crop="dragonfruit").status_code == 422
    # Buyer cannot add cycles.
    assert _cycle(client, cast["buyer"], farm["id"]).status_code == 403


def test_mark_harvested(client: TestClient, cast: dict) -> None:
    # 10 acres: 3 for the cycle being harvested, 3 for the wheat that fits once it is,
    # and room left for the planned tomato below.
    farm = _farm(client, cast["farmer"], area="10")
    cycle = _cycle(client, cast["farmer"], farm["id"], area="3").json()

    # Default harvest date is today when none is given.
    r = client.patch(f"{CYCLES}/{cycle['id']}", json={"status": "harvested"}, headers=_auth(cast["farmer"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "harvested"
    assert body["actual_harvest_date"] == str(TODAY)
    # Harvested land is free: another 3-acre cycle now fits.
    assert _cycle(client, cast["farmer"], farm["id"], area="3", crop="wheat").status_code == 201

    # A harvested cycle cannot go back to growing or planned.
    assert client.patch(
        f"{CYCLES}/{cycle['id']}", json={"status": "growing"}, headers=_auth(cast["farmer"])
    ).status_code == 409

    # Planned -> growing -> harvested is allowed, with an explicit date.
    planned = _cycle(
        client, cast["farmer"], farm["id"], status="planned", area="0.5", crop="tomato"
    ).json()
    assert client.patch(
        f"{CYCLES}/{planned['id']}", json={"status": "growing"}, headers=_auth(cast["farmer"])
    ).status_code == 200
    done = client.patch(
        f"{CYCLES}/{planned['id']}",
        json={"status": "harvested", "actual_harvest_date": str(TODAY - timedelta(days=1))},
        headers=_auth(cast["farmer"]),
    )
    assert done.status_code == 200
    assert done.json()["actual_harvest_date"] == str(TODAY - timedelta(days=1))


def test_mark_harvested_sets_actual_harvest_date_today(
    client: TestClient, cast: dict, frozen_clock: None
) -> None:
    """With no date supplied, a harvest is stamped with the **India** calendar date.

    The clock is frozen at 2026-12-03T20:30Z, which is 02:00 IST on 2026-12-04. The API
    must store 2026-12-04. A UTC-based default would store 2026-12-03 and is exactly the
    bug this pins down.
    """
    farm = _farm(client, cast["farmer"], area="10")
    cycle = _cycle(
        client,
        cast["farmer"],
        farm["id"],
        area="3",
        # Sown before the frozen date so the harvest ordering is valid.
        sowing_date=str(FROZEN_IST_DATE - timedelta(days=90)),
    ).json()

    r = client.patch(
        f"{CYCLES}/{cycle['id']}", json={"status": "harvested"}, headers=_auth(cast["farmer"])
    )
    assert r.status_code == 200, r.text
    stored = r.json()["actual_harvest_date"]
    assert stored == "2026-12-04", f"expected the IST date, got {stored}"
    # Guard against a UTC-based default creeping back in.
    assert stored != "2026-12-03"


def test_another_farmer_cannot_edit_a_cycle(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    cycle = _cycle(client, cast["farmer"], farm["id"]).json()
    for path, body in (
        (f"{CYCLES}/{cycle['id']}", {"status": "harvested"}),
        (f"{CYCLES}/{cycle['id']}", {"variety": "Hijacked"}),
    ):
        assert client.patch(path, json=body, headers=_auth(cast["farmer2"])).status_code == 404
    assert client.get(CYCLES, headers=_auth(cast["farmer2"])).json()["total"] == 0
    # Unchanged for the owner.
    owner_view = client.get(f"{FARMS}/{farm['id']}/cycles", headers=_auth(cast["farmer"])).json()
    assert owner_view["items"][0]["status"] == "growing"


def test_land_fit_rules(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"], area="5")
    assert _cycle(client, cast["farmer"], farm["id"], area="4").status_code == 201
    # 4 of 5 acres are committed; 2 more do not fit.
    over = _cycle(client, cast["farmer"], farm["id"], area="2", crop="wheat")
    assert over.status_code == 409
    assert "acres free" in over.json()["detail"]
    # 1 more does.
    assert _cycle(client, cast["farmer"], farm["id"], area="1", crop="wheat").status_code == 201
    # The farm cannot now shrink below 5 used acres.
    shrink = client.patch(f"{FARMS}/{farm['id']}", json={"area": "3"}, headers=_auth(cast["farmer"]))
    assert shrink.status_code == 409
    # Growing the farm is fine.
    assert client.patch(f"{FARMS}/{farm['id']}", json={"area": "8"}, headers=_auth(cast["farmer"])).status_code == 200


def test_unknown_ids_are_404(client: TestClient, cast: dict) -> None:
    assert client.get(f"{FARMS}/999999", headers=_auth(cast["farmer"])).status_code == 404
    assert _cycle(client, cast["farmer"], 999999).status_code == 404
    assert client.patch(f"{CYCLES}/999999", json={"status": "harvested"}, headers=_auth(cast["farmer"])).status_code == 404
