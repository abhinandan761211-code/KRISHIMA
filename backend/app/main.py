"""FastAPI application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError, SQLAlchemyError

from app.api.v1.router import api_router
from app.core.config import settings
from app.db.session import get_engine
from app.log import logger
from app.schemas.auth import HealthStatus

DESCRIPTION = """
Agriculture marketplace backend. Phase 1 covers accounts and authentication.

One account can hold several roles. Allowed roles: `farmer`, `buyer`, `retailer`,
`transporter`, `warehouse_operator`, `worker`, `content_creator`, `equipment_owner`.

Click **Authorize**, paste the `access_token` returned by `/api/v1/auth/login`,
and protected endpoints (`/api/v1/users/me`) will use the bearer token.
"""


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        # Not fatal: feedback can still be collected for later review. But an empty
        # list means nobody can open /support, which is easy to miss in the field.
        if not settings.support_operator_id_set:
            logger.warning(
                "SUPPORT_OPERATOR_IDS is empty — the pilot support desk is closed to "
                "every account until it lists at least one user id."
            )
        else:
            logger.info(
                "Pilot support desk enabled for %d operator account(s)",
                len(settings.support_operator_id_set),
            )
        yield

    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description=DESCRIPTION,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
        openapi_tags=[
            {"name": "health", "description": "Service and database liveness."},
            {"name": "auth", "description": "Registration and login."},
            {"name": "users", "description": "Authenticated user profile."},
        ],
        swagger_ui_parameters={"persistAuthorization": True},
    )

    @app.get(
        "/health",
        response_model=HealthStatus,
        tags=["health"],
        summary="Check API and database connectivity",
        responses={503: {"description": "Database unavailable"}},
    )
    def health(db_engine: Annotated[Engine, Depends(get_engine)]) -> HealthStatus | JSONResponse:
        try:
            with db_engine.connect() as conn:
                conn.execute(text("SELECT 1"))
        except SQLAlchemyError:
            return JSONResponse(
                status_code=503,
                content={"status": "unhealthy", "database": "unavailable"},
            )
        return HealthStatus(status="ok", database="ok")

    app.include_router(api_router)

    # Same-origin deployment: the React build is served by this app, so the browser
    # talks to one HTTPS origin and no CORS is needed. ``/api`` and ``/health`` are
    # registered above and win over the catch-all; every other path falls back to
    # ``index.html`` so client routes such as ``/support`` survive a reload.
    dist = Path(settings.frontend_dist_dir).resolve() if settings.frontend_dist_dir else None
    if dist is not None and (dist / "index.html").is_file():
        build_files = frozenset(
            p.relative_to(dist).as_posix() for p in dist.rglob("*") if p.is_file()
        )
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False, response_model=None)
        def spa(path: str) -> FileResponse | JSONResponse:
            # Only paths that exist in the build are files. Anything else is either an
            # API path (404, never index.html), a missing asset (also 404, so a broken
            # image does not look like a valid page), or a client route (index.html).
            # Checking against the build listing — not the filesystem — also makes the
            # choice independent of the current working directory.
            if path in build_files:
                return FileResponse(dist / path)
            last_segment = path.rsplit("/", 1)[-1]
            if path.startswith("api/") or "." in last_segment:
                return JSONResponse(status_code=404, content={"detail": "Not Found"})
            return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})

    elif settings.frontend_dist_dir:
        logger.warning(
            "FRONTEND_DIST_DIR=%s does not contain index.html — serving the API only",
            settings.frontend_dist_dir,
        )

    # Database outages surface as OperationalError while a session is opened, so
    # they are translated to a controlled 503 instead of an unhandled 500.
    @app.exception_handler(OperationalError)
    async def _database_unavailable(_request: Request, _exc: OperationalError) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={"detail": "Database unavailable"},
        )

    return app


app = create_app()
