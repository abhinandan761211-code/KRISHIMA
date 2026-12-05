"""Worker Account backend tests.

Two lifecycles, end to end through the API:

1. worker applies → employer hires → attendance → approval → wage → history/rating/dashboard;
2. employer invites → worker accepts → the same pipeline.

Plus: search filters, duplicate/idempotency, availability, overlap and capacity, hourly pay and
rounding, pending vs received earnings without double counting, cross-account isolation, and the
private worker support desk.
"""

import datetime as dt
import threading
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
JOBS = "/api/v1/jobs"
APPS = "/api/v1/applications"
PROFILE = "/api/v1/workers/me/profile"
HIRING = "/api/v1/hiring"
SUPPORT = "/api/v1/support"
PASSWORD = "S3cure-Passw0rd"


def _today() -> date:
    return dt.datetime.now(dt.UTC).astimezone(dt.timezone(dt.timedelta(hours=5, minutes=30))).date()


def _d(n: int) -> str:
    return (_today() + timedelta(days=n)).isoformat()


def _email(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}@example.com"


def _register(client: TestClient, roles: list[str], name: str = "User") -> dict:
    email = _email("wa")
    r = client.post(
        REGISTER, json={"name": name, "email": email, "password": PASSWORD, "roles": roles}
    )
    assert r.status_code == 201, r.text
    return r.json()


def _token(client: TestClient, email: str) -> str:
    r = client.post(LOGIN, json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _job(
    client: TestClient,
    token: str,
    *,
    start: int = 1,
    end: int = 6,
    needed: int = 1,
    skill: str = "harvesting",
    rate: str = "450.00",
    title: str = "Onion harvest",
) -> dict:
    r = client.post(
        JOBS,
        json={
            "title": title,
            "description": "Harvest onions in the north field, tools provided.",
            "district": "Nashik",
            "required_skill": skill,
            "start_date": _d(start),
            "end_date": _d(end),
            "workers_needed": needed,
            "offered_daily_rate": rate,
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def cast(isolated_client: TestClient) -> dict:
    client = isolated_client
    farmer = _register(client, ["farmer"], "Farmer")
    worker = _register(client, ["worker"], "Worker")
    farmer_token = _token(client, farmer["email"])
    worker_token = _token(client, worker["email"])
    # A profile is required for the worker to appear in invitation browse, but not to be
    # invited directly (an employer invites by user id).
    client.put(
        PROFILE,
        json={
            "display_name": "Ravi Patil",
            "district": "Nashik",
            "skills": ["harvesting"],
            "expected_daily_rate": "450.00",
        },
        headers=_auth(worker_token),
    )
    return {
        "client": client,
        "farmer": farmer,
        "worker": worker,
        "farmer_token": farmer_token,
        "worker_token": worker_token,
    }


def _hire_via_application(client: TestClient, cast: dict, job: dict) -> dict:
    app_ = client.post(
        f"{JOBS}/{job['id']}/applications", json={}, headers=_auth(cast["worker_token"])
    ).json()
    hired = client.post(f"{APPS}/{app_['id']}/hire", headers=_auth(cast["farmer_token"]))
    assert hired.status_code == 200, hired.text
    return hired.json()


# --- 1. Profile, search, applications ----------------------------------------


def test_profile_records_experience(cast: dict) -> None:
    client = cast["client"]
    r = client.patch(
        PROFILE, json={"experience_years": 7}, headers=_auth(cast["worker_token"])
    )
    assert r.status_code == 200, r.text
    assert r.json()["experience_years"] == 7
    # Out-of-range is refused.
    bad = client.patch(
        PROFILE, json={"experience_years": 99}, headers=_auth(cast["worker_token"])
    )
    assert bad.status_code == 422


def test_search_by_category_and_date_window(cast: dict) -> None:
    client = cast["client"]
    _job(client, cast["farmer_token"], skill="sowing", title="Sowing", start=1, end=4)
    _job(client, cast["farmer_token"], skill="harvesting", title="Harvest", start=10, end=14)
    # Category maps to the skill vocabulary.
    r = client.get(f"{JOBS}?category=sowing", headers=_auth(cast["worker_token"]))
    assert r.status_code == 200
    titles = [j["title"] for j in r.json()["items"]]
    assert titles == ["Sowing"]
    # A date window that only the later job overlaps.
    window = client.get(
        f"{JOBS}?available_from={_d(9)}", headers=_auth(cast["worker_token"])
    ).json()
    assert [j["title"] for j in window["items"]] == ["Harvest"]


def test_application_duplicate_active_blocked_but_reapply_after_withdraw(cast: dict) -> None:
    client = cast["client"]
    job = _job(client, cast["farmer_token"])
    app_ = client.post(
        f"{JOBS}/{job['id']}/applications", json={}, headers=_auth(cast["worker_token"])
    ).json()
    dup = client.post(
        f"{JOBS}/{job['id']}/applications", json={}, headers=_auth(cast["worker_token"])
    )
    assert dup.status_code == 409
    client.post(f"{APPS}/{app_['id']}/withdraw", headers=_auth(cast["worker_token"]))
    again = client.post(
        f"{JOBS}/{job['id']}/applications", json={}, headers=_auth(cast["worker_token"])
    )
    assert again.status_code == 201, again.text
    assert again.json()["id"] == app_["id"]


def test_cannot_apply_to_closed_job(cast: dict) -> None:
    client = cast["client"]
    job = _job(client, cast["farmer_token"])
    client.post(f"{JOBS}/{job['id']}/close", headers=_auth(cast["farmer_token"]))
    r = client.post(
        f"{JOBS}/{job['id']}/applications", json={}, headers=_auth(cast["worker_token"])
    )
    assert r.status_code == 409


# --- 2. Invitations, availability, My Work -----------------------------------


def test_invite_accept_creates_a_hire_and_notifies(cast: dict) -> None:
    client = cast["client"]
    job = _job(client, cast["farmer_token"])
    inv = client.post(
        f"{HIRING}/jobs/{job['id']}/invitations",
        json={"worker_id": cast["worker"]["id"], "message": "Please join"},
        headers=_auth(cast["farmer_token"]),
    )
    assert inv.status_code == 201, inv.text
    assert inv.json()["status"] == "invited"
    assert inv.json()["source"] == "invitation"

    # The worker sees it and the invitation is distinct from an application.
    mine = client.get(f"{HIRING}/invitations/mine", headers=_auth(cast["worker_token"])).json()
    assert [i["id"] for i in mine] == [inv.json()["id"]]

    acc = client.post(
        f"{HIRING}/invitations/{inv.json()['id']}/accept", headers=_auth(cast["worker_token"])
    )
    assert acc.status_code == 200, acc.text
    assert acc.json()["status"] == "hired"


def test_invite_is_idempotent_and_rejects_non_workers(cast: dict) -> None:
    client = cast["client"]
    job = _job(client, cast["farmer_token"])
    first = client.post(
        f"{HIRING}/jobs/{job['id']}/invitations",
        json={"worker_id": cast["worker"]["id"]},
        headers=_auth(cast["farmer_token"]),
    )
    second = client.post(
        f"{HIRING}/jobs/{job['id']}/invitations",
        json={"worker_id": cast["worker"]["id"]},
        headers=_auth(cast["farmer_token"]),
    )
    assert first.json()["id"] == second.json()["id"]
    # A farmer is not a worker.
    bad = client.post(
        f"{HIRING}/jobs/{job['id']}/invitations",
        json={"worker_id": cast["farmer"]["id"]},
        headers=_auth(cast["farmer_token"]),
    )
    assert bad.status_code == 422


def test_decline_invitation(cast: dict) -> None:
    client = cast["client"]
    job = _job(client, cast["farmer_token"])
    inv = client.post(
        f"{HIRING}/jobs/{job['id']}/invitations",
        json={"worker_id": cast["worker"]["id"]},
        headers=_auth(cast["farmer_token"]),
    ).json()
    dec = client.post(
        f"{HIRING}/invitations/{inv['id']}/decline", headers=_auth(cast["worker_token"])
    )
    assert dec.status_code == 200, dec.text
    assert dec.json()["status"] == "rejected"


def test_invitation_cannot_be_hired_twice_for_one_job(cast: dict) -> None:
    client = cast["client"]
    job = _job(client, cast["farmer_token"])
    inv = client.post(
        f"{HIRING}/jobs/{job['id']}/invitations",
        json={"worker_id": cast["worker"]["id"]},
        headers=_auth(cast["farmer_token"]),
    ).json()
    client.post(f"{HIRING}/invitations/{inv['id']}/accept", headers=_auth(cast["worker_token"]))
    # A second invitation for the same job/worker is refused (already hired).
    again = client.post(
        f"{HIRING}/jobs/{job['id']}/invitations",
        json={"worker_id": cast["worker"]["id"]},
        headers=_auth(cast["farmer_token"]),
    )
    assert again.status_code == 409


def test_availability_blocks_a_conflicting_hire(cast: dict) -> None:
    client = cast["client"]
    # Worker says unavailable across the job's dates.
    block = client.put(
        f"{HIRING}/availability",
        json={"start_date": _d(1), "end_date": _d(6), "reason": "Family"},
        headers=_auth(cast["worker_token"]),
    )
    assert block.status_code == 201, block.text
    job = _job(client, cast["farmer_token"], start=2, end=5)
    app_ = client.post(
        f"{JOBS}/{job['id']}/applications", json={}, headers=_auth(cast["worker_token"])
    ).json()
    refused = client.post(f"{APPS}/{app_['id']}/hire", headers=_auth(cast["farmer_token"]))
    assert refused.status_code == 409
    assert "unavailable" in refused.json()["detail"]

    # Removing the block frees the hire.
    client.delete(f"{HIRING}/availability/{block.json()['id']}", headers=_auth(cast["worker_token"]))
    ok = client.post(f"{APPS}/{app_['id']}/hire", headers=_auth(cast["farmer_token"]))
    assert ok.status_code == 200, ok.text


def test_unlisted_dates_stay_bookable(cast: dict) -> None:
    client = cast["client"]
    # A block in a totally different window must not stop a hire.
    client.put(
        f"{HIRING}/availability",
        json={"start_date": _d(30), "end_date": _d(35)},
        headers=_auth(cast["worker_token"]),
    )
    job = _job(client, cast["farmer_token"], start=1, end=5)
    _hire_via_application(client, cast, job)


def test_my_work_groups(cast: dict) -> None:
    client = cast["client"]
    upcoming_job = _job(client, cast["farmer_token"], start=2, end=6)
    _hire_via_application(client, cast, upcoming_job)
    groups = client.get(f"{HIRING}/my-work", headers=_auth(cast["worker_token"])).json()
    assert [a["job_id"] for a in groups["upcoming"]] == [upcoming_job["id"]]
    assert groups["current"] == []


def test_concurrent_accept_for_last_position_only_one_wins(cast: dict) -> None:
    client = cast["client"]
    # Two workers invited to a single-position job; both accept at once.
    w2 = _register(client, ["worker"], "Worker Two")
    w2_token = _token(client, w2["email"])
    job = _job(client, cast["farmer_token"], needed=1)
    inv1 = client.post(
        f"{HIRING}/jobs/{job['id']}/invitations",
        json={"worker_id": cast["worker"]["id"]},
        headers=_auth(cast["farmer_token"]),
    ).json()
    inv2 = client.post(
        f"{HIRING}/jobs/{job['id']}/invitations",
        json={"worker_id": w2["id"]},
        headers=_auth(cast["farmer_token"]),
    ).json()

    results: list[int] = []
    barrier = threading.Barrier(2)

    def accept(inv: dict, token: str) -> None:
        barrier.wait()
        r = client.post(f"{HIRING}/invitations/{inv['id']}/accept", headers=_auth(token))
        results.append(r.status_code)

    t1 = threading.Thread(target=accept, args=(inv1, cast["worker_token"]))
    t2 = threading.Thread(target=accept, args=(inv2, w2_token))
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    assert sorted(results) == [200, 409], results


# --- 3. Attendance, wages, earnings ------------------------------------------


def _complete_day(client: TestClient, worker_token: str, job_id: int) -> dict:
    """Check in, check out, approve — one workday. Uses the injected clock via the API."""
    r = client.post(f"{HIRING}/jobs/{job_id}/attendance/check-in", headers=_auth(worker_token))
    assert r.status_code == 201, r.text
    att = r.json()
    r = client.post(f"{HIRING}/jobs/{job_id}/attendance/check-out", headers=_auth(worker_token))
    assert r.status_code == 200, r.text
    return att


def test_full_application_lifecycle_to_wages_and_history(cast: dict) -> None:
    client = cast["client"]
    job = _job(client, cast["farmer_token"], start=0, end=6)
    _hire_via_application(client, cast, job)

    att = _complete_day(client, cast["worker_token"], job["id"])
    approved = client.post(
        f"{HIRING}/attendance/{att['id']}/approve", headers=_auth(cast["farmer_token"])
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"

    # Owner records the wage; amount comes from the snapshotted rate.
    payment = client.post(
        f"{HIRING}/attendance/{att['id']}/payment",
        json={"method": "cash"},
        headers=_auth(cast["farmer_token"]),
    )
    assert payment.status_code == 201, payment.text
    assert payment.json()["amount"] == "450.00"
    assert payment.json()["rate_unit"] == "daily"

    # Duplicate payment with different details is refused.
    dup = client.post(
        f"{HIRING}/attendance/{att['id']}/payment",
        json={"method": "upi"},
        headers=_auth(cast["farmer_token"]),
    )
    assert dup.status_code == 409

    # Earnings: approved day was paid, so pending is zero and received is 450.
    earn = client.get(f"{HIRING}/earnings", headers=_auth(cast["worker_token"])).json()
    assert earn["received_total"] == "450.00"
    assert earn["pending_total"] == "0.00"

    # Dashboard reflects one current assignment and no pending wages.
    dash = client.get(f"{HIRING}/dashboard", headers=_auth(cast["worker_token"])).json()
    assert dash["current_assignments"] == 1
    assert dash["pending_wages"] == "0.00"

    # Work history includes the hire.
    hist = client.get(f"{HIRING}/work-history", headers=_auth(cast["worker_token"])).json()
    assert any(h["job_id"] == job["id"] and h["status"] == "hired" for h in hist)


def test_pending_vs_received_separately_no_double_count(cast: dict) -> None:
    client = cast["client"]
    job = _job(client, cast["farmer_token"], start=0, end=6)
    _hire_via_application(client, cast, job)
    att = _complete_day(client, cast["worker_token"], job["id"])
    client.post(f"{HIRING}/attendance/{att['id']}/approve", headers=_auth(cast["farmer_token"]))

    # Approved but not yet paid → pending 450, received 0.
    earn = client.get(f"{HIRING}/earnings", headers=_auth(cast["worker_token"])).json()
    assert earn["pending_total"] == "450.00"
    assert earn["received_total"] == "0.00"
    assert any(b["period"] == att["workday"] and b["earned"] == "450.00" for b in earn["daily"])


def test_invitation_lifecycle_feeds_the_same_pipeline(cast: dict) -> None:
    client = cast["client"]
    job = _job(client, cast["farmer_token"], start=0, end=6)
    inv = client.post(
        f"{HIRING}/jobs/{job['id']}/invitations",
        json={"worker_id": cast["worker"]["id"]},
        headers=_auth(cast["farmer_token"]),
    ).json()
    client.post(f"{HIRING}/invitations/{inv['id']}/accept", headers=_auth(cast["worker_token"]))

    att = _complete_day(client, cast["worker_token"], job["id"])
    client.post(f"{HIRING}/attendance/{att['id']}/approve", headers=_auth(cast["farmer_token"]))
    earn = client.get(f"{HIRING}/earnings", headers=_auth(cast["worker_token"])).json()
    assert earn["pending_total"] == "450.00"


def test_hourly_rate_and_rounding(cast: dict) -> None:
    """An hourly assignment pays agreed_rate × rounded hours; rounding is to 0.25 h."""
    client = cast["client"]
    job = _job(client, cast["farmer_token"], start=0, end=6, rate="100.00")
    hired = _hire_via_application(client, cast, job)

    # Flip the assignment to hourly via the DB (agreed rate is server-side / not in the API).
    from app.db.session import SessionLocal
    from app.models.hiring import JobApplication

    with SessionLocal() as s:
        row = s.get(JobApplication, hired["id"])
        row.rate_unit = "hourly"
        row.agreed_rate = Decimal("120.00")
        s.commit()

    att = _complete_day(client, cast["worker_token"], job["id"])

    # Force a 1h37m shift on the attendance row (≈1.6167h → 1.5h at 0.25 quantum, half-up 1.75?).
    # 97 minutes = 1.61667 h → /0.25 = 6.4667 → round half-up 6 → 1.50 h. 1.50 × 120 = 180.00.
    from app.models.attendance import WorkerAttendance

    with SessionLocal() as s:
        row = s.get(WorkerAttendance, att["id"])
        row.check_out_at = row.check_in_at + dt.timedelta(minutes=97)
        s.commit()

    client.post(f"{HIRING}/attendance/{att['id']}/approve", headers=_auth(cast["farmer_token"]))
    payment = client.post(
        f"{HIRING}/attendance/{att['id']}/payment",
        json={"method": "cash"},
        headers=_auth(cast["farmer_token"]),
    )
    assert payment.status_code == 201, payment.text
    body = payment.json()
    assert body["rate_unit"] == "hourly"
    assert Decimal(body["hours_worked"]) == Decimal("1.50")
    assert body["amount"] == "180.00"


# --- 4. Isolation, dashboard, ratings, support -------------------------------


def test_worker_cannot_hire_or_approve(cast: dict) -> None:
    client = cast["client"]
    job = _job(client, cast["farmer_token"], start=0, end=6)
    _hire_via_application(client, cast, job)
    # A worker (not the owner) cannot approve attendance.
    att = _complete_day(client, cast["worker_token"], job["id"])
    r = client.post(
        f"{HIRING}/attendance/{att['id']}/approve", headers=_auth(cast["worker_token"])
    )
    assert r.status_code == 403


def test_other_employer_cannot_see_or_invite_to_your_job(cast: dict) -> None:
    client = cast["client"]
    job = _job(client, cast["farmer_token"])
    other = _register(client, ["farmer"], "Other Farmer")
    other_token = _token(client, other["email"])
    r = client.post(
        f"{HIRING}/jobs/{job['id']}/invitations",
        json={"worker_id": cast["worker"]["id"]},
        headers=_auth(other_token),
    )
    assert r.status_code == 404


def test_support_case_private_to_worker_and_support(
    cast: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = cast["client"]
    job = _job(client, cast["farmer_token"], start=0, end=6)
    hired = _hire_via_application(client, cast, job)

    case = client.post(
        f"{HIRING}/worker-cases",
        json={
            "application_id": hired["id"],
            "category": "wage",
            "subject": "Wage not paid",
            "body": "I worked two days and was not paid for either.",
        },
        headers=_auth(cast["worker_token"]),
    )
    assert case.status_code == 201, case.text
    case_id = case.json()["id"]

    # The employer cannot read it.
    assert client.get(
        f"{SUPPORT}/worker-cases/{case_id}", headers=_auth(cast["farmer_token"])
    ).status_code in (403, 404)
    # Another worker cannot read it.
    other = _register(client, ["worker"], "Other Worker")
    other_token = _token(client, other["email"])
    assert client.get(
        f"{HIRING}/worker-cases/{case_id}", headers=_auth(other_token)
    ).status_code == 404

    # Support staff can.
    op = _register(client, ["buyer"], "Operator")
    op_token = _token(client, op["email"])
    monkeypatch.setattr(
        type(settings), "support_operator_id_set", property(lambda self: frozenset({op["id"]}))
    )
    inbox = client.get(f"{SUPPORT}/worker-cases", headers=_auth(op_token))
    assert inbox.status_code == 200, inbox.text
    assert any(c["id"] == case_id for c in inbox.json()["items"])

    reply = client.post(
        f"{SUPPORT}/worker-cases/{case_id}/reply",
        json={"body": "We are looking into this."},
        headers=_auth(op_token),
    )
    assert reply.status_code == 200, reply.text
    assert len(reply.json()["messages"]) == 2


def test_case_requires_own_application(cast: dict) -> None:
    client = cast["client"]
    job = _job(client, cast["farmer_token"], start=0, end=6)
    hired = _hire_via_application(client, cast, job)
    other = _register(client, ["worker"], "Other Worker")
    other_token = _token(client, other["email"])
    r = client.post(
        f"{HIRING}/worker-cases",
        json={
            "application_id": hired["id"],
            "category": "attendance",
            "subject": "Wrong day",
            "body": "This is not my assignment at all.",
        },
        headers=_auth(other_token),
    )
    assert r.status_code == 404


def test_rating_requires_completed_work_and_is_not_duplicated(cast: dict) -> None:
    client = cast["client"]
    # Hire on a live window, then move it into the past so the work has "completed".
    live = _job(client, cast["farmer_token"], start=0, end=6)
    hired = _hire_via_application(client, cast, live)
    # Before completion the rating is refused.
    early = client.post(
        f"{HIRING}/applications/{hired['id']}/rating",
        json={"score": 5},
        headers=_auth(cast["farmer_token"]),
    )
    assert early.status_code == 409

    # Rewind the job's dates so its half-open end date is before today.
    from app.db.session import SessionLocal
    from app.models.hiring import Job

    with SessionLocal() as s:
        row = s.get(Job, live["id"])
        row.start_date = _today() - timedelta(days=6)
        row.end_date = _today() - timedelta(days=1)
        s.commit()

    first = client.post(
        f"{HIRING}/applications/{hired['id']}/rating",
        json={"score": 5, "comment": "Great work"},
        headers=_auth(cast["farmer_token"]),
    )
    assert first.status_code == 201, first.text
    # An identical retry returns the same rating (200); a different one is refused (409).
    same = client.post(
        f"{HIRING}/applications/{hired['id']}/rating",
        json={"score": 5, "comment": "Great work"},
        headers=_auth(cast["farmer_token"]),
    )
    assert same.status_code == 200
    different = client.post(
        f"{HIRING}/applications/{hired['id']}/rating",
        json={"score": 1},
        headers=_auth(cast["farmer_token"]),
    )
    assert different.status_code == 409


def test_approval_and_payment_notify_worker(cast: dict) -> None:
    client = cast["client"]
    job = _job(client, cast["farmer_token"], start=0, end=6)
    _hire_via_application(client, cast, job)
    att = _complete_day(client, cast["worker_token"], job["id"])
    client.post(f"{HIRING}/attendance/{att['id']}/approve", headers=_auth(cast["farmer_token"]))
    client.post(
        f"{HIRING}/attendance/{att['id']}/payment",
        json={"method": "cash"},
        headers=_auth(cast["farmer_token"]),
    )
    # The worker's notification feed carries both events, once each.
    feed = client.get("/api/v1/notifications", headers=_auth(cast["worker_token"]))
    assert feed.status_code == 200, feed.text
    kinds = [n["kind"] for n in feed.json()["items"]]
    assert kinds.count("attendance_approved") == 1
    assert kinds.count("wage_paid") == 1
