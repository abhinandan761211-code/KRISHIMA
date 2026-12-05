"""Staff roles (Admin / Super Admin) and the staff audit log.

Covers the contract that matters for an internal privilege:

* staff roles are stored apart from the eight public account roles;
* public registration cannot choose a staff role;
* the bootstrap CLI promotes an existing account, once;
* a Super Admin grants and revokes Admin, audited in the same transaction;
* a repeated identical request writes no second audit event;
* **revocation applies to an already-issued JWT**, because permissions are resolved from
  the database on each request rather than read from the token.
"""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.core.staff import StaffRole
from app.db.session import SessionLocal
from app.models.staff import StaffRoleAudit, UserStaffRole
from app.models.user import User
from app.services import staff as service

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
STAFF_ME = "/api/v1/staff/me"
AUDIT = "/api/v1/staff/audit"
PASSWORD = "S3cure-Passw0rd"


def _email(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}@example.com"


def _register(client: TestClient, roles: list[str], name: str = "User") -> dict:
    payload = {
        "name": name,
        "email": _email("staff"),
        "password": PASSWORD,
        "roles": roles,
    }
    r = client.post(REGISTER, json=payload)
    assert r.status_code == 201, r.text
    return r.json()


def _token(client: TestClient, email: str) -> str:
    r = client.post(LOGIN, json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _make_super_admin(client: TestClient, email: str) -> None:
    """Promote through the same service call the CLI uses."""
    with SessionLocal() as db:
        service.bootstrap_super_admin(db, email=email)


def _audit_events(target_user_id: int) -> list[StaffRoleAudit]:
    with SessionLocal() as db:
        return list(
            db.scalars(
                select(StaffRoleAudit)
                .where(StaffRoleAudit.target_user_id == target_user_id)
                .order_by(StaffRoleAudit.id)
            ).all()
        )


def _staff_rows(user_id: int) -> list[str]:
    with SessionLocal() as db:
        return [
            r
            for r in db.scalars(
                select(UserStaffRole.role).where(UserStaffRole.user_id == user_id)
            ).all()
        ]


# --- public registration cannot mint staff ------------------------------------


@pytest.mark.parametrize("role", ["admin", "super_admin"])
def test_registration_rejects_staff_roles(isolated_client: TestClient, role: str) -> None:
    client = isolated_client
    email = _email("escalate")
    r = client.post(
        REGISTER,
        json={"name": "Escalate", "email": email, "password": PASSWORD, "roles": [role]},
    )
    assert r.status_code == 422, r.text
    # Nothing was created, so there is no account to log in to.
    assert client.post(LOGIN, json={"email": email, "password": PASSWORD}).status_code == 401


def test_registration_accepts_only_the_eight_public_roles(isolated_client: TestClient) -> None:
    client = isolated_client
    body = _register(client, ["farmer", "buyer", "retailer", "transporter"])
    assert set(body["roles"]) == {"farmer", "buyer", "retailer", "transporter"}
    # A public account has no staff access at all.
    token = _token(client, body["email"])
    assert client.get(STAFF_ME, headers=_auth(token)).status_code == 403


def test_staff_roles_are_stored_apart_from_account_roles(isolated_client: TestClient) -> None:
    client = isolated_client
    user = _register(client, ["farmer"])
    _make_super_admin(client, user["email"])

    with SessionLocal() as db:
        row = db.get(User, user["id"])
        # The public role table is untouched: no staff role leaked into it.
        assert {r.role for r in row.roles} == {"farmer"}


# --- bootstrap ----------------------------------------------------------------


def test_bootstrap_promotes_an_existing_account(isolated_client: TestClient) -> None:
    client = isolated_client
    user = _register(client, ["farmer"], "Owner")
    _make_super_admin(client, user["email"])

    token = _token(client, user["email"])
    me = client.get(STAFF_ME, headers=_auth(token))
    assert me.status_code == 200, me.text
    assert me.json() == {
        "user_id": user["id"],
        "roles": [StaffRole.SUPER_ADMIN.value],
        "is_staff": True,
        "is_super_admin": True,
        # A Super Admin holds both permissions implicitly.
        "permissions": ["moderation", "support"],
    }
    assert _staff_rows(user["id"]) == [StaffRole.SUPER_ADMIN.value]

    events = _audit_events(user["id"])
    assert len(events) == 1
    assert events[0].action == "bootstrap"
    assert events[0].role == StaffRole.SUPER_ADMIN.value
    assert events[0].actor_source == "cli"


def test_bootstrap_refuses_an_unknown_account(isolated_client: TestClient) -> None:
    client = isolated_client
    with SessionLocal() as db:
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc:
            service.bootstrap_super_admin(db, email="nobody-here@example.com")
    assert exc.value.status_code == 404


def test_bootstrap_refuses_a_second_super_admin(isolated_client: TestClient) -> None:
    client = isolated_client
    first = _register(client, ["farmer"], "First")
    second = _register(client, ["farmer"], "Second")
    _make_super_admin(client, first["email"])

    from fastapi import HTTPException

    with SessionLocal() as db:
        with pytest.raises(HTTPException) as exc:
            service.bootstrap_super_admin(db, email=second["email"])
    assert exc.value.status_code == 409
    assert _staff_rows(second["id"]) == []


def test_bootstrap_cli_runs_against_the_database(isolated_client: TestClient, capsys) -> None:
    client = isolated_client
    """The real entry point: ``python -m app.cli bootstrap-super-admin --email``."""
    from app.cli import main

    user = _register(client, ["farmer"], "Cli Owner")
    assert main(["bootstrap-super-admin", "--email", user["email"]]) == 0
    assert "Super Admin" in capsys.readouterr().out
    assert StaffRole.SUPER_ADMIN.value in _staff_rows(user["id"])

    # A second run is refused rather than silently adding another.
    other = _register(client, ["farmer"], "Other")
    assert main(["bootstrap-super-admin", "--email", other["email"]]) == 1
    assert "error:" in capsys.readouterr().err
    assert _staff_rows(other["id"]) == []


# --- unauthorized access ------------------------------------------------------


def test_grant_requires_super_admin(isolated_client: TestClient) -> None:
    client = isolated_client
    target = _register(client, ["farmer"], "Target")
    plain = _register(client, ["buyer"], "Plain")
    token = _token(client, plain["email"])

    r = client.post(f"/api/v1/staff/admins/{target['id']}", headers=_auth(token))
    assert r.status_code == 403
    assert _staff_rows(target["id"]) == []


def test_anonymous_and_garbage_tokens_are_rejected(isolated_client: TestClient) -> None:
    client = isolated_client
    target = _register(client, ["farmer"], "Target")
    assert client.post(f"/api/v1/staff/admins/{target['id']}").status_code == 401
    assert (
        client.post(
            f"/api/v1/staff/admins/{target['id']}", headers=_auth("not-a-real-token")
        ).status_code
        == 401
    )
    assert client.get(AUDIT).status_code == 401


def test_admin_can_read_own_staff_roles_but_not_the_audit_log(isolated_client: TestClient) -> None:
    client = isolated_client
    sa = _register(client, ["farmer"], "Root")
    _make_super_admin(client, sa["email"])
    sa_token = _token(client, sa["email"])

    admin = _register(client, ["retailer"], "Admin")
    assert (
        client.post(f"/api/v1/staff/admins/{admin['id']}", headers=_auth(sa_token)).status_code
        == 200
    )
    admin_token = _token(client, admin["email"])

    me = client.get(STAFF_ME, headers=_auth(admin_token))
    assert me.status_code == 200
    assert me.json()["roles"] == [StaffRole.ADMIN.value]
    assert me.json()["is_super_admin"] is False

    # The audit log is Super Admin only, and an Admin cannot grant admins either.
    assert client.get(AUDIT, headers=_auth(admin_token)).status_code == 403
    assert (
        client.post(f"/api/v1/staff/admins/{sa['id']}", headers=_auth(admin_token)).status_code
        == 403
    )


def test_grant_unknown_user_is_404(isolated_client: TestClient) -> None:
    client = isolated_client
    sa = _register(client, ["farmer"], "Root")
    _make_super_admin(client, sa["email"])
    token = _token(client, sa["email"])
    assert client.post("/api/v1/staff/admins/99999999", headers=_auth(token)).status_code == 404


def test_super_admin_role_cannot_be_granted_over_the_api(isolated_client: TestClient) -> None:
    client = isolated_client
    """There is no route that mints a second Super Admin."""
    sa = _register(client, ["farmer"], "Root")
    _make_super_admin(client, sa["email"])
    token = _token(client, sa["email"])
    other = _register(client, ["farmer"], "Other")

    with SessionLocal() as db:
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc:
            service.grant_role(
                db, actor=None, target_user_id=other["id"], role=StaffRole.SUPER_ADMIN
            )
    # Refused by the service itself, not merely by the absence of a route.
    assert exc.value.status_code == 422
    assert _staff_rows(other["id"]) == []
    # And no API surface exposes it: only the /admins route exists.
    r = client.post(f"/api/v1/staff/super-admins/{other['id']}", headers=_auth(token))
    assert r.status_code == 404


# --- grant / revoke and the audit log ----------------------------------------


def test_grant_and_revoke_write_one_audit_event_each(isolated_client: TestClient) -> None:
    client = isolated_client
    sa = _register(client, ["farmer"], "Root")
    _make_super_admin(client, sa["email"])
    sa_token = _token(client, sa["email"])
    target = _register(client, ["worker"], "Target")

    granted = client.post(f"/api/v1/staff/admins/{target['id']}", headers=_auth(sa_token))
    assert granted.status_code == 200, granted.text
    assert granted.json() == {
        "user_id": target["id"],
        "role": "admin",
        "action": "grant",
        "changed": True,
    }
    assert _staff_rows(target["id"]) == [StaffRole.ADMIN.value]

    revoked = client.delete(f"/api/v1/staff/admins/{target['id']}", headers=_auth(sa_token))
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["changed"] is True
    assert _staff_rows(target["id"]) == []

    events = _audit_events(target["id"])
    assert [(e.action, e.role, e.action_seq) for e in events] == [
        ("grant", "admin", 1),
        ("revoke", "admin", 1),
    ]
    # Actor, target and timestamp are all recorded.
    for e in events:
        assert e.actor_id == sa["id"]
        assert e.created_at is not None
        assert e.actor_source == "api"


def test_repeated_identical_requests_create_one_audit_event(isolated_client: TestClient) -> None:
    client = isolated_client
    sa = _register(client, ["farmer"], "Root")
    _make_super_admin(client, sa["email"])
    sa_token = _token(client, sa["email"])
    target = _register(client, ["worker"], "Target")

    results = [
        client.post(f"/api/v1/staff/admins/{target['id']}", headers=_auth(sa_token))
        for _ in range(3)
    ]
    assert [r.status_code for r in results] == [200, 200, 200]
    assert [r.json()["changed"] for r in results] == [True, False, False]
    grant_events = [e for e in _audit_events(target["id"]) if e.action == "grant"]
    assert len(grant_events) == 1

    for _ in range(3):
        assert (
            client.delete(
                f"/api/v1/staff/admins/{target['id']}", headers=_auth(sa_token)
            ).status_code
            == 200
        )
    revoke_events = [e for e in _audit_events(target["id"]) if e.action == "revoke"]
    assert len(revoke_events) == 1


def test_regrant_after_revoke_gets_a_new_sequence(isolated_client: TestClient) -> None:
    client = isolated_client
    """grant → revoke → grant is two grants, so the second is seq 2, not a silent no-op."""
    sa = _register(client, ["farmer"], "Root")
    _make_super_admin(client, sa["email"])
    sa_token = _token(client, sa["email"])
    target = _register(client, ["worker"], "Target")

    client.post(f"/api/v1/staff/admins/{target['id']}", headers=_auth(sa_token))
    client.delete(f"/api/v1/staff/admins/{target['id']}", headers=_auth(sa_token))
    again = client.post(f"/api/v1/staff/admins/{target['id']}", headers=_auth(sa_token))

    assert again.json()["changed"] is True
    grants = [(e.action, e.action_seq) for e in _audit_events(target["id"]) if e.action == "grant"]
    assert grants == [("grant", 1), ("grant", 2)]


def test_role_change_and_audit_share_one_transaction(isolated_client: TestClient) -> None:
    client = isolated_client
    """If the audit insert fails, the role change is rolled back with it."""
    sa = _register(client, ["farmer"], "Root")
    _make_super_admin(client, sa["email"])
    target = _register(client, ["worker"], "Target")

    original = service._record

    def boom(*args, **kwargs):  # noqa: ANN001
        raise RuntimeError("audit unavailable")

    service._record = boom  # type: ignore[assignment]
    try:
        with SessionLocal() as db:
            actor = db.get(User, sa["id"])
            with pytest.raises(RuntimeError):
                service.grant_role(
                    db, actor=actor, target_user_id=target["id"], role=StaffRole.ADMIN
                )
    finally:
        service._record = original  # type: ignore[assignment]

    assert _staff_rows(target["id"]) == []
    assert _audit_events(target["id"]) == []


def test_audit_log_is_super_admin_only_and_newest_first(isolated_client: TestClient) -> None:
    client = isolated_client
    sa = _register(client, ["farmer"], "Root")
    _make_super_admin(client, sa["email"])
    sa_token = _token(client, sa["email"])
    target = _register(client, ["worker"], "Target")
    client.post(f"/api/v1/staff/admins/{target['id']}", headers=_auth(sa_token))

    r = client.get(AUDIT, headers=_auth(sa_token), params={"limit": 50})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] >= 2
    newest = body["items"][0]
    assert newest["role"] == "admin" and newest["action"] == "grant"
    assert newest["target_user_id"] == target["id"]
    assert newest["target_name"] == "Target"
    assert newest["actor_id"] == sa["id"]
    assert newest["actor_name"] == "Root"
    assert newest["created_at"]


def test_audit_log_pagination(isolated_client: TestClient) -> None:
    client = isolated_client
    sa = _register(client, ["farmer"], "Root")
    _make_super_admin(client, sa["email"])
    sa_token = _token(client, sa["email"])

    page = client.get(AUDIT, headers=_auth(sa_token), params={"limit": 1, "offset": 0})
    assert page.status_code == 200
    assert len(page.json()["items"]) == 1
    assert page.json()["total"] >= 1

    assert client.get(AUDIT, headers=_auth(sa_token), params={"limit": 0}).status_code == 422


# --- revocation with an existing token ---------------------------------------


def test_revocation_applies_to_an_existing_jwt(isolated_client: TestClient) -> None:
    client = isolated_client
    """The core requirement: no re-login, no new token — the next request is refused."""
    sa = _register(client, ["farmer"], "Root")
    _make_super_admin(client, sa["email"])
    sa_token = _token(client, sa["email"])

    admin = _register(client, ["retailer"], "Admin")
    client.post(f"/api/v1/staff/admins/{admin['id']}", headers=_auth(sa_token))

    # Token issued BEFORE the revoke, and never reissued afterwards.
    admin_token = _token(client, admin["email"])
    assert client.get(STAFF_ME, headers=_auth(admin_token)).status_code == 200

    assert (
        client.delete(f"/api/v1/staff/admins/{admin['id']}", headers=_auth(sa_token)).status_code
        == 200
    )

    # Same token, same value: still valid as a credential, no longer staff.
    assert client.get(STAFF_ME, headers=_auth(admin_token)).status_code == 403
    assert client.get(AUDIT, headers=_auth(admin_token)).status_code == 403

    # And the account itself still works — only staff access was taken away.
    assert client.get("/api/v1/users/me", headers=_auth(admin_token)).status_code == 200


def test_revoked_super_admin_loses_access_immediately(isolated_client: TestClient) -> None:
    client = isolated_client
    """Even the top role is read live: a revoked Super Admin cannot keep acting."""
    sa = _register(client, ["farmer"], "Root")
    _make_super_admin(client, sa["email"])
    sa_token = _token(client, sa["email"])
    target = _register(client, ["worker"], "Target")

    # Revoke the Super Admin's own role directly (no API path exists for this, by design).
    with SessionLocal() as db:
        row = db.scalars(
            select(UserStaffRole).where(
                UserStaffRole.user_id == sa["id"],
                UserStaffRole.role == StaffRole.SUPER_ADMIN.value,
            )
        ).first()
        db.delete(row)
        db.commit()

    assert client.get(AUDIT, headers=_auth(sa_token)).status_code == 403
    assert (
        client.post(f"/api/v1/staff/admins/{target['id']}", headers=_auth(sa_token)).status_code
        == 403
    )
    assert _staff_rows(target["id"]) == []
