"""Soil health records (Phase 16).

| Method | Path | Who |
| --- | --- | --- |
| `GET` | `/api/v1/soil-tests` | farmer — own tests (`?farm_id=`), newest sample first |
| `POST` | `/api/v1/soil-tests` | farmer — add a test to **their own** farm |
| `GET` | `/api/v1/soil-tests/{id}` | owning farmer only (others 404) |
| `GET` | `/api/v1/farms/{id}/soil-tests` | owning farmer — all tests on one farm |

A farmer may keep **many** tests per farm (a Soil Health Card every season). Every value is
optional — a **partial report** is valid — and each nutrient keeps the unit printed on the
report. Ownership reuses :func:`app.services.farms.get_farm`: another farmer's farm or test
is a 404, never a 403.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import DbSession, require_roles
from app.core.config import settings
from app.core.roles import Role
from app.models.soil import SoilHealthRecord
from app.models.user import User
from app.schemas.soil import (
    SoilReportAttach,
    SoilReportRead,
    SoilReportUploadRequest,
    SoilReportUploadTicket,
    SoilTestCreate,
    SoilTestPage,
    SoilTestRead,
)
from app.services import soil as service
from app.services.farms import get_farm

router = APIRouter(tags=["soil"])

FarmerUser = Annotated[User, Depends(require_roles(Role.FARMER))]


def _to_read(record: SoilHealthRecord, *, latest: bool) -> SoilTestRead:
    data = SoilTestRead.model_validate(record)
    data.latest = latest
    data.has_attachment = record.attachment_path is not None
    return data


@router.get(
    "/soil-tests",
    response_model=SoilTestPage,
    summary="Your soil tests, newest sample first (farmer)",
    responses={
        403: {"description": "Account lacks the farmer role"},
        404: {"description": "The farm filter is not yours"},
    },
)
def list_tests(
    farmer: FarmerUser,
    db: DbSession,
    farm_id: Annotated[int | None, Query(gt=0)] = None,
) -> SoilTestPage:
    if farm_id is not None:
        get_farm(db, farm_id, farmer)  # 404 if not yours
    records = service.list_tests(db, farmer, farm_id=farm_id)
    latest = service.latest_ids(db, farmer)
    return SoilTestPage(
        items=[_to_read(r, latest=r.id in latest) for r in records], total=len(records)
    )


@router.post(
    "/soil-tests",
    response_model=SoilTestRead,
    status_code=status.HTTP_201_CREATED,
    summary="Add a soil test to your farm (partial reports allowed)",
    responses={
        403: {"description": "Account lacks the farmer role"},
        404: {"description": "Farm not found or not yours"},
        422: {"description": "pH outside 0–14, a negative nutrient, or a future sample date"},
    },
)
def create_test(payload: SoilTestCreate, farmer: FarmerUser, db: DbSession) -> SoilTestRead:
    record = service.create_test(
        db,
        farmer,
        farm_id=payload.farm_id,
        sample_date=payload.sample_date,
        lab_name=payload.lab_name,
        reference=payload.reference,
        ph=payload.ph,
        nitrogen=payload.nitrogen,
        nitrogen_unit=payload.nitrogen_unit,
        phosphorus=payload.phosphorus,
        phosphorus_unit=payload.phosphorus_unit,
        potassium=payload.potassium,
        potassium_unit=payload.potassium_unit,
        notes=payload.notes,
    )
    db.commit()
    db.refresh(record)
    latest = service.latest_ids(db, farmer)
    return _to_read(record, latest=record.id in latest)


@router.get(
    "/soil-tests/{test_id}",
    response_model=SoilTestRead,
    summary="One soil test (owning farmer only)",
    responses={404: {"description": "Soil test not found or not yours"}},
)
def read_test(test_id: int, farmer: FarmerUser, db: DbSession) -> SoilTestRead:
    record = service.get_test(db, test_id, farmer)
    latest = service.latest_ids(db, farmer)
    return _to_read(record, latest=record.id in latest)


@router.get(
    "/farms/{farm_id}/soil-tests",
    response_model=SoilTestPage,
    summary="Every soil test on one of your farms (newest first)",
    responses={404: {"description": "Farm not found or not yours"}},
)
def farm_tests(farm_id: int, farmer: FarmerUser, db: DbSession) -> SoilTestPage:
    farm = get_farm(db, farm_id, farmer)
    records = service.farm_tests(db, farmer, farm)
    latest = service.latest_ids(db, farmer)
    return SoilTestPage(
        items=[_to_read(r, latest=r.id in latest) for r in records], total=len(records)
    )


# --- report attachment ------------------------------------------------------ #


@router.post(
    "/soil-tests/{test_id}/report/upload-url",
    response_model=SoilReportUploadTicket,
    summary="Signed upload URL for this test's report (owning farmer only)",
    responses={
        404: {"description": "Soil test not found or not yours"},
        422: {"description": "Type is not PDF, JPEG or PNG"},
        503: {"description": "Report storage is not configured"},
    },
)
def report_upload_url(
    test_id: int, payload: SoilReportUploadRequest, farmer: FarmerUser, db: DbSession
) -> SoilReportUploadTicket:
    ticket = service.issue_upload(db, farmer, test_id, payload.mime_type)
    return SoilReportUploadTicket(**ticket)


@router.post(
    "/soil-tests/{test_id}/report",
    response_model=SoilTestRead,
    summary="Attach the uploaded report after checking its size and format",
    responses={
        404: {"description": "Soil test not found or not yours"},
        413: {"description": "Report is larger than 8 MB"},
        422: {"description": "File missing, empty, or not a real PDF/JPEG/PNG"},
    },
)
def attach_report(
    test_id: int, payload: SoilReportAttach, farmer: FarmerUser, db: DbSession
) -> SoilTestRead:
    record = service.attach_report(db, farmer, test_id, payload.storage_path)
    db.commit()
    db.refresh(record)
    latest = service.latest_ids(db, farmer)
    return _to_read(record, latest=record.id in latest)


@router.get(
    "/soil-tests/{test_id}/report",
    response_model=SoilReportRead,
    summary="Short-lived link to this test's report (owning farmer only)",
    responses={
        404: {"description": "Soil test not found, not yours, or has no report"},
        503: {"description": "Report storage is not configured"},
    },
)
def read_report(test_id: int, farmer: FarmerUser, db: DbSession) -> SoilReportRead:
    # Ownership first: a link is only ever minted for the caller's own record.
    record = service.get_test(db, test_id, farmer)
    if not record.attachment_path:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="This soil test has no report")
    url = service.report_url(record)
    if url is None:  # pragma: no cover - guarded by attachment_path above
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="This soil test has no report")
    return SoilReportRead(
        url=url,
        mime_type=record.attachment_mime,
        size_bytes=record.attachment_size,
        expires_in=settings.soil_report_url_ttl_seconds,
    )


@router.delete(
    "/soil-tests/{test_id}/report",
    response_model=SoilTestRead,
    summary="Remove this test's report (owning farmer only)",
    responses={404: {"description": "Soil test not found or not yours"}},
)
def delete_report(test_id: int, farmer: FarmerUser, db: DbSession) -> SoilTestRead:
    record = service.remove_report(db, farmer, test_id)
    db.commit()
    db.refresh(record)
    latest = service.latest_ids(db, farmer)
    return _to_read(record, latest=record.id in latest)
