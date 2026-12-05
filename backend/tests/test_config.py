"""Configuration tests: DATABASE_URL validation (no database required)."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings

SECRET = "x" * 40
SUPABASE_DSN = (
    "postgresql+psycopg://postgres.ref:pw@aws-0-ap-south-1.pooler.supabase.com:5432/postgres"
)


def test_database_url_unset_uses_local_postgres_fields() -> None:
    settings = Settings(database_url=None, jwt_secret_key=SECRET)
    assert settings.sqlalchemy_database_uri == (
        "postgresql+psycopg://krishima:krishima@localhost:5432/krishima"
    )


def test_database_url_empty_falls_back_to_local() -> None:
    settings = Settings(database_url="", jwt_secret_key=SECRET)
    assert settings.sqlalchemy_database_uri.startswith("postgresql+psycopg://krishima:")


def test_database_url_overrides_postgres_fields() -> None:
    settings = Settings(database_url=SUPABASE_DSN, jwt_secret_key=SECRET)
    assert settings.sqlalchemy_database_uri == SUPABASE_DSN


@pytest.mark.parametrize(
    ("value", "match"),
    [
        # A Supabase project URL (REST/Auth endpoint) is not a database connection.
        ("https://abcxyz.supabase.co", "must be a PostgreSQL connection string"),
        ("postgres://user:pw@host:5432/db", "must be a PostgreSQL connection string"),
        (
            "postgresql+psycopg://postgres.ref:<db-password>@aws-0-ap-south-1.pooler.supabase.com:5432/postgres",
            "placeholder",
        ),
    ],
)
def test_invalid_database_url_is_rejected(value: str, match: str) -> None:
    """An unusable URL must fail loudly instead of silently using the local DB."""
    with pytest.raises(ValidationError, match=match):
        Settings(database_url=value, jwt_secret_key=SECRET)
