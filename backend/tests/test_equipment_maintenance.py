"""Equipment maintenance blocks (Phase 31).

The contract under test:

* an owner schedules/cancels maintenance on **their own** machine, with half-open dates;
* maintenance dates appear in availability (dates only, never the reason);
* rental **requests** and **confirmations** overlapping an active block are refused;
* adjacent dates do not conflict (``[10, 12)`` then ``[12, 14)`` is fine);
* cancelling releases the dates but keeps the block in the owner's history;
* scheduling refuses an overlapping confirmed rental or another active block (409);
* scheduling and rental confirmation cannot both succeed for overlapping dates.
"""

import threading
import time
import uuid
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.equipment import Equipment

from app.services import equipment as equipment_service

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
EQUIPMENT = "/api/v1/equipment"
RENTALS = "/api/v1/equipment-rentals"
PASSWORD = "S3cure-Passw0rd"


# --- helpers ------------------------------------------------------------------


def _email(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}@example.com"


def _register(client: TestClient, roles: list[str], name: str) -> dict:
    payload = {"name": name, "email": _email("mnt"), "password": PASSWORD, "roles": roles}
    r = client.post(REGISTER, json=payload)
    assert r.status_code == 201, r.text
    return r.json()


def _token(client: TestClient, email: str) -> str:
    r = client.post(LOGIN, json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _equipment(client: TestClient, token: str) -> dict:
    r = client.post(
        EQUIPMENT,
        json={
            "name": f"Tractor {uuid.uuid4().hex[:6]}",
            "equipment_type": "tractor",
            "district": "Nashik",
            "daily_rate": "1200.00",
            "description": "75 HP tractor with rotavator",
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _schedule(client: TestClient, token: str, equipment_id: int, start: date, end: date, reason="Engine service"):
    return client.post(
        f"{EQUIPMENT}/{equipment_id}/maintenance",
        json={"reason": reason, "start_date": start.isoformat(), "end_date": end.isoformat()},
        headers=_auth(token),
    )


def _rent(client: TestClient, token: str, equipment_id: int, start: date, end: date):
    return client.post(
        RENTALS,
        json={
            "equipment_id": equipment_id,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
        },
        headers=_auth(token),
    )


def _confirm(client: TestClient, token: str, rental_id: int):
    return client.post(f"{RENTALS}/{rental_id}/confirm", headers=_auth(token))


@pytest.fixture
def setup(isolated_client: TestClient) -> dict:
    client = isolated_client
    owner = _register(client, ["equipment_owner"], "Owner")
    farmer = _register(client, ["farmer"], "Farmer")
    owner_token, farmer_token = _token(client, owner["email"]), _token(client, farmer["email"])
    machine = _equipment(client, owner_token)
    today = equipment_service.today_utc()
    return {
        "owner": owner_token,
        "owner_id": owner["id"],
        "farmer": farmer_token,
        "equipment": machine,
        "today": today,
        # Well ahead of "today" so requests and confirmations are valid.
        "d": today + timedelta(days=10),
    }


def _avail(client: TestClient, token: str, equipment_id: int, start: date, end: date) -> dict:
    r = client.get(
        f"{EQUIPMENT}/{equipment_id}/availability",
        params={"start_date": start.isoformat(), "end_date": end.isoformat()},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    return r.json()


# --- scheduling and availability ----------------------------------------------


def test_scheduled_maintenance_blocks_availability(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    d = setup["d"]
    eq_id = setup["equipment"]["id"]

    created = _schedule(client, setup["owner"], eq_id, d, d + timedelta(days=2))
    assert created.status_code == 201, created.text
    block = created.json()
    assert block["status"] == "scheduled"
    assert block["reason"] == "Engine service"
    assert block["start_date"] == d.isoformat()
    # Half-open: end is exclusive.
    assert block["end_date"] == (d + timedelta(days=2)).isoformat()

    avail = _avail(client, setup["farmer"], eq_id, d + timedelta(days=2), d + timedelta(days=4))
    # The window starts on the exclusive end date, so the machine is free there.
    assert avail["available"] is True
    assert avail["maintenance"] == []

    inside = _avail(client, setup["farmer"], eq_id, d, d + timedelta(days=1))
    assert inside["available"] is False
    assert [{m["start_date"], m["end_date"]} for m in inside["maintenance"]] == [
        {d.isoformat(), (d + timedelta(days=2)).isoformat()}
    ]
    # Dates only: the reason must never reach a renter.
    assert "reason" not in str(inside)


def test_adjacent_dates_do_not_conflict(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    d = setup["d"]
    eq_id = setup["equipment"]["id"]

    first = _schedule(client, setup["owner"], eq_id, d, d + timedelta(days=2))
    assert first.status_code == 201

    # Starts exactly when the first ends — half-open ranges do not overlap.
    second = _schedule(client, setup["owner"], eq_id, d + timedelta(days=2), d + timedelta(days=4))
    assert second.status_code == 201, second.text

    # A rental in the same adjacent slot is fine too.
    rental = _rent(client, setup["farmer"], eq_id, d + timedelta(days=4), d + timedelta(days=6))
    assert rental.status_code == 201, rental.text


def test_overlapping_maintenance_is_refused(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    d = setup["d"]
    eq_id = setup["equipment"]["id"]
    assert _schedule(client, setup["owner"], eq_id, d, d + timedelta(days=3)).status_code == 201

    # Fully inside, straddling the start, and straddling the end: all overlap.
    for start, end in (
        (d + timedelta(days=1), d + timedelta(days=2)),
        (d - timedelta(days=1), d + timedelta(days=1)),
        (d + timedelta(days=2), d + timedelta(days=5)),
    ):
        r = _schedule(client, setup["owner"], eq_id, start, end)
        assert r.status_code == 409, (start, end, r.text)


def test_invalid_date_range_is_rejected(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    d = setup["d"]
    eq_id = setup["equipment"]["id"]
    # end == start is empty under half-open semantics.
    assert _schedule(client, setup["owner"], eq_id, d, d).status_code == 422
    assert _schedule(client, setup["owner"], eq_id, d, d - timedelta(days=1)).status_code == 422


# --- maintenance vs rentals ---------------------------------------------------


def test_rental_request_overlapping_maintenance_is_refused(
    isolated_client: TestClient, setup: dict
) -> None:
    client = isolated_client
    d = setup["d"]
    eq_id = setup["equipment"]["id"]
    assert _schedule(client, setup["owner"], eq_id, d, d + timedelta(days=3)).status_code == 201

    r = _rent(client, setup["farmer"], eq_id, d + timedelta(days=1), d + timedelta(days=2))
    assert r.status_code == 409, r.text
    assert "maintenance" in r.json()["detail"].lower()


def test_maintenance_over_confirmed_rental_is_refused(
    isolated_client: TestClient, setup: dict
) -> None:
    client = isolated_client
    d = setup["d"]
    eq_id = setup["equipment"]["id"]

    rental = _rent(client, setup["farmer"], eq_id, d, d + timedelta(days=3))
    assert rental.status_code == 201
    assert _confirm(client, setup["owner"], rental.json()["id"]).status_code == 200

    r = _schedule(client, setup["owner"], eq_id, d + timedelta(days=1), d + timedelta(days=2))
    assert r.status_code == 409, r.text
    assert "booked" in r.json()["detail"].lower()

    # An adjacent block is still allowed.
    ok = _schedule(client, setup["owner"], eq_id, d + timedelta(days=3), d + timedelta(days=5))
    assert ok.status_code == 201, ok.text


def test_confirmation_over_maintenance_is_refused(isolated_client: TestClient, setup: dict) -> None:
    """A request made before the block, confirmed after it: refused at confirmation."""
    client = isolated_client
    d = setup["d"]
    eq_id = setup["equipment"]["id"]

    # Request first (maintenance is not yet scheduled, so the request passes).
    rental = _rent(client, setup["farmer"], eq_id, d, d + timedelta(days=2))
    assert rental.status_code == 201, rental.text

    # The owner then schedules maintenance over those dates.
    assert _schedule(client, setup["owner"], eq_id, d, d + timedelta(days=2)).status_code == 201

    # The confirmation must now be refused — the row lock re-checks maintenance.
    refused = _confirm(client, setup["owner"], rental.json()["id"])
    assert refused.status_code == 409, refused.text
    assert "maintenance" in refused.json()["detail"].lower()


# --- cancellation releases the dates ------------------------------------------


def test_cancelling_releases_dates_and_keeps_history(
    isolated_client: TestClient, setup: dict
) -> None:
    client = isolated_client
    d = setup["d"]
    eq_id = setup["equipment"]["id"]

    block = _schedule(client, setup["owner"], eq_id, d, d + timedelta(days=3)).json()
    # Blocked: a rental request is refused.
    assert _rent(client, setup["farmer"], eq_id, d, d + timedelta(days=1)).status_code == 409

    cancelled = client.post(
        f"{EQUIPMENT}/maintenance/{block['id']}/cancel", headers=_auth(setup["owner"])
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["cancelled_at"]
    # The reason is still there for the owner.
    assert cancelled.json()["reason"] == "Engine service"

    # The dates are free again.
    rental = _rent(client, setup["farmer"], eq_id, d, d + timedelta(days=1))
    assert rental.status_code == 201, rental.text
    assert _confirm(client, setup["owner"], rental.json()["id"]).status_code == 200

    # The block stays in the owner's history, marked cancelled.
    history = client.get(f"{EQUIPMENT}/{eq_id}/maintenance", headers=_auth(setup["owner"]))
    assert history.status_code == 200
    assert [b["status"] for b in history.json()] == ["cancelled"]

    # Availability no longer treats it as blocking.
    avail = _avail(client, setup["farmer"], eq_id, d, d + timedelta(days=1))
    assert [m for m in avail["maintenance"] if m["start_date"] == d.isoformat()] == []


def test_cancel_is_idempotent(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    d = setup["d"]
    eq_id = setup["equipment"]["id"]
    block = _schedule(client, setup["owner"], eq_id, d, d + timedelta(days=2)).json()

    first = client.post(f"{EQUIPMENT}/maintenance/{block['id']}/cancel", headers=_auth(setup["owner"]))
    stamp = first.json()["cancelled_at"]
    again = client.post(f"{EQUIPMENT}/maintenance/{block['id']}/cancel", headers=_auth(setup["owner"]))
    assert again.status_code == 200
    assert again.json()["cancelled_at"] == stamp


# --- owner access -------------------------------------------------------------


def test_cross_account_access_is_denied(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    d = setup["d"]
    eq_id = setup["equipment"]["id"]
    block = _schedule(client, setup["owner"], eq_id, d, d + timedelta(days=2)).json()

    other_owner = _register(client, ["equipment_owner"], "Other Owner")
    other_token = _token(client, other_owner["email"])

    # Another owner: cannot schedule on this machine, read its history, or cancel the block.
    assert _schedule(client, other_token, eq_id, d + timedelta(days=10), d + timedelta(days=12)).status_code == 404
    assert client.get(f"{EQUIPMENT}/{eq_id}/maintenance", headers=_auth(other_token)).status_code == 404
    assert (
        client.post(f"{EQUIPMENT}/maintenance/{block['id']}/cancel", headers=_auth(other_token)).status_code
        == 404
    )

    # A farmer cannot schedule or cancel at all (owner-only role), nor read the history.
    assert _schedule(client, setup["farmer"], eq_id, d + timedelta(days=10), d + timedelta(days=12)).status_code == 403
    assert client.get(f"{EQUIPMENT}/{eq_id}/maintenance", headers=_auth(setup["farmer"])).status_code == 403
    assert (
        client.post(f"{EQUIPMENT}/maintenance/{block['id']}/cancel", headers=_auth(setup["farmer"])).status_code
        == 403
    )
    # But a farmer DOES see the date in availability, without the reason.
    avail = _avail(client, setup["farmer"], eq_id, d, d + timedelta(days=1))
    assert avail["available"] is False
    detail = client.get(
        f"{EQUIPMENT}/{eq_id}/availability",
        params={"start_date": d.isoformat(), "end_date": (d + timedelta(days=1)).isoformat()},
        headers=_auth(setup["farmer"]),
    )
    assert detail.status_code == 200
    assert "Engine service" not in detail.text


def test_scheduling_on_another_owners_machine_is_404(isolated_client: TestClient, setup: dict) -> None:
    client = isolated_client
    d = setup["d"]
    other_token = _token(client, _register(client, ["equipment_owner"], "Op")["email"])
    theirs = _equipment(client, other_token)

    # The first owner cannot schedule on the second owner's machine.
    r = _schedule(client, setup["owner"], theirs["id"], d, d + timedelta(days=2))
    assert r.status_code == 404


# --- race: maintenance vs rental confirmation ---------------------------------


def test_maintenance_and_rental_confirmation_cannot_both_win(
    isolated_client: TestClient, setup: dict
) -> None:
    """Both take the equipment row lock, so overlapping dates resolve to exactly one winner.

    The race is *forced* rather than hoped for: an outside session holds the equipment row
    lock, so both requests block on it, and releasing it lets them resolve one at a time.
    Without the lock in ``schedule_maintenance`` both would succeed (verified by removing
    it), which is the double-booking this test exists to prevent.
    """
    client = isolated_client
    d = setup["d"]
    eq_id = setup["equipment"]["id"]

    rental = _rent(client, setup["farmer"], eq_id, d, d + timedelta(days=2))
    assert rental.status_code == 201, rental.text
    rental_id = rental.json()["id"]

    # Hold the equipment row so both requests queue behind it.
    holder = SessionLocal()
    holder.execute(
        select(Equipment).where(Equipment.id == eq_id).with_for_update()
    ).first()

    results: list[tuple[str, int]] = []

    def do_rental() -> None:
        r = _confirm(client, setup["owner"], rental_id)
        results.append(("rental", r.status_code))

    def do_maintenance() -> None:
        r = _schedule(client, setup["owner"], eq_id, d, d + timedelta(days=2))
        results.append(("maintenance", r.status_code))

    threads = [threading.Thread(target=do_rental), threading.Thread(target=do_maintenance)]
    for t in threads:
        t.start()
    # Both are now blocked on the row lock.
    time.sleep(1.0)
    holder.commit()
    holder.close()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "maintenance/rental race deadlocked"

    wins = [name for name, code in results if code in (200, 201)]
    losses = [name for name, code in results if code == 409]
    assert len(wins) == 1, results
    assert len(losses) == 1, results
    assert set(wins) | set(losses) == {"rental", "maintenance"}
