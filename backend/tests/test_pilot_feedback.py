"""Phase 9 tests: pilot feedback and the operator support desk.

Covers the two access rules the brief asks for — an **ordinary account** cannot open
the support desk or read anyone else's feedback — and that reviewing feedback leaves
the buyer's order-issue flow untouched.
"""

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
LISTINGS = "/api/v1/listings"
ORDERS = "/api/v1/orders"
SHIPMENTS = "/api/v1/shipments"
FEEDBACK = "/api/v1/feedback"
SUPPORT = "/api/v1/support"

PASSWORD = "S3cure-Passw0rd"
PICKUP = "2026-12-20"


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


def _feedback(client: TestClient, token: str, **body) -> dict:
    payload = {"message": "I could not find where to change the pickup time."}
    payload.update(body)
    r = client.post(FEEDBACK, json=payload, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def operator(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> dict:
    """An operator account, made one through configuration (not a role)."""
    operator_id = _register(client, "op9@example.com", ["buyer"], "Pilot Operator")
    # ``settings`` is a cached object read by the dependency at request time.
    monkeypatch.setattr(
        type(settings), "support_operator_id_set", property(lambda self: frozenset({operator_id}))
    )
    return {"id": operator_id, "token": _token(client, "op9@example.com")}


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    _register(client, "f9p@example.com", ["farmer"], "Farmer")
    _register(client, "b9p@example.com", ["buyer"], "Buyer")
    _register(client, "b9q@example.com", ["buyer"], "Other Buyer")
    _register(client, "t9p@example.com", ["transporter"], "Driver")
    return {
        "farmer": _token(client, "f9p@example.com"),
        "buyer": _token(client, "b9p@example.com"),
        "buyer2": _token(client, "b9q@example.com"),
        "transporter": _token(client, "t9p@example.com"),
    }


def _order_in_delivery(client: TestClient, cast: dict) -> dict:
    listing = client.post(
        LISTINGS,
        json={
            "crop": "onion",
            "grade": "A",
            "quantity": "500",
            "unit": "kg",
            "price_per_kg": "18.50",
            "district": "Nashik",
            "pickup_date": PICKUP,
        },
        headers=_auth(cast["farmer"]),
    ).json()
    order = client.post(
        ORDERS,
        json={"listing_id": listing["id"], "quantity": "100", "unit": "kg"},
        headers=_auth(cast["buyer"]),
    ).json()
    client.post(f"{ORDERS}/{order['id']}/confirm", headers=_auth(cast["farmer"]))
    tid = client.get("/api/v1/users/me", headers=_auth(cast["transporter"])).json()["id"]
    shipment = client.post(
        f"{ORDERS}/{order['id']}/shipment",
        json={"transporter_id": tid},
        headers=_auth(cast["farmer"]),
    ).json()
    for step in ("picked_up", "in_transit", "delivered"):
        client.patch(
            f"{SHIPMENTS}/{shipment['id']}/status",
            json={"status": step},
            headers=_auth(cast["transporter"]),
        )
    return order


# --- submitting feedback ----------------------------------------------------


def test_any_signed_in_account_can_send_feedback(client: TestClient, cast: dict) -> None:
    entry = _feedback(client, cast["buyer"], screen="/orders")
    assert entry["message"].startswith("I could not find")
    assert entry["screen"] == "/orders"
    assert entry["order_id"] is None
    assert entry["role"] == "buyer"


def test_feedback_can_link_one_of_the_callers_own_orders(client: TestClient, cast: dict) -> None:
    order = _order_in_delivery(client, cast)
    entry = _feedback(client, cast["buyer"], order_id=order["id"], screen="/orders/1")
    assert entry["order_id"] == order["id"]

    # The farmer is a party to the same order, so they may point at it too.
    assert _feedback(client, cast["farmer"], order_id=order["id"])["order_id"] == order["id"]

    # Anybody else's order id is 404 — the same as every other record-level check.
    r = client.post(
        FEEDBACK,
        json={"message": "Trying to point at someone else's order", "order_id": order["id"]},
        headers=_auth(cast["buyer2"]),
    )
    assert r.status_code == 404, r.text
    # A missing order is 404 as well, never 422: ids of others are not confirmed.
    r = client.post(
        FEEDBACK,
        json={"message": "No such order here", "order_id": 999_999},
        headers=_auth(cast["buyer"]),
    )
    assert r.status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"message": ""},
        {"message": "    "},
        {"message": "abc"},
        {"message": "x" * 2001},
        {"message": "valid text", "order_id": 0},
    ],
)
def test_feedback_validation(client: TestClient, cast: dict, body: dict) -> None:
    r = client.post(FEEDBACK, json=body, headers=_auth(cast["buyer"]))
    assert r.status_code == 422, r.text


def test_anonymous_cannot_send_feedback(client: TestClient) -> None:
    assert client.post(FEEDBACK, json={"message": "hello there"}).status_code == 401


def test_mine_is_scoped_to_the_caller(client: TestClient, cast: dict) -> None:
    _feedback(client, cast["buyer"], message="Buyer's first note")
    _feedback(client, cast["buyer"], message="Buyer's second note")
    _feedback(client, cast["buyer2"], message="The other buyer's note")

    mine = client.get(f"{FEEDBACK}/mine", headers=_auth(cast["buyer"])).json()
    assert mine["total"] == 2
    assert [i["message"] for i in mine["items"]][0] == "Buyer's second note"

    other = client.get(f"{FEEDBACK}/mine", headers=_auth(cast["buyer2"])).json()
    assert other["total"] == 1
    assert all("Buyer's" not in i["message"] for i in other["items"])


# --- the support desk is configuration-gated --------------------------------


def test_ordinary_account_cannot_open_the_support_desk(client: TestClient, cast: dict) -> None:
    token = cast["buyer"]
    for path in (
        f"{SUPPORT}/feedback",
        f"{SUPPORT}/issues",
        f"{SUPPORT}/counts",
    ):
        r = client.get(path, headers=_auth(token))
        assert r.status_code == 403, (path, r.status_code, r.text)
    r = client.post(f"{SUPPORT}/feedback/1/review", headers=_auth(token))
    assert r.status_code == 403


def test_anonymous_cannot_open_the_support_desk(client: TestClient) -> None:
    assert client.get(f"{SUPPORT}/feedback").status_code == 401


def test_me_reports_support_access_from_configuration(
    client: TestClient, cast: dict, operator: dict
) -> None:
    ordinary = client.get("/api/v1/users/me", headers=_auth(cast["buyer"])).json()
    # ``is_moderator`` is a separate allowlist (Phase 12); it stays false here.
    assert ordinary["support"] == {"is_operator": False, "is_moderator": False}

    staff = client.get("/api/v1/users/me", headers=_auth(operator["token"])).json()
    assert staff["support"] == {"is_operator": True, "is_moderator": False}


def test_operator_can_list_and_filter_feedback(
    client: TestClient, cast: dict, operator: dict
) -> None:
    _feedback(client, cast["buyer"], message="A buyer problem", screen="/orders")
    _feedback(client, cast["farmer"], message="A farmer problem", screen="/farmer")
    _feedback(client, cast["transporter"], message="A driver problem", screen="/transporter")

    body = client.get(f"{SUPPORT}/feedback", headers=_auth(operator["token"])).json()
    assert body["total"] == 3
    assert body["unreviewed"] == 3
    # Unreviewed first; within the group the newest is on top.
    assert body["items"][0]["user_name"] == "Driver"

    by_role = client.get(
        f"{SUPPORT}/feedback", params={"role": "farmer"}, headers=_auth(operator["token"])
    ).json()
    assert by_role["total"] == 1 and by_role["items"][0]["user_name"] == "Farmer"

    by_screen = client.get(
        f"{SUPPORT}/feedback", params={"screen": "/transporter"}, headers=_auth(operator["token"])
    ).json()
    assert by_screen["total"] == 1

    mine = client.get(
        f"{SUPPORT}/feedback",
        params={"role": "buyer", "user_id": body["items"][-1]["user_id"]},
        headers=_auth(operator["token"]),
    ).json()
    assert mine["total"] == 1


def test_operator_review_is_idempotent_and_filters_work(
    client: TestClient, cast: dict, operator: dict
) -> None:
    entry = _feedback(client, cast["buyer"], message="Needs review please")

    first = client.post(
        f"{SUPPORT}/feedback/{entry['id']}/review", headers=_auth(operator["token"])
    )
    assert first.status_code == 200, first.text
    assert first.json()["reviewed_by"] == operator["id"]

    again = client.post(
        f"{SUPPORT}/feedback/{entry['id']}/review", headers=_auth(operator["token"])
    )
    assert again.status_code == 200
    assert again.json()["reviewed_at"] == first.json()["reviewed_at"]

    reviewed = client.get(
        f"{SUPPORT}/feedback", params={"review": "reviewed"}, headers=_auth(operator["token"])
    ).json()
    assert reviewed["total"] == 1 and reviewed["items"][0]["reviewed_at"]

    unreviewed = client.get(
        f"{SUPPORT}/feedback", params={"review": "unreviewed"}, headers=_auth(operator["token"])
    ).json()
    assert unreviewed["total"] == 0
    assert unreviewed["unreviewed"] == 0

    assert client.post(
        f"{SUPPORT}/feedback/999999/review", headers=_auth(operator["token"])
    ).status_code == 404


def test_operator_sees_existing_issues_without_changing_them(
    client: TestClient, cast: dict, operator: dict
) -> None:
    order = _order_in_delivery(client, cast)
    issue = client.post(
        f"{ORDERS}/{order['id']}/issues",
        json={"category": "quality", "description": "Some bags were damp"},
        headers=_auth(cast["buyer"]),
    ).json()

    issues = client.get(f"{SUPPORT}/issues", headers=_auth(operator["token"])).json()
    assert issues["total"] == 1
    row = issues["items"][0]
    assert row["id"] == issue["id"] and row["status"] == "open"

    # Reviewing feedback about the order leaves the issue untouched.
    entry = _feedback(client, cast["buyer"], order_id=order["id"])
    client.post(f"{SUPPORT}/feedback/{entry['id']}/review", headers=_auth(operator["token"]))

    still_open = client.get(f"{SUPPORT}/issues", params={"status": "open"},
                            headers=_auth(operator["token"])).json()
    assert still_open["total"] == 1
    buyer_view = client.get(f"{ORDERS}/{order['id']}", headers=_auth(cast["buyer"])).json()
    assert buyer_view["issues"][0]["status"] == "open"

    # The operator has no way to respond to or close the issue.
    assert client.post(
        f"/api/v1/issues/{issue['id']}/respond",
        json={"response": "Operator here"},
        headers=_auth(operator["token"]),
    ).status_code in (403, 404)

    # Filtering by an unknown status is a validation error.
    assert client.get(
        f"{SUPPORT}/issues", params={"status": "pending"}, headers=_auth(operator["token"])
    ).status_code == 422


def test_support_counts(client: TestClient, cast: dict, operator: dict) -> None:
    _order_in_delivery(client, cast)
    _feedback(client, cast["buyer"])
    counts = client.get(f"{SUPPORT}/counts", headers=_auth(operator["token"])).json()
    assert counts["unreviewed_feedback"] == 1
    assert counts["feedback_total"] == 1
    assert counts["completed_orders"] == 1
    assert "open_issues" in counts


def test_feedback_is_never_visible_to_another_ordinary_account(
    client: TestClient, cast: dict
) -> None:
    _feedback(client, cast["buyer"], message="Only for the operator")
    # Another buyer's list is their own; the support desk is refused outright.
    other = client.get(f"{FEEDBACK}/mine", headers=_auth(cast["buyer2"])).json()
    assert other["total"] == 0
    assert client.get(f"{SUPPORT}/feedback", headers=_auth(cast["buyer2"])).status_code == 403
