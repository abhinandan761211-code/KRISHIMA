"""Phase 1 API tests: registration, login, profile, role deps, health."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.roles import ALL_ROLES, Role
from app.core.security import create_access_token, decode_access_token

REGISTER_URL = "/api/v1/auth/register"
LOGIN_URL = "/api/v1/auth/login"
ME_URL = "/api/v1/users/me"


def _payload(**overrides) -> dict:
    data = {
        "name": "Ramesh Kumar",
        "email": "ramesh@example.com",
        "password": "S3cure-Passw0rd",
        "roles": ["farmer", "transporter"],
    }
    data.update(overrides)
    return data


def _login(client: TestClient, email: str, password: str) -> str:
    response = client.post(LOGIN_URL, json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


# --- registration -----------------------------------------------------------


def test_register_creates_user_with_roles(client: TestClient) -> None:
    response = client.post(REGISTER_URL, json=_payload())
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["id"] > 0
    assert body["name"] == "Ramesh Kumar"
    assert body["email"] == "ramesh@example.com"
    assert sorted(body["roles"]) == ["farmer", "transporter"]
    assert "password" not in body
    assert "password_hash" not in body
    assert "T" in body["created_at"]


def test_register_accepts_all_eight_roles(client: TestClient) -> None:
    response = client.post(
        REGISTER_URL,
        json=_payload(email="allroles@example.com", roles=[r.value for r in ALL_ROLES]),
    )
    assert response.status_code == 201, response.text
    assert sorted(response.json()["roles"]) == sorted(r.value for r in ALL_ROLES)


def test_register_normalizes_email(client: TestClient) -> None:
    first = client.post(REGISTER_URL, json=_payload(email="Farmer@Example.COM"))
    assert first.status_code == 201, first.text
    assert first.json()["email"] == "farmer@example.com"

    duplicate = client.post(REGISTER_URL, json=_payload(email="FARMER@example.com"))
    assert duplicate.status_code == 409


def test_register_duplicate_email_rejected(client: TestClient, registered_user: dict) -> None:
    response = client.post(REGISTER_URL, json=_payload(name="Someone Else"))
    assert response.status_code == 409
    assert response.json()["detail"] == "Email already registered"


def test_register_invalid_role_rejected(client: TestClient) -> None:
    response = client.post(REGISTER_URL, json=_payload(roles=["farmer", "astronaut"]))
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "roles", 1]


def test_register_requires_at_least_one_role(client: TestClient) -> None:
    response = client.post(REGISTER_URL, json=_payload(roles=[]))
    assert response.status_code == 422


def test_register_rejects_short_password(client: TestClient) -> None:
    response = client.post(REGISTER_URL, json=_payload(password="short"))
    assert response.status_code == 422


def test_register_rejects_invalid_email(client: TestClient) -> None:
    response = client.post(REGISTER_URL, json=_payload(email="not-an-email"))
    assert response.status_code == 422


def test_password_is_hashed_with_argon2id(client: TestClient, db_session) -> None:
    from sqlalchemy import select

    from app.models.user import User

    client.post(REGISTER_URL, json=_payload())
    user = db_session.scalar(select(User).where(User.email == "ramesh@example.com"))
    assert user is not None
    assert user.password_hash.startswith("$argon2id$")
    assert "S3cure-Passw0rd" not in user.password_hash


# --- login ------------------------------------------------------------------


def test_login_returns_jwt(client: TestClient, registered_user: dict) -> None:
    response = client.post(
        LOGIN_URL,
        json={"email": registered_user["email"], "password": registered_user["password"]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["access_token"].count(".") == 2
    assert body["expires_in"] > 0

    claims = decode_access_token(body["access_token"])
    assert claims["type"] == "access"
    assert claims["exp"] > claims["iat"]


def test_login_email_is_case_insensitive(client: TestClient, registered_user: dict) -> None:
    response = client.post(
        LOGIN_URL,
        json={"email": "RAMESH@Example.com", "password": registered_user["password"]},
    )
    assert response.status_code == 200, response.text


def test_login_wrong_password_rejected(client: TestClient, registered_user: dict) -> None:
    response = client.post(
        LOGIN_URL, json={"email": registered_user["email"], "password": "wrong-password"}
    )
    assert response.status_code == 401
    assert "access_token" not in response.json()


def test_login_unknown_email_rejected(client: TestClient) -> None:
    response = client.post(
        LOGIN_URL, json={"email": "nobody@example.com", "password": "whatever1"}
    )
    assert response.status_code == 401


# --- profile ----------------------------------------------------------------


def test_me_requires_token(client: TestClient) -> None:
    assert client.get(ME_URL).status_code == 401

    bad = client.get(ME_URL, headers={"Authorization": "Bearer not-a-jwt"})
    assert bad.status_code == 401
    assert bad.headers["WWW-Authenticate"] == "Bearer"


def test_me_returns_profile_with_token(client: TestClient, registered_user: dict) -> None:
    token = _login(client, registered_user["email"], registered_user["password"])

    response = client.get(ME_URL, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["email"] == registered_user["email"]
    assert body["name"] == registered_user["name"]
    assert sorted(body["roles"]) == ["farmer", "transporter"]
    assert "password_hash" not in body


def test_me_rejects_expired_token(client: TestClient, registered_user: dict) -> None:
    token = _login(client, registered_user["email"], registered_user["password"])
    user_id = decode_access_token(token)["sub"]
    expired = create_access_token(user_id, expires_delta=timedelta(seconds=-1))

    assert client.get(ME_URL, headers={"Authorization": f"Bearer {expired}"}).status_code == 401


def test_me_rejects_token_for_deleted_user(client: TestClient) -> None:
    ghost_token = create_access_token(999_999_999)
    assert client.get(ME_URL, headers={"Authorization": f"Bearer {ghost_token}"}).status_code == 401


# --- role dependencies ------------------------------------------------------


@pytest.fixture
def role_routes():
    """Mount temporary protected routes on the app and remove them afterwards."""
    from fastapi import Depends

    from app.api.deps import require_roles
    from app.main import app

    @app.get("/_test/farmer-only", include_in_schema=False)
    def _farmer_only(_user=Depends(require_roles(Role.FARMER))):  # noqa: ANN001
        return {"ok": True}

    @app.get("/_test/transporter-and-farmer", include_in_schema=False)
    def _both(_user=Depends(require_roles(Role.TRANSPORTER, Role.FARMER))):  # noqa: ANN001
        return {"ok": True}

    @app.get("/_test/worker-only", include_in_schema=False)
    def _worker_only(_user=Depends(require_roles(Role.WORKER))):  # noqa: ANN001
        return {"ok": True}

    yield app
    app.router.routes[:] = [
        r for r in app.router.routes if not getattr(r, "path", "").startswith("/_test")
    ]


def test_require_roles_allows_matching_role(
    client: TestClient, registered_user: dict, role_routes
) -> None:
    headers = {"Authorization": f"Bearer {_login(client, registered_user['email'], registered_user['password'])}"}
    assert client.get("/_test/farmer-only", headers=headers).status_code == 200
    assert client.get("/_test/transporter-and-farmer", headers=headers).status_code == 200


def test_require_roles_denies_missing_role(
    client: TestClient, registered_user: dict, role_routes
) -> None:
    headers = {"Authorization": f"Bearer {_login(client, registered_user['email'], registered_user['password'])}"}
    forbidden = client.get("/_test/worker-only", headers=headers)
    assert forbidden.status_code == 403
    assert "worker" in forbidden.json()["detail"]


def test_require_roles_denies_anonymous(client: TestClient, role_routes) -> None:
    assert client.get("/_test/farmer-only").status_code == 401


# --- health -----------------------------------------------------------------


def test_health_ok(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_health_503_when_database_unavailable() -> None:
    from sqlalchemy.exc import OperationalError

    import app.main as main_module

    class _BrokenEngine:
        def connect(self):
            raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    main_module.app.dependency_overrides[main_module.get_engine] = lambda: _BrokenEngine()
    try:
        with TestClient(main_module.app) as isolated_client:
            response = isolated_client.get("/health")
    finally:
        main_module.app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.json() == {"status": "unhealthy", "database": "unavailable"}


def test_business_endpoint_returns_503_when_database_unavailable() -> None:
    """A DB outage during a DB-backed request must not surface as a 500."""
    from sqlalchemy.exc import OperationalError

    from app.api.deps import get_db
    from app.main import app as main_app

    def broken_db():
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    main_app.dependency_overrides[get_db] = broken_db
    try:
        with TestClient(main_app) as isolated_client:
            response = isolated_client.post(
                REGISTER_URL, json=_payload(email="outage@example.com")
            )
    finally:
        main_app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.json() == {"detail": "Database unavailable"}
