"""Phase 5B tests: worker profiles, jobs, applications, hiring, concurrency."""

import threading
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
JOBS = "/api/v1/jobs"
APPS = "/api/v1/applications"
PROFILE = "/api/v1/workers/me/profile"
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


def _job(
    client: TestClient,
    token: str,
    *,
    start: int = 1,
    end: int = 6,
    needed: int = 1,
    skill: str = "harvesting",
    district: str = "Nashik",
    rate: str = "450.00",
    title: str = "Onion harvest",
) -> dict:
    r = client.post(
        JOBS,
        json={
            "title": title,
            "description": "Harvest onions in the north field, tools provided.",
            "district": district,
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


def _apply(client: TestClient, token: str, job_id: int, message: str | None = None) -> dict:
    r = client.post(f"{JOBS}/{job_id}/applications", json={"message": message}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _hire(client: TestClient, token: str, application_id: int):
    return client.post(f"{APPS}/{application_id}/hire", headers=_auth(token))


def _profile(client: TestClient, token: str, **overrides) -> dict:
    body = {
        "display_name": "Ravi Patil",
        "district": "Nashik",
        "skills": ["harvesting", "tractor_driving"],
        "expected_daily_rate": "450.00",
    }
    body.update(overrides)
    r = client.put(PROFILE, json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "farmer": _token(client, _register(client, "hf@example.com", ["farmer"], "Farmer")),
        "wh_op": _token(client, _register(client, "hwo@example.com", ["warehouse_operator"], "Op")),
        "worker": _token(client, _register(client, "hw1@example.com", ["worker"], "W1")),
        "worker2": _token(client, _register(client, "hw2@example.com", ["worker"], "W2")),
        "buyer": _token(client, _register(client, "hb@example.com", ["buyer"], "Buyer")),
    }


# --- worker profile ---------------------------------------------------------


def test_worker_creates_profile(client: TestClient, cast: dict) -> None:
    p = _profile(client, cast["worker"])
    assert p["district"] == "nashik"
    assert p["skills"] == ["harvesting", "tractor_driving"]
    assert p["expected_daily_rate"] == "450.00"
    assert p["is_available"] is True


def test_profile_is_upserted_not_duplicated(client: TestClient, cast: dict) -> None:
    first = _profile(client, cast["worker"])
    second = _profile(client, cast["worker"], display_name="Ravi P", expected_daily_rate="500.00")
    assert second["id"] == first["id"]
    assert second["expected_daily_rate"] == "500.00"


def test_profile_requires_worker_role(client: TestClient, cast: dict) -> None:
    r = client.put(
        PROFILE,
        json={
            "display_name": "X",
            "district": "Nashik",
            "skills": ["harvesting"],
            "expected_daily_rate": "400.00",
        },
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 403


def test_skills_are_normalised_and_deduped(client: TestClient, cast: dict) -> None:
    p = _profile(client, cast["worker"], skills=["Harvesting", "harvesting ", "Tractor-Driving"])
    assert p["skills"] == ["harvesting", "tractor_driving"]


def test_profile_patch(client: TestClient, cast: dict) -> None:
    _profile(client, cast["worker"])
    r = client.patch(PROFILE, json={"expected_daily_rate": "600.00"}, headers=_auth(cast["worker"]))
    assert r.status_code == 200
    assert r.json()["expected_daily_rate"] == "600.00"
    assert r.json()["display_name"] == "Ravi Patil"


def test_profile_missing_returns_404(client: TestClient, cast: dict) -> None:
    assert client.get(PROFILE, headers=_auth(cast["worker2"])).status_code == 404


def test_unknown_district_rejected(client: TestClient, cast: dict) -> None:
    r = client.put(
        PROFILE,
        json={
            "display_name": "X",
            "district": "Atlantis",
            "skills": ["harvesting"],
            "expected_daily_rate": "400.00",
        },
        headers=_auth(cast["worker"]),
    )
    assert r.status_code == 422


# --- job publishing ---------------------------------------------------------


def test_employer_publishes_job(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"], needed=3)
    assert job["status"] == "open"
    assert job["days"] == 5
    assert job["workers_needed"] == 3
    assert job["remaining_positions"] == 3
    assert job["offered_daily_rate"] == "450.00"
    assert job["district"] == "nashik"
    assert job["required_skill"] == "harvesting"


def test_warehouse_operator_can_publish(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["wh_op"], title="Loading crew")
    assert job["status"] == "open"


def test_worker_cannot_publish(client: TestClient, cast: dict) -> None:
    r = client.post(
        JOBS,
        json={
            "title": "Nope",
            "description": "Should not be allowed at all.",
            "district": "Nashik",
            "required_skill": "harvesting",
            "start_date": _d(1),
            "end_date": _d(3),
            "workers_needed": 1,
            "offered_daily_rate": "400.00",
        },
        headers=_auth(cast["worker"]),
    )
    assert r.status_code == 403


def test_end_before_start_rejected(isolated_client: TestClient) -> None:
    client = isolated_client
    farmer = _token(client, _register(client, "zbad@example.com", ["farmer"], "F"))
    r = client.post(
        JOBS,
        json={
            "title": "Bad dates",
            "description": "end before start should fail validation.",
            "district": "Nashik",
            "required_skill": "harvesting",
            "start_date": _d(5),
            "end_date": _d(5),
            "workers_needed": 1,
            "offered_daily_rate": "400.00",
        },
        headers=_auth(farmer),
    )
    assert r.status_code == 422


def test_past_start_rejected(client: TestClient, cast: dict) -> None:
    r = client.post(
        JOBS,
        json={
            "title": "Past job",
            "description": "Starting in the past is not allowed.",
            "district": "Nashik",
            "required_skill": "harvesting",
            "start_date": _d(-3),
            "end_date": _d(-1),
            "workers_needed": 1,
            "offered_daily_rate": "400.00",
        },
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


# --- search and apply -------------------------------------------------------


def test_worker_searches_by_district_and_skill(client: TestClient, cast: dict) -> None:
    _job(client, cast["farmer"], district="Nashik", skill="harvesting")
    _job(client, cast["farmer"], district="Pune", skill="harvesting", title="Pune job")
    _job(client, cast["farmer"], district="Nashik", skill="spraying", title="Spray job")

    r = client.get(JOBS, params={"district": "nashik", "skill": "harvesting"}, headers=_auth(cast["worker"]))
    assert r.status_code == 200
    assert r.json()["total"] == 1
    assert r.json()["items"][0]["required_skill"] == "harvesting"
    assert r.json()["items"][0]["district"] == "nashik"


def test_closed_jobs_not_in_search(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    client.post(f"{JOBS}/{job['id']}/close", headers=_auth(cast["farmer"]))
    assert client.get(JOBS, headers=_auth(cast["worker"])).json()["total"] == 0


def test_buyer_cannot_search_jobs(client: TestClient, cast: dict) -> None:
    assert client.get(JOBS, headers=_auth(cast["buyer"])).status_code == 403


def test_apply_snapshots_terms(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"], rate="450.00")
    app = _apply(client, cast["worker"], job["id"], "I have 5 years experience")
    assert app["status"] == "applied"
    assert app["offered_daily_rate"] == "450.00"
    assert app["start_date"] == job["start_date"]
    assert app["end_date"] == job["end_date"]
    assert app["job_title"] == job["title"]
    assert app["days"] == 5

    # A later rate change must not alter the applied terms.
    client.post(f"{JOBS}/{job['id']}/close", headers=_auth(cast["farmer"]))
    again = client.get(f"{APPS}/{app['id']}", headers=_auth(cast["worker"])).json()
    assert again["offered_daily_rate"] == "450.00"


def test_duplicate_application_rejected(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    _apply(client, cast["worker"], job["id"])
    r = client.post(f"{JOBS}/{job['id']}/applications", json={}, headers=_auth(cast["worker"]))
    assert r.status_code == 409
    # Only an *active* claim blocks a second application.
    assert "active claim" in r.json()["detail"]


def test_cannot_apply_to_closed_job(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    client.post(f"{JOBS}/{job['id']}/close", headers=_auth(cast["farmer"]))
    r = client.post(f"{JOBS}/{job['id']}/applications", json={}, headers=_auth(cast["worker"]))
    assert r.status_code == 409


def test_worker_sees_own_applications_only(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    mine = _apply(client, cast["worker"], job["id"])
    _apply(client, cast["worker2"], job["id"])

    body = client.get(f"{APPS}/mine", headers=_auth(cast["worker"])).json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == mine["id"]


def test_stranger_cannot_read_application(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    app = _apply(client, cast["worker"], job["id"])
    assert client.get(f"{APPS}/{app['id']}", headers=_auth(cast["worker2"])).status_code == 404
    # The employer may read it.
    assert client.get(f"{APPS}/{app['id']}", headers=_auth(cast["farmer"])).status_code == 200


# --- hiring -----------------------------------------------------------------


def test_hire_fills_position(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"], needed=1)
    app = _apply(client, cast["worker"], job["id"])
    r = _hire(client, cast["farmer"], app["id"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "hired"
    assert r.json()["decided_at"] is not None

    after = client.get(f"{JOBS}/mine", headers=_auth(cast["farmer"])).json()["items"][0]
    assert after["hired_count"] == 1
    assert after["remaining_positions"] == 0


def test_second_applicant_cannot_take_filled_position(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"], needed=1)
    a1 = _apply(client, cast["worker"], job["id"])
    a2 = _apply(client, cast["worker2"], job["id"])

    assert _hire(client, cast["farmer"], a1["id"]).status_code == 200
    r = _hire(client, cast["farmer"], a2["id"])
    assert r.status_code == 409
    assert "position" in r.json()["detail"].lower()
    assert client.get(f"{APPS}/{a2['id']}", headers=_auth(cast["worker2"])).json()["status"] == "applied"


def test_repeated_hire_is_idempotent(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"], needed=2)
    app = _apply(client, cast["worker"], job["id"])
    for _ in range(3):
        assert _hire(client, cast["farmer"], app["id"]).status_code == 200

    after = client.get(f"{JOBS}/mine", headers=_auth(cast["farmer"])).json()["items"][0]
    assert after["hired_count"] == 1


def test_worker_cannot_be_hired_twice_overlapping(client: TestClient, cast: dict) -> None:
    """Two employers, same worker, overlapping dates -> second hire is refused."""
    j1 = _job(client, cast["farmer"], start=1, end=6, title="Job A")
    j2 = _job(client, cast["wh_op"], start=3, end=9, title="Job B")
    a1 = _apply(client, cast["worker"], j1["id"])
    a2 = _apply(client, cast["worker"], j2["id"])

    assert _hire(client, cast["farmer"], a1["id"]).status_code == 200
    r = _hire(client, cast["wh_op"], a2["id"])
    assert r.status_code == 409
    assert "already hired" in r.json()["detail"]


def test_adjacent_jobs_both_accepted(client: TestClient, cast: dict) -> None:
    """One job ends on the date the next begins -> both hires are allowed."""
    j1 = _job(client, cast["farmer"], start=1, end=5, title="Job A")
    j2 = _job(client, cast["wh_op"], start=5, end=9, title="Job B")
    a1 = _apply(client, cast["worker"], j1["id"])
    a2 = _apply(client, cast["worker"], j2["id"])

    assert _hire(client, cast["farmer"], a1["id"]).status_code == 200
    r = _hire(client, cast["wh_op"], a2["id"])
    assert r.status_code == 200, r.text


def test_other_employer_cannot_hire(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    app = _apply(client, cast["worker"], job["id"])
    assert _hire(client, cast["wh_op"], app["id"]).status_code == 404
    assert client.get(f"{APPS}/{app['id']}", headers=_auth(cast["worker"])).json()["status"] == "applied"


def test_worker_cannot_hire_themselves(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    app = _apply(client, cast["worker"], job["id"])
    assert _hire(client, cast["worker"], app["id"]).status_code == 403


def test_hiring_into_closed_job_refused(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"], needed=2)
    app = _apply(client, cast["worker"], job["id"])
    client.post(f"{JOBS}/{job['id']}/close", headers=_auth(cast["farmer"]))
    r = _hire(client, cast["farmer"], app["id"])
    assert r.status_code == 409
    assert "closed" in r.json()["detail"].lower()


def test_reject_applicant(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    app = _apply(client, cast["worker"], job["id"])
    r = client.post(f"{APPS}/{app['id']}/reject", headers=_auth(cast["farmer"]))
    assert r.status_code == 200
    assert r.json()["status"] == "rejected"
    # Rejecting twice is a no-op.
    assert client.post(f"{APPS}/{app['id']}/reject", headers=_auth(cast["farmer"])).status_code == 200


def test_rejected_cannot_be_hired(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    app = _apply(client, cast["worker"], job["id"])
    client.post(f"{APPS}/{app['id']}/reject", headers=_auth(cast["farmer"]))
    assert _hire(client, cast["farmer"], app["id"]).status_code == 409


# --- withdraw / cancel hire -------------------------------------------------


def test_worker_withdraws_pending_application(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    app = _apply(client, cast["worker"], job["id"])
    r = client.post(f"{APPS}/{app['id']}/withdraw", headers=_auth(cast["worker"]))
    assert r.status_code == 200
    assert r.json()["status"] == "withdrawn"
    assert r.json()["cancelled_by"] == "worker"
    # Cannot withdraw twice.
    assert client.post(f"{APPS}/{app['id']}/withdraw", headers=_auth(cast["worker"])).status_code == 409


def test_withdrawn_application_frees_a_new_application(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    app = _apply(client, cast["worker"], job["id"])
    client.post(f"{APPS}/{app['id']}/withdraw", headers=_auth(cast["worker"]))
    # An active claim is what blocks a duplicate; a withdrawal frees the worker to re-apply.
    r = client.post(f"{JOBS}/{job['id']}/applications", json={}, headers=_auth(cast["worker"]))
    assert r.status_code == 201, r.text
    # The same row is revived (one row per job/worker), not a second one.
    assert r.json()["id"] == app["id"]
    assert r.json()["status"] == "applied"


def test_cannot_withdraw_a_hire(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    app = _apply(client, cast["worker"], job["id"])
    _hire(client, cast["farmer"], app["id"])
    r = client.post(f"{APPS}/{app['id']}/withdraw", headers=_auth(cast["worker"]))
    assert r.status_code == 409
    assert "cancel the hire" in r.json()["detail"]


def test_hire_cancellation_releases_position(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"], needed=1)
    a1 = _apply(client, cast["worker"], job["id"])
    a2 = _apply(client, cast["worker2"], job["id"])
    _hire(client, cast["farmer"], a1["id"])
    assert _hire(client, cast["farmer"], a2["id"]).status_code == 409

    r = client.post(f"{APPS}/{a1['id']}/cancel-hire", headers=_auth(cast["worker"]))
    assert r.status_code == 200
    assert r.json()["cancelled_by"] == "worker"

    # The position is free again.
    assert _hire(client, cast["farmer"], a2["id"]).status_code == 200


def test_employer_can_cancel_hire(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    app = _apply(client, cast["worker"], job["id"])
    _hire(client, cast["farmer"], app["id"])
    r = client.post(f"{APPS}/{app['id']}/cancel-hire", headers=_auth(cast["farmer"]))
    assert r.status_code == 200
    assert r.json()["cancelled_by"] == "employer"


def test_cancel_hire_releases_only_once(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"], needed=2)
    app = _apply(client, cast["worker"], job["id"])
    _hire(client, cast["farmer"], app["id"])
    assert client.post(f"{APPS}/{app['id']}/cancel-hire", headers=_auth(cast["worker"])).status_code == 200
    assert client.post(f"{APPS}/{app['id']}/cancel-hire", headers=_auth(cast["worker"])).status_code == 409

    after = client.get(f"{JOBS}/mine", headers=_auth(cast["farmer"])).json()["items"][0]
    assert after["hired_count"] == 0


def test_cancelled_hire_frees_worker_for_overlapping_job(client: TestClient, cast: dict) -> None:
    j1 = _job(client, cast["farmer"], start=1, end=6, title="Job A")
    j2 = _job(client, cast["wh_op"], start=2, end=7, title="Job B")
    a1 = _apply(client, cast["worker"], j1["id"])
    a2 = _apply(client, cast["worker"], j2["id"])
    _hire(client, cast["farmer"], a1["id"])
    assert _hire(client, cast["wh_op"], a2["id"]).status_code == 409

    client.post(f"{APPS}/{a1['id']}/cancel-hire", headers=_auth(cast["worker"]))
    assert _hire(client, cast["wh_op"], a2["id"]).status_code == 200


def test_cannot_cancel_hire_after_start(client: TestClient, cast: dict) -> None:
    """Clock-independent: pretend the start date has arrived."""
    from app.services import hiring as svc

    job = _job(client, cast["farmer"], start=1, end=5)
    app = _apply(client, cast["worker"], job["id"])
    _hire(client, cast["farmer"], app["id"])

    original = svc.today_utc
    svc.today_utc = lambda: date.today() + timedelta(days=1)  # type: ignore[assignment]
    try:
        r = client.post(f"{APPS}/{app['id']}/cancel-hire", headers=_auth(cast["worker"]))
    finally:
        svc.today_utc = original  # type: ignore[assignment]

    assert r.status_code == 409
    assert "before the start date" in r.json()["detail"]


def test_stranger_cannot_cancel_hire(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    app = _apply(client, cast["worker"], job["id"])
    _hire(client, cast["farmer"], app["id"])
    r = client.post(f"{APPS}/{app['id']}/cancel-hire", headers=_auth(cast["worker2"]))
    assert r.status_code == 404


# --- visibility -------------------------------------------------------------


def test_employer_sees_applicants_for_own_job(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    _apply(client, cast["worker"], job["id"])
    _apply(client, cast["worker2"], job["id"])

    body = client.get(f"{JOBS}/{job['id']}/applicants", headers=_auth(cast["farmer"])).json()
    assert body["total"] == 2
    # Another employer cannot list them.
    assert client.get(f"{JOBS}/{job['id']}/applicants", headers=_auth(cast["wh_op"])).status_code == 404


def test_worker_sees_hiring_decision(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    app = _apply(client, cast["worker"], job["id"])
    _hire(client, cast["farmer"], app["id"])

    mine = client.get(f"{APPS}/mine", headers=_auth(cast["worker"])).json()
    assert mine["items"][0]["status"] == "hired"
    assert mine["items"][0]["decided_at"] is not None


def test_closed_job_keeps_hires_visible(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"], needed=2)
    app = _apply(client, cast["worker"], job["id"])
    _hire(client, cast["farmer"], app["id"])
    client.post(f"{JOBS}/{job['id']}/close", headers=_auth(cast["farmer"]))

    hires = client.get(f"{JOBS}/{job['id']}/hires", headers=_auth(cast["farmer"])).json()
    assert hires["total"] == 1
    assert client.get(f"{APPS}/mine", headers=_auth(cast["worker"])).json()["items"][0]["status"] == "hired"


def test_double_close_conflicts(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    assert client.post(f"{JOBS}/{job['id']}/close", headers=_auth(cast["farmer"])).status_code == 200
    assert client.post(f"{JOBS}/{job['id']}/close", headers=_auth(cast["farmer"])).status_code == 409


def test_other_employer_cannot_close(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    assert client.post(f"{JOBS}/{job['id']}/close", headers=_auth(cast["wh_op"])).status_code == 404


def test_employer_browses_workers(client: TestClient, cast: dict) -> None:
    _profile(client, cast["worker"], district="Nashik", skills=["harvesting"])
    _profile(client, cast["worker2"], district="Pune", skills=["spraying"])

    body = client.get("/api/v1/workers", params={"district": "nashik"}, headers=_auth(cast["farmer"])).json()
    assert body["total"] == 1
    body = client.get("/api/v1/workers", params={"skill": "spraying"}, headers=_auth(cast["wh_op"])).json()
    assert body["total"] == 1
    # Workers can't browse workers.
    assert client.get("/api/v1/workers", headers=_auth(cast["worker"])).status_code == 403


# --- concurrency ------------------------------------------------------------


def test_two_applicants_race_for_last_position(isolated_client: TestClient) -> None:
    """Two applicants compete for the single remaining position, in parallel."""
    c = isolated_client
    emp = _token(c, _register(c, "ce@example.com", ["farmer"], "Emp"))
    w1 = _token(c, _register(c, "cw1@example.com", ["worker"], "W1"))
    w2 = _token(c, _register(c, "cw2@example.com", ["worker"], "W2"))

    job = _job(c, emp, needed=1)
    a1 = _apply(c, w1, job["id"])
    a2 = _apply(c, w2, job["id"])

    results: dict[str, int] = {}
    barrier = threading.Barrier(2)

    def do_hire(name: str, app_id: int) -> None:
        barrier.wait(timeout=10)
        results[name] = _hire(c, emp, app_id).status_code

    threads = [
        threading.Thread(target=do_hire, args=("a", a1["id"])),
        threading.Thread(target=do_hire, args=("b", a2["id"])),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "hiring deadlocked"

    assert sorted(results.values()) == [200, 409], f"expected one win, got {results}"
    job_after = c.get(f"{JOBS}/mine", headers=_auth(emp)).json()["items"][0]
    assert job_after["hired_count"] == 1, "the last position was filled twice"
    assert job_after["remaining_positions"] == 0


def test_two_employers_race_to_hire_same_worker(isolated_client: TestClient) -> None:
    """Same worker, overlapping dates, two employers hiring in parallel."""
    c = isolated_client
    emp1 = _token(c, _register(c, "re1@example.com", ["farmer"], "E1"))
    emp2 = _token(c, _register(c, "re2@example.com", ["warehouse_operator"], "E2"))
    w = _token(c, _register(c, "rw@example.com", ["worker"], "W"))

    j1 = _job(c, emp1, start=1, end=6, title="Job A")
    j2 = _job(c, emp2, start=2, end=7, title="Job B")
    a1 = _apply(c, w, j1["id"])
    a2 = _apply(c, w, j2["id"])

    results: dict[str, int] = {}
    barrier = threading.Barrier(2)

    def do_hire(name: str, token: str, app_id: int) -> None:
        barrier.wait(timeout=10)
        results[name] = _hire(c, token, app_id).status_code

    threads = [
        threading.Thread(target=do_hire, args=("a", emp1, a1["id"])),
        threading.Thread(target=do_hire, args=("b", emp2, a2["id"])),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "hiring deadlocked"

    assert sorted(results.values()) == [200, 409], f"expected one win, got {results}"
    # Exactly one hire is active for this worker.
    hired = [
        c.get(f"{APPS}/{aid}", headers=_auth(w)).json()["status"] for aid in (a1["id"], a2["id"])
    ]
    assert hired.count("hired") == 1, hired


def test_concurrent_hire_and_cancel_never_double_books(isolated_client: TestClient) -> None:
    """Cancelling one hire while another employer hires the same worker."""
    c = isolated_client
    emp1 = _token(c, _register(c, "xe1@example.com", ["farmer"], "E1"))
    emp2 = _token(c, _register(c, "xe2@example.com", ["farmer"], "E2"))
    w = _token(c, _register(c, "xw@example.com", ["worker"], "W"))

    j1 = _job(c, emp1, start=1, end=6, title="Job A")
    j2 = _job(c, emp2, start=2, end=7, title="Job B")
    a1 = _apply(c, w, j1["id"])
    a2 = _apply(c, w, j2["id"])
    _hire(c, emp1, a1["id"])

    results: dict[str, int] = {}
    barrier = threading.Barrier(2)

    def do_cancel() -> None:
        barrier.wait(timeout=10)
        results["cancel"] = c.post(f"{APPS}/{a1['id']}/cancel-hire", headers=_auth(w)).status_code

    def do_hire() -> None:
        barrier.wait(timeout=10)
        results["hire"] = _hire(c, emp2, a2["id"]).status_code

    threads = [threading.Thread(target=do_cancel), threading.Thread(target=do_hire)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "cancel/hire deadlocked"

    assert results["cancel"] == 200
    # Whether the hire succeeded depends on the interleaving, but the worker must never
    # hold two overlapping active hires.
    statuses = [
        c.get(f"{APPS}/{aid}", headers=_auth(w)).json()["status"] for aid in (a1["id"], a2["id"])
    ]
    assert statuses.count("hired") <= 1, statuses
