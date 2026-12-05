"""Phase 14 tests: crop calendar and farm activities.

Covered:

* **Scheduling** — all five activity types, notes, and the cycle's farm resolved onto the
  card; scheduling on someone else's cycle is 404; a harvest-complete cycle only accepts
  ``other``.
* **Calendar views** — today / upcoming / overdue / completed calculated against the
  **India date** (a UTC evening is already the next day in India), with farm and crop
  filters, and counts.
* **Reschedule** and **cancel** — allowed while planned, refused once completed or
  cancelled (409); cancel is idempotent.
* **Completion** — records the actual date and note; repeated completion keeps exactly
  one completed record and the first completion time; completed activities stay in the
  crop history.
* **Cross-account** — another farmer gets 404 on every route and sees nothing.
"""

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.activity import IST, india_today
from app.models.activity import CropActivity

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
FARMS = "/api/v1/farms"
CYCLES = "/api/v1/crop-cycles"
ACTIVITIES = "/api/v1/activities"

PASSWORD = "S3cure-Passw0rd"
TODAY = india_today()


def _register(client: TestClient, email: str, roles: list[str], name: str = "User") -> int:
    r = client.post(REGISTER, json={"name": name, "email": email, "password": PASSWORD, "roles": roles})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _token(client: TestClient, email: str) -> str:
    return client.post(LOGIN, json={"email": email, "password": PASSWORD}).json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def cast(client: TestClient) -> dict:
    _register(client, "f14@example.com", ["farmer"], "Farmer")
    _register(client, "f14b@example.com", ["farmer"], "Other Farmer")
    _register(client, "b14@example.com", ["buyer"], "Buyer")
    return {
        "farmer": _token(client, "f14@example.com"),
        "farmer2": _token(client, "f14b@example.com"),
        "buyer": _token(client, "b14@example.com"),
    }


def _setup(client: TestClient, token: str, *, name: str = "Bhosari farm") -> tuple[dict, dict]:
    farm = client.post(
        FARMS,
        json={"name": name, "village": "Bhosari", "district": "Nashik", "area": "10", "area_unit": "acres"},
        headers=_auth(token),
    ).json()
    cycle = client.post(
        f"{FARMS}/{farm['id']}/cycles",
        json={
            "crop": "onion",
            "variety": "Nashik red",
            "sowing_date": str(TODAY - timedelta(days=20)),
            "expected_harvest_date": str(TODAY + timedelta(days=80)),
            "status": "growing",
            "area": "2",
        },
        headers=_auth(token),
    ).json()
    return farm, cycle


def _schedule(client: TestClient, token: str, cycle_id: int, day: date, **kw):
    body = {"cycle_id": cycle_id, "activity_type": "irrigation", "planned_date": str(day)}
    body.update(kw)
    return client.post(ACTIVITIES, json=body, headers=_auth(token))


def _view(client: TestClient, token: str, view: str, **params):
    return client.get(ACTIVITIES, params={"view": view, **params}, headers=_auth(token))


# --- India date -------------------------------------------------------------


def test_india_today_uses_the_indian_calendar_date() -> None:
    # 20:30 UTC on 31 Dec is 02:00 IST on 1 Jan: the calendar date has already moved on.
    assert india_today(datetime(2026, 12, 31, 20, 30, tzinfo=UTC)) == date(2027, 1, 1)
    # 18:00 UTC is 23:30 IST the same day.
    assert india_today(datetime(2026, 12, 31, 18, 0, tzinfo=UTC)) == date(2026, 12, 31)
    assert IST.utcoffset(None) == timedelta(hours=5, minutes=30)


# --- scheduling -------------------------------------------------------------


def test_schedule_every_activity_type(client: TestClient, cast: dict) -> None:
    farm, cycle = _setup(client, cast["farmer"])
    for activity_type in ("sowing", "irrigation", "fertilization", "harvesting", "other"):
        r = _schedule(
            client, cast["farmer"], cycle["id"], TODAY + timedelta(days=3),
            activity_type=activity_type, notes=f"  {activity_type} note  ",
        )
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["activity_type"] == activity_type
        assert body["status"] == "planned"
        assert body["notes"] == f"{activity_type} note"  # trimmed
        assert body["farm_name"] == farm["name"]
        assert body["crop"] == "onion"
        assert body["variety"] == "Nashik red"

    # Unknown type, missing cycle, and a cycle that is not yours.
    bad = client.post(
        ACTIVITIES,
        json={"cycle_id": cycle["id"], "activity_type": "spraying", "planned_date": str(TODAY)},
        headers=_auth(cast["farmer"]),
    )
    assert bad.status_code == 422
    assert _schedule(client, cast["farmer"], 999999, TODAY).status_code == 404
    assert _schedule(client, cast["farmer2"], cycle["id"], TODAY).status_code == 404
    # A buyer lacks the farmer role.
    assert _schedule(client, cast["buyer"], cycle["id"], TODAY).status_code == 403


def test_harvested_cycle_only_accepts_other_activities(client: TestClient, cast: dict) -> None:
    _, cycle = _setup(client, cast["farmer"])
    client.patch(f"{CYCLES}/{cycle['id']}", json={"status": "harvested"}, headers=_auth(cast["farmer"]))
    assert _schedule(client, cast["farmer"], cycle["id"], TODAY, activity_type="irrigation").status_code == 409
    assert _schedule(client, cast["farmer"], cycle["id"], TODAY, activity_type="other").status_code == 201


# --- views ------------------------------------------------------------------


def test_calendar_views(client: TestClient, cast: dict) -> None:
    _, cycle = _setup(client, cast["farmer"])
    overdue = _schedule(client, cast["farmer"], cycle["id"], TODAY - timedelta(days=2), notes="late").json()
    today = _schedule(client, cast["farmer"], cycle["id"], TODAY).json()
    upcoming = _schedule(client, cast["farmer"], cycle["id"], TODAY + timedelta(days=4)).json()

    page = _view(client, cast["farmer"], "today").json()
    assert page["today"] == str(TODAY)
    assert [a["id"] for a in page["items"]] == [today["id"]]
    assert page["items"][0]["bucket"] == "today"
    assert page["counts"] == {"today": 1, "upcoming": 1, "overdue": 1, "completed": 0}

    assert [a["id"] for a in _view(client, cast["farmer"], "overdue").json()["items"]] == [overdue["id"]]
    assert [a["id"] for a in _view(client, cast["farmer"], "upcoming").json()["items"]] == [upcoming["id"]]
    assert _view(client, cast["farmer"], "completed").json()["total"] == 0
    assert _view(client, cast["farmer"], "all").json()["total"] == 3
    # An invalid view is a 422 from the query pattern.
    assert client.get(ACTIVITIES, params={"view": "week"}, headers=_auth(cast["farmer"])).status_code == 422


def test_farm_and_crop_filters(client: TestClient, cast: dict) -> None:
    _, cycle_a = _setup(client, cast["farmer"], name="North")
    farm_b, cycle_b = _setup(client, cast["farmer"], name="South")
    _schedule(client, cast["farmer"], cycle_a["id"], TODAY + timedelta(days=1))
    _schedule(client, cast["farmer"], cycle_b["id"], TODAY + timedelta(days=2))

    by_farm = _view(client, cast["farmer"], "upcoming", farm_id=farm_b["id"]).json()
    assert [a["cycle_id"] for a in by_farm["items"]] == [cycle_b["id"]]
    by_cycle = _view(client, cast["farmer"], "upcoming", cycle_id=cycle_a["id"]).json()
    assert by_cycle["total"] == 1
    # Filtering by someone else's farm is a 404, not an empty list.
    other_farm, _ = _setup(client, cast["farmer2"], name="Theirs")
    assert _view(client, cast["farmer"], "upcoming", farm_id=other_farm["id"]).status_code == 404


# --- reschedule and cancel --------------------------------------------------


def test_reschedule_updates_the_same_activity(client: TestClient, cast: dict) -> None:
    _, cycle = _setup(client, cast["farmer"])
    activity = _schedule(client, cast["farmer"], cycle["id"], TODAY + timedelta(days=1)).json()
    r = client.patch(
        f"{ACTIVITIES}/{activity['id']}",
        json={"planned_date": str(TODAY + timedelta(days=5))},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 200, r.text
    assert r.json()["id"] == activity["id"]
    assert r.json()["planned_date"] == str(TODAY + timedelta(days=5))
    assert r.json()["status"] == "planned"
    # The original date no longer has it.
    assert _view(client, cast["farmer"], "all").json()["total"] == 1


def test_cancel_is_idempotent_and_hides_from_calendar(client: TestClient, cast: dict) -> None:
    _, cycle = _setup(client, cast["farmer"])
    activity = _schedule(client, cast["farmer"], cycle["id"], TODAY).json()
    first = client.post(f"{ACTIVITIES}/{activity['id']}/cancel", headers=_auth(cast["farmer"]))
    assert first.status_code == 200
    assert first.json()["status"] == "cancelled"
    cancelled_at = first.json()["cancelled_at"]
    again = client.post(f"{ACTIVITIES}/{activity['id']}/cancel", headers=_auth(cast["farmer"]))
    assert again.status_code == 200
    assert again.json()["cancelled_at"] == cancelled_at  # first cancellation time kept
    # Out of today/upcoming/overdue; still in "all" and the crop history.
    assert _view(client, cast["farmer"], "today").json()["total"] == 0
    assert _view(client, cast["farmer"], "all").json()["total"] == 1
    history = client.get(f"{CYCLES}/{cycle['id']}/history", headers=_auth(cast["farmer"])).json()
    assert history["items"][0]["status"] == "cancelled"


# --- completion -------------------------------------------------------------


def test_complete_records_actual_date_and_history(client: TestClient, cast: dict) -> None:
    _, cycle = _setup(client, cast["farmer"])
    activity = _schedule(
        client, cast["farmer"], cycle["id"], TODAY, activity_type="irrigation", notes="Drip line set"
    ).json()
    r = client.post(
        f"{ACTIVITIES}/{activity['id']}/complete",
        json={"actual_date": str(TODAY), "completion_note": "Ran for 2 hours"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "completed"
    assert body["actual_date"] == str(TODAY)
    assert body["completion_note"] == "Ran for 2 hours"
    assert body["completed_at"] is not None

    # Moves to the completed view and out of today's.
    assert _view(client, cast["farmer"], "today").json()["total"] == 0
    completed = _view(client, cast["farmer"], "completed").json()
    assert [a["id"] for a in completed["items"]] == [activity["id"]]
    # Still in the crop history.
    history = client.get(f"{CYCLES}/{cycle['id']}/history", headers=_auth(cast["farmer"])).json()
    assert history["items"][0]["status"] == "completed"


def test_duplicate_completion_keeps_one_record(client: TestClient, cast: dict, db_session) -> None:
    _, cycle = _setup(client, cast["farmer"])
    activity = _schedule(client, cast["farmer"], cycle["id"], TODAY).json()

    first = client.post(
        f"{ACTIVITIES}/{activity['id']}/complete",
        json={"completion_note": "first"},
        headers=_auth(cast["farmer"]),
    )
    assert first.status_code == 201
    completed_at = first.json()["completed_at"]

    # A double tap, and a retry with *different* values: both answer 200 with the
    # original record untouched.
    for body in ({"completion_note": "first"}, {"actual_date": str(TODAY - timedelta(days=3)), "completion_note": "changed"}):
        again = client.post(f"{ACTIVITIES}/{activity['id']}/complete", json=body, headers=_auth(cast["farmer"]))
        assert again.status_code == 200, again.text
        assert again.json()["completion_note"] == "first"
        assert again.json()["actual_date"] == str(TODAY)
        assert again.json()["completed_at"] == completed_at

    assert db_session.query(CropActivity).filter_by(status="completed").count() == 1
    # A completed activity cannot be rescheduled or cancelled afterwards.
    assert client.patch(f"{ACTIVITIES}/{activity['id']}", json={"planned_date": str(TODAY)}, headers=_auth(cast["farmer"])).status_code == 409
    assert client.post(f"{ACTIVITIES}/{activity['id']}/cancel", headers=_auth(cast["farmer"])).status_code == 409


def test_cancelled_activity_cannot_be_completed(client: TestClient, cast: dict) -> None:
    _, cycle = _setup(client, cast["farmer"])
    activity = _schedule(client, cast["farmer"], cycle["id"], TODAY).json()
    client.post(f"{ACTIVITIES}/{activity['id']}/cancel", headers=_auth(cast["farmer"]))
    assert client.post(f"{ACTIVITIES}/{activity['id']}/complete", json={}, headers=_auth(cast["farmer"])).status_code == 409
    assert client.patch(f"{ACTIVITIES}/{activity['id']}", json={"planned_date": str(TODAY)}, headers=_auth(cast["farmer"])).status_code == 409


# --- cross-account ----------------------------------------------------------


def test_another_farmer_cannot_see_or_touch_activities(client: TestClient, cast: dict) -> None:
    _, cycle = _setup(client, cast["farmer"])
    activity = _schedule(client, cast["farmer"], cycle["id"], TODAY).json()
    other = cast["farmer2"]

    assert _view(client, other, "today").json()["total"] == 0
    assert client.get(f"{CYCLES}/{cycle['id']}/history", headers=_auth(other)).status_code == 404
    assert client.patch(f"{ACTIVITIES}/{activity['id']}", json={"planned_date": str(TODAY)}, headers=_auth(other)).status_code == 404
    assert client.post(f"{ACTIVITIES}/{activity['id']}/complete", json={}, headers=_auth(other)).status_code == 404
    assert client.post(f"{ACTIVITIES}/{activity['id']}/cancel", headers=_auth(other)).status_code == 404

    # Untouched for the owner.
    owner_today = _view(client, cast["farmer"], "today").json()
    assert owner_today["total"] == 1 and owner_today["items"][0]["status"] == "planned"


def test_validation(client: TestClient, cast: dict) -> None:
    _, cycle = _setup(client, cast["farmer"])
    # Far-past planned date.
    assert _schedule(client, cast["farmer"], cycle["id"], TODAY - timedelta(days=400)).status_code == 422
    # Notes over the limit.
    r = client.post(
        ACTIVITIES,
        json={"cycle_id": cycle["id"], "activity_type": "other", "planned_date": str(TODAY), "notes": "x" * 1001},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422
    # Anonymous.
    assert client.get(ACTIVITIES).status_code == 401
