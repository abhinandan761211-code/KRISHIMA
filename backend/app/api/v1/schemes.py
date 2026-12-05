"""Government schemes: farmer discovery and saved list, plus staff catalog management.

Farmer-facing (any signed-in account):

| `GET`    | `/api/v1/schemes`                 | published schemes covering a state/district (`state`, `district`, `category`) |
| `GET`    | `/api/v1/schemes/coverage`        | states/districts/categories that have published schemes |
| `GET`    | `/api/v1/schemes/{id}`            | one published scheme |
| `GET`    | `/api/v1/saved-schemes`           | own saved schemes, newest first |
| `POST`   | `/api/v1/saved-schemes`           | save a scheme (idempotent) |
| `DELETE` | `/api/v1/saved-schemes/{id}`      | unsave (idempotent) |

Staff catalog management (`require_staff` — the existing Admin/Super Admin permission):

| `GET`    | `/api/v1/staff/schemes`              | all entries, drafts included (`status=`) |
| `POST`   | `/api/v1/staff/schemes`              | create a draft |
| `GET`    | `/api/v1/staff/schemes/{id}`         | one entry, draft or not |
| `PATCH`  | `/api/v1/staff/schemes/{id}`         | edit an entry |
| `POST`   | `/api/v1/staff/schemes/{id}/publish` | publish (needs official source + verified date) |
| `POST`   | `/api/v1/staff/schemes/{id}/archive` | archive an entry |

Saved schemes are scoped by the caller's id: a request can only ever read or change the
authenticated farmer's list. A scheme's coverage (national vs state/district) is resolved
server-side, never trusted from the client beyond the state/district it asks about.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import CurrentUser, DbSession, StaffUser
from app.schemas.scheme import (
    SavedSchemeDeleteResult,
    SavedSchemePage,
    SavedSchemeRead,
    SchemeCoverage,
    SchemePage,
    SchemePublishResult,
    SchemeRead,
    SchemeWrite,
    StaffSchemePage,
    StaffSchemeRead,
)
from app.services import schemes as service

router = APIRouter(tags=["schemes"])

CATEGORY_PATTERN = "^(income_support|crop_insurance|irrigation|equipment_subsidy)$"


def _read(db, scheme, *, farmer_id: int | None) -> SchemeRead:
    return SchemeRead.model_validate(service.read_scheme(db, scheme, farmer_id=farmer_id))


def _staff_read(db, scheme) -> StaffSchemeRead:
    data = service.read_scheme(db, scheme, farmer_id=None)
    return StaffSchemeRead.model_validate(
        {
            **data,
            "status": scheme.status,
            "created_at": scheme.created_at,
            "updated_at": scheme.updated_at,
        }
    )


# --- farmer discovery -------------------------------------------------------


@router.get(
    "/schemes",
    response_model=SchemePage,
    summary="Published schemes that cover a state (and district); national + statewide included",
    responses={
        422: {"description": "A state is required, or an unsupported category"},
    },
)
def list_schemes(
    current_user: CurrentUser,
    db: DbSession,
    state: Annotated[str, Query(min_length=2, description="State, e.g. Maharashtra")],
    district: Annotated[
        str | None, Query(description="District, e.g. Nashik")
    ] = None,
    category: Annotated[
        str | None, Query(pattern=CATEGORY_PATTERN, description="One of the four categories")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SchemePage:
    items, total = service.list_schemes(
        db,
        state=state,
        district=district,
        category=category,
        farmer_id=current_user.id,
        limit=limit,
        offset=offset,
    )
    return SchemePage(
        items=[_read(db, s, farmer_id=current_user.id) for s in items], total=total
    )


@router.get(
    "/schemes/coverage",
    response_model=SchemeCoverage,
    summary="States, districts and categories that have at least one published scheme",
)
def scheme_coverage(current_user: CurrentUser, db: DbSession) -> SchemeCoverage:
    return SchemeCoverage.model_validate(service.coverage(db))


@router.get(
    "/schemes/{scheme_id}",
    response_model=SchemeRead,
    summary="One published scheme (404 for a draft, archived, or unknown id)",
)
def read_scheme(scheme_id: int, current_user: CurrentUser, db: DbSession) -> SchemeRead:
    scheme = service.get_published_scheme(db, scheme_id)
    return _read(db, scheme, farmer_id=current_user.id)


# --- saved schemes ----------------------------------------------------------


@router.get(
    "/saved-schemes",
    response_model=SavedSchemePage,
    summary="Your saved schemes, newest first",
)
def list_saved_schemes(current_user: CurrentUser, db: DbSession) -> SavedSchemePage:
    rows = service.list_saved(db, current_user)
    return SavedSchemePage(
        items=[
            SavedSchemeRead(
                scheme=_read(db, row.scheme, farmer_id=current_user.id),
                saved_at=row.saved_at,
            )
            for row in rows
        ],
        total=len(rows),
    )


@router.post(
    "/saved-schemes/{scheme_id}",
    response_model=SchemeRead,
    status_code=status.HTTP_201_CREATED,
    summary="Save a scheme (idempotent: saving twice returns the same scheme with 200)",
    responses={
        200: {"description": "Already saved — the scheme is returned unchanged"},
        404: {"description": "No such published scheme"},
    },
)
def save_scheme(
    scheme_id: int, current_user: CurrentUser, db: DbSession, response: Response
) -> SchemeRead:
    saved, created = service.save_scheme(db, current_user, scheme_id=scheme_id)
    db.commit()
    if not created:
        response.status_code = status.HTTP_200_OK
    scheme = service.get_published_scheme(db, saved.scheme_id)
    return _read(db, scheme, farmer_id=current_user.id)


@router.delete(
    "/saved-schemes/{scheme_id}",
    response_model=SavedSchemeDeleteResult,
    summary="Unsave a scheme; safe to repeat",
)
def unsave_scheme(
    scheme_id: int, current_user: CurrentUser, db: DbSession
) -> SavedSchemeDeleteResult:
    removed = service.unsave_scheme(db, current_user, scheme_id=scheme_id)
    db.commit()
    return SavedSchemeDeleteResult(scheme_id=scheme_id, removed=removed)


# --- staff catalog management ----------------------------------------------


@router.get(
    "/staff/schemes",
    response_model=StaffSchemePage,
    summary="Every catalog entry, drafts included (staff)",
    responses={403: {"description": "Account is not staff"}},
)
def list_staff_schemes(
    staff: StaffUser,
    db: DbSession,
    status_filter: Annotated[
        str | None,
        Query(alias="status", pattern="^(draft|published|archived)$"),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> StaffSchemePage:
    items, total = service.list_staff_schemes(
        db, status_filter=status_filter, limit=limit, offset=offset
    )
    return StaffSchemePage(
        items=[_staff_read(db, s) for s in items], total=total
    )


@router.post(
    "/staff/schemes",
    response_model=StaffSchemeRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a draft catalog entry (staff); publish separately",
    responses={403: {"description": "Account is not staff"}, 422: {"description": "Invalid entry"}},
)
def create_scheme(payload: SchemeWrite, staff: StaffUser, db: DbSession) -> StaffSchemeRead:
    scheme = service.create_scheme(db, payload)
    db.commit()
    db.refresh(scheme)
    return _staff_read(db, scheme)


@router.get(
    "/staff/schemes/{scheme_id}",
    response_model=StaffSchemeRead,
    summary="One catalog entry, draft or not (staff)",
    responses={403: {"description": "Account is not staff"}, 404: {"description": "No such entry"}},
)
def read_staff_scheme(scheme_id: int, staff: StaffUser, db: DbSession) -> StaffSchemeRead:
    return _staff_read(db, service.get_staff_scheme(db, scheme_id))


@router.patch(
    "/staff/schemes/{scheme_id}",
    response_model=StaffSchemeRead,
    summary="Edit a catalog entry (staff)",
    responses={403: {"description": "Account is not staff"}, 404: {"description": "No such entry"}, 422: {"description": "Invalid entry"}},
)
def update_scheme(
    scheme_id: int, payload: SchemeWrite, staff: StaffUser, db: DbSession
) -> StaffSchemeRead:
    scheme = service.update_scheme(db, scheme_id, payload)
    db.commit()
    db.refresh(scheme)
    return _staff_read(db, scheme)


@router.post(
    "/staff/schemes/{scheme_id}/publish",
    response_model=SchemePublishResult,
    summary="Publish (staff) — refused without an official source URL and verification date",
    responses={
        403: {"description": "Account is not staff"},
        404: {"description": "No such entry"},
        # A 422 means the entry could not be verified and stays a draft.
        422: {"description": "The entry is missing an official source or verification date"},
    },
)
def publish_scheme(
    scheme_id: int, staff: StaffUser, db: DbSession, response: Response
) -> SchemePublishResult:
    scheme, problems = service.publish_scheme(db, scheme_id)
    if problems:
        db.rollback()
        response.status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
        return SchemePublishResult(
            id=scheme.id, status=scheme.status, published=False, problems=problems
        )
    db.commit()
    db.refresh(scheme)
    return SchemePublishResult(
        id=scheme.id, status=scheme.status, published=True, problems=[]
    )


@router.post(
    "/staff/schemes/{scheme_id}/archive",
    response_model=StaffSchemeRead,
    summary="Archive a catalog entry so farmers no longer see it (staff)",
    responses={403: {"description": "Account is not staff"}, 404: {"description": "No such entry"}},
)
def archive_scheme(scheme_id: int, staff: StaffUser, db: DbSession) -> StaffSchemeRead:
    scheme = service.archive_scheme(db, scheme_id)
    db.commit()
    db.refresh(scheme)
    return _staff_read(db, scheme)
