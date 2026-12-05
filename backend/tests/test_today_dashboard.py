"""Farmer dashboard "Aaj ka kaam" (today's work) — backend contract.

The dashboard reads three things in one round trip, all bucketed by the **India calendar
date**:

* **today** — planned tasks due today plus every overdue one (overdue is labelled by
  ``bucket='overdue'``);
* **next 7 days** — planned tasks from tomorrow through today + 7, date-ordered;
* **pending sales** — the farmer's incoming orders that still carry a farmer action
  (confirm / assign transporter), each naming the order screen it opens.

Only ``planned`` activities are tasks; a completed one never reappears in a pending section.
Everything is scoped to the caller: another farmer's tasks and orders never leak in.

Covers the acceptance checks:
* a task moved to another date lands in the right section;
* a completed task does not come back to pending after a reload;
* another farmer's task cannot be read or edited (404);
* each pending sale points at the real order.
"""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.activity import india_today

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
FARMS = "/api/v1/farms"
ACTIVITIES = "/api/v1/activities"
DASHBOARD = "/api/v1/activities/dashboard"
LISTINGS = "/api/v1/listings"
ORDERS = "/api/v1/orders"
PASSWORD = "S3cure-Passw0rd"

TODAY = india_today()


# --- helpers ----------------------------------------------------------------


def _register(client: TestClient, email: str, roles: list[str], name: str = "User") -> int:
    r = client.post(
        REGISTER, json={"name": name, "email": email, "password": PASSWORD, "roles": roles}
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _token(client: TestClient, email: str) -> str:
    r = client.post(LOGIN, json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _farm_cycle(client: TestClient, token: str, *, name: str = "Bhosari farm") -> tuple[dict, dict]:
    farm = client.post(
        FARMS,
        json={
            "name": name,
            "village": "Bhosari",
            "district": "Nashik",
            "area": "10",
            "area_unit": "acres",
        },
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


def _schedule(client: TestClient, token: str, cycle_id: int, day, **kw) -> dict:
    body = {"cycle_id": cycle_id, "activity_type": "irrigation", "planned_date": str(day)}
    body.update(kw)
    r = client.post(ACTIVITIES, json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _dashboard(client: TestClient, token: str) -> dict:
    r = client.get(DASHBOARD, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _listing(client: TestClient, token: str) -> dict:
    r = client.post(
        LISTINGS,
        json={
            "crop": "onion",
            "grade": "A",
            "quantity": "10",
            "unit": "quintal",
            "price_per_kg": "18.50",
            "district": "Nashik",
            "pickup_date": str(TODAY + timedelta(days=7)),
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    _register(client, "dash-f@example.com", ["farmer"], "Farmer")
    _register(client, "dash-f2@example.com", ["farmer"], "Other Farmer")
    _register(client, "dash-b@example.com", ["buyer"], "Buyer")
    return {
        "farmer": _token(client, "dash-f@example.com"),
        "farmer2": _token(client, "dash-f2@example.com"),
        "buyer": _token(client, "dash-b@example.com"),
    }


# --- today + overdue --------------------------------------------------------


def test_today_shows_today_and_overdue_with_labels(client: TestClient, cast: dict) -> None:
    _, cycle = _farm_cycle(client, cast["farmer"])
    _schedule(client, cast["farmer"], cycle["id"], TODAY, notes="Water the north bed")
    _schedule(client, cast["farmer"], cycle["id"], TODAY - timedelta(days=3), notes="Late weeding")

    body = _dashboard(client, cast["farmer"])
    assert body["today"] == str(TODAY)
    items = body["today_items"]
    # Both today's task and the overdue one are in "today" — nothing overdue is dropped.
    assert len(items) == 2
    buckets = {i["notes"]: i["bucket"] for i in items}
    assert buckets["Water the north bed"] == "today"
    assert buckets["Late weeding"] == "overdue"
    # Linked farm/crop travel with each item.
    assert all(i["farm_name"] == "Bhosari farm" for i in items)
    assert all(i["crop"] == "onion" for i in items)
    assert body["counts"]["overdue"] == 1


def test_completed_task_leaves_today_and_stays_gone(client: TestClient, cast: dict) -> None:
    """A task marked done does not reappear in today's list after a reload."""
    _, cycle = _farm_cycle(client, cast["farmer"])
    task = _schedule(client, cast["farmer"], cycle["id"], TODAY)

    assert len(_dashboard(client, cast["farmer"])["today_items"]) == 1
    done = client.post(f"{ACTIVITIES}/{task['id']}/complete", json={}, headers=_auth(cast["farmer"]))
    assert done.status_code in (200, 201), done.text

    reloaded = _dashboard(client, cast["farmer"])
    assert reloaded["today_items"] == [], "a completed task must not come back to pending"


# --- next 7 days ------------------------------------------------------------


def test_next_seven_days_is_date_ordered_and_bounded(client: TestClient, cast: dict) -> None:
    _, cycle = _farm_cycle(client, cast["farmer"])
    _schedule(client, cast["farmer"], cycle["id"], TODAY + timedelta(days=5), notes="Day 5")
    _schedule(client, cast["farmer"], cycle["id"], TODAY + timedelta(days=1), notes="Day 1")
    _schedule(client, cast["farmer"], cycle["id"], TODAY + timedelta(days=3), notes="Day 3")
    # Outside the window (8 days out) — must not appear.
    _schedule(client, cast["farmer"], cycle["id"], TODAY + timedelta(days=8), notes="Day 8")

    body = _dashboard(client, cast["farmer"])
    notes = [i["notes"] for i in body["upcoming_items"]]
    assert notes == ["Day 1", "Day 3", "Day 5"], "sorted by date, bounded to 7 days"
    assert "Day 8" not in notes


# --- reschedule moves a task between sections -------------------------------


def test_reschedule_moves_task_between_sections(client: TestClient, cast: dict) -> None:
    _, cycle = _farm_cycle(client, cast["farmer"])
    task = _schedule(client, cast["farmer"], cycle["id"], TODAY, notes="Move me")

    assert [i["id"] for i in _dashboard(client, cast["farmer"])["today_items"]] == [task["id"]]

    # Move it to +2 days -> it should leave "today" and land in "next 7 days".
    moved = client.patch(
        f"{ACTIVITIES}/{task['id']}", json={"planned_date": str(TODAY + timedelta(days=2))},
        headers=_auth(cast["farmer"]),
    )
    assert moved.status_code == 200, moved.text

    body = _dashboard(client, cast["farmer"])
    assert body["today_items"] == []
    assert [i["id"] for i in body["upcoming_items"]] == [task["id"]]

    # Move it back to today -> it returns to "today".
    client.patch(
        f"{ACTIVITIES}/{task['id']}", json={"planned_date": str(TODAY)},
        headers=_auth(cast["farmer"]),
    )
    assert [i["id"] for i in _dashboard(client, cast["farmer"])["today_items"]] == [task["id"]]


# --- pending sales ----------------------------------------------------------


def test_pending_sale_points_at_the_order(client: TestClient, cast: dict) -> None:
    listing = _listing(client, cast["farmer"])
    order = client.post(
        ORDERS,
        json={"listing_id": listing["id"], "quantity": "2", "unit": "quintal"},
        headers=_auth(cast["buyer"]),
    )
    assert order.status_code == 201, order.text
    order_id = order.json()["id"]

    body = _dashboard(client, cast["farmer"])
    sales = body["pending_sales"]
    assert len(sales) == 1
    sale = sales[0]
    assert sale["order_id"] == order_id, "the row opens the real order"
    assert sale["crop"] == "onion"
    assert sale["next_action"] == "confirm"
    assert sale["status"] == "requested"

    # Confirming it removes it from the pending set (next action becomes assign_transporter
    # only once a shipment exists; with none the farmer's remaining action is assignment).
    client.post(f"{ORDERS}/{order_id}/confirm", headers=_auth(cast["farmer"]))
    after = _dashboard(client, cast["farmer"])
    actions = {s["order_id"]: s["next_action"] for s in after["pending_sales"]}
    # A confirmed order with no shipment still needs the farmer to assign a transporter.
    assert actions.get(order_id) == "assign_transporter"


def test_no_pending_sales_when_nothing_ordered(client: TestClient, cast: dict) -> None:
    body = _dashboard(client, cast["farmer"])
    assert body["pending_sales"] == []
    assert body["counts"]["pending_sales"] == 0


# --- ownership --------------------------------------------------------------


def test_other_farmer_cannot_see_your_dashboard(client: TestClient, cast: dict) -> None:
    _, cycle = _farm_cycle(client, cast["farmer"])
    task = _schedule(client, cast["farmer"], cycle["id"], TODAY, notes="Mine only")
    listing = _listing(client, cast["farmer"])
    client.post(
        ORDERS, json={"listing_id": listing["id"], "quantity": "1", "unit": "quintal"},
        headers=_auth(cast["buyer"]),
    )

    other = _dashboard(client, cast["farmer2"])
    assert other["today_items"] == []
    assert other["upcoming_items"] == []
    assert other["pending_sales"] == []

    # And the other farmer cannot edit the task (404 — never confirmed to exist).
    patch = client.patch(
        f"{ACTIVITIES}/{task['id']}",
        json={"planned_date": str(TODAY + timedelta(days=1))},
        headers=_auth(cast["farmer2"]),
    )
    assert patch.status_code == 404
    complete = client.post(
        f"{ACTIVITIES}/{task['id']}/complete", json={}, headers=_auth(cast["farmer2"])
    )
    assert complete.status_code == 404


def test_dashboard_requires_the_farmer_role(client: TestClient, cast: dict) -> None:
    assert client.get(DASHBOARD, headers=_auth(cast["buyer"])).status_code == 403
    assert client.get(DASHBOARD).status_code == 401
