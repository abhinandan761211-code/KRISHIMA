"""Phase 5A tests: warehouse listings, storage bookings, capacity, concurrency."""

import threading
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
WAREHOUSES = "/api/v1/warehouses"
BOOKINGS = "/api/v1/warehouse-bookings"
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


def _warehouse(client: TestClient, token: str, capacity: str = "500", **overrides) -> dict:
    body = {
        "name": "Nashik Cold Storage",
        "district": "Nashik",
        "storage_type": "cold",
        "capacity_kg": capacity,
        "rate_per_kg_per_day": "0.75",
    }
    body.update(overrides)
    r = client.post(WAREHOUSES, json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _booking(
    client: TestClient, token: str, warehouse_id: int, qty: str, start: int, end: int
) -> dict:
    r = client.post(
        BOOKINGS,
        json={"warehouse_id": warehouse_id, "quantity_kg": qty, "start_date": _d(start), "end_date": _d(end)},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _confirm(client: TestClient, token: str, booking_id: int):
    return client.post(f"{BOOKINGS}/{booking_id}/confirm", headers=_auth(token))


def _cancel(client: TestClient, token: str, booking_id: int):
    return client.post(f"{BOOKINGS}/{booking_id}/cancel", headers=_auth(token))


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "operator": _token(client, _register(client, "op@example.com", ["warehouse_operator"], "Op")),
        "operator2": _token(client, _register(client, "op2@example.com", ["warehouse_operator"], "Op2")),
        "farmer": _token(client, _register(client, "wf@example.com", ["farmer"], "Farmer")),
        "buyer": _token(client, _register(client, "wb@example.com", ["buyer"], "Buyer")),
        "retailer": _token(client, _register(client, "wr@example.com", ["retailer"], "Retailer")),
    }


# --- warehouse listings -----------------------------------------------------


def test_operator_creates_warehouse(client: TestClient, cast: dict) -> None:
    w = _warehouse(client, cast["operator"])
    assert w["capacity_kg"] == "500.000"
    assert w["rate_per_kg_per_day"] == "0.75"
    assert w["storage_type"] == "cold"
    assert w["is_active"] is True
    assert w["district"] == "nashik"


def test_warehouse_requires_operator_role(client: TestClient, cast: dict) -> None:
    r = client.post(
        WAREHOUSES,
        json={
            "name": "X",
            "district": "Nashik",
            "storage_type": "dry",
            "capacity_kg": "100",
            "rate_per_kg_per_day": "1.00",
        },
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 403
    assert "warehouse_operator" in r.json()["detail"]


def test_invalid_storage_type_rejected(client: TestClient, cast: dict) -> None:
    r = client.post(
        WAREHOUSES,
        json={
            "name": "X",
            "district": "Nashik",
            "storage_type": "frozen",
            "capacity_kg": "100",
            "rate_per_kg_per_day": "1.00",
        },
        headers=_auth(cast["operator"]),
    )
    assert r.status_code == 422


def test_browse_filters_by_district_and_type(client: TestClient, cast: dict) -> None:
    _warehouse(client, cast["operator"], name="Nashik Cold", district="Nashik", storage_type="cold")
    _warehouse(client, cast["operator"], name="Pune Dry", district="Pune", storage_type="dry")

    r = client.get(WAREHOUSES, params={"district": "Pune"}, headers=_auth(cast["farmer"]))
    assert r.json()["total"] == 1
    assert r.json()["items"][0]["storage_type"] == "dry"

    r = client.get(WAREHOUSES, params={"storage_type": "cold"}, headers=_auth(cast["buyer"]))
    assert r.json()["total"] == 1
    assert r.json()["items"][0]["name"] == "Nashik Cold"


def test_retailer_can_browse(client: TestClient, cast: dict) -> None:
    _warehouse(client, cast["operator"])
    assert client.get(WAREHOUSES, headers=_auth(cast["retailer"])).json()["total"] == 1


def test_transporter_cannot_browse(client: TestClient, cast: dict) -> None:
    transporter = _token(client, _register(client, "bt@example.com", ["transporter"], "T"))
    r = client.get(WAREHOUSES, headers=_auth(transporter))
    assert r.status_code == 403
    assert "farmer" in r.json()["detail"]


def test_inactive_warehouse_hidden(client: TestClient, cast: dict) -> None:
    w = _warehouse(client, cast["operator"])
    client.patch(f"{WAREHOUSES}/{w['id']}", json={"is_active": False}, headers=_auth(cast["operator"]))
    assert client.get(WAREHOUSES, headers=_auth(cast["farmer"])).json()["total"] == 0
    assert client.get(f"{WAREHOUSES}/{w['id']}", headers=_auth(cast["farmer"])).status_code == 404


def test_other_operator_cannot_edit(client: TestClient, cast: dict) -> None:
    w = _warehouse(client, cast["operator"])
    r = client.patch(f"{WAREHOUSES}/{w['id']}", json={"capacity_kg": "999"}, headers=_auth(cast["operator2"]))
    assert r.status_code == 404


# --- booking request --------------------------------------------------------


def test_request_snapshots_rate_and_total(client: TestClient, cast: dict) -> None:
    w = _warehouse(client, cast["operator"], rate_per_kg_per_day="0.75")
    b = _booking(client, cast["farmer"], w["id"], "300", 1, 8)
    # 7 nights x 300 kg x 0.75
    assert b["days"] == 7
    assert b["total_amount"] == "1575.00"
    assert b["rate_per_kg_per_day"] == "0.75"
    assert b["status"] == "requested"

    # A later rate change must not alter the quoted booking.
    client.patch(f"{WAREHOUSES}/{w['id']}", json={"rate_per_kg_per_day": "2.00"}, headers=_auth(cast["operator"]))
    again = client.get(f"{BOOKINGS}/{b['id']}", headers=_auth(cast["farmer"])).json()
    assert again["rate_per_kg_per_day"] == "0.75"
    assert again["total_amount"] == "1575.00"


def test_request_does_not_reserve_capacity(client: TestClient, cast: dict) -> None:
    w = _warehouse(client, cast["operator"])
    _booking(client, cast["farmer"], w["id"], "500", 1, 5)
    detail = client.get(
        f"{WAREHOUSES}/{w['id']}", params={"start_date": _d(1), "end_date": _d(5)},
        headers=_auth(cast["farmer"]),
    ).json()
    # Unconfirmed requests hold nothing.
    assert detail["availability"]["peak_occupied_kg"] == "0.000"
    assert detail["availability"]["peak_free_kg"] == "500.000"


def test_end_date_must_be_after_start(client: TestClient, cast: dict) -> None:
    w = _warehouse(client, cast["operator"])
    r = client.post(
        BOOKINGS,
        json={"warehouse_id": w["id"], "quantity_kg": "10", "start_date": _d(5), "end_date": _d(5)},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


def test_past_start_date_rejected(client: TestClient, cast: dict) -> None:
    w = _warehouse(client, cast["operator"])
    r = client.post(
        BOOKINGS,
        json={"warehouse_id": w["id"], "quantity_kg": "10", "start_date": _d(-2), "end_date": _d(-1)},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


def test_quantity_above_total_capacity_rejected(client: TestClient, cast: dict) -> None:
    w = _warehouse(client, cast["operator"], capacity="500")
    r = client.post(
        BOOKINGS,
        json={"warehouse_id": w["id"], "quantity_kg": "600", "start_date": _d(1), "end_date": _d(3)},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


def test_transporter_cannot_request_storage(client: TestClient, cast: dict) -> None:
    transporter = _token(client, _register(client, "wt@example.com", ["transporter"], "T"))
    w = _warehouse(client, cast["operator"])
    r = client.post(
        BOOKINGS,
        json={"warehouse_id": w["id"], "quantity_kg": "10", "start_date": _d(1), "end_date": _d(3)},
        headers=_auth(transporter),
    )
    assert r.status_code == 403


# --- confirmation and capacity ----------------------------------------------


def test_confirm_reserves_capacity(client: TestClient, cast: dict) -> None:
    w = _warehouse(client, cast["operator"], capacity="500")
    b = _booking(client, cast["farmer"], w["id"], "300", 1, 5)
    r = _confirm(client, cast["operator"], b["id"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "confirmed"
    assert r.json()["confirmed_at"] is not None

    detail = client.get(
        f"{WAREHOUSES}/{w['id']}", params={"start_date": _d(1), "end_date": _d(5)},
        headers=_auth(cast["farmer"]),
    ).json()
    assert detail["availability"]["peak_occupied_kg"] == "300.000"
    assert detail["availability"]["peak_free_kg"] == "200.000"


def test_overlapping_confirmations_beyond_capacity_409(client: TestClient, cast: dict) -> None:
    w = _warehouse(client, cast["operator"], capacity="500")
    a = _booking(client, cast["farmer"], w["id"], "300", 1, 6)
    b = _booking(client, cast["buyer"], w["id"], "300", 2, 7)

    assert _confirm(client, cast["operator"], a["id"]).status_code == 200
    r = _confirm(client, cast["operator"], b["id"])
    assert r.status_code == 409
    assert "Not enough capacity" in r.json()["detail"]
    # The failed confirmation reserves nothing.
    assert client.get(f"{BOOKINGS}/{b['id']}", headers=_auth(cast["buyer"])).json()["status"] == "requested"


def test_non_overlapping_days_both_confirm(client: TestClient, cast: dict) -> None:
    """Two 300 kg bookings on consecutive, non-overlapping days both fit in 500 kg."""
    w = _warehouse(client, cast["operator"], capacity="500")
    a = _booking(client, cast["farmer"], w["id"], "300", 1, 2)  # day 1 only
    b = _booking(client, cast["buyer"], w["id"], "300", 2, 3)  # day 2 only

    assert _confirm(client, cast["operator"], a["id"]).status_code == 200
    assert _confirm(client, cast["operator"], b["id"]).status_code == 200

    detail = client.get(
        f"{WAREHOUSES}/{w['id']}",
        params={"start_date": _d(1), "end_date": _d(3)},
        headers=_auth(cast["farmer"]),
    ).json()
    # Peak concurrency is 300 kg, so 200 kg stays free on every day.
    assert detail["availability"]["peak_occupied_kg"] == "300.000"
    assert detail["availability"]["peak_free_kg"] == "200.000"
    for day in detail["availability"]["days"]:
        assert day["free_kg"] == "200.000"


def test_consecutive_range_touching_boundary_does_not_overlap(client: TestClient, cast: dict) -> None:
    """[1,4) and [4,7) touch but do not overlap, so both confirm in a 300 kg warehouse."""
    w = _warehouse(client, cast["operator"], capacity="300")
    a = _booking(client, cast["farmer"], w["id"], "300", 1, 4)
    b = _booking(client, cast["buyer"], w["id"], "300", 4, 7)
    assert _confirm(client, cast["operator"], a["id"]).status_code == 200
    assert _confirm(client, cast["operator"], b["id"]).status_code == 200


def test_repeated_confirmation_is_idempotent(client: TestClient, cast: dict) -> None:
    w = _warehouse(client, cast["operator"], capacity="500")
    b = _booking(client, cast["farmer"], w["id"], "300", 1, 5)
    for _ in range(3):
        assert _confirm(client, cast["operator"], b["id"]).status_code == 200

    detail = client.get(
        f"{WAREHOUSES}/{w['id']}", params={"start_date": _d(1), "end_date": _d(5)},
        headers=_auth(cast["farmer"]),
    ).json()
    assert detail["availability"]["peak_occupied_kg"] == "300.000"


def test_other_operator_cannot_confirm(client: TestClient, cast: dict) -> None:
    w = _warehouse(client, cast["operator"])
    b = _booking(client, cast["farmer"], w["id"], "300", 1, 5)
    r = _confirm(client, cast["operator2"], b["id"])
    assert r.status_code == 404
    assert client.get(f"{BOOKINGS}/{b['id']}", headers=_auth(cast["farmer"])).json()["status"] == "requested"


def test_requester_cannot_confirm(client: TestClient, cast: dict) -> None:
    w = _warehouse(client, cast["operator"])
    b = _booking(client, cast["farmer"], w["id"], "300", 1, 5)
    r = _confirm(client, cast["farmer"], b["id"])
    assert r.status_code == 403


# --- cancellation -----------------------------------------------------------


def test_cancel_releases_capacity(client: TestClient, cast: dict) -> None:
    w = _warehouse(client, cast["operator"], capacity="500")
    a = _booking(client, cast["farmer"], w["id"], "300", 1, 6)
    b = _booking(client, cast["buyer"], w["id"], "300", 1, 6)

    assert _confirm(client, cast["operator"], a["id"]).status_code == 200
    assert _confirm(client, cast["operator"], b["id"]).status_code == 409

    r = _cancel(client, cast["farmer"], a["id"])
    assert r.status_code == 200
    assert r.json()["status"] == "cancelled"
    assert r.json()["cancelled_by"] == "requester"

    # Capacity is free again.
    assert _confirm(client, cast["operator"], b["id"]).status_code == 200


def test_operator_can_cancel(client: TestClient, cast: dict) -> None:
    w = _warehouse(client, cast["operator"])
    b = _booking(client, cast["farmer"], w["id"], "100", 1, 4)
    r = _cancel(client, cast["operator"], b["id"])
    assert r.status_code == 200
    assert r.json()["cancelled_by"] == "operator"


def test_repeated_cancel_is_409_and_releases_once(client: TestClient, cast: dict) -> None:
    w = _warehouse(client, cast["operator"], capacity="500")
    b = _booking(client, cast["farmer"], w["id"], "300", 1, 5)
    _confirm(client, cast["operator"], b["id"])
    assert _cancel(client, cast["farmer"], b["id"]).status_code == 200
    assert _cancel(client, cast["farmer"], b["id"]).status_code == 409

    detail = client.get(
        f"{WAREHOUSES}/{w['id']}", params={"start_date": _d(1), "end_date": _d(5)},
        headers=_auth(cast["farmer"]),
    ).json()
    assert detail["availability"]["peak_occupied_kg"] == "0.000"


def test_cannot_cancel_on_or_after_start(client: TestClient, cast: dict) -> None:
    """Cancellation closes once a booking's start date arrives (clock-independent)."""
    from app.services import warehouses as svc

    w = _warehouse(client, cast["operator"])
    b = _booking(client, cast["farmer"], w["id"], "100", 1, 4)
    _confirm(client, cast["operator"], b["id"])

    # Pretend the start date has arrived.
    monkeypatch_start = date.today() + timedelta(days=1)
    original = svc.today_utc
    svc.today_utc = lambda: monkeypatch_start  # type: ignore[assignment]
    try:
        r = _cancel(client, cast["farmer"], b["id"])
    finally:
        svc.today_utc = original  # type: ignore[assignment]

    assert r.status_code == 409
    assert "before the start date" in r.json()["detail"]
    assert client.get(f"{BOOKINGS}/{b['id']}", headers=_auth(cast["farmer"])).json()["status"] == "confirmed"


def test_stranger_cannot_cancel(client: TestClient, cast: dict) -> None:
    w = _warehouse(client, cast["operator"])
    b = _booking(client, cast["farmer"], w["id"], "100", 1, 4)
    assert _cancel(client, cast["buyer"], b["id"]).status_code == 404


# --- capacity edits ---------------------------------------------------------


def test_capacity_reduction_below_peak_rejected(client: TestClient, cast: dict) -> None:
    w = _warehouse(client, cast["operator"], capacity="500")
    b = _booking(client, cast["farmer"], w["id"], "400", 1, 5)
    _confirm(client, cast["operator"], b["id"])

    r = client.patch(f"{WAREHOUSES}/{w['id']}", json={"capacity_kg": "300"}, headers=_auth(cast["operator"]))
    assert r.status_code == 409
    assert "400" in r.json()["detail"]


def test_capacity_edit_uses_peak_not_sum(client: TestClient, cast: dict) -> None:
    """Two 300 kg bookings on separate days have a peak of 300, not 600."""
    w = _warehouse(client, cast["operator"], capacity="500")
    a = _booking(client, cast["farmer"], w["id"], "300", 1, 2)
    b = _booking(client, cast["buyer"], w["id"], "300", 2, 3)
    _confirm(client, cast["operator"], a["id"])
    _confirm(client, cast["operator"], b["id"])

    # 300 kg is enough because they never overlap.
    r = client.patch(f"{WAREHOUSES}/{w['id']}", json={"capacity_kg": "300"}, headers=_auth(cast["operator"]))
    assert r.status_code == 200, r.text
    # But 299 kg is not.
    r = client.patch(f"{WAREHOUSES}/{w['id']}", json={"capacity_kg": "299"}, headers=_auth(cast["operator"]))
    assert r.status_code == 409


def test_capacity_increase_allows_more_bookings(client: TestClient, cast: dict) -> None:
    w = _warehouse(client, cast["operator"], capacity="500")
    a = _booking(client, cast["farmer"], w["id"], "500", 1, 5)
    _confirm(client, cast["operator"], a["id"])

    b = _booking(client, cast["buyer"], w["id"], "300", 1, 5)
    assert _confirm(client, cast["operator"], b["id"]).status_code == 409

    client.patch(f"{WAREHOUSES}/{w['id']}", json={"capacity_kg": "800"}, headers=_auth(cast["operator"]))
    assert _confirm(client, cast["operator"], b["id"]).status_code == 200


# --- visibility -------------------------------------------------------------


def test_requester_lists_own_bookings(client: TestClient, cast: dict) -> None:
    w = _warehouse(client, cast["operator"])
    mine = _booking(client, cast["farmer"], w["id"], "100", 1, 4)
    _booking(client, cast["buyer"], w["id"], "50", 1, 4)

    body = client.get(f"{BOOKINGS}/mine", headers=_auth(cast["farmer"])).json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == mine["id"]


def test_operator_lists_bookings_for_own_warehouses(client: TestClient, cast: dict) -> None:
    w1 = _warehouse(client, cast["operator"], name="One")
    w2 = _warehouse(client, cast["operator2"], name="Two")
    _booking(client, cast["farmer"], w1["id"], "100", 1, 4)
    _booking(client, cast["farmer"], w2["id"], "100", 1, 4)

    body = client.get(f"{BOOKINGS}/operator", headers=_auth(cast["operator"])).json()
    assert body["total"] == 1
    assert body["items"][0]["warehouse_id"] == w1["id"]


def test_stranger_cannot_read_booking(client: TestClient, cast: dict) -> None:
    w = _warehouse(client, cast["operator"])
    b = _booking(client, cast["farmer"], w["id"], "100", 1, 4)
    assert client.get(f"{BOOKINGS}/{b['id']}", headers=_auth(cast["buyer"])).status_code == 404
    # Operator of the warehouse may read it.
    assert client.get(f"{BOOKINGS}/{b['id']}", headers=_auth(cast["operator"])).status_code == 200


def test_availability_days_are_half_open(client: TestClient, cast: dict) -> None:
    """A booking [d1, d3) occupies d1 and d2 but not d3."""
    w = _warehouse(client, cast["operator"], capacity="500")
    b = _booking(client, cast["farmer"], w["id"], "200", 1, 3)
    _confirm(client, cast["operator"], b["id"])

    detail = client.get(
        f"{WAREHOUSES}/{w['id']}", params={"start_date": _d(1), "end_date": _d(4)},
        headers=_auth(cast["farmer"]),
    ).json()
    days = {d["day"]: d for d in detail["availability"]["days"]}
    assert days[_d(1)]["occupied_kg"] == "200.000"
    assert days[_d(2)]["occupied_kg"] == "200.000"
    assert days[_d(3)]["occupied_kg"] == "0.000"  # exclusive end


# --- concurrency (real connections) -----------------------------------------


def test_concurrent_confirmation_only_one_wins(isolated_client: TestClient) -> None:
    """500 kg warehouse, two 300 kg overlapping requests confirmed in parallel.

    Each thread issues a real HTTP request on its own pooled connection, so the
    ``SELECT ... FOR UPDATE`` on the warehouse row genuinely contends.
    """
    c = isolated_client
    op = _token(c, _register(c, "cf_op@example.com", ["warehouse_operator"], "Op"))
    f1 = _token(c, _register(c, "cf_f1@example.com", ["farmer"], "F1"))
    f2 = _token(c, _register(c, "cf_f2@example.com", ["farmer"], "F2"))

    w = _warehouse(c, op, capacity="500")
    a = _booking(c, f1, w["id"], "300", 1, 6)
    b = _booking(c, f2, w["id"], "300", 2, 7)  # overlapping

    results: dict[str, int] = {}
    barrier = threading.Barrier(2)

    def confirm(name: str, booking_id: int) -> None:
        barrier.wait(timeout=10)
        results[name] = _confirm(c, op, booking_id).status_code

    threads = [
        threading.Thread(target=confirm, args=("a", a["id"])),
        threading.Thread(target=confirm, args=("b", b["id"])),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "confirmation deadlocked"

    assert sorted(results.values()) == [200, 409], f"expected one win, got {results}"

    detail = c.get(
        f"{WAREHOUSES}/{w['id']}", params={"start_date": _d(1), "end_date": _d(7)},
        headers=_auth(f1),
    ).json()
    assert detail["availability"]["peak_occupied_kg"] == "300.000"
    assert detail["availability"]["peak_free_kg"] == "200.000"

    # Each requester can only see their own booking; the operator sees both.
    statuses = {
        c.get(f"{BOOKINGS}/{a['id']}", headers=_auth(f1)).json()["status"],
        c.get(f"{BOOKINGS}/{b['id']}", headers=_auth(f2)).json()["status"],
    }
    assert statuses == {"confirmed", "requested"}


def test_concurrent_confirm_and_cancel_never_overbooks(isolated_client: TestClient) -> None:
    c = isolated_client
    op = _token(c, _register(c, "rc_op@example.com", ["warehouse_operator"], "Op"))
    f1 = _token(c, _register(c, "rc_f1@example.com", ["farmer"], "F1"))
    f2 = _token(c, _register(c, "rc_f2@example.com", ["farmer"], "F2"))

    w = _warehouse(c, op, capacity="500")
    a = _booking(c, f1, w["id"], "300", 1, 6)
    b = _booking(c, f2, w["id"], "300", 1, 6)
    assert _confirm(c, op, a["id"]).status_code == 200

    results: dict[str, int] = {}
    barrier = threading.Barrier(2)

    def do_cancel() -> None:
        barrier.wait(timeout=10)
        results["cancel"] = _cancel(c, f1, a["id"]).status_code

    def do_confirm() -> None:
        barrier.wait(timeout=10)
        results["confirm"] = _confirm(c, op, b["id"]).status_code

    threads = [threading.Thread(target=do_cancel), threading.Thread(target=do_confirm)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "cancel/confirm deadlocked"

    detail = c.get(
        f"{WAREHOUSES}/{w['id']}", params={"start_date": _d(1), "end_date": _d(6)},
        headers=_auth(f1),
    ).json()
    occupied = detail["availability"]["peak_occupied_kg"]
    # Whatever the interleaving, the warehouse never exceeds its capacity.
    assert occupied in {"0.000", "300.000"}, occupied
    assert results["cancel"] == 200
