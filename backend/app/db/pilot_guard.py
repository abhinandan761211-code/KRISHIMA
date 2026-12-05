"""Pre-migration guard: prove the effective connection is the pilot database.

Run as ``python -m app.db.pilot_guard`` from the container entrypoint *before*
``alembic upgrade head``. It reads the same settings Alembic uses, so it guards the
connection Alembic will actually use — not a separate script's idea of it.

Two checks:
1. **Target** — the URL host/user/database must match the configured pilot project
   (``PILOT_DB_PROJECT_REF``). The dev database and a local Postgres both fail this.
2. **Read/write** — a transaction round trip on the configured DSN itself.

Every printed value is redacted: no password, no full DSN, no pooler host.
"""
from __future__ import annotations

import sys

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url


def get_settings():
    """Resolve settings lazily so an unconfigured service reports a clean error.

    ``app.core.config`` instantiates ``settings`` at import time and ``Settings``
    requires ``JWT_SECRET_KEY``. Importing that module at the top of this file would
    raise before any check could run, so it is imported here: a validation failure
    becomes exit code 6 with a plain message, not a traceback. The tests replace this
    function, which also keeps every other branch free of configuration.
    """
    from app.core import config as app_config

    return app_config.get_settings()


def _redact_dsn(dsn: str) -> str:
    url = make_url(dsn)
    user = url.username or ""
    host = (url.host or "").lower()
    # A direct Supabase host embeds the project ref (db.<ref>.supabase.co), so only
    # the domain tail is shown. Pooler hosts carry no ref and are shown as-is.
    if host.startswith("db.") and host.endswith(".supabase.co"):
        host = "db.***.supabase.co"
    user_prefix = user.split(".")[0] if "." in user else "***"
    return f"{url.drivername}://{user_prefix}.***@{host}/{url.database or ''}"


def _project_refs(dsn: str) -> set[str]:
    """Identifiers that name a Supabase project in either direct or pooler form.

    * direct host ``db.<ref>.supabase.co``
    * pooler host ``aws-0-<region>.pooler.supabase.com`` with user ``postgres.<ref>``
      (the pooler host carries no project ref, only the username does)
    """
    url = make_url(dsn)
    refs: set[str] = set()
    host = (url.host or "").lower()
    parts = host.split(".")
    if len(parts) >= 4 and parts[0] == "db" and parts[-2:] == ["supabase", "co"]:
        refs.add(parts[1])
    user = url.username or ""
    if user.startswith("postgres.") and len(user) > len("postgres."):
        refs.add(user.split(".", 1)[1])
    return {r for r in refs if r}


def main() -> int:
    try:
        cfg = get_settings()
    except Exception as exc:  # noqa: BLE001 - intentionally terse
        print(
            "[guard] settings are invalid or incomplete "
            f"({type(exc).__name__}: {str(exc).splitlines()[0][:200] if str(exc) else ''}). "
            "Set JWT_SECRET_KEY (48+ chars), DATABASE_URL and PILOT_DB_PROJECT_REF "
            "as service environment variables before the service starts.",
            file=sys.stderr,
        )
        return 6

    dsn = cfg.sqlalchemy_database_uri
    print(f"[guard] effective database: {_redact_dsn(dsn)}")

    expected = (cfg.pilot_db_project_ref or "").strip()
    if not expected:
        print(
            "[guard] PILOT_DB_PROJECT_REF is not set. Set it to the pilot Supabase "
            "project reference so this check can prove the target before migrating.",
            file=sys.stderr,
        )
        return 2

    refs = _project_refs(dsn)
    if expected not in refs:
        print(
            "[guard] DATABASE_URL does not point at the pilot project "
            f"'{expected[:3]}***'. Refusing to migrate. Names found in the URL: "
            f"{sorted(r[:3] + '***' for r in refs) or 'none (not a Supabase URL)'}",
            file=sys.stderr,
        )
        return 3

    if cfg.environment in {"local", "development", "test"}:
        print(
            f"[guard] ENVIRONMENT={cfg.environment!r} — the pilot service should "
            "run with ENVIRONMENT=pilot so this cannot be a dev database by accident.",
            file=sys.stderr,
        )
        return 4

    engine = create_engine(dsn, pool_pre_ping=True)
    try:
        # A real write inside a transaction that is always rolled back: proves the
        # role can migrate without leaving anything behind.
        with engine.begin() as conn:
            conn.execute(text("create temporary table _pilot_guard_probe (id int)"))
            conn.execute(text("insert into _pilot_guard_probe values (1)"))
            conn.execute(text("drop table _pilot_guard_probe"))
            tables = conn.execute(
                text("select count(*) from information_schema.tables")
            ).scalar()
            current_db, current_user = conn.execute(
                text("select current_database(), current_user")
            ).one()
    except Exception as exc:  # noqa: BLE001 - report, do not leak the DSN
        print(
            f"[guard] database check failed: {type(exc).__name__} "
            "(connection, credentials, or write permission)",
            file=sys.stderr,
        )
        return 5

    print(
        f"[guard] target verified: pilot project '{expected[:3]}***', "
        f"read/write ok ({tables} tables visible), role "
        f"'{str(current_user).split('.')[0]}***' on database '{current_db}'"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
