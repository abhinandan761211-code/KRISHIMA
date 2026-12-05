"""Phase 17 tests: farm finance — ownership, amount validation, date filters, recalculation.

Totals are computed on the server, so these tests assert the numbers the API returns
rather than re-adding them in the test.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
FARMS = "/api/v1/farms"
FINANCE = "/api/v1/finance"

PASSWORD = "S3cure-Passw0rd"
TODAY = date.today()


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


def _farm(client: TestClient, token: str, name: str = "Bhosari farm") -> dict:
    r = client.post(
        FARMS,
        json={"name": name, "village": "Bhosari", "district": "Nashik", "area": "5"},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _entry(
    client: TestClient,
    token: str,
    farm_id: int,
    *,
    kind: str = "income",
    category: str | None = None,
    amount: str = "5000.00",
    entry_date: str | None = None,
    note: str | None = None,
) -> dict:
    body = {
        "entry_date": entry_date or TODAY.isoformat(),
        "kind": kind,
        "category": category or ("crop_sale" if kind == "income" else "seeds"),
        "amount": amount,
    }
    if note is not None:
        body["note"] = note
    r = client.post(f"{FARMS}/{farm_id}/finance", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _page(client: TestClient, token: str, **params) -> dict:
    r = client.get(FINANCE, params=params, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "farmer": _token(client, _register(client, "fin-farmer@example.com", ["farmer"], "F")),
        "other": _token(client, _register(client, "fin-other@example.com", ["farmer"], "O")),
        "buyer": _token(client, _register(client, "fin-buyer@example.com", ["buyer"], "B")),
    }


# --- the headline case: 5000 income, 2000 expense -> 3000 net ---------------


def test_net_cash_flow_5000_income_2000_expense(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    _entry(client, cast["farmer"], farm["id"], kind="income", category="crop_sale", amount="5000.00")
    _entry(client, cast["farmer"], farm["id"], kind="expense", category="seeds", amount="1200.00")
    _entry(client, cast["farmer"], farm["id"], kind="expense", category="labour", amount="800.00")

    page = _page(client, cast["farmer"], farm_id=farm["id"])
    assert page["totals"]["income"] == "5000.00"
    assert page["totals"]["expense"] == "2000.00"
    assert page["totals"]["net"] == "3000.00"
    assert page["totals"]["entry_count"] == 3


def test_expense_categories_include_the_common_ones(client: TestClient, cast: dict) -> None:
    cats = client.get(f"{FINANCE}/categories", headers=_auth(cast["farmer"])).json()
    for required in ("seeds", "fertiliser", "labour", "equipment", "transport"):
        assert required in cats["expense"]
    assert "crop_sale" in cats["income"]


def test_money_is_stored_as_numeric(client: TestClient, cast: dict, db_session) -> None:
    from sqlalchemy import text

    farm = _farm(client, cast["farmer"])
    e = _entry(client, cast["farmer"], farm["id"], amount="1234.56")
    row = db_session.execute(
        text("select amount, pg_typeof(amount)::text from farm_finance_entries where id = :i"),
        {"i": e["id"]},
    ).one()
    assert row[0] == Decimal("1234.56")
    assert row[1] == "numeric"


def test_paise_are_preserved_in_totals(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    _entry(client, cast["farmer"], farm["id"], amount="0.10")
    _entry(client, cast["farmer"], farm["id"], amount="0.20")
    page = _page(client, cast["farmer"], farm_id=farm["id"])
    # No float rounding: 0.10 + 0.20 is exactly 0.30.
    assert page["totals"]["income"] == "0.30"


# --- amount validation ------------------------------------------------------


@pytest.mark.parametrize("amount", ["0", "-1", "-0.01", "0.00"])
def test_non_positive_amount_rejected(client: TestClient, cast: dict, amount: str) -> None:
    farm = _farm(client, cast["farmer"])
    r = client.post(
        f"{FARMS}/{farm['id']}/finance",
        json={"entry_date": TODAY.isoformat(), "kind": "income", "category": "crop_sale", "amount": amount},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


def test_more_than_paise_rejected(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    r = client.post(
        f"{FARMS}/{farm['id']}/finance",
        json={"entry_date": TODAY.isoformat(), "kind": "income", "category": "crop_sale", "amount": "10.001"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


def test_non_numeric_amount_rejected(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    r = client.post(
        f"{FARMS}/{farm['id']}/finance",
        json={"entry_date": TODAY.isoformat(), "kind": "income", "category": "crop_sale", "amount": "abc"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


def test_expense_category_cannot_be_used_for_income(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    r = client.post(
        f"{FARMS}/{farm['id']}/finance",
        json={"entry_date": TODAY.isoformat(), "kind": "income", "category": "seeds", "amount": "100"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


def test_unknown_category_rejected(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    r = client.post(
        f"{FARMS}/{farm['id']}/finance",
        json={"entry_date": TODAY.isoformat(), "kind": "expense", "category": "bribes", "amount": "100"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


def test_db_rejects_zero_amount(client: TestClient, cast: dict, db_session) -> None:
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    farm = _farm(client, cast["farmer"])
    farmer_id = client.get("/api/v1/users/me", headers=_auth(cast["farmer"])).json()["id"]
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.execute(
                text(
                    "insert into farm_finance_entries (farm_id, farmer_id, entry_date, kind, category, amount) "
                    "values (:f, :u, :d, 'income', 'crop_sale', 0)"
                ),
                {"f": farm["id"], "u": farmer_id, "d": TODAY},
            )


# --- ownership --------------------------------------------------------------


def test_cannot_add_to_another_farmers_farm(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    r = client.post(
        f"{FARMS}/{farm['id']}/finance",
        json={"entry_date": TODAY.isoformat(), "kind": "income", "category": "crop_sale", "amount": "100"},
        headers=_auth(cast["other"]),
    )
    assert r.status_code == 404
    assert _page(client, cast["farmer"], farm_id=farm["id"])["totals"]["entry_count"] == 0


def test_other_farmer_cannot_edit_or_delete(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    e = _entry(client, cast["farmer"], farm["id"], amount="500.00")

    r = client.patch(
        f"{FINANCE}/{e['id']}",
        json={"entry_date": TODAY.isoformat(), "kind": "income", "category": "crop_sale", "amount": "1.00"},
        headers=_auth(cast["other"]),
    )
    assert r.status_code == 404
    assert client.delete(f"{FINANCE}/{e['id']}", headers=_auth(cast["other"])).status_code == 404
    # Unchanged for the owner.
    assert _page(client, cast["farmer"], farm_id=farm["id"])["totals"]["income"] == "500.00"


def test_list_scoped_to_caller(client: TestClient, cast: dict) -> None:
    mine = _farm(client, cast["farmer"])
    theirs = _farm(client, cast["other"])
    _entry(client, cast["farmer"], mine["id"], amount="5000.00")
    _entry(client, cast["other"], theirs["id"], amount="9999.00")

    page = _page(client, cast["farmer"])
    assert page["totals"]["income"] == "5000.00"
    assert {i["farm_id"] for i in page["items"]} == {mine["id"]}


def test_farm_filter_must_be_own(client: TestClient, cast: dict) -> None:
    theirs = _farm(client, cast["other"])
    r = client.get(FINANCE, params={"farm_id": theirs["id"]}, headers=_auth(cast["farmer"]))
    assert r.status_code == 404


def test_buyer_cannot_use_finance(client: TestClient, cast: dict) -> None:
    assert client.get(FINANCE, headers=_auth(cast["buyer"])).status_code == 403


def test_anonymous_rejected(client: TestClient) -> None:
    assert client.get(FINANCE).status_code == 401


def test_cascade_delete_with_farm(client: TestClient, cast: dict, db_session) -> None:
    from sqlalchemy import text

    farm = _farm(client, cast["farmer"])
    _entry(client, cast["farmer"], farm["id"])
    db_session.execute(text("delete from farms where id = :f"), {"f": farm["id"]})
    left = db_session.execute(
        text("select count(*) from farm_finance_entries where farm_id = :f"), {"f": farm["id"]}
    ).scalar()
    assert left == 0


# --- date filters -----------------------------------------------------------


def test_defaults_to_current_india_month(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    page = _page(client, cast["farmer"])
    start = date.fromisoformat(page["start_date"])
    end = date.fromisoformat(page["end_date"])
    assert start.day == 1
    assert start.month == end.month and start.year == end.year
    # The range covers today.
    assert start <= TODAY <= end
    # Nothing outside the month is included.
    last_month = start - timedelta(days=1)
    _entry(client, cast["farmer"], farm["id"], amount="700.00", entry_date=last_month.isoformat())
    _entry(client, cast["farmer"], farm["id"], amount="5000.00", entry_date=TODAY.isoformat())
    page = _page(client, cast["farmer"])
    assert page["totals"]["income"] == "5000.00"


def test_explicit_date_range_filters_entries(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    _entry(client, cast["farmer"], farm["id"], amount="100.00", entry_date="2026-01-10")
    _entry(client, cast["farmer"], farm["id"], amount="200.00", entry_date="2026-02-10")
    _entry(client, cast["farmer"], farm["id"], amount="300.00", entry_date="2026-03-10")

    page = _page(client, cast["farmer"], start_date="2026-02-01", end_date="2026-02-28")
    assert page["totals"]["income"] == "200.00"
    assert [i["amount"] for i in page["items"]] == ["200.00"]

    # Inclusive on both ends.
    page = _page(client, cast["farmer"], start_date="2026-01-10", end_date="2026-02-10")
    assert page["totals"]["income"] == "300.00"


def test_end_before_start_rejected(client: TestClient, cast: dict) -> None:
    r = client.get(
        FINANCE, params={"start_date": "2026-03-01", "end_date": "2026-02-01"}, headers=_auth(cast["farmer"])
    )
    assert r.status_code == 422


def test_overview_groups_by_farm(client: TestClient, cast: dict) -> None:
    a = _farm(client, cast["farmer"], name="Farm A")
    b = _farm(client, cast["farmer"], name="Farm B")
    _entry(client, cast["farmer"], a["id"], amount="5000.00")
    _entry(client, cast["farmer"], a["id"], kind="expense", category="labour", amount="2000.00")
    _entry(client, cast["farmer"], b["id"], amount="1000.00")

    body = client.get(f"{FINANCE}/overview", headers=_auth(cast["farmer"])).json()
    rows = {r["farm_name"]: r for r in body["farms"]}
    assert rows["Farm A"]["net"] == "3000.00"
    assert rows["Farm B"]["net"] == "1000.00"
    assert body["totals"]["net"] == "4000.00"


# --- recalculation after an edit -------------------------------------------


def test_edit_recalculates_totals(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    _entry(client, cast["farmer"], farm["id"], amount="5000.00")
    expense = _entry(client, cast["farmer"], farm["id"], kind="expense", category="seeds", amount="2000.00")

    before = _page(client, cast["farmer"], farm_id=farm["id"])["totals"]
    assert (before["income"], before["expense"], before["net"]) == ("5000.00", "2000.00", "3000.00")

    # Raise the expense to 2500 -> net 2500.
    r = client.patch(
        f"{FINANCE}/{expense['id']}",
        json={"entry_date": expense["entry_date"], "kind": "expense", "category": "seeds", "amount": "2500.00"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 200, r.text
    after = _page(client, cast["farmer"], farm_id=farm["id"])["totals"]
    assert (after["income"], after["expense"], after["net"]) == ("5000.00", "2500.00", "2500.00")


def test_edit_switching_kind_moves_money_between_totals(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    e = _entry(client, cast["farmer"], farm["id"], kind="expense", category="seeds", amount="1000.00")

    r = client.patch(
        f"{FINANCE}/{e['id']}",
        json={"entry_date": e["entry_date"], "kind": "income", "category": "crop_sale", "amount": "1000.00"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 200, r.text
    totals = _page(client, cast["farmer"], farm_id=farm["id"])["totals"]
    assert (totals["income"], totals["expense"], totals["net"]) == ("1000.00", "0.00", "1000.00")


def test_edit_cannot_make_amount_invalid(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    e = _entry(client, cast["farmer"], farm["id"], amount="500.00")
    r = client.patch(
        f"{FINANCE}/{e['id']}",
        json={"entry_date": e["entry_date"], "kind": "income", "category": "crop_sale", "amount": "0"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422
    assert _page(client, cast["farmer"], farm_id=farm["id"])["totals"]["income"] == "500.00"


def test_edit_category_must_match_new_kind(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    e = _entry(client, cast["farmer"], farm["id"], kind="expense", category="seeds", amount="100.00")
    # Switch to income but keep the expense category -> rejected.
    r = client.patch(
        f"{FINANCE}/{e['id']}",
        json={"entry_date": e["entry_date"], "kind": "income", "category": "seeds", "amount": "100.00"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


def test_delete_recalculates_totals(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    _entry(client, cast["farmer"], farm["id"], amount="5000.00")
    expense = _entry(client, cast["farmer"], farm["id"], kind="expense", category="labour", amount="2000.00")

    assert client.delete(f"{FINANCE}/{expense['id']}", headers=_auth(cast["farmer"])).status_code == 204
    totals = _page(client, cast["farmer"], farm_id=farm["id"])["totals"]
    assert (totals["income"], totals["expense"], totals["net"]) == ("5000.00", "0.00", "5000.00")


def test_note_is_optional_and_trimmed(client: TestClient, cast: dict) -> None:
    farm = _farm(client, cast["farmer"])
    no_note = _entry(client, cast["farmer"], farm["id"])
    assert no_note["note"] is None
    with_note = _entry(client, cast["farmer"], farm["id"], note="  Urea 2 bags  ")
    assert with_note["note"] == "Urea 2 bags"
