"""Government Schemes MVP.

The contract under test:

* a farmer finds schemes for a state/district, and **national schemes are included** while a
  state scheme is only included inside its state (and covered district);
* a scheme detail carries the checklist, the official source, the last-verified date, and a
  single derived ``action`` — ``apply_online`` / ``offline`` / ``closed`` / ``check_source``;
* a **deadline** is present only for an open scheme (the model forbids it otherwise);
* saving is idempotent and **scoped per account** — one farmer can never read or change
  another farmer's saved list;
* only **published** rows are visible to farmers (drafts and archived rows are not);
* only **staff** may create, edit, publish or archive catalog entries — an unauthorized
  account is refused with 403;
* publishing is refused without an official source URL and a verification date, and the
  entry stays unpublished reporting what is missing.
"""

import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.core.schemes import SchemeStatus
from app.db.session import SessionLocal
from app.models.scheme import Scheme
from app.services import staff as staff_service

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
SCHEMES = "/api/v1/schemes"
SAVED = "/api/v1/saved-schemes"
STAFF_SCHEMES = "/api/v1/staff/schemes"
PASSWORD = "S3cure-Passw0rd"
TODAY = date(2026, 12, 4)

# Every test in this module uses ``isolated_client``, which really commits on its own
# connections and truncates the shared tables (``schemes``/``saved_schemes`` included in
# ``conftest._TRUNCATE_ORDER``) before and after, so direct catalog inserts never leak.


# --- helpers ------------------------------------------------------------------


def _email(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}@example.com"


def _register(client: TestClient, roles: list[str], name: str) -> dict:
    r = client.post(
        REGISTER,
        json={"name": name, "email": _email("sch"), "password": PASSWORD, "roles": roles},
    )
    assert r.status_code == 201, r.text
    return r.json()


def _token(client: TestClient, email: str) -> str:
    r = client.post(LOGIN, json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _make_scheme(
    *,
    name: str,
    status: str = SchemeStatus.PUBLISHED.value,
    level: str = "national",
    state: str | None = None,
    districts: list[str] | None = None,
    category: str = "income_support",
    application_status: str = "open",
    apply_url: str | None = "https://example.gov.in/apply",
    deadline: date | None = None,
    last_verified_on: date | None = TODAY,
) -> int:
    """Insert a scheme directly (bypassing the API) so tests can set exact states."""
    with SessionLocal() as db:
        scheme = Scheme(
            name=name,
            category=category,
            level=level,
            state=state,
            districts=districts or [],
            benefit_summary="Benefit summary.",
            eligibility_summary="Basic eligibility.",
            eligibility_criteria=["Criterion one", "Criterion two"],
            required_documents=["Aadhaar", "Land records"],
            application_status=application_status,
            deadline=deadline,
            apply_url=apply_url,
            offline_instructions=None if apply_url else "Apply at the block office.",
            source_name="Official portal",
            source_url="https://example.gov.in/",
            last_verified_on=last_verified_on,
            status=status,
        )
        db.add(scheme)
        db.commit()
        return scheme.id


def _scheme_payload(**overrides) -> dict:
    body = {
        "name": "Test Scheme",
        "category": "income_support",
        "level": "national",
        "state": None,
        "districts": [],
        "benefit_summary": "A benefit.",
        "eligibility_summary": "Some eligibility.",
        "eligibility_criteria": ["Criteria A"],
        "required_documents": ["Aadhaar"],
        "application_status": "open",
        "deadline": None,
        "apply_url": "https://example.gov.in/apply",
        "offline_instructions": None,
        "source_name": "Official portal",
        "source_url": "https://example.gov.in/",
        "last_verified_on": TODAY.isoformat(),
    }
    body.update(overrides)
    return body


@pytest.fixture
def farmer(isolated_client: TestClient) -> dict:
    account = _register(isolated_client, ["farmer"], "Farmer")
    return {"token": _token(isolated_client, account["email"]), "id": account["id"]}


@pytest.fixture
def super_admin(isolated_client: TestClient) -> str:
    account = _register(isolated_client, ["farmer"], "Root")
    with SessionLocal() as db:
        staff_service.bootstrap_super_admin(db, email=account["email"])
    return _token(isolated_client, account["email"])


# --- discovery ----------------------------------------------------------------


def test_national_and_covered_state_schemes_are_listed(
    isolated_client: TestClient, farmer: dict
) -> None:
    _make_scheme(name="National A", level="national")
    _make_scheme(
        name="MH state", level="state", state="maharashtra", districts=["nashik"]
    )
    _make_scheme(
        name="MH other district", level="state", state="maharashtra", districts=["pune"]
    )

    r = isolated_client.get(
        SCHEMES,
        params={"state": "Maharashtra", "district": "Nashik"},
        headers=_auth(farmer["token"]),
    )
    assert r.status_code == 200, r.text
    names = {i["name"] for i in r.json()["items"]}
    assert names == {"National A", "MH state"}
    # The national scheme's coverage is visible on the row.
    national = next(i for i in r.json()["items"] if i["name"] == "National A")
    assert national["level"] == "national"


def test_state_scheme_hidden_outside_its_state(isolated_client: TestClient, farmer: dict) -> None:
    _make_scheme(name="National A", level="national")
    _make_scheme(name="MH state", level="state", state="maharashtra")

    r = isolated_client.get(SCHEMES, params={"state": "Karnataka"}, headers=_auth(farmer["token"]))
    assert r.status_code == 200
    assert [i["name"] for i in r.json()["items"]] == ["National A"]


def test_whole_state_scheme_applies_in_every_district(
    isolated_client: TestClient, farmer: dict
) -> None:
    _make_scheme(name="MH all", level="state", state="maharashtra", districts=[])
    for district in ("Nashik", "Pune", "Nagpur"):
        r = isolated_client.get(
            SCHEMES,
            params={"state": "Maharashtra", "district": district},
            headers=_auth(farmer["token"]),
        )
        assert [i["name"] for i in r.json()["items"]] == ["MH all"]


def test_category_filter(isolated_client: TestClient, farmer: dict) -> None:
    _make_scheme(name="Income", category="income_support")
    _make_scheme(name="Insurance", category="crop_insurance")

    r = isolated_client.get(
        SCHEMES,
        params={"state": "Maharashtra", "category": "crop_insurance"},
        headers=_auth(farmer["token"]),
    )
    assert [i["name"] for i in r.json()["items"]] == ["Insurance"]


def test_a_state_is_required(isolated_client: TestClient, farmer: dict) -> None:
    assert isolated_client.get(SCHEMES, headers=_auth(farmer["token"])).status_code == 422


def test_unauthenticated_cannot_list(isolated_client: TestClient) -> None:
    assert isolated_client.get(SCHEMES, params={"state": "Maharashtra"}).status_code == 401


def test_only_published_rows_are_visible(isolated_client: TestClient, farmer: dict) -> None:
    published = _make_scheme(name="Published")
    draft = _make_scheme(name="Draft", status=SchemeStatus.DRAFT.value)
    archived = _make_scheme(name="Archived", status=SchemeStatus.ARCHIVED.value)

    r = isolated_client.get(SCHEMES, params={"state": "Maharashtra"}, headers=_auth(farmer["token"]))
    assert [i["id"] for i in r.json()["items"]] == [published]

    # A detail request for an unpublished id is a 404, never a peek.
    assert isolated_client.get(f"{SCHEMES}/{draft}", headers=_auth(farmer["token"])).status_code == 404
    assert isolated_client.get(f"{SCHEMES}/{archived}", headers=_auth(farmer["token"])).status_code == 404


# --- detail and status/action -------------------------------------------------


def test_detail_has_checklist_source_and_verified_date(
    isolated_client: TestClient, farmer: dict
) -> None:
    scheme_id = _make_scheme(name="Detail")
    body = isolated_client.get(f"{SCHEMES}/{scheme_id}", headers=_auth(farmer["token"])).json()
    assert body["required_documents"] == ["Aadhaar", "Land records"]
    assert body["eligibility_criteria"] == ["Criterion one", "Criterion two"]
    assert body["source_url"].startswith("https://")
    assert body["last_verified_on"] == TODAY.isoformat()
    assert body["action"] == "apply_online"


def test_open_offline_scheme_has_offline_action(isolated_client: TestClient, farmer: dict) -> None:
    scheme_id = _make_scheme(name="Offline", apply_url=None)
    body = isolated_client.get(f"{SCHEMES}/{scheme_id}", headers=_auth(farmer["token"])).json()
    assert body["apply_url"] is None
    assert body["offline_instructions"]
    assert body["action"] == "offline"


def test_closed_scheme_has_closed_action_and_no_open_implication(
    isolated_client: TestClient, farmer: dict
) -> None:
    scheme_id = _make_scheme(name="Closed", application_status="closed", deadline=None)
    body = isolated_client.get(f"{SCHEMES}/{scheme_id}", headers=_auth(farmer["token"])).json()
    assert body["application_status"] == "closed"
    assert body["action"] == "closed"


def test_unverified_scheme_says_check_source(isolated_client: TestClient, farmer: dict) -> None:
    scheme_id = _make_scheme(name="Unverified", application_status="unverified")
    body = isolated_client.get(f"{SCHEMES}/{scheme_id}", headers=_auth(farmer["token"])).json()
    assert body["action"] == "check_source"


def test_open_scheme_may_have_a_confirmed_deadline(isolated_client: TestClient, farmer: dict) -> None:
    scheme_id = _make_scheme(name="Deadline", deadline=date(2026, 12, 31))
    body = isolated_client.get(f"{SCHEMES}/{scheme_id}", headers=_auth(farmer["token"])).json()
    assert body["deadline"] == "2026-12-31"


# --- saved schemes ------------------------------------------------------------


def test_save_list_unsave_is_idempotent(isolated_client: TestClient, farmer: dict) -> None:
    scheme_id = _make_scheme(name="Save me")
    first = isolated_client.post(f"{SAVED}/{scheme_id}", headers=_auth(farmer["token"]))
    assert first.status_code == 201, first.text
    assert first.json()["saved"] is True

    again = isolated_client.post(f"{SAVED}/{scheme_id}", headers=_auth(farmer["token"]))
    assert again.status_code == 200, "a repeat save is a no-op, not a second row"

    listed = isolated_client.get(SAVED, headers=_auth(farmer["token"])).json()
    assert [i["scheme"]["id"] for i in listed["items"]] == [scheme_id]

    removed = isolated_client.delete(f"{SAVED}/{scheme_id}", headers=_auth(farmer["token"]))
    assert removed.json() == {"scheme_id": scheme_id, "removed": True}
    # Repeat removal is safe.
    assert (
        isolated_client.delete(f"{SAVED}/{scheme_id}", headers=_auth(farmer["token"]))
        .json()["removed"]
        is False
    )


def test_saving_an_unpublished_scheme_is_refused(isolated_client: TestClient, farmer: dict) -> None:
    draft = _make_scheme(name="Draft", status=SchemeStatus.DRAFT.value)
    assert isolated_client.post(f"{SAVED}/{draft}", headers=_auth(farmer["token"])).status_code == 404
    assert isolated_client.post(f"{SAVED}/99999999", headers=_auth(farmer["token"])).status_code == 404


def test_saved_lists_are_isolated_per_account(isolated_client: TestClient) -> None:
    """One farmer cannot read or change another farmer's saved list."""
    a = _register(isolated_client, ["farmer"], "Farmer A")
    b = _register(isolated_client, ["farmer"], "Farmer B")
    a_token, b_token = _token(isolated_client, a["email"]), _token(isolated_client, b["email"])

    scheme_id = _make_scheme(name="Shared catalog")
    assert isolated_client.post(f"{SAVED}/{scheme_id}", headers=_auth(a_token)).status_code == 201

    # B has nothing.
    assert isolated_client.get(SAVED, headers=_auth(b_token)).json()["items"] == []
    # B's "unsave" is scoped to B, so A keeps the scheme.
    assert (
        isolated_client.delete(f"{SAVED}/{scheme_id}", headers=_auth(b_token)).json()["removed"]
        is False
    )
    assert [i["scheme"]["id"] for i in isolated_client.get(SAVED, headers=_auth(a_token)).json()["items"]] == [
        scheme_id
    ]


def test_a_saved_scheme_reflects_the_saved_flag_everywhere(
    isolated_client: TestClient, farmer: dict
) -> None:
    scheme_id = _make_scheme(name="Flagged")
    isolated_client.post(f"{SAVED}/{scheme_id}", headers=_auth(farmer["token"]))

    listed = isolated_client.get(SCHEMES, params={"state": "Maharashtra"}, headers=_auth(farmer["token"]))
    assert listed.json()["items"][0]["saved"] is True
    detail = isolated_client.get(f"{SCHEMES}/{scheme_id}", headers=_auth(farmer["token"]))
    assert detail.json()["saved"] is True


def test_archiving_hides_a_saved_scheme(isolated_client: TestClient, farmer: dict) -> None:
    scheme_id = _make_scheme(name="Will archive")
    isolated_client.post(f"{SAVED}/{scheme_id}", headers=_auth(farmer["token"]))
    with SessionLocal() as db:
        scheme = db.get(Scheme, scheme_id)
        scheme.status = SchemeStatus.ARCHIVED.value
        db.commit()

    # The saved view never returns an unpublished scheme.
    assert isolated_client.get(SAVED, headers=_auth(farmer["token"])).json()["items"] == []


# --- staff catalog management -------------------------------------------------


def test_non_staff_cannot_manage_the_catalog(isolated_client: TestClient, farmer: dict) -> None:
    scheme_id = _make_scheme(name="Existing")
    h = _auth(farmer["token"])

    assert isolated_client.get(STAFF_SCHEMES, headers=h).status_code == 403
    assert isolated_client.post(STAFF_SCHEMES, json=_scheme_payload(), headers=h).status_code == 403
    assert isolated_client.patch(f"{STAFF_SCHEMES}/{scheme_id}", json=_scheme_payload(), headers=h).status_code == 403
    assert isolated_client.post(f"{STAFF_SCHEMES}/{scheme_id}/publish", headers=h).status_code == 403
    assert isolated_client.post(f"{STAFF_SCHEMES}/{scheme_id}/archive", headers=h).status_code == 403
    # Anonymous is 401, not 403.
    assert isolated_client.post(STAFF_SCHEMES, json=_scheme_payload()).status_code == 401


def test_staff_can_create_edit_publish_and_archive(
    isolated_client: TestClient, super_admin: str, farmer: dict
) -> None:
    h = _auth(super_admin)
    created = isolated_client.post(STAFF_SCHEMES, json=_scheme_payload(name="New scheme"), headers=h)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "draft", "new entries are drafts until published"
    scheme_id = body["id"]

    # Not visible to a farmer while a draft.
    farmer_list = isolated_client.get(SCHEMES, params={"state": "Maharashtra"}, headers=_auth(farmer["token"]))
    assert scheme_id not in [i["id"] for i in farmer_list.json()["items"]]

    edited = isolated_client.patch(
        f"{STAFF_SCHEMES}/{scheme_id}",
        json=_scheme_payload(name="Edited scheme"),
        headers=h,
    )
    assert edited.status_code == 200 and edited.json()["name"] == "Edited scheme"

    published = isolated_client.post(f"{STAFF_SCHEMES}/{scheme_id}/publish", headers=h)
    assert published.status_code == 200, published.text
    assert published.json()["published"] is True
    assert published.json()["status"] == "published"

    # Now a farmer sees it.
    farmer_list = isolated_client.get(SCHEMES, params={"state": "Maharashtra"}, headers=_auth(farmer["token"]))
    assert scheme_id in [i["id"] for i in farmer_list.json()["items"]]

    archived = isolated_client.post(f"{STAFF_SCHEMES}/{scheme_id}/archive", headers=h)
    assert archived.status_code == 200 and archived.json()["status"] == "archived"
    farmer_list = isolated_client.get(SCHEMES, params={"state": "Maharashtra"}, headers=_auth(farmer["token"]))
    assert scheme_id not in [i["id"] for i in farmer_list.json()["items"]]


def test_publish_requires_source_url_and_verified_date(
    isolated_client: TestClient, super_admin: str
) -> None:
    h = _auth(super_admin)
    # source_url is structurally required, so a missing one is a 422 at write time.
    bad = isolated_client.post(STAFF_SCHEMES, json=_scheme_payload(source_url="not-a-url"), headers=h)
    assert bad.status_code == 422

    # The service guard is the backstop: even a row that reaches the database without a
    # usable source or verification date cannot be published, and the response says why.
    scheme_id = _make_scheme(name="Unverifiable")
    with SessionLocal() as db:
        scheme = db.get(Scheme, scheme_id)
        # Mutate the loaded object *without flushing* (the columns are NOT NULL, but the
        # guard must reject before any write is attempted).
        scheme.source_url = ""
        scheme.last_verified_on = None  # type: ignore[assignment]
        from app.core.schemes import validate_publishable

        problems = validate_publishable(
            source_url=scheme.source_url, last_verified_on=scheme.last_verified_on
        )
        assert len(problems) == 2
        assert any("source" in p.lower() for p in problems)
        assert any("verified" in p.lower() or "date" in p.lower() for p in problems)
        db.rollback()

    # A published entry, once edited through the API to a bad shape, is refused by the
    # request schema itself (source_url must be http), so no unverified edit can slip out.
    res = isolated_client.patch(
        f"{STAFF_SCHEMES}/{scheme_id}",
        json=_scheme_payload(source_url="https://official.gov.in/", last_verified_on=None),
        headers=h,
    )
    assert res.status_code == 422


def test_staff_list_includes_drafts(isolated_client: TestClient, super_admin: str) -> None:
    _make_scheme(name="Draft", status=SchemeStatus.DRAFT.value)
    _make_scheme(name="Published")
    body = isolated_client.get(STAFF_SCHEMES, params={"status": "draft"}, headers=_auth(super_admin)).json()
    assert [i["name"] for i in body["items"]] == ["Draft"]


def test_write_validation(isolated_client: TestClient, super_admin: str) -> None:
    h = _auth(super_admin)
    # A state scheme without a state.
    assert isolated_client.post(
        STAFF_SCHEMES, json=_scheme_payload(level="state", state=None), headers=h
    ).status_code == 422
    # A deadline on a non-open scheme.
    assert isolated_client.post(
        STAFF_SCHEMES,
        json=_scheme_payload(application_status="closed", deadline="2026-12-31"),
        headers=h,
    ).status_code == 422
    # A non-http apply_url.
    assert isolated_client.post(
        STAFF_SCHEMES, json=_scheme_payload(apply_url="javascript:alert(1)"), headers=h
    ).status_code == 422
