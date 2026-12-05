"""Buyer Workspace: dashboard, spend, purchases, suppliers, mandi prices, quality records.

Read-only dashboard and summary endpoints, plus order-linked quality records (inspections and
certificates). Buyer-owned data is scoped to ``order.buyer_id == current_user.id``; another
buyer's orders and any stranger get a **404**.

| Method | Path | Who |
| --- | --- | --- |
| `GET`  | `/buyer/dashboard` | buyer/retailer — active purchases, actions needed, spend |
| `GET`  | `/buyer/purchases` | buyer/retailer — active or completed purchases (`?state=`) |
| `GET`  | `/buyer/spend` | buyer/retailer — recorded spend over a date range |
| `GET`  | `/buyer/mandi-prices` | any signed-in — official mandi prices, or an explicit block |
| `GET`  | `/farmers/{id}/public-profile` | any signed-in — public farmer fields only |
| `GET`  | `/orders/{id}/inspections` | buyer or owning farmer |
| `POST` | `/orders/{id}/inspections` | buyer or owning farmer |
| `GET`  | `/orders/{id}/certificates` | buyer or owning farmer |
| `POST` | `/orders/{id}/certificates` | buyer or owning farmer |
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import CurrentUser, DbSession, require_any_role
from app.core.roles import Role
from app.models.order import Order
from app.models.user import User
from app.schemas.order_quality import (
    BuyerDashboard,
    CertificateCreate,
    CertificateRead,
    InspectionCreate,
    InspectionRead,
    MandiPriceRead,
    PublicFarmerProfile,
    PurchasePage,
    PurchaseRow,
    SpendRead,
)
from app.services import buyer_workspace as workspace
from app.services import order_quality as quality
from app.services.orders import lock_order

router = APIRouter(tags=["buyer workspace"])

BuyerUser = Annotated[User, Depends(require_any_role(Role.BUYER, Role.RETAILER))]


# --- dashboard / summaries ----------------------------------------------------


@router.get(
    "/buyer/dashboard",
    response_model=BuyerDashboard,
    summary="Your active purchases, the actions needed, and recorded spend",
    responses={403: {"description": "Account lacks the buyer or retailer role"}},
)
def dashboard(
    buyer: BuyerUser,
    db: DbSession,
    date_from: Annotated[
        str | None, Query(alias="date_from", description="YYYY-MM-DD (inclusive)")
    ] = None,
    date_to: Annotated[
        str | None, Query(alias="date_to", description="YYYY-MM-DD (inclusive)")
    ] = None,
) -> BuyerDashboard:
    from datetime import date as _date

    df = _date.fromisoformat(date_from) if date_from else None
    dt = _date.fromisoformat(date_to) if date_to else None
    data = workspace.dashboard(db, buyer, date_from=df, date_to=dt)
    return BuyerDashboard(**data)


@router.get(
    "/buyer/purchases",
    response_model=PurchasePage,
    summary="Your active or completed purchases with shipment, receipt, payment and issues",
    responses={
        403: {"description": "Account lacks the buyer or retailer role"},
        422: {"description": "state must be 'active' or 'completed'"},
    },
)
def purchases(
    buyer: BuyerUser,
    db: DbSession,
    state: Annotated[Literal["active", "completed"], Query()] = "active",
    date_from: Annotated[str | None, Query()] = None,
    date_to: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PurchasePage:
    from datetime import date as _date

    df = _date.fromisoformat(date_from) if date_from else None
    dt = _date.fromisoformat(date_to) if date_to else None
    rows, total = workspace.purchases(
        db, buyer, state=state, date_from=df, date_to=dt, limit=limit, offset=offset
    )
    return PurchasePage(
        items=[PurchaseRow(**r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
        state=state,
    )


@router.get(
    "/buyer/spend",
    response_model=SpendRead,
    summary="Recorded spend over confirmed payments within a date range",
    responses={403: {"description": "Account lacks the buyer or retailer role"}},
)
def spend(
    buyer: BuyerUser,
    db: DbSession,
    date_from: Annotated[str | None, Query()] = None,
    date_to: Annotated[str | None, Query()] = None,
) -> SpendRead:
    from datetime import date as _date

    df = _date.fromisoformat(date_from) if date_from else None
    dt = _date.fromisoformat(date_to) if date_to else None
    return SpendRead(**workspace.spend_summary(db, buyer, date_from=df, date_to=dt))


# --- discovery ----------------------------------------------------------------


@router.get(
    "/buyer/mandi-prices",
    response_model=MandiPriceRead,
    summary="Official mandi prices, or an explicit block when no source is configured",
)
def mandi_prices(
    current_user: CurrentUser,
    crop: Annotated[str, Query(min_length=1, max_length=64)],
    district: Annotated[str | None, Query(max_length=96)] = None,
) -> MandiPriceRead:
    return MandiPriceRead(**workspace.mandi_prices(crop=crop, district=district))


@router.get(
    "/farmers/{farmer_id}/public-profile",
    response_model=PublicFarmerProfile,
    summary="A farmer's public profile fields only (name, district, active listings)",
    responses={404: {"description": "No such farmer"}},
)
def farmer_profile(
    farmer_id: int, current_user: CurrentUser, db: DbSession
) -> PublicFarmerProfile:
    return PublicFarmerProfile(**workspace.public_farmer_profile(db, farmer_id))


# --- quality records: inspections --------------------------------------------


def _order_for(db: DbSession, order_id: int, user: User) -> Order:
    return quality.party_order(db, order_id, user)


def _inspection_read(record, url: str | None) -> InspectionRead:
    data = InspectionRead.model_validate(record)
    data.has_attachment = record.storage_path is not None
    data.attachment_url = url
    return data


@router.get(
    "/orders/{order_id}/inspections",
    response_model=list[InspectionRead],
    summary="Quality inspections on an order (buyer or owning farmer)",
    responses={404: {"description": "Order not found, or not a party to it"}},
)
def list_inspections(
    order_id: int, current_user: CurrentUser, db: DbSession
) -> list[InspectionRead]:
    order = _order_for(db, order_id, current_user)
    return [
        _inspection_read(r, quality.inspection_attachment_url(r))
        for r in quality.list_inspections(db, order)
    ]


@router.post(
    "/orders/{order_id}/inspections",
    response_model=InspectionRead,
    status_code=status.HTTP_201_CREATED,
    summary="Record a quality inspection on an order (buyer or owning farmer)",
    responses={
        404: {"description": "Order not found, or not a party to it"},
        409: {"description": "Order not confirmed/completed"},
        422: {"description": "Unknown result or grade, or an attachment without a MIME type"},
    },
)
def add_inspection(
    order_id: int,
    payload: InspectionCreate,
    current_user: CurrentUser,
    db: DbSession,
) -> InspectionRead:
    order = lock_order(db, order_id)
    q = quality.party_order(db, order_id, current_user)
    _assert_attachment(payload.storage_path, payload.mime_type)
    record = quality.add_inspection(
        db,
        q,
        current_user,
        inspector_name=payload.inspector_name,
        result=payload.result,
        grade=payload.grade,
        notes=payload.notes,
        storage_path=payload.storage_path,
        mime_type=payload.mime_type,
        size_bytes=payload.size_bytes,
    )
    db.commit()
    db.refresh(record)
    return _inspection_read(record, quality.inspection_attachment_url(record))


# --- quality records: certificates -------------------------------------------


def _certificate_read(record, url: str | None) -> CertificateRead:
    data = CertificateRead.model_validate(record)
    data.has_attachment = record.storage_path is not None
    data.attachment_url = url
    return data


@router.get(
    "/orders/{order_id}/certificates",
    response_model=list[CertificateRead],
    summary="Certificates attached to an order (buyer or owning farmer)",
    responses={404: {"description": "Order not found, or not a party to it"}},
)
def list_certificates(
    order_id: int, current_user: CurrentUser, db: DbSession
) -> list[CertificateRead]:
    order = _order_for(db, order_id, current_user)
    return [
        _certificate_read(r, quality.certificate_attachment_url(r))
        for r in quality.list_certificates(db, order)
    ]


@router.post(
    "/orders/{order_id}/certificates",
    response_model=CertificateRead,
    status_code=status.HTTP_201_CREATED,
    summary="Attach a certificate to an order (buyer or owning farmer)",
    responses={
        404: {"description": "Order not found, or not a party to it"},
        409: {"description": "Order not confirmed/completed"},
        422: {"description": "Unknown kind, invalid validity window, or attachment without MIME"},
    },
)
def add_certificate(
    order_id: int,
    payload: CertificateCreate,
    current_user: CurrentUser,
    db: DbSession,
) -> CertificateRead:
    order = lock_order(db, order_id)
    q = quality.party_order(db, order_id, current_user)
    _assert_attachment(payload.storage_path, payload.mime_type)
    record = quality.add_certificate(
        db,
        q,
        current_user,
        kind=payload.kind,
        issuer=payload.issuer,
        reference_number=payload.reference_number,
        valid_from=payload.valid_from,
        valid_until=payload.valid_until,
        storage_path=payload.storage_path,
        mime_type=payload.mime_type,
        size_bytes=payload.size_bytes,
    )
    db.commit()
    db.refresh(record)
    return _certificate_read(record, quality.certificate_attachment_url(record))


def _assert_attachment(storage_path: str | None, mime_type: str | None) -> None:
    if storage_path and not mime_type:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="An attachment needs its mime_type",
        )
    if storage_path and not storage_path.startswith("proofs/"):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="storage_path must be an uploaded attachment under proofs/",
        )
