"""Tests for the pre-migration pilot guard and the same-origin SPA mount.

These are DB-free: ``main()`` is run with a stubbed settings object and, for the
DB-backed branches, with the local test server.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.db import pilot_guard

PILOT_DSN = "postgresql+psycopg://postgres.pilotrefabc:secret@aws-0-ap-south-1.pooler.supabase.com:5432/postgres"
OTHER_DSN = "postgresql+psycopg://postgres.devproject:secret@aws-0-ap-south-1.pooler.supabase.com:5432/postgres"


def _settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "jwt_secret_key": "x" * 48,
        "database_url": PILOT_DSN,
        "pilot_db_project_ref": "pilotrefabc",
        "environment": "pilot",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def _run(monkeypatch, settings: Settings, capsys) -> tuple[int, str]:
    monkeypatch.setattr(pilot_guard, "get_settings", lambda: settings)
    code = pilot_guard.main()
    out = capsys.readouterr()
    return code, out.out + out.err


# --- project identification -------------------------------------------------


@pytest.mark.parametrize(
    "dsn,expected",
    [
        (PILOT_DSN, {"pilotrefabc"}),
        ("postgresql+psycopg://postgres.abc123:pw@db.abc123.supabase.co:5432/postgres", {"abc123"}),
        ("postgresql+psycopg://postgres:pw@db.abc123.supabase.co:5432/postgres", {"abc123"}),
        ("postgresql+psycopg://krishima:krishima@localhost:5432/krishima", set()),
    ],
)
def test_project_refs_reads_the_ref_from_either_supabase_form(dsn: str, expected: set[str]) -> None:
    assert pilot_guard._project_refs(dsn) == expected


def test_redaction_never_prints_the_password_user_or_ref() -> None:
    text = pilot_guard._redact_dsn(PILOT_DSN)
    assert "secret" not in text
    assert "pilotrefabc" not in text
    text = pilot_guard._redact_dsn("postgresql+psycopg://postgres:pw@db.abc123.supabase.co:5432/postgres")
    assert "abc123" not in text and "pw" not in text


# --- refusal paths ----------------------------------------------------------


def test_missing_pilot_ref_is_refused(monkeypatch, capsys) -> None:
    code, out = _run(monkeypatch, _settings(pilot_db_project_ref=None), capsys)
    assert code == 2
    assert "PILOT_DB_PROJECT_REF is not set" in out


def test_other_project_is_refused_before_connecting(monkeypatch, capsys) -> None:
    code, out = _run(monkeypatch, _settings(database_url=OTHER_DSN), capsys)
    assert code == 3
    assert "does not point at the pilot project" in out
    assert "secret" not in out


def test_local_postgres_is_refused(monkeypatch, capsys) -> None:
    code, out = _run(
        monkeypatch,
        _settings(
            database_url="postgresql+psycopg://krishima:krishima@localhost:5432/krishima",
            pilot_db_project_ref="pilotrefabc",
        ),
        capsys,
    )
    assert code == 3
    assert "not a Supabase URL" in out


def test_local_environment_is_refused_even_for_the_pilot_project(monkeypatch, capsys) -> None:
    code, out = _run(monkeypatch, _settings(environment="local"), capsys)
    assert code == 4
    assert "ENVIRONMENT" in out


def test_unreachable_database_is_refused_without_leaking_the_dsn(monkeypatch, capsys) -> None:
    # A syntactically valid pilot-shaped DSN whose host cannot be reached.
    code, out = _run(
        monkeypatch,
        _settings(
            database_url=(
                "postgresql+psycopg://postgres.pilotrefabc:secret@127.0.0.1:1/postgres"
            )
        ),
        capsys,
    )
    assert code == 5
    assert "database check failed" in out
    assert "secret" not in out


# --- success path -----------------------------------------------------------


def test_pilot_target_passes_the_read_write_check(monkeypatch, capsys, db_session) -> None:
    """The target check passes and a real read/write round trip succeeds.

    The DSN claims the pilot project (so the target check runs for real) while the
    engine is redirected to the test database, so the write probe is genuine without
    needing a live Supabase project.
    """
    from sqlalchemy import create_engine as real_create_engine

    from app.db.session import get_engine

    test_engine = get_engine()
    monkeypatch.setattr(pilot_guard, "create_engine", lambda *_a, **_k: test_engine)
    assert real_create_engine is not pilot_guard.create_engine

    code, out = _run(monkeypatch, _settings(), capsys)
    assert code == 0, out
    assert "target verified" in out
    assert "read/write ok" in out
    assert "secret" not in out and "pilotrefabc" not in out


# --- entrypoint wiring ------------------------------------------------------


def test_entrypoint_guards_before_migrating_and_uses_render_port() -> None:
    script = (Path(__file__).resolve().parents[1] / "scripts" / "render-entrypoint.sh").read_text()
    # Use the command lines, not any mention in a comment.
    guard = script.index("python -m app.db.pilot_guard")
    migrate = script.index("alembic upgrade head")
    serve = script.index("exec uvicorn")
    assert guard < migrate < serve
    assert '"${PORT:-8000}"' in script
    assert "alembic downgrade" not in script
    assert "set -euo pipefail" in script
    # A first boot must not be blocked on the operator id that only exists after the
    # operator registers on the deployed service.
    assert "SUPPORT_OPERATOR_IDS is empty: starting" in script
    assert "exit 1" not in script.split("SUPPORT_OPERATOR_IDS is empty")[1].split("fi")[0]


def test_guard_runs_as_a_module() -> None:
    """The entrypoint calls `python -m app.db.pilot_guard`; make sure that resolves."""
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import app.db.pilot_guard as g; "
            "print(g._project_refs('postgresql+psycopg://postgres.abc:pw@db.abc.supabase.co/x'))",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "abc" in proc.stdout


# --- same-origin SPA --------------------------------------------------------


def test_spa_routes_fall_back_to_index_html(db_session, tmp_path, monkeypatch) -> None:
    from app.core.config import settings as live
    from app.db.session import get_db, get_engine
    from app.main import app, create_app

    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "index.html").write_text("<!doctype html><div id=root></div>")

    monkeypatch.setattr(live, "frontend_dist_dir", str(tmp_path))
    # Built after the setting is in place, because routes are registered in the factory.
    spa_app = create_app()
    spa_app.dependency_overrides[get_db] = lambda: db_session
    spa_app.dependency_overrides[get_engine] = lambda: get_engine()
    try:
        with TestClient(spa_app) as c:
            r = c.get("/support")
            assert r.status_code == 200 and "id=root" in r.text, (r.status_code, r.text[:200])
            r = c.get("/orders/14")
            assert r.status_code == 200 and "id=root" in r.text, (r.status_code, r.text[:200])
            assert c.get("/assets/app.js").text == "console.log(1)"  # real file
            assert c.get("/favicon.ico").status_code == 404          # missing asset
            assert c.get("/api/v1/nope").status_code == 404          # API never falls back
            assert c.get("/health").json()["status"] == "ok"         # health wins
            assert c.get("/api/v1/users/me").status_code == 401      # API wins over catch-all
    finally:
        app.dependency_overrides.clear()
