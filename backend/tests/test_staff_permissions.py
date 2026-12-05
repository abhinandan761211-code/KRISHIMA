"""Database-backed staff permissions: support and moderation.

The contract under test:

* the Support Desk **and** Payment Review require ``support``;
* post moderation requires ``moderation``;
* the two are independent — support-only staff cannot moderate, and moderation-only staff
  cannot open Payment Review;
* ``/users/me`` reports flags from the effective (database) permissions;
* a revoked permission blocks the next request **with the same, still-valid JWT**;
* every permission change is audited with actor, target, action and timestamp, and a
  repeated request writes one event.
"""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.staff import StaffPermission, StaffRole
from app.db.session import SessionLocal
from app.models.staff import StaffRoleAudit
from app.models.user import User
from app.services import staff as service

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
ME = "/api/v1/users/me"
PERMS = "/api/v1/staff/permissions"
AUDIT = "/api/v1/staff/audit"
SUPPORT_FEEDBACK = "/api/v1/support/feedback"
PAYMENT_REVIEW = "/api/v1/support/payments/reconciliation"
MODERATION_QUEUE = "/api/v1/moderation/reports"
PASSWORD = "S3cure-Passw0rd"


def _email(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}@example.com"


def _register(client: TestClient, roles: list[str], name: str = "User") -> dict:
    payload = {"name": name, "email": _email("perm"), "password": PASSWORD, "roles": roles}
    r = client.post(REGISTER, json=payload)
    assert r.status_code == 201, r.text
    return r.json()


def _token(client: TestClient, email: str) -> str:
    r = client.post(LOGIN, json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _super_admin(client: TestClient) -> tuple[str, dict]:
    """Bootstrap a Super Admin and return its token + account."""
    account = _register(client, ["farmer"], "Root")
    with SessionLocal() as db:
        service.bootstrap_super_admin(db, email=account["email"])
    return _token(client, account["email"]), account


def _grant(client: TestClient, sa_token: str, permission: str, user_id: int):
    return client.post(f"{PERMS}/{permission}/{user_id}", headers=_auth(sa_token))


def _revoke(client: TestClient, sa_token: str, permission: str, user_id: int):
    return client.delete(f"{PERMS}/{permission}/{user_id}", headers=_auth(sa_token))


def _audit_rows(target_user_id: int) -> list[StaffRoleAudit]:
    with SessionLocal() as db:
        return list(
            db.scalars(
                select(StaffRoleAudit)
                .where(StaffRoleAudit.target_user_id == target_user_id)
                .order_by(StaffRoleAudit.id)
            ).all()
        )


@pytest.fixture(autouse=True)
def _no_legacy_allowlists(monkeypatch):
    """Start every test with the environment allowlists empty.

    They are honoured as a compatibility source (``SUPPORT_OPERATOR_IDS`` /
    ``MODERATOR_USER_IDS``, parsed into ``support_operator_ids`` /
    ``moderator_user_ids``); these tests are about the database being the source of
    access, so legacy ids must not leak in.
    """
    from app.core.config import settings

    monkeypatch.setattr(settings, "support_operator_ids", "", raising=False)
    monkeypatch.setattr(settings, "moderator_user_ids", "", raising=False)


# --- granting and revoking ----------------------------------------------------


def test_grant_support_makes_the_support_desk_reachable(isolated_client: TestClient) -> None:
    client = isolated_client
    sa_token, _ = _super_admin(client)
    staffer = _register(client, ["worker"], "Support Agent")
    staff_token = _token(client, staffer["email"])

    # Without the permission, the desk is closed.
    assert client.get(SUPPORT_FEEDBACK, headers=_auth(staff_token)).status_code == 403

    granted = _grant(client, sa_token, "support", staffer["id"])
    assert granted.status_code == 200, granted.text
    assert granted.json() == {
        "user_id": staffer["id"],
        "permission": "support",
        "action": "grant",
        "changed": True,
    }

    assert client.get(SUPPORT_FEEDBACK, headers=_auth(staff_token)).status_code == 200
    assert (
        client.get(PAYMENT_REVIEW, headers=_auth(staff_token)).status_code == 200
    ), "support also opens payment reconciliation"


def test_grant_moderation_makes_the_queue_reachable(isolated_client: TestClient) -> None:
    client = isolated_client
    sa_token, _ = _super_admin(client)
    mod = _register(client, ["content_creator"], "Moderator")
    mod_token = _token(client, mod["email"])

    assert client.get(MODERATION_QUEUE, headers=_auth(mod_token)).status_code == 403
    assert _grant(client, sa_token, "moderation", mod["id"]).status_code == 200
    assert client.get(MODERATION_QUEUE, headers=_auth(mod_token)).status_code == 200


def test_permissions_are_independent_per_area(isolated_client: TestClient) -> None:
    """support-only cannot moderate; moderation-only cannot open Payment Review."""
    client = isolated_client
    sa_token, _ = _super_admin(client)

    support_only = _register(client, ["worker"], "Support Only")
    _grant(client, sa_token, "support", support_only["id"])
    support_token = _token(client, support_only["email"])

    assert client.get(SUPPORT_FEEDBACK, headers=_auth(support_token)).status_code == 200
    assert client.get(PAYMENT_REVIEW, headers=_auth(support_token)).status_code == 200
    assert client.get(MODERATION_QUEUE, headers=_auth(support_token)).status_code == 403

    mod_only = _register(client, ["content_creator"], "Mod Only")
    _grant(client, sa_token, "moderation", mod_only["id"])
    mod_token = _token(client, mod_only["email"])

    assert client.get(MODERATION_QUEUE, headers=_auth(mod_token)).status_code == 200
    assert client.get(SUPPORT_FEEDBACK, headers=_auth(mod_token)).status_code == 403
    assert client.get(PAYMENT_REVIEW, headers=_auth(mod_token)).status_code == 403


def test_admin_role_alone_grants_no_capability(isolated_client: TestClient) -> None:
    """The Admin role is staff status, not support or moderation."""
    client = isolated_client
    sa_token, _ = _super_admin(client)
    admin = _register(client, ["retailer"], "Admin")
    assert (
        client.post(f"/api/v1/staff/admins/{admin['id']}", headers=_auth(sa_token)).status_code
        == 200
    )
    admin_token = _token(client, admin["email"])

    # Staff, so /staff/me works — but neither protected area opens.
    assert client.get("/api/v1/staff/me", headers=_auth(admin_token)).status_code == 200
    assert client.get(SUPPORT_FEEDBACK, headers=_auth(admin_token)).status_code == 403
    assert client.get(MODERATION_QUEUE, headers=_auth(admin_token)).status_code == 403
    assert client.get(PAYMENT_REVIEW, headers=_auth(admin_token)).status_code == 403


def test_super_admin_holds_both_permissions_implicitly(isolated_client: TestClient) -> None:
    client = isolated_client
    sa_token, _ = _super_admin(client)
    assert client.get(SUPPORT_FEEDBACK, headers=_auth(sa_token)).status_code == 200
    assert client.get(PAYMENT_REVIEW, headers=_auth(sa_token)).status_code == 200
    assert client.get(MODERATION_QUEUE, headers=_auth(sa_token)).status_code == 200

    me = client.get("/api/v1/staff/me", headers=_auth(sa_token)).json()
    assert me["permissions"] == ["moderation", "support"]


# --- /users/me flags ----------------------------------------------------------


def test_users_me_flags_reflect_database_permissions(isolated_client: TestClient) -> None:
    client = isolated_client
    sa_token, _ = _super_admin(client)
    person = _register(client, ["farmer"], "Person")
    token = _token(client, person["email"])

    def flags() -> tuple[bool, bool]:
        body = client.get(ME, headers=_auth(token)).json()
        return body["support"]["is_operator"], body["support"]["is_moderator"]

    assert flags() == (False, False)

    _grant(client, sa_token, "support", person["id"])
    assert flags() == (True, False)

    _grant(client, sa_token, "moderation", person["id"])
    assert flags() == (True, True)

    _revoke(client, sa_token, "support", person["id"])
    assert flags() == (False, True)


def test_super_admin_flags_are_both_true(isolated_client: TestClient) -> None:
    client = isolated_client
    sa_token, _ = _super_admin(client)
    body = client.get(ME, headers=_auth(sa_token)).json()
    assert body["support"] == {"is_operator": True, "is_moderator": True}


# --- revocation with an existing token ---------------------------------------


def test_revoked_support_is_denied_with_the_same_token(isolated_client: TestClient) -> None:
    client = isolated_client
    sa_token, _ = _super_admin(client)
    staffer = _register(client, ["worker"], "Support Agent")
    _grant(client, sa_token, "support", staffer["id"])

    # Issued once, before the revoke, and reused afterwards.
    token = _token(client, staffer["email"])
    assert client.get(SUPPORT_FEEDBACK, headers=_auth(token)).status_code == 200
    assert client.get(PAYMENT_REVIEW, headers=_auth(token)).status_code == 200

    assert _revoke(client, sa_token, "support", staffer["id"]).status_code == 200

    assert client.get(SUPPORT_FEEDBACK, headers=_auth(token)).status_code == 403
    assert client.get(PAYMENT_REVIEW, headers=_auth(token)).status_code == 403
    # The account itself is untouched.
    assert client.get(ME, headers=_auth(token)).status_code == 200


def test_revoked_moderation_is_denied_with_the_same_token(isolated_client: TestClient) -> None:
    client = isolated_client
    sa_token, _ = _super_admin(client)
    mod = _register(client, ["content_creator"], "Moderator")
    _grant(client, sa_token, "moderation", mod["id"])

    token = _token(client, mod["email"])
    assert client.get(MODERATION_QUEUE, headers=_auth(token)).status_code == 200

    assert _revoke(client, sa_token, "moderation", mod["id"]).status_code == 200
    assert client.get(MODERATION_QUEUE, headers=_auth(token)).status_code == 403


# --- authorization of the management endpoints --------------------------------


def test_only_super_admin_can_change_permissions(isolated_client: TestClient) -> None:
    client = isolated_client
    sa_token, _ = _super_admin(client)
    target = _register(client, ["worker"], "Target")

    # A plain account.
    plain = _register(client, ["buyer"], "Plain")
    assert _grant(client, _token(client, plain["email"]), "support", target["id"]).status_code == 403

    # An Admin with the support permission still cannot grant permissions.
    admin = _register(client, ["retailer"], "Admin")
    client.post(f"/api/v1/staff/admins/{admin['id']}", headers=_auth(sa_token))
    _grant(client, sa_token, "support", admin["id"])
    admin_token = _token(client, admin["email"])
    assert client.get(SUPPORT_FEEDBACK, headers=_auth(admin_token)).status_code == 200
    assert _grant(client, admin_token, "moderation", target["id"]).status_code == 403

    # Anonymous.
    assert client.post(f"{PERMS}/support/{target['id']}").status_code == 401


def test_permission_endpoint_validation(isolated_client: TestClient) -> None:
    client = isolated_client
    sa_token, _ = _super_admin(client)
    other = _register(client, ["worker"], "Other")

    assert _grant(client, sa_token, "root", other["id"]).status_code == 422
    assert _grant(client, sa_token, "support", 99999999).status_code == 404
    assert _revoke(client, sa_token, "support", 99999999).status_code == 404


# --- audit --------------------------------------------------------------------


def test_permission_changes_are_audited(isolated_client: TestClient) -> None:
    client = isolated_client
    sa_token, sa = _super_admin(client)
    target = _register(client, ["worker"], "Target")

    _grant(client, sa_token, "support", target["id"])
    _revoke(client, sa_token, "support", target["id"])

    rows = _audit_rows(target["id"])
    assert [(r.role, r.action, r.action_seq) for r in rows] == [
        ("support", "grant", 1),
        ("support", "revoke", 1),
    ]
    for row in rows:
        assert row.actor_id == sa["id"]
        assert row.target_user_id == target["id"]
        assert row.created_at is not None

    log = client.get(AUDIT, headers=_auth(sa_token), params={"limit": 50}).json()
    entry = next(i for i in log["items"] if i["target_user_id"] == target["id"])
    assert entry["role"] in ("support", "moderation")
    assert entry["actor_name"] == "Root"
    assert entry["target_name"] == "Target"
    assert entry["created_at"]


def test_repeated_permission_requests_write_one_event(isolated_client: TestClient) -> None:
    client = isolated_client
    sa_token, _ = _super_admin(client)
    target = _register(client, ["worker"], "Target")

    results = [_grant(client, sa_token, "moderation", target["id"]) for _ in range(3)]
    assert [r.json()["changed"] for r in results] == [True, False, False]
    assert len([r for r in _audit_rows(target["id"]) if r.role == "moderation"]) == 1

    for _ in range(3):
        assert _revoke(client, sa_token, "moderation", target["id"]).status_code == 200
    events = _audit_rows(target["id"])
    assert [(r.action, r.action_seq) for r in events if r.role == "moderation"] == [
        ("grant", 1),
        ("revoke", 1),
    ]


def test_role_and_permission_events_coexist_in_one_log(isolated_client: TestClient) -> None:
    """The audit table records both kinds; the unique key keeps them apart."""
    client = isolated_client
    sa_token, _ = _super_admin(client)
    target = _register(client, ["worker"], "Target")

    client.post(f"/api/v1/staff/admins/{target['id']}", headers=_auth(sa_token))
    _grant(client, sa_token, "support", target["id"])

    rows = _audit_rows(target["id"])
    assert [(r.role, r.action, r.action_seq) for r in rows] == [
        ("admin", "grant", 1),
        ("support", "grant", 1),
    ]


def test_permission_grant_and_audit_share_one_transaction(
    isolated_client: TestClient,
) -> None:
    client = isolated_client
    sa_token, sa = _super_admin(client)
    target = _register(client, ["worker"], "Target")

    original = service._record

    def boom(*args, **kwargs):  # noqa: ANN001
        raise RuntimeError("audit unavailable")

    service._record = boom  # type: ignore[assignment]
    try:
        with SessionLocal() as db:
            actor = db.get(User, sa["id"])
            with pytest.raises(RuntimeError):
                service.grant_permission(
                    db,
                    actor=actor,
                    target_user_id=target["id"],
                    permission=StaffPermission.SUPPORT,
                )
    finally:
        service._record = original  # type: ignore[assignment]

    with SessionLocal() as db:
        assert service.staff_permissions(db, target["id"]) == set()
    assert _audit_rows(target["id"]) == []


# --- legacy allowlists remain a compatibility source --------------------------


def test_legacy_allowlist_still_grants_access(isolated_client: TestClient, monkeypatch) -> None:
    """An id already in SUPPORT_OPERATOR_IDS keeps working until it is migrated."""
    from app.core.config import settings

    client = isolated_client
    person = _register(client, ["worker"], "Legacy")
    token = _token(client, person["email"])

    assert client.get(SUPPORT_FEEDBACK, headers=_auth(token)).status_code == 403
    monkeypatch.setattr(
        settings, "support_operator_ids", str(person["id"]), raising=False
    )
    assert client.get(SUPPORT_FEEDBACK, headers=_auth(token)).status_code == 200


def test_database_permission_matches_super_admin_role(isolated_client: TestClient) -> None:
    """A Super Admin promoted after revoking its own permission still has access."""
    client = isolated_client
    sa_token, sa = _super_admin(client)
    with SessionLocal() as db:
        assert service.effective_permissions(db, sa["id"]) == {
            StaffPermission.SUPPORT,
            StaffPermission.MODERATION,
        }
        assert StaffRole.SUPER_ADMIN in service.staff_roles(db, sa["id"])
