"""Worker attendance on hired job applications (Phase 29).

The contract under test:

* the **workday is the Asia/Kolkata date**, while check-in/check-out are stored in UTC;
* one record per hired application per workday, and repeats preserve the original
  timestamps;
* checkout before check-in is refused;
* a workday outside the job's schedule is refused;
* the job owner (farmer or warehouse operator) can view and approve; the worker sees
  their own records and approval status; nobody else sees anything.
"""

import uuid
from datetime import UTC, date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db.session import SessionLocal
from app.models.attendance import WorkerAttendance
from app.models.hiring import Job
from app.services import attendance as service

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
JOBS = "/api/v1/jobs"
APPS = "/api/v1/applications"
ATT = "/api/v1/hiring"
PASSWORD = "S3cure-Passw0rd"


# --- helpers ------------------------------------------------------------------


def _email(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}@example.com"


def _register(client: TestClient, roles: list[str], name: str) -> dict:
    payload = {"name": name, "email": _email("att"), "password": PASSWORD, "roles": roles}
    r = client.post(REGISTER, json=payload)
    assert r.status_code == 201, r.text
    return r.json()


def _token(client: TestClient, email: str) -> str:
    r = client.post(LOGIN, json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _job(client: TestClient, token: str, *, start: date, end: date, needed: int = 1) -> dict:
    r = client.post(
        JOBS,
        json={
            "title": "Onion harvest",
            "description": "Harvest onions in the north field, tools provided.",
            "district": "Nashik",
            "required_skill": "harvesting",
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "workers_needed": needed,
            "offered_daily_rate": "450.00",
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _apply(client: TestClient, token: str, job_id: int) -> dict:
    r = client.post(f"{JOBS}/{job_id}/applications", json={"message": "Ready"}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _hire(client: TestClient, token: str, application_id: int) -> dict:
    r = client.post(f"{APPS}/{application_id}/hire", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _at(day: date, hour_utc: int, minute: int = 0) -> datetime:
    """A UTC instant on ``day`` — used to drive the injected clock."""
    return datetime(day.year, day.month, day.day, hour_utc, minute, tzinfo=UTC)


@pytest.fixture
def setup(isolated_client: TestClient) -> dict:
    """An owner (farmer) with a job running today, and one hired worker."""
    client = isolated_client
    owner = _register(client, ["farmer"], "Owner")
    worker = _register(client, ["worker"], "Worker")
    owner_token, worker_token = _token(client, owner["email"]), _token(client, worker["email"])

    # Hiring and attendance now share one business date: the India calendar date.
    today = service.india_today()
    # Half-open [today, today+3): today (and the IST day) is a scheduled workday.
    job = _job(client, owner_token, start=today, end=today + timedelta(days=3))
    application = _apply(client, worker_token, job["id"])
    hired = _hire(client, owner_token, application["id"])

    return {
        "owner": owner_token,
        "owner_id": owner["id"],
        "worker": worker_token,
        "worker_id": worker["id"],
        "job": job,
        "application": hired,
        "today": today,
    }


def _check_in(client: TestClient, token: str, job_id: int, now: datetime | None = None):
    return client.post(f"{ATT}/jobs/{job_id}/attendance/check-in", headers=_auth(token))


def _check_out(client: TestClient, token: str, job_id: int):
    return client.post(f"{ATT}/jobs/{job_id}/attendance/check-out", headers=_auth(token))


def _hired_worker_for(client: TestClient, owner_token: str, *, start: date, end: date) -> tuple[str, dict]:
    """A fresh job on the given dates plus a fresh hired worker (no overlapping hire)."""
    worker = _register(client, ["worker"], "Worker")
    worker_token = _token(client, worker["email"])
    job = _job(client, owner_token, start=start, end=end)
    app_record = _apply(client, worker_token, job["id"])
    hired = _hire(client, owner_token, app_record["id"])
    return worker_token, {"job": job, "application": hired, "worker_id": worker["id"]}


# --- the happy path -----------------------------------------------------------


def test_check_in_to_approval(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    job_id = setup["job"]["id"]

    checked = _check_in(client, setup["worker"], job_id)
    assert checked.status_code == 201, checked.text
    record = checked.json()
    assert record["job_id"] == job_id
    assert record["worker_id"] == setup["worker_id"]
    assert record["status"] == "present"
    assert record["check_out_at"] is None
    # The workday is the India calendar date, not the job's UTC start date.
    assert record["workday"] == service.india_today().isoformat()
    # Serialised in UTC regardless of the connection or server timezone.
    assert record["check_in_at"].endswith("Z") or "+00:00" in record["check_in_at"]

    out = _check_out(client, setup["worker"], job_id)
    assert out.status_code == 200, out.text
    assert out.json()["check_out_at"] is not None
    assert out.json()["id"] == record["id"]

    # The owner sees it, and approves the completed day.
    listed = client.get(f"{ATT}/jobs/{job_id}/attendance", headers=_auth(setup["owner"]))
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 1

    approved = client.post(
        f"{ATT}/attendance/{record['id']}/approve", headers=_auth(setup["owner"])
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert approved.json()["approved_by"] == setup["owner_id"]
    assert approved.json()["approved_at"]

    # The worker sees the approval status on their own record.
    mine = client.get(f"{ATT}/attendance/mine", headers=_auth(setup["worker"]))
    assert mine.status_code == 200
    assert mine.json()["items"][0]["status"] == "approved"


def test_workday_uses_ist_not_utc(isolated_client: TestClient, setup: dict, monkeypatch) -> None:
    """At 20:30 UTC it is already the next day in India, and that is the workday recorded."""
    client = isolated_client
    # Freeze "now" late on the previous UTC day, so its IST date is *today*. Deriving the
    # instants from the real date keeps the UTC->IST boundary check from going stale.
    utc_day = service.india_today() - timedelta(days=1)
    frozen = datetime(utc_day.year, utc_day.month, utc_day.day, 20, 30, tzinfo=UTC)  # 02:00 IST next day

    class _Frozen(datetime):
        @classmethod
        def now(cls, tz=None):  # noqa: ANN001, ANN206
            return frozen if tz is None else frozen.astimezone(tz)

    monkeypatch.setattr("app.services.attendance.datetime", _Frozen)

    # A job spanning the frozen IST date, with its own worker.
    ist_day = utc_day + timedelta(days=1)
    worker_token, made = _hired_worker_for(
        client, setup["owner"], start=ist_day, end=ist_day + timedelta(days=2)
    )
    job = made["job"]

    r = _check_in(client, worker_token, job["id"])
    assert r.status_code == 201, r.text
    assert r.json()["workday"] == ist_day.isoformat(), "must be the IST date, not the UTC date"


# --- duplicates preserve the original timestamps ------------------------------


def test_repeated_check_in_keeps_the_original_timestamp(
    isolated_client: TestClient, setup: dict, monkeypatch
) -> None:
    client = isolated_client
    job_id = setup["job"]["id"]

    first = _check_in(client, setup["worker"], job_id)
    assert first.status_code == 201
    original = first.json()
    original_at = original["check_in_at"]

    # Move the clock forward, then repeat: the stored instant must not move.
    later = datetime.now(UTC) + timedelta(hours=3)

    class _Later(datetime):
        @classmethod
        def now(cls, tz=None):  # noqa: ANN001, ANN206
            return later if tz is None else later.astimezone(tz)

    monkeypatch.setattr("app.services.attendance.datetime", _Later)

    repeat = _check_in(client, setup["worker"], job_id)
    assert repeat.status_code == 200, repeat.text
    assert repeat.json()["id"] == original["id"]
    assert repeat.json()["check_in_at"] == original_at

    # One record, not two.
    listed = client.get(f"{ATT}/jobs/{job_id}/attendance", headers=_auth(setup["owner"]))
    assert listed.json()["total"] == 1


def test_repeated_check_out_keeps_the_original_timestamp(
    isolated_client: TestClient, setup: dict, monkeypatch
) -> None:
    client = isolated_client
    job_id = setup["job"]["id"]
    _check_in(client, setup["worker"], job_id)

    first = _check_out(client, setup["worker"], job_id)
    assert first.status_code == 200
    original_out = first.json()["check_out_at"]

    later = datetime.now(UTC) + timedelta(hours=2)

    class _Later(datetime):
        @classmethod
        def now(cls, tz=None):  # noqa: ANN001, ANN206
            return later if tz is None else later.astimezone(tz)

    monkeypatch.setattr("app.services.attendance.datetime", _Later)

    repeat = _check_out(client, setup["worker"], job_id)
    assert repeat.status_code == 200, repeat.text
    assert repeat.json()["check_out_at"] == original_out


# --- invalid transitions ------------------------------------------------------


def test_checkout_before_checkin_is_refused(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    r = _check_out(client, setup["worker"], setup["job"]["id"])
    assert r.status_code == 409, r.text
    assert "check in" in r.json()["detail"].lower()

    # Nothing was created by the refusal.
    listed = client.get(f"{ATT}/jobs/{setup['job']['id']}/attendance", headers=_auth(setup["owner"]))
    assert listed.json()["total"] == 0


def test_workday_outside_the_schedule_is_refused(
    isolated_client: TestClient, setup: dict
) -> None:
    client = isolated_client
    today = service.india_today()

    # A job that finished two days ago. Hiring refuses a past start date, so the job is
    # created with a valid schedule and then moved into the past directly — the shape of
    # a real job whose dates have since elapsed.
    past_worker, past = _hired_worker_for(
        client, setup["owner"], start=today, end=today + timedelta(days=2)
    )
    with SessionLocal() as db:
        row = db.get(Job, past["job"]["id"])
        assert row is not None
        row.start_date = today - timedelta(days=5)
        row.end_date = today - timedelta(days=2)
        db.commit()
    r = _check_in(client, past_worker, past["job"]["id"])
    assert r.status_code == 409, r.text
    assert "schedule" in r.json()["detail"].lower()

    # A job that has not started yet.
    future_worker, future = _hired_worker_for(
        client, setup["owner"], start=today + timedelta(days=2), end=today + timedelta(days=5)
    )
    assert _check_in(client, future_worker, future["job"]["id"]).status_code == 409


def test_check_in_requires_a_hired_application(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    today = service.india_today()
    applicant = _register(client, ["worker"], "Applicant")
    applicant_token = _token(client, applicant["email"])
    job = _job(client, setup["owner"], start=today, end=today + timedelta(days=3))
    _apply(client, applicant_token, job["id"])  # applied, not hired

    r = _check_in(client, applicant_token, job["id"])
    assert r.status_code == 409, r.text
    assert "hired" in r.json()["detail"].lower()


def test_approve_requires_a_completed_day(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    record = _check_in(client, setup["worker"], setup["job"]["id"]).json()

    early = client.post(f"{ATT}/attendance/{record['id']}/approve", headers=_auth(setup["owner"]))
    assert early.status_code == 409, early.text
    assert "completed" in early.json()["detail"].lower()


def test_approval_is_idempotent(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    record = _check_in(client, setup["worker"], setup["job"]["id"]).json()
    _check_out(client, setup["worker"], setup["job"]["id"])

    first = client.post(f"{ATT}/attendance/{record['id']}/approve", headers=_auth(setup["owner"]))
    stamp = first.json()["approved_at"]
    again = client.post(f"{ATT}/attendance/{record['id']}/approve", headers=_auth(setup["owner"]))
    assert again.status_code == 200
    assert again.json()["approved_at"] == stamp


# --- access -------------------------------------------------------------------


def test_cross_account_access_is_denied(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    job_id = setup["job"]["id"]
    record = _check_in(client, setup["worker"], job_id).json()
    _check_out(client, setup["worker"], job_id)

    # Another worker cannot check in against this job, nor see this record.
    other = _register(client, ["worker"], "Other Worker")
    other_token = _token(client, other["email"])
    assert _check_in(client, other_token, job_id).status_code == 404
    assert client.get(f"{ATT}/attendance/mine", headers=_auth(other_token)).json()["total"] == 0

    # Another owner cannot read the job's attendance or approve the record.
    other_owner = _register(client, ["farmer"], "Other Owner")
    other_owner_token = _token(client, other_owner["email"])
    assert (
        client.get(f"{ATT}/jobs/{job_id}/attendance", headers=_auth(other_owner_token)).status_code
        == 404
    )
    assert (
        client.post(
            f"{ATT}/attendance/{record['id']}/approve", headers=_auth(other_owner_token)
        ).status_code
        == 404
    )

    # The worker cannot act as an owner, and the owner cannot check in as the worker.
    assert (
        client.get(f"{ATT}/jobs/{job_id}/attendance", headers=_auth(setup["worker"])).status_code
        == 403
    )
    assert (
        client.post(
            f"{ATT}/attendance/{record['id']}/approve", headers=_auth(setup["worker"])
        ).status_code
        == 403
    )
    assert _check_in(client, setup["owner"], job_id).status_code == 403


def test_warehouse_operator_owner_can_view_and_approve(
    isolated_client: TestClient, setup: dict
) -> None:
    """The employer need not be a farmer: a warehouse operator owns jobs too."""
    client = isolated_client
    operator = _register(client, ["warehouse_operator"], "Operator")
    operator_token = _token(client, operator["email"])
    today = service.india_today()
    worker_token, made = _hired_worker_for(
        client, operator_token, start=today, end=today + timedelta(days=3)
    )
    job = made["job"]

    record = _check_in(client, worker_token, job["id"]).json()
    _check_out(client, worker_token, job["id"])

    listed = client.get(f"{ATT}/jobs/{job['id']}/attendance", headers=_auth(operator_token))
    assert listed.status_code == 200
    assert listed.json()["total"] == 1

    approved = client.post(
        f"{ATT}/attendance/{record['id']}/approve", headers=_auth(operator_token)
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"


def test_timestamps_are_stored_and_served_in_utc(
    isolated_client: TestClient, setup: dict
) -> None:
    """The column is TIMESTAMPTZ and the payload states UTC, whatever the DB session zone."""
    client = isolated_client
    record = _check_in(client, setup["worker"], setup["job"]["id"]).json()

    # Served as UTC.
    assert record["check_in_at"].endswith("Z"), record["check_in_at"]

    # Stored as the same instant: read it back with the session in a non-UTC zone.
    with SessionLocal() as db:
        db.execute(text("SET TIME ZONE 'Asia/Kolkata'"))
        row = db.get(WorkerAttendance, record["id"])
        assert row is not None
        stored = row.check_in_at
        assert stored.tzinfo is not None
        # Same instant as what was served.
        served = datetime.fromisoformat(record["check_in_at"].replace("Z", "+00:00"))
        assert stored.astimezone(UTC) == served
# --- hiring and attendance must agree on the workday --------------------------


class _FrozenDateTime(datetime):
    """A ``datetime`` whose ``now()`` is pinned, patched into both services."""

    frozen: datetime

    @classmethod
    def now(cls, tz=None):  # noqa: ANN001, ANN206
        return cls.frozen if tz is None else cls.frozen.astimezone(tz)


@pytest.fixture
def clock_at_2030_utc(monkeypatch) -> datetime:
    """Freeze the clock at 2026-12-03T20:30Z — 02:00 IST on 2026-12-04.

    Both services are patched, so hiring and attendance see the same instant.
    """
    frozen = datetime(2026, 12, 3, 20, 30, tzinfo=UTC)
    _FrozenDateTime.frozen = frozen
    # ``india_today`` is the single seam both services read, so freezing it here pins
    # hiring and attendance to the same instant regardless of import style.
    monkeypatch.setattr(
        "app.core.activity.datetime", _FrozenDateTime, raising=False
    )
    # Event timestamps are separate: hiring stamps them with ``datetime.now(UTC)``, so
    # freezing that module pins ``cancelled_at`` / ``decided_at`` to the same instant.
    monkeypatch.setattr("app.services.hiring.datetime", _FrozenDateTime, raising=False)
    monkeypatch.setattr("app.services.attendance.datetime", _FrozenDateTime, raising=False)
    assert frozen.astimezone(timezone(timedelta(hours=5, minutes=30))).date() == date(2026, 12, 4)
    return frozen


def test_hiring_and_attendance_share_the_india_workday(
    isolated_client: TestClient, clock_at_2030_utc: datetime
) -> None:
    """At 20:30 UTC the India date is 4 Dec, and both sides must say 2026-12-04.

    This is the case the old UTC-based hiring check got wrong: it would have called
    2026-12-04 "the future" while attendance treated it as today.
    """
    client = isolated_client
    owner = _register(client, ["farmer"], "Owner")
    owner_token = _token(client, owner["email"])
    worker_token, made = _hired_worker_for(
        client, owner_token, start=date(2026, 12, 4), end=date(2026, 12, 6)
    )
    job = made["job"]

    # Hiring accepted a job starting on the *India* date, which is still "tomorrow" in UTC.
    assert job["start_date"] == "2026-12-04"

    # Attendance records that same India date as the workday.
    r = _check_in(client, worker_token, job["id"])
    assert r.status_code == 201, r.text
    record = r.json()
    assert record["workday"] == "2026-12-04"
    assert record["workday"] == job["start_date"], "hiring and attendance must agree"
    # The event instant itself is still UTC.
    assert record["check_in_at"] == "2026-12-03T20:30:00Z"


def test_job_creation_uses_the_india_date(
    isolated_client: TestClient, clock_at_2030_utc: datetime
) -> None:
    """A job starting on the India date is not "in the past", even though UTC says 3 Dec."""
    client = isolated_client
    owner = _register(client, ["farmer"], "Owner")
    owner_token = _token(client, owner["email"])

    # The India date (4 Dec) is acceptable.
    ok = client.post(
        JOBS,
        json={
            "title": "Onion harvest",
            "description": "Harvest onions in the north field, tools provided.",
            "district": "Nashik",
            "required_skill": "harvesting",
            "start_date": "2026-12-04",
            "end_date": "2026-12-06",
            "workers_needed": 1,
            "offered_daily_rate": "450.00",
        },
        headers=_auth(owner_token),
    )
    assert ok.status_code == 201, ok.text

    # The UTC date (3 Dec) is the past in India, so it is refused.
    past = client.post(
        JOBS,
        json={
            "title": "Yesterday's work",
            "description": "Harvest onions in the north field, tools provided.",
            "district": "Nashik",
            "required_skill": "harvesting",
            "start_date": "2026-12-03",
            "end_date": "2026-12-06",
            "workers_needed": 1,
            "offered_daily_rate": "450.00",
        },
        headers=_auth(owner_token),
    )
    assert past.status_code == 422, past.text
    assert "past" in past.json()["detail"].lower()


def test_cancel_cutoff_uses_the_india_date(
    isolated_client: TestClient, clock_at_2030_utc: datetime
) -> None:
    """A hire starting on the India date is already "today", so it cannot be cancelled."""
    client = isolated_client
    owner = _register(client, ["farmer"], "Owner")
    owner_token = _token(client, owner["email"])
    worker_token, made = _hired_worker_for(
        client, owner_token, start=date(2026, 12, 4), end=date(2026, 12, 6)
    )
    application_id = made["application"]["id"]

    # The job starts on the India date (today), so the cutoff has passed.
    blocked = client.post(f"{APPS}/{application_id}/cancel-hire", headers=_auth(owner_token))
    assert blocked.status_code == 409, blocked.text
    assert "before the start date" in blocked.json()["detail"].lower()

    # A hire that starts tomorrow in India can still be cancelled.
    later_token, later = _hired_worker_for(
        client, owner_token, start=date(2026, 12, 6), end=date(2026, 12, 8)
    )
    allowed = client.post(
        f"{APPS}/{later['application']['id']}/cancel-hire", headers=_auth(owner_token)
    )
    assert allowed.status_code == 200, allowed.text
    # The cancellation instant is still UTC, not the business date.
    assert allowed.json()["cancelled_at"].startswith("2026-12-03T20:30")
