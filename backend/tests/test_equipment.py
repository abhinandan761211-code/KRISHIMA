"""Phase 5C tests: equipment listings, rentals, availability, concurrency."""

import threading
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
EQUIPMENT = "/api/v1/equipment"
RENTALS = "/api/v1/equipment-rentals"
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


def _machine(client: TestClient, token: str, rate: str = "1200.00", **overrides) -> dict:
    body = {
        "name": "Mahindra 575 DI",
        "equipment_type": "tractor",
        "district": "Nashik",
        "daily_rate": rate,
    }
    body.update(overrides)
    r = client.post(EQUIPMENT, json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _rental(client: TestClient, token: str, equipment_id: int, start: int, end: int) -> dict:
    r = client.post(
        RENTALS,
        json={"equipment_id": equipment_id, "start_date": _d(start), "end_date": _d(end)},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _confirm(client: TestClient, token: str, rental_id: int):
    return client.post(f"{RENTALS}/{rental_id}/confirm", headers=_auth(token))


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "owner": _token(client, _register(client, "eo@example.com", ["equipment_owner"], "Owner")),
        "owner2": _token(client, _register(client, "eo2@example.com", ["equipment_owner"], "Owner2")),
        "farmer": _token(client, _register(client, "ef1@example.com", ["farmer"], "F1")),
        "farmer2": _token(client, _register(client, "ef2@example.com", ["farmer"], "F2")),
        "buyer": _token(client, _register(client, "eb@example.com", ["buyer"], "Buyer")),
    }


# --- listings ---------------------------------------------------------------


def test_owner_publishes_machine(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    assert e["name"] == "Mahindra 575 DI"
    assert e["equipment_type"] == "tractor"
    assert e["district"] == "nashik"
    assert e["daily_rate"] == "1200.00"
    assert e["status"] == "active"


def test_equipment_requires_owner_role(client: TestClient, cast: dict) -> None:
    r = client.post(
        EQUIPMENT,
        json={"name": "X", "equipment_type": "tractor", "district": "Nashik", "daily_rate": "100"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 403
    assert "equipment_owner" in r.json()["detail"]


def test_invalid_equipment_type_rejected(client: TestClient, cast: dict) -> None:
    r = client.post(
        EQUIPMENT,
        json={"name": "X", "equipment_type": "hovercraft", "district": "Nashik", "daily_rate": "100"},
        headers=_auth(cast["owner"]),
    )
    assert r.status_code == 422


def test_owner_edits_and_pauses(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    r = client.patch(f"{EQUIPMENT}/{e['id']}", json={"daily_rate": "1500.00", "status": "paused"}, headers=_auth(cast["owner"]))
    assert r.status_code == 200
    assert r.json()["daily_rate"] == "1500.00"
    assert r.json()["status"] == "paused"


def test_other_owner_cannot_edit(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    r = client.patch(f"{EQUIPMENT}/{e['id']}", json={"daily_rate": "1.00"}, headers=_auth(cast["owner2"]))
    assert r.status_code == 404


def test_paused_machine_hidden_from_search(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    client.patch(f"{EQUIPMENT}/{e['id']}", json={"status": "paused"}, headers=_auth(cast["owner"]))
    assert client.get(EQUIPMENT, headers=_auth(cast["farmer"])).json()["total"] == 0
    assert client.get(f"{EQUIPMENT}/{e['id']}", headers=_auth(cast["farmer"])).status_code == 404


# --- search -----------------------------------------------------------------


def test_search_filters_type_and_district(client: TestClient, cast: dict) -> None:
    _machine(client, cast["owner"], name="Nashik Tractor", equipment_type="tractor", district="Nashik")
    _machine(client, cast["owner"], name="Pune Harvester", equipment_type="harvester", district="Pune")

    r = client.get(EQUIPMENT, params={"equipment_type": "harvester"}, headers=_auth(cast["farmer"]))
    assert r.json()["total"] == 1
    assert r.json()["items"][0]["name"] == "Pune Harvester"

    r = client.get(EQUIPMENT, params={"district": "nashik"}, headers=_auth(cast["farmer"]))
    assert r.json()["total"] == 1
    assert r.json()["items"][0]["name"] == "Nashik Tractor"


def test_search_excludes_machines_booked_in_window(client: TestClient, cast: dict) -> None:
    free = _machine(client, cast["owner"], name="Free Tractor")
    booked = _machine(client, cast["owner"], name="Booked Tractor")

    r = _rental(client, cast["farmer"], booked["id"], 1, 5)
    _confirm(client, cast["owner"], r["id"])

    body = client.get(
        EQUIPMENT, params={"start_date": _d(2), "end_date": _d(4)}, headers=_auth(cast["farmer2"])
    ).json()
    assert [i["id"] for i in body["items"]] == [free["id"]]


def test_search_requires_both_dates(client: TestClient, cast: dict) -> None:
    r = client.get(EQUIPMENT, params={"start_date": _d(1)}, headers=_auth(cast["farmer"]))
    assert r.status_code == 422


def test_buyer_cannot_search_equipment(client: TestClient, cast: dict) -> None:
    assert client.get(EQUIPMENT, headers=_auth(cast["buyer"])).status_code == 403


def test_availability_hides_renter_details(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    r = _rental(client, cast["farmer"], e["id"], 1, 5)
    _confirm(client, cast["owner"], r["id"])

    detail = client.get(
        f"{EQUIPMENT}/{e['id']}", params={"start_date": _d(1), "end_date": _d(6)},
        headers=_auth(cast["farmer2"]),
    ).json()
    avail = detail["availability"]
    assert avail["available"] is False
    assert len(avail["booked"]) == 1
    # Only the date range is exposed — no renter id, name, or price.
    assert set(avail["booked"][0]) == {"start_date", "end_date"}


# --- requesting -------------------------------------------------------------


def test_request_quotes_total(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"], rate="1200.00")
    r = _rental(client, cast["farmer"], e["id"], 1, 4)  # 3 days
    assert r["days"] == 3
    assert r["daily_rate"] == "1200.00"
    assert r["total_amount"] == "3600.00"
    assert r["status"] == "requested"


def test_quote_survives_rate_change(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"], rate="1200.00")
    r = _rental(client, cast["farmer"], e["id"], 1, 4)
    client.patch(f"{EQUIPMENT}/{e['id']}", json={"daily_rate": "2000.00"}, headers=_auth(cast["owner"]))
    again = client.get(f"{RENTALS}/{r['id']}", headers=_auth(cast["farmer"])).json()
    assert again["daily_rate"] == "1200.00"
    assert again["total_amount"] == "3600.00"


def test_pending_requests_leave_calendar_available(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    _rental(client, cast["farmer"], e["id"], 1, 5)

    detail = client.get(
        f"{EQUIPMENT}/{e['id']}", params={"start_date": _d(1), "end_date": _d(5)},
        headers=_auth(cast["farmer2"]),
    ).json()
    assert detail["availability"]["available"] is True
    assert detail["availability"]["booked"] == []


def test_request_on_booked_dates_409(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    r = _rental(client, cast["farmer"], e["id"], 1, 5)
    _confirm(client, cast["owner"], r["id"])

    resp = client.post(
        RENTALS,
        json={"equipment_id": e["id"], "start_date": _d(2), "end_date": _d(4)},
        headers=_auth(cast["farmer2"]),
    )
    assert resp.status_code == 409
    assert "already booked" in resp.json()["detail"]


def test_end_before_start_rejected(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    r = client.post(
        RENTALS,
        json={"equipment_id": e["id"], "start_date": _d(5), "end_date": _d(5)},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


def test_past_start_rejected(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    r = client.post(
        RENTALS,
        json={"equipment_id": e["id"], "start_date": _d(-3), "end_date": _d(-1)},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


def test_owner_cannot_rent_own_machine(client: TestClient, cast: dict) -> None:
    """Owners lack the farmer role, so the role check refuses first."""
    e = _machine(client, cast["owner"])
    r = client.post(
        RENTALS,
        json={"equipment_id": e["id"], "start_date": _d(1), "end_date": _d(3)},
        headers=_auth(cast["owner"]),
    )
    assert r.status_code == 403


# --- confirmation -----------------------------------------------------------


def test_confirm_books_dates(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    r = _rental(client, cast["farmer"], e["id"], 1, 5)
    resp = _confirm(client, cast["owner"], r["id"])
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "confirmed"
    assert resp.json()["confirmed_at"] is not None


def test_repeated_confirm_is_idempotent(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    r = _rental(client, cast["farmer"], e["id"], 1, 5)
    for _ in range(3):
        assert _confirm(client, cast["owner"], r["id"]).status_code == 200

    detail = client.get(
        f"{EQUIPMENT}/{e['id']}", params={"start_date": _d(1), "end_date": _d(5)},
        headers=_auth(cast["farmer"]),
    ).json()
    assert len(detail["availability"]["booked"]) == 1


def test_overlapping_confirm_409(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    a = _rental(client, cast["farmer"], e["id"], 1, 6)
    b = _rental(client, cast["farmer2"], e["id"], 3, 8)
    assert _confirm(client, cast["owner"], a["id"]).status_code == 200
    resp = _confirm(client, cast["owner"], b["id"])
    assert resp.status_code == 409
    assert "already booked" in resp.json()["detail"]
    assert client.get(f"{RENTALS}/{b['id']}", headers=_auth(cast["farmer2"])).json()["status"] == "requested"


def test_adjacent_rentals_both_confirm(client: TestClient, cast: dict) -> None:
    """A rental may start on the day the previous one ends."""
    e = _machine(client, cast["owner"])
    a = _rental(client, cast["farmer"], e["id"], 1, 5)   # days 1-4
    b = _rental(client, cast["farmer2"], e["id"], 5, 9)  # starts exactly when a ends
    assert _confirm(client, cast["owner"], a["id"]).status_code == 200
    resp = _confirm(client, cast["owner"], b["id"])
    assert resp.status_code == 200, resp.text


def test_other_owner_cannot_confirm(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    r = _rental(client, cast["farmer"], e["id"], 1, 5)
    assert _confirm(client, cast["owner2"], r["id"]).status_code == 404
    assert client.get(f"{RENTALS}/{r['id']}", headers=_auth(cast["farmer"])).json()["status"] == "requested"


def test_renter_cannot_confirm(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    r = _rental(client, cast["farmer"], e["id"], 1, 5)
    assert _confirm(client, cast["farmer"], r["id"]).status_code == 403


def test_paused_machine_blocks_confirmation(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    r = _rental(client, cast["farmer"], e["id"], 1, 5)
    client.patch(f"{EQUIPMENT}/{e['id']}", json={"status": "paused"}, headers=_auth(cast["owner"]))
    resp = _confirm(client, cast["owner"], r["id"])
    assert resp.status_code == 409
    assert "paused" in resp.json()["detail"].lower()


def test_pausing_keeps_existing_confirmation_visible(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    r = _rental(client, cast["farmer"], e["id"], 1, 5)
    _confirm(client, cast["owner"], r["id"])
    client.patch(f"{EQUIPMENT}/{e['id']}", json={"status": "paused"}, headers=_auth(cast["owner"]))

    # The renter still sees their confirmed booking.
    assert client.get(f"{RENTALS}/{r['id']}", headers=_auth(cast["farmer"])).json()["status"] == "confirmed"
    # The owner still sees it in their request list.
    body = client.get(f"{RENTALS}/owner", headers=_auth(cast["owner"])).json()
    assert body["total"] == 1


# --- cancellation -----------------------------------------------------------


def test_cancel_releases_dates(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    a = _rental(client, cast["farmer"], e["id"], 1, 6)
    _confirm(client, cast["owner"], a["id"])

    r = client.post(f"{RENTALS}/{a['id']}/cancel", headers=_auth(cast["farmer"]))
    assert r.status_code == 200
    assert r.json()["status"] == "cancelled"
    assert r.json()["cancelled_by"] == "renter"

    # Dates are free again.
    b = _rental(client, cast["farmer2"], e["id"], 1, 6)
    assert _confirm(client, cast["owner"], b["id"]).status_code == 200


def test_owner_can_cancel(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    a = _rental(client, cast["farmer"], e["id"], 1, 5)
    _confirm(client, cast["owner"], a["id"])
    r = client.post(f"{RENTALS}/{a['id']}/cancel", headers=_auth(cast["owner"]))
    assert r.status_code == 200
    assert r.json()["cancelled_by"] == "owner"


def test_cancel_only_once(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    a = _rental(client, cast["farmer"], e["id"], 1, 5)
    _confirm(client, cast["owner"], a["id"])
    assert client.post(f"{RENTALS}/{a['id']}/cancel", headers=_auth(cast["farmer"])).status_code == 200
    assert client.post(f"{RENTALS}/{a['id']}/cancel", headers=_auth(cast["farmer"])).status_code == 409


def test_cannot_cancel_pending_request(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    a = _rental(client, cast["farmer"], e["id"], 1, 5)
    r = client.post(f"{RENTALS}/{a['id']}/cancel", headers=_auth(cast["farmer"]))
    assert r.status_code == 409
    assert "pending" in r.json()["detail"]


def test_cannot_cancel_after_start(client: TestClient, cast: dict) -> None:
    """Clock-independent: pretend the start date has arrived."""
    from app.services import equipment as svc

    e = _machine(client, cast["owner"])
    a = _rental(client, cast["farmer"], e["id"], 1, 5)
    _confirm(client, cast["owner"], a["id"])

    original = svc.today_utc
    svc.today_utc = lambda: date.today() + timedelta(days=1)  # type: ignore[assignment]
    try:
        r = client.post(f"{RENTALS}/{a['id']}/cancel", headers=_auth(cast["farmer"]))
    finally:
        svc.today_utc = original  # type: ignore[assignment]

    assert r.status_code == 409
    assert "before the start date" in r.json()["detail"]


def test_stranger_cannot_cancel(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    a = _rental(client, cast["farmer"], e["id"], 1, 5)
    _confirm(client, cast["owner"], a["id"])
    assert client.post(f"{RENTALS}/{a['id']}/cancel", headers=_auth(cast["farmer2"])).status_code == 404


# --- visibility -------------------------------------------------------------


def test_renter_lists_own_rentals(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    mine = _rental(client, cast["farmer"], e["id"], 1, 4)
    _rental(client, cast["farmer2"], e["id"], 6, 9)

    body = client.get(f"{RENTALS}/mine", headers=_auth(cast["farmer"])).json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == mine["id"]


def test_owner_lists_rentals_for_own_machines(client: TestClient, cast: dict) -> None:
    e1 = _machine(client, cast["owner"], name="Mine")
    e2 = _machine(client, cast["owner2"], name="Theirs")
    _rental(client, cast["farmer"], e1["id"], 1, 4)
    _rental(client, cast["farmer"], e2["id"], 1, 4)

    body = client.get(f"{RENTALS}/owner", headers=_auth(cast["owner"])).json()
    assert body["total"] == 1
    assert body["items"][0]["equipment_id"] == e1["id"]


def test_stranger_cannot_read_rental(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    a = _rental(client, cast["farmer"], e["id"], 1, 4)
    assert client.get(f"{RENTALS}/{a['id']}", headers=_auth(cast["farmer2"])).status_code == 404
    assert client.get(f"{RENTALS}/{a['id']}", headers=_auth(cast["owner"])).status_code == 200


def test_owner_calendar_is_owner_only(client: TestClient, cast: dict) -> None:
    e = _machine(client, cast["owner"])
    a = _rental(client, cast["farmer"], e["id"], 1, 4)
    _confirm(client, cast["owner"], a["id"])
    assert client.get(f"{EQUIPMENT}/{e['id']}/calendar", headers=_auth(cast["owner"])).status_code == 200
    assert client.get(f"{EQUIPMENT}/{e['id']}/calendar", headers=_auth(cast["owner2"])).status_code == 404


def test_equipment_types_endpoint(client: TestClient) -> None:
    body = client.get(f"{EQUIPMENT}/types").json()
    assert "tractor" in body["types"]
    assert "harvester" in body["types"]


# --- concurrency ------------------------------------------------------------


def test_concurrent_confirmation_only_one_wins(isolated_client: TestClient) -> None:
    """Two overlapping rentals on one machine confirmed in parallel."""
    c = isolated_client
    owner = _token(c, _register(c, "ceo@example.com", ["equipment_owner"], "O"))
    f1 = _token(c, _register(c, "cef1@example.com", ["farmer"], "F1"))
    f2 = _token(c, _register(c, "cef2@example.com", ["farmer"], "F2"))

    e = _machine(c, owner)
    a = _rental(c, f1, e["id"], 1, 6)
    b = _rental(c, f2, e["id"], 2, 7)  # overlaps a

    results: dict[str, int] = {}
    barrier = threading.Barrier(2)

    def do_confirm(name: str, rental_id: int) -> None:
        barrier.wait(timeout=10)
        results[name] = _confirm(c, owner, rental_id).status_code

    threads = [
        threading.Thread(target=do_confirm, args=("a", a["id"])),
        threading.Thread(target=do_confirm, args=("b", b["id"])),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "confirmation deadlocked"

    assert sorted(results.values()) == [200, 409], f"expected one win, got {results}"

    detail = c.get(
        f"{EQUIPMENT}/{e['id']}", params={"start_date": _d(1), "end_date": _d(7)},
        headers=_auth(f1),
    ).json()
    assert len(detail["availability"]["booked"]) == 1


def test_concurrent_confirm_and_cancel_never_double_books(isolated_client: TestClient) -> None:
    c = isolated_client
    owner = _token(c, _register(c, "rco@example.com", ["equipment_owner"], "O"))
    f1 = _token(c, _register(c, "rcf1@example.com", ["farmer"], "F1"))
    f2 = _token(c, _register(c, "rcf2@example.com", ["farmer"], "F2"))

    e = _machine(c, owner)
    a = _rental(c, f1, e["id"], 1, 6)
    b = _rental(c, f2, e["id"], 1, 6)
    assert _confirm(c, owner, a["id"]).status_code == 200

    results: dict[str, int] = {}
    barrier = threading.Barrier(2)

    def do_cancel() -> None:
        barrier.wait(timeout=10)
        results["cancel"] = c.post(f"{RENTALS}/{a['id']}/cancel", headers=_auth(f1)).status_code

    def do_confirm() -> None:
        barrier.wait(timeout=10)
        results["confirm"] = _confirm(c, owner, b["id"]).status_code

    threads = [threading.Thread(target=do_cancel), threading.Thread(target=do_confirm)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "cancel/confirm deadlocked"

    assert results["cancel"] == 200
    detail = c.get(
        f"{EQUIPMENT}/{e['id']}", params={"start_date": _d(1), "end_date": _d(6)},
        headers=_auth(f1),
    ).json()
    # Never more than one confirmed rental on a single machine.
    assert len(detail["availability"]["booked"]) <= 1
