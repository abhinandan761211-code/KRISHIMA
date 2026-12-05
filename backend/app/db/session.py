"""Database engine and per-request session management."""

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings

engine = create_engine(
    settings.sqlalchemy_database_uri,
    pool_pre_ping=True,
    # Mobile pilot: every pooled connection to a remote (Supabase pooler) database
    # costs a TLS handshake. Keep idle connections warm and hold a couple open so a
    # farmer's next tap never pays for a new connection.
    pool_size=5,
    max_overflow=5,
    pool_recycle=1800,
    pool_timeout=10,
    future=True,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """FastAPI dependency yielding a session that is always closed."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_engine() -> Engine:
    """Engine backing ``get_db``.

    Exposed as a dependency so the health check probes exactly the database the
    application uses (it shares this override in tests as well).
    """
    return engine
