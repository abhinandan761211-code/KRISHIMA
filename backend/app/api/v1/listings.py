"""Crop listing endpoints (Phase 2).

Farmers own listings and can create, edit and close them. Buyers and retailers
search *active* listings by crop and district. Orders and stock reservations are
Phase 3; this module only tracks listed and available quantity in kg.
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, DbSession, require_any_role, require_roles
from app.core.crops import (
    SUPPORTED_CROPS,
    SUPPORTED_DISTRICTS,
    ListingStatus,
    normalize_crop,
    normalize_district,
)
from app.core.order_status import OrderStatus
from app.core.roles import Role
from app.core.units import QuantityUnit, to_kg
from app.models.crop_listing import CropListing
from app.models.order import Order
from app.models.user import User
from app.services import harvest as harvest_service
from app.schemas.listing import (
    ListingClosed,
    ListingCreate,
    ListingPage,
    ListingRead,
    ListingUpdate,
)

router = APIRouter(prefix="/listings", tags=["listings"])

FarmerUser = Annotated[User, Depends(require_roles(Role.FARMER))]
BuyerUser = Annotated[User, Depends(require_any_role(Role.BUYER, Role.RETAILER))]

CURRENT_YEAR = datetime.now(UTC).year
MAX_PICKUP_HORIZON_DAYS = 365


def _get_listing_or_404(db: Session, listing_id: int) -> CropListing:
    listing = db.get(CropListing, listing_id)
    if listing is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Listing not found")
    return listing


def _ensure_active(listing: CropListing) -> None:
    if listing.status == ListingStatus.CLOSED:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="Listing is closed and can no longer be modified"
        )


@router.get(
    "/crops",
    response_model=list[str],
    summary="Crops accepted by the marketplace (pilot catalogue)",
)
def list_crops() -> list[str]:
    return sorted(SUPPORTED_CROPS)


@router.get(
    "/districts",
    response_model=list[str],
    summary="Districts accepted by the marketplace (pilot catalogue)",
)
def list_districts() -> list[str]:
    return sorted(SUPPORTED_DISTRICTS)


@router.post(
    "",
    response_model=ListingRead,
    status_code=status.HTTP_201_CREATED,
    summary="Publish a crop listing (farmers only)",
    responses={
        403: {"description": "Account lacks the farmer role"},
        404: {"description": "harvest_lot_id is not one of your harvest lots"},
        409: {"description": "harvest_lot_id does not have enough stock left to list"},
    },
)
def create_listing(payload: ListingCreate, farmer: FarmerUser, db: DbSession) -> CropListing:
    if payload.pickup_date < date.today():
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="pickup_date cannot be in the past"
        )
    if (payload.pickup_date - date.today()).days > MAX_PICKUP_HORIZON_DAYS:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"pickup_date cannot be more than {MAX_PICKUP_HORIZON_DAYS} days ahead",
        )

    quantity_kg = payload.quantity_kg

    # A linked listing draws its stock from a harvest lot. Lock the lot first so two
    # concurrent listings against the same lot cannot both fit, then allocate atomically.
    if payload.harvest_lot_id is not None:
        lot = harvest_service.lock_lot(db, payload.harvest_lot_id)
        if lot is None or lot.farmer_id != farmer.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Harvest lot not found")
        if lot.crop != payload.crop:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"This listing is for {payload.crop} but the harvest lot is {lot.crop}",
            )
        harvest_service.allocate(db, lot.id, quantity_kg)

    listing = CropListing(
        farmer_id=farmer.id,
        crop=payload.crop,
        grade=payload.grade.value,
        district=payload.district,
        quantity_kg=quantity_kg,
        available_kg=quantity_kg,
        input_quantity=payload.quantity,
        input_unit=payload.unit.value,
        price_per_kg=payload.price_per_kg,
        pickup_date=payload.pickup_date,
        status=ListingStatus.ACTIVE.value,
        harvest_lot_id=payload.harvest_lot_id,
        allocated_kg=quantity_kg if payload.harvest_lot_id is not None else Decimal("0"),
    )
    db.add(listing)
    db.commit()
    db.refresh(listing)
    return listing


@router.get(
    "",
    response_model=ListingPage,
    summary="Search active listings by crop and district (buyers and retailers)",
    responses={403: {"description": "Account lacks a buyer or retailer role"}},
)
def search_listings(
    buyer: BuyerUser,
    db: DbSession,
    crop: Annotated[str | None, Query(description="Crop name, e.g. onion")] = None,
    district: Annotated[str | None, Query(description="District, e.g. Nashik")] = None,
    grade: Annotated[str | None, Query(description="Grade A, B or C")] = None,
    max_price_per_kg: Annotated[Decimal | None, Query(gt=0)] = None,
    pickup_before: Annotated[date | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ListingPage:
    conditions = [CropListing.status == ListingStatus.ACTIVE.value]
    if crop:
        conditions.append(CropListing.crop == normalize_crop(crop))
    if district:
        conditions.append(CropListing.district == normalize_district(district))
    if grade:
        try:
            conditions.append(CropListing.grade == grade.upper())
        except AttributeError:  # pragma: no cover - guard for non-str input
            raise HTTPException(422, detail="grade must be a string") from None
    if max_price_per_kg is not None:
        conditions.append(CropListing.price_per_kg <= max_price_per_kg)
    if pickup_before is not None:
        conditions.append(CropListing.pickup_date <= pickup_before)

    total = db.scalar(select(func.count()).select_from(CropListing).where(*conditions)) or 0
    items = (
        db.scalars(
            select(CropListing)
            .where(*conditions)
            .order_by(CropListing.price_per_kg.asc(), CropListing.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        .all()
    )
    return ListingPage(items=list(items), total=total, limit=limit, offset=offset)


@router.get(
    "/mine",
    response_model=ListingPage,
    summary="List the current farmer's own listings (farmers only)",
)
def my_listings(
    farmer: FarmerUser,
    db: DbSession,
    include_closed: Annotated[bool, Query(description="Include closed listings")] = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ListingPage:
    conditions = [CropListing.farmer_id == farmer.id]
    if not include_closed:
        conditions.append(CropListing.status == ListingStatus.ACTIVE.value)

    total = db.scalar(select(func.count()).select_from(CropListing).where(*conditions)) or 0
    items = db.scalars(
        select(CropListing)
        .where(*conditions)
        .order_by(CropListing.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return ListingPage(items=list(items), total=total, limit=limit, offset=offset)


@router.get(
    "/{listing_id}",
    response_model=ListingRead,
    summary="Read one listing",
    responses={404: {"description": "Listing not found, closed, or not visible to the caller"}},
)
def read_listing(listing_id: int, current_user: CurrentUser, db: DbSession) -> CropListing:
    """Active listings are readable by any signed-in account.

    Closed or inactive listings are only visible to the farmer who owns them.
    """
    listing = _get_listing_or_404(db, listing_id)
    is_owner = listing.farmer_id == current_user.id
    if listing.status != ListingStatus.ACTIVE and not is_owner:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Listing not found")
    return listing


@router.patch(
    "/{listing_id}",
    response_model=ListingRead,
    summary="Edit one of your own listings (farmers only)",
    responses={
        403: {"description": "Account lacks the farmer role"},
        404: {"description": "Listing not found or owned by another farmer"},
        409: {"description": "Listing is closed"},
    },
)
def update_listing(
    listing_id: int,
    payload: ListingUpdate,
    farmer: FarmerUser,
    db: DbSession,
) -> CropListing:
    # Lock the listing first so the committed-stock check and the write are atomic, and
    # a confirmation/cancellation that changes availability cannot interleave.
    listing = db.scalars(
        select(CropListing).where(CropListing.id == listing_id).with_for_update()
    ).first()
    if listing is None or listing.farmer_id != farmer.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Listing not found")
    _ensure_active(listing)

    if payload.grade is not None:
        listing.grade = payload.grade.value
    if payload.price_per_kg is not None:
        if payload.price_per_kg.as_tuple().exponent < -2:
            raise HTTPException(422, detail="price_per_kg supports at most 2 decimal places")
        listing.price_per_kg = payload.price_per_kg
    if payload.district is not None:
        listing.district = payload.district
    if payload.pickup_date is not None:
        if payload.pickup_date < date.today():
            raise HTTPException(422, detail="pickup_date cannot be in the past")
        if (payload.pickup_date - date.today()).days > MAX_PICKUP_HORIZON_DAYS:
            raise HTTPException(
                422, detail=f"pickup_date cannot be more than {MAX_PICKUP_HORIZON_DAYS} days ahead"
            )
        listing.pickup_date = payload.pickup_date

    if payload.quantity is not None:
        unit = QuantityUnit(payload.unit) if payload.unit else QuantityUnit(listing.input_unit)
        new_quantity_kg = to_kg(payload.quantity, unit)

        # Stock already spoken for = everything that was confirmed and not since
        # cancelled. Delivered orders still count: their goods left the farm, so a
        # listing total may never drop below them either.
        committed_kg = db.scalar(
            select(func.coalesce(func.sum(Order.quantity_kg), 0)).where(
                Order.listing_id == listing.id,
                Order.status.in_(
                    (OrderStatus.CONFIRMED.value, OrderStatus.COMPLETED.value)
                ),
            )
        ) or Decimal("0")
        if new_quantity_kg < committed_kg:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail=(
                    f"quantity cannot be lower than the {committed_kg} kg already committed "
                    "to confirmed or delivered orders"
                ),
            )

        # Grow/shrink available stock by the change in the listing total. This is
        # expressed as a relative update so it composes with whatever reservations
        # are already reflected in `available_kg`.
        delta = new_quantity_kg - listing.quantity_kg
        new_available = listing.available_kg + delta
        if new_available < 0:  # pragma: no cover - guarded by the check above
            raise HTTPException(
                status.HTTP_409_CONFLICT, detail="quantity would leave unreserved stock negative"
            )

        # A linked lot moves with the listing: growing it draws more from the lot (409
        # if the lot cannot spare it); shrinking gives the difference back.
        if listing.harvest_lot_id is not None:
            harvest_service.lock_lot(db, listing.harvest_lot_id)
            harvest_service.reallocate(db, listing.harvest_lot_id, delta)
        listing.allocated_kg = new_quantity_kg

        listing.quantity_kg = new_quantity_kg
        listing.available_kg = new_available
        listing.input_quantity = payload.quantity
        listing.input_unit = unit.value

    db.commit()
    db.refresh(listing)
    return listing


@router.post(
    "/{listing_id}/close",
    response_model=ListingClosed,
    summary="Close one of your own listings (farmers only)",
    responses={
        404: {"description": "Listing not found or owned by another farmer"},
        409: {"description": "Listing is already closed"},
    },
)
def close_listing(listing_id: int, farmer: FarmerUser, db: DbSession) -> ListingClosed:
    listing = db.scalars(
        select(CropListing).where(CropListing.id == listing_id).with_for_update()
    ).first()
    if listing is None or listing.farmer_id != farmer.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Listing not found")
    if listing.status == ListingStatus.CLOSED:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Listing is already closed")

    # Release the unsold, unreserved stock back to the harvest lot. Confirmed and
    # delivered orders stay accounted for: they remain on this closed listing, so the
    # lot keeps only that committed quantity allocated to it. ``available_kg`` is exactly
    # the unsold, unreserved stock (confirming deducts it, cancelling restores it), so the
    # release is ``quantity - available`` of committed stock left behind. Closing an
    # already-closed listing is refused above, so this release cannot run twice.
    if listing.harvest_lot_id is not None:
        harvest_service.lock_lot(db, listing.harvest_lot_id)
        released = Decimal(listing.available_kg)
        harvest_service.release(db, listing.harvest_lot_id, released)
        # What stays allocated to the lot is the stock already committed to confirmed or
        # delivered orders; nothing is left available to sell from this listing.
        listing.allocated_kg = Decimal(listing.quantity_kg) - released

    listing.status = ListingStatus.CLOSED.value
    listing.closed_at = datetime.now(UTC)
    db.commit()
    db.refresh(listing)
    return ListingClosed(
        id=listing.id,
        status=ListingStatus(listing.status),
        closed_at=listing.closed_at,
    )
