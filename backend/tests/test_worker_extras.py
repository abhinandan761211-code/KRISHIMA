"""Find Workers: wage-band filters, scoped work history, post-completion ratings.

Ratings are only valid once work has finished. Rather than wait out a real job, tests move the
service's notion of "today" forward (the same clock-independence trick the equipment tests
use), so the eligibility rule itself is what is exercised.
"""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.services import worker_ratings as ratings_service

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


def _job(client: TestClient, token: str, **over) -> dict:
    body = {
        "title": "Onion harvest",
        "description": "Harvest onions in the north field, tools provided.",
        "district": "Nashik",
        "required_skill": "harvesting",
        "start_date": _d(1),
        "end_date": _d(6),
        "workers_needed": 1,
        "offered_daily_rate": "450.00",
    }
    body.update(over)
    r = client.post(JOBS, json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _profile(client: TestClient, token: str, **over) -> dict:
    body = {
        "display_name": "Ravi Patil",
        "district": "Nashik",
        "skills": ["harvesting"],
        "expected_daily_rate": "450.00",
    }
    body.update(over)
    r = client.put(PROFILE, json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _hired(client: TestClient, farmer: str, worker: str, job: dict) -> dict:
    app = client.post(
        f"{JOBS}/{job['id']}/applications", json={"message": None}, headers=_auth(worker)
    ).json()
    r = client.post(f"{APPS}/{app['id']}/hire", headers=_auth(farmer))
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "farmer": _token(client, _register(client, "wf@example.com", ["farmer"], "Farmer")),
        "farmer2": _token(client, _register(client, "wf2@example.com", ["farmer"], "Farmer2")),
        "worker": _token(client, _register(client, "ww1@example.com", ["worker"], "W1")),
        "worker2": _token(client, _register(client, "ww2@example.com", ["worker"], "W2")),
    }


# --- wage-band filters --------------------------------------------------------


def test_browse_workers_filters_by_wage(client: TestClient, cast: dict) -> None:
    _profile(client, cast["worker"], expected_daily_rate="400.00", display_name="Cheap")
    _profile(client, cast["worker2"], expected_daily_rate="800.00", display_name="Dear")

    body = client.get(
        "/api/v1/workers", params={"max_daily_rate": "500.00"}, headers=_auth(cast["farmer"])
    ).json()
    assert body["total"] == 1
    assert body["items"][0]["display_name"] == "Cheap"

    body = client.get(
        "/api/v1/workers", params={"min_daily_rate": "600.00"}, headers=_auth(cast["farmer"])
    ).json()
    assert body["total"] == 1
    assert body["items"][0]["display_name"] == "Dear"


def test_search_jobs_filters_by_wage(client: TestClient, cast: dict) -> None:
    _job(client, cast["farmer"], offered_daily_rate="400.00", title="Low")
    _job(client, cast["farmer"], offered_daily_rate="900.00", title="High")

    body = client.get(
        "/api/v1/jobs", params={"max_daily_rate": "500.00"}, headers=_auth(cast["worker"])
    ).json()
    assert body["total"] == 1
    assert body["items"][0]["title"] == "Low"


# --- scoped work history ------------------------------------------------------


def test_worker_history_is_own_only(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    _hired(client, cast["farmer"], cast["worker"], job)
    # worker2 never applied; their history is empty.
    mine = client.get("/api/v1/hiring/work-history", headers=_auth(cast["worker"])).json()
    assert len(mine) == 1
    assert mine[0]["job_title"] == "Onion harvest"
    other = client.get("/api/v1/hiring/work-history", headers=_auth(cast["worker2"])).json()
    assert other == []


def test_employer_history_sees_only_own_jobs(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    _hired(client, cast["farmer"], cast["worker"], job)

    mine = client.get(
        "/api/v1/hiring/work-history", params={"as_role": "employer"}, headers=_auth(cast["farmer"])
    ).json()
    assert len(mine) == 1
    # A different employer sees none of it.
    theirs = client.get(
        "/api/v1/hiring/work-history",
        params={"as_role": "employer"},
        headers=_auth(cast["farmer2"]),
    ).json()
    assert theirs == []


# --- ratings ------------------------------------------------------------------


def test_rating_rejected_before_work_finishes(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    hire = _hired(client, cast["farmer"], cast["worker"], job)
    r = client.post(
        f"/api/v1/hiring/applications/{hire['id']}/rating",
        json={"score": 5}, headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 409


def test_rating_allowed_after_work_finishes(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    hire = _hired(client, cast["farmer"], cast["worker"], job)

    original = ratings_service.india_today
    ratings_service.india_today = lambda: date.today() + timedelta(days=10)  # type: ignore[assignment]
    try:
        r = client.post(
            f"/api/v1/hiring/applications/{hire['id']}/rating",
            json={"score": 5, "comment": "Great work"}, headers=_auth(cast["farmer"]),
        )
        assert r.status_code == 201, r.text
        assert r.json()["score"] == 5
        assert r.json()["rater_role"] == "worker"
        assert r.json()["ratee_id"] != r.json()["rater_id"]

        # Worker rates the employer back.
        back = client.post(
            f"/api/v1/hiring/applications/{hire['id']}/rating",
            json={"score": 4}, headers=_auth(cast["worker"]),
        )
        assert back.status_code == 201
        assert back.json()["rater_role"] == "employer"
    finally:
        ratings_service.india_today = original  # type: ignore[assignment]

    summary = client.get(
        f"/api/v1/users/{r.json()['ratee_id']}/ratings", headers=_auth(cast["worker"])
    ).json()
    assert summary["summary"]["count"] == 1
    assert summary["summary"]["average"] == 5.0


def test_rating_is_idempotent(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    hire = _hired(client, cast["farmer"], cast["worker"], job)
    original = ratings_service.india_today
    ratings_service.india_today = lambda: date.today() + timedelta(days=10)  # type: ignore[assignment]
    try:
        first = client.post(
            f"/api/v1/hiring/applications/{hire['id']}/rating",
            json={"score": 5}, headers=_auth(cast["farmer"]),
        )
        again = client.post(
            f"/api/v1/hiring/applications/{hire['id']}/rating",
            json={"score": 5}, headers=_auth(cast["farmer"]),
        )
        assert first.status_code == 201
        assert again.status_code == 200
        assert again.json()["id"] == first.json()["id"]

        # A different score is refused.
        diff = client.post(
            f"/api/v1/hiring/applications/{hire['id']}/rating",
            json={"score": 1}, headers=_auth(cast["farmer"]),
        )
        assert diff.status_code == 409
    finally:
        ratings_service.india_today = original  # type: ignore[assignment]


def test_stranger_cannot_rate(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    hire = _hired(client, cast["farmer"], cast["worker"], job)
    original = ratings_service.india_today
    ratings_service.india_today = lambda: date.today() + timedelta(days=10)  # type: ignore[assignment]
    try:
        r = client.post(
            f"/api/v1/hiring/applications/{hire['id']}/rating",
            json={"score": 5}, headers=_auth(cast["worker2"]),
        )
        assert r.status_code == 404
    finally:
        ratings_service.india_today = original  # type: ignore[assignment]


def test_score_out_of_range_rejected(client: TestClient, cast: dict) -> None:
    job = _job(client, cast["farmer"])
    hire = _hired(client, cast["farmer"], cast["worker"], job)
    original = ratings_service.india_today
    ratings_service.india_today = lambda: date.today() + timedelta(days=10)  # type: ignore[assignment]
    try:
        r = client.post(
            f"/api/v1/hiring/applications/{hire['id']}/rating",
            json={"score": 6}, headers=_auth(cast["farmer"]),
        )
        assert r.status_code == 422
    finally:
        ratings_service.india_today = original  # type: ignore[assignment]
