"""Worker wage tracking on approved attendance (Phase 30).

The contract under test:

* wages are calculated **server-side** from the daily rate snapshotted when the worker was
  hired (``application.offered_daily_rate``), never from the request;
* only **approved** workdays count toward earnings;
* one payment per attendance day: an identical retry returns the original, a different
  payment for the same day is refused;
* the three-day example: 3 × ₹450 approved → earned ₹1,350, one day paid ₹450 → ₹900 pending;
* the job owner records payments and reads the job's wages; a worker reads their own;
  anyone else gets a 404.
"""

import uuid
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db.session import SessionLocal
from app.services import attendance as attendance_service

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
JOBS = "/api/v1/jobs"
APPS = "/api/v1/applications"
HIRING = "/api/v1/hiring"
PASSWORD = "S3cure-Passw0rd"
RATE = "450.00"


# --- helpers ------------------------------------------------------------------


def _email(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}@example.com"


def _register(client: TestClient, roles: list[str], name: str) -> dict:
    payload = {"name": name, "email": _email("wage"), "password": PASSWORD, "roles": roles}
    r = client.post(REGISTER, json=payload)
    assert r.status_code == 201, r.text
    return r.json()


def _token(client: TestClient, email: str) -> str:
    r = client.post(LOGIN, json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _job(client: TestClient, token: str, *, start: date, end: date) -> dict:
    r = client.post(
        JOBS,
        json={
            "title": "Onion harvest",
            "description": "Harvest onions in the north field, tools provided.",
            "district": "Nashik",
            "required_skill": "harvesting",
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "workers_needed": 3,
            "offered_daily_rate": RATE,
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _hired_worker(client: TestClient, owner_token: str, job_id: int) -> tuple[str, dict]:
    worker = _register(client, ["worker"], "Worker")
    worker_token = _token(client, worker["email"])
    r = client.post(f"{JOBS}/{job_id}/applications", json={"message": "Ready"}, headers=_auth(worker_token))
    assert r.status_code == 201, r.text
    hired = client.post(f"{APPS}/{r.json()['id']}/hire", headers=_auth(owner_token))
    assert hired.status_code == 200, hired.text
    return worker_token, hired.json()


def _approved_day(
    client: TestClient, worker_token: str, owner_token: str, job_id: int, *, reuse: bool = False
) -> dict:
    """Check in, check out and approve the current workday.

    Attendance allows one record per workday, so calling this twice on the same day
    returns the *same* record (a 200 on check-in). Pass ``reuse=True`` for the follow-up
    calls when several "days" are being counted in one test run.
    """
    checked = client.post(f"{HIRING}/jobs/{job_id}/attendance/check-in", headers=_auth(worker_token))
    assert checked.status_code in ({200, 201} if reuse else {201}), checked.text
    out = client.post(f"{HIRING}/jobs/{job_id}/attendance/check-out", headers=_auth(worker_token))
    assert out.status_code == 200, out.text
    record_id = out.json()["id"]
    approved = client.post(f"{HIRING}/attendance/{record_id}/approve", headers=_auth(owner_token))
    assert approved.status_code == 200, approved.text
    return approved.json()


def _approve_days(
    client: TestClient, worker_token: str, owner_token: str, job_id: int, count: int
) -> list[dict]:
    """Approve ``count`` distinct workdays for one worker on one job.

    The workday is a real calendar date, so several days cannot be produced by calling
    check-in repeatedly — the second call is an idempotent repeat of the first. Instead the
    extra days are inserted directly as approved attendance rows, which is the shape the
    database holds after a multi-day job. The first day goes through the real endpoints.
    """
    days = [_approved_day(client, worker_token, owner_token, job_id)]
    with SessionLocal() as db:
        first = db.execute(
            text("SELECT application_id, job_id, worker_id, workday FROM worker_attendance WHERE id = :i"),
            {"i": days[0]["id"]},
        ).one()
        for offset in range(1, count):
            row = db.execute(
                text(
                    "INSERT INTO worker_attendance "
                    "(application_id, job_id, worker_id, workday, check_in_at, check_out_at, status, approved_by, approved_at) "
                    "VALUES (:app, :job, :worker, :day, now(), now(), 'approved', :by, now()) RETURNING id"
                ),
                {
                    "app": first.application_id,
                    "job": first.job_id,
                    "worker": first.worker_id,
                    "day": first.workday + timedelta(days=offset),
                    "by": None,
                },
            ).one()
            db.commit()
            days.append({"id": row.id, "status": "approved"})
    return days


def _pay(client: TestClient, token: str, attendance_id: int, **details):
    body = {"method": "cash", **details}
    return client.post(f"{HIRING}/attendance/{attendance_id}/payment", json=body, headers=_auth(token))


def _summary(client: TestClient, token: str, job_id: int) -> dict:
    r = client.get(f"{HIRING}/jobs/{job_id}/wages/me", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def setup(isolated_client: TestClient) -> dict:
    client = isolated_client
    owner = _register(client, ["farmer"], "Owner")
    owner_token = _token(client, owner["email"])
    today = attendance_service.india_today()
    # Half-open [today, today+5): room for several workdays.
    job = _job(client, owner_token, start=today, end=today + timedelta(days=5))
    worker_token, application = _hired_worker(client, owner_token, job["id"])
    return {
        "owner": owner_token,
        "owner_id": owner["id"],
        "worker": worker_token,
        "worker_id": application["worker_id"],
        "job": job,
        "application": application,
        "today": today,
    }


# --- the headline example -----------------------------------------------------


def test_three_approved_days_then_one_payment(
    isolated_client: TestClient, setup: dict
) -> None:
    """3 approved days at ₹450 → earned ₹1,350; one day paid → ₹450 paid, ₹900 pending."""
    client = isolated_client
    job_id = setup["job"]["id"]

    # The rate is the one snapshotted at hire, not a client-supplied figure.
    assert setup["application"]["offered_daily_rate"] == RATE

    days = _approve_days(client, setup["worker"], setup["owner"], job_id, 3)

    # Three approved days is the whole picture: ₹1,350 earned, nothing paid yet.
    summary = _summary(client, setup["worker"], job_id)
    assert summary["daily_rate"] == RATE
    assert summary["approved_days"] == 3
    assert summary["earned"] == "1350.00"
    assert summary["paid"] == "0.00"
    assert summary["pending"] == "1350.00"
    assert len(summary["approved_workdays"]) == 3

    # Pay one day.
    paid = _pay(client, setup["owner"], days[0]["id"], method="upi", reference="UPI-998877")
    assert paid.status_code == 201, paid.text
    payment = paid.json()
    # The amount is computed on the server from the saved daily rate.
    assert payment["amount"] == RATE
    assert payment["daily_rate"] == RATE
    assert payment["method"] == "upi"
    assert payment["reference"] == "UPI-998877"
    assert payment["recorded_by"] == setup["owner_id"]
    assert payment["paid_at"].endswith("Z")

    after = _summary(client, setup["worker"], job_id)
    assert after["earned"] == "1350.00"
    assert after["paid"] == "450.00"
    assert after["pending"] == "900.00"


def test_owner_sees_every_worker_summary(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    job_id = setup["job"]["id"]
    second_token, second = _hired_worker(client, setup["owner"], job_id)

    _approved_day(client, setup["worker"], setup["owner"], job_id)
    _approved_day(client, second_token, setup["owner"], job_id)

    rows = client.get(f"{HIRING}/jobs/{job_id}/wages", headers=_auth(setup["owner"]))
    assert rows.status_code == 200, rows.text
    body = rows.json()
    assert len(body) == 2
    assert {r["worker_id"] for r in body} == {setup["worker_id"], second["worker_id"]}
    for row in body:
        assert row["summary"]["earned"] == "450.00"
        assert row["summary"]["pending"] == "450.00"
        assert row["worker_name"] == "Worker"


# --- only approved days earn --------------------------------------------------


def test_unapproved_attendance_earns_nothing_and_cannot_be_paid(
    isolated_client: TestClient, setup: dict
) -> None:
    client = isolated_client
    job_id = setup["job"]["id"]

    # Checked in and out, but NOT approved.
    client.post(f"{HIRING}/jobs/{job_id}/attendance/check-in", headers=_auth(setup["worker"]))
    out = client.post(f"{HIRING}/jobs/{job_id}/attendance/check-out", headers=_auth(setup["worker"]))
    assert out.status_code == 200
    record = out.json()
    assert record["status"] == "present"

    summary = _summary(client, setup["worker"], job_id)
    assert summary["approved_days"] == 0
    assert summary["earned"] == "0.00"
    assert summary["pending"] == "0.00"

    # Paying an unapproved day is refused.
    refused = _pay(client, setup["owner"], record["id"])
    assert refused.status_code == 409, refused.text
    assert "approved" in refused.json()["detail"].lower()

    # And nothing was recorded.
    assert (
        client.get(f"{HIRING}/attendance/{record['id']}/payment", headers=_auth(setup["owner"])).status_code
        == 404
    )


# --- duplicate submissions ----------------------------------------------------


def test_identical_retry_returns_the_original_payment(
    isolated_client: TestClient, setup: dict
) -> None:
    client = isolated_client
    day = _approved_day(client, setup["worker"], setup["owner"], setup["job"]["id"])

    first = _pay(client, setup["owner"], day["id"], method="cash")
    assert first.status_code == 201
    original = first.json()

    for _ in range(3):
        again = _pay(client, setup["owner"], day["id"], method="cash")
        assert again.status_code == 200, again.text
        assert again.json()["id"] == original["id"]
        assert again.json()["paid_at"] == original["paid_at"]

    # One payment only: paid is one day's wage, not four.
    summary = _summary(client, setup["worker"], setup["job"]["id"])
    assert summary["paid"] == "450.00"
    assert summary["pending"] == "0.00"


def test_second_payment_with_different_details_is_refused(
    isolated_client: TestClient, setup: dict
) -> None:
    client = isolated_client
    day = _approved_day(client, setup["worker"], setup["owner"], setup["job"]["id"])

    assert _pay(client, setup["owner"], day["id"], method="cash").status_code == 201

    # A different method, reference — or both — for the same day is a conflict.
    for details in (
        {"method": "upi", "reference": "UPI-1"},
        {"method": "cash", "reference": "some note"},
        {"method": "bank_transfer"},
    ):
        r = _pay(client, setup["owner"], day["id"], **details)
        assert r.status_code == 409, (details, r.text)

    # The original payment still stands, unchanged.
    summary = _summary(client, setup["worker"], setup["job"]["id"])
    assert summary["paid"] == "450.00"


def test_repeated_payment_does_not_double_count(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    job_id = setup["job"]["id"]
    days = _approve_days(client, setup["worker"], setup["owner"], job_id, 2)

    _pay(client, setup["owner"], days[0]["id"], method="cash")
    _pay(client, setup["owner"], days[1]["id"], method="cash")
    # Retry both.
    _pay(client, setup["owner"], days[0]["id"], method="cash")
    _pay(client, setup["owner"], days[1]["id"], method="cash")

    summary = _summary(client, setup["worker"], job_id)
    assert summary["earned"] == "900.00"
    assert summary["paid"] == "900.00"
    assert summary["pending"] == "0.00"


# --- access -------------------------------------------------------------------


def test_cross_account_access_is_denied(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    job_id = setup["job"]["id"]
    day = _approved_day(client, setup["worker"], setup["owner"], job_id)
    _pay(client, setup["owner"], day["id"], method="cash")

    # Another worker: no summary, no payment access, cannot pay.
    other_worker = _register(client, ["worker"], "Other Worker")
    other_worker_token = _token(client, other_worker["email"])
    assert (
        client.get(f"{HIRING}/jobs/{job_id}/wages/me", headers=_auth(other_worker_token)).status_code
        == 404
    )
    assert (
        client.get(f"{HIRING}/attendance/{day['id']}/payment", headers=_auth(other_worker_token)).status_code
        == 404
    )
    assert _pay(client, other_worker_token, day["id"]).status_code == 403

    # Another owner: cannot see the job's wages, cannot pay.
    other_owner = _register(client, ["farmer"], "Other Owner")
    other_owner_token = _token(client, other_owner["email"])
    assert (
        client.get(f"{HIRING}/jobs/{job_id}/wages", headers=_auth(other_owner_token)).status_code
        == 404
    )
    assert _pay(client, other_owner_token, day["id"]).status_code == 404

    # The worker cannot pay (owner-only), and cannot read the whole-job roll-up.
    assert _pay(client, setup["worker"], day["id"]).status_code == 403
    assert (
        client.get(f"{HIRING}/jobs/{job_id}/wages", headers=_auth(setup["worker"])).status_code
        == 403
    )

    # The worker CAN read the payment on their own day.
    own = client.get(f"{HIRING}/attendance/{day['id']}/payment", headers=_auth(setup["worker"]))
    assert own.status_code == 200
    assert own.json()["amount"] == "450.00"


def test_warehouse_operator_owner_can_pay(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    operator = _register(client, ["warehouse_operator"], "Operator")
    operator_token = _token(client, operator["email"])
    today = attendance_service.india_today()
    job = _job(client, operator_token, start=today, end=today + timedelta(days=3))
    worker_token, _app = _hired_worker(client, operator_token, job["id"])

    day = _approved_day(client, worker_token, operator_token, job["id"])
    paid = _pay(client, operator_token, day["id"], method="bank_transfer", reference="UTR-77")
    assert paid.status_code == 201, paid.text
    assert paid.json()["amount"] == "450.00"

    assert _summary(client, worker_token, job["id"])["paid"] == "450.00"


# --- money is NUMERIC, not float ----------------------------------------------


def test_money_columns_are_numeric(isolated_client: TestClient, setup: dict) -> None:
    """The amount and rate live in PostgreSQL NUMERIC, so paise never drift."""
    client = isolated_client
    day = _approved_day(client, setup["worker"], setup["owner"], setup["job"]["id"])
    _pay(client, setup["owner"], day["id"], method="cash")

    with SessionLocal() as db:
        types = dict(
            db.execute(
                text(
                    "SELECT column_name, data_type FROM information_schema.columns "
                    "WHERE table_name = 'wage_payments' "
                    "AND column_name IN ('amount', 'daily_rate')"
                )
            ).all()
        )
    assert types == {"amount": "numeric", "daily_rate": "numeric"}
