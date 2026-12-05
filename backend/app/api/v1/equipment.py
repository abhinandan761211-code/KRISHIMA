"""Equipment listings and rentals (Phase 5C).

- Equipment owners publish one listing per physical machine, edit it, and pause/resume it.
- Farmers search active equipment by type, district and dates, and request rentals.
- Only the owner confirms; confirmation locks the machine row and rejects overlapping
  confirmed rentals in the same transaction.

Visibility follows the existing convention: something the caller may not see returns 404.
Search and availability responses never expose other renters' booking details — only the
occupied date ranges.
"""

from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, DbSession, require_roles
from app.core.crops import normalize_district
from app.core.equipment import (
    OPERATOR_SERVICE_TYPES,
    EquipmentStatus,
    EquipmentType,
    PricingUnit,
    RentalStatus,
)
from app.core.roles import Role
from app.models.equipment import Equipment, EquipmentRental
from app.models.equipment_maintenance import EquipmentMaintenance
from app.models.user import User
from app.schemas.equipment import (
    BookedRange,
    EquipmentAvailability,
    EquipmentCreate,
    EquipmentDetail,
    EquipmentPage,
    EquipmentRead,
    EquipmentTypesResponse,
    EquipmentUpdate,
    MaintenanceCreate,
    MaintenanceRead,
    RentalCreate,
    RentalPage,
    RentalRead,
)
from app.services import equipment_maintenance as maintenance_service
from app.services.equipment import (
    assert_bookable,
    booked_ranges,
    cancel_rental,
    complete_rental,
    confirm_rental,
    is_available,
    lock_equipment,
    quote_hourly,
    quote_total,
    today_utc,
)

router = APIRouter(tags=["equipment"])

OwnerUser = Annotated[User, Depends(require_roles(Role.EQUIPMENT_OWNER))]
FarmerUser = Annotated[User, Depends(require_roles(Role.FARMER))]

DEFAULT_WINDOW_DAYS = 60


def _equipment_or_404(db: Session, equipment_id: int) -> Equipment:
    equipment = db.get(Equipment, equipment_id)
    if equipment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Equipment not found")
    return equipment


def _equipment_read(equipment: Equipment) -> EquipmentRead:
    data = EquipmentRead.model_validate(equipment)
    data.requires_service_quote = EquipmentType(equipment.equipment_type) in OPERATOR_SERVICE_TYPES
    return data


def _detail_read(db: Session, equipment: Equipment) -> EquipmentDetail:
    data = EquipmentDetail.model_validate(equipment)
    data.requires_service_quote = EquipmentType(equipment.equipment_type) in OPERATOR_SERVICE_TYPES
    return data


def _owned_equipment(db: Session, equipment_id: int, owner_id: int) -> Equipment:
    equipment = _equipment_or_404(db, equipment_id)
    if equipment.owner_id != owner_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Equipment not found")
    return equipment


def _rental_or_404(db: Session, rental_id: int) -> EquipmentRental:
    rental = db.get(EquipmentRental, rental_id)
    if rental is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Rental not found")
    return rental


def _rental_role(user: User, rental: EquipmentRental) -> str:
    if rental.owner_id == user.id:
        return "owner"
    if rental.renter_id == user.id:
        return "renter"
    raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Rental not found")


def _availability(db: Session, equipment: Equipment, start: date, end: date) -> EquipmentAvailability:
    booked = booked_ranges(db, equipment.id, within_start=start, within_end=end)
    # Maintenance blocks the same dates as a rental. Only the *dates* are exposed, never
    # the reason, so a renter cannot read the owner's internal notes.
    maintenance = maintenance_service.maintenance_ranges(
        db, equipment.id, within_start=start, within_end=end
    )
    free_of_rentals = is_available(db, equipment.id, start, end)
    return EquipmentAvailability(
        equipment_id=equipment.id,
        window_start=start,
        window_end=end,
        available=free_of_rentals and not maintenance,
        # Date ranges only — never who booked them.
        booked=[BookedRange(start_date=s, end_date=e) for s, e in booked],
        maintenance=[BookedRange(**m) for m in maintenance],
    )


# --- reference --------------------------------------------------------------


@router.get(
    "/equipment/types",
    response_model=EquipmentTypesResponse,
    summary="Equipment types accepted by the marketplace",
)
def list_equipment_types() -> EquipmentTypesResponse:
    return EquipmentTypesResponse(types=[t.value for t in EquipmentType])


# --- farmer: search and rentals --------------------------------------------


@router.get(
    "/equipment",
    response_model=EquipmentPage,
    summary="Search active equipment by type, district and dates (farmers)",
    responses={403: {"description": "Account lacks the farmer role"}},
)
def search_equipment(
    farmer: FarmerUser,
    db: DbSession,
    equipment_type: Annotated[EquipmentType | None, Query()] = None,
    district: Annotated[str | None, Query()] = None,
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> EquipmentPage:
    if (start_date is None) != (end_date is None):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="provide both start_date and end_date, or neither",
        )
    if start_date and end_date and end_date <= start_date:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="end_date must be after start_date"
        )

    conditions = [Equipment.status == EquipmentStatus.ACTIVE.value]
    if equipment_type:
        conditions.append(Equipment.equipment_type == equipment_type.value)
    if district:
        conditions.append(Equipment.district == normalize_district(district))

    if start_date and end_date:
        # Exclude machines with a confirmed rental overlapping the window. Pending
        # requests do not block availability.
        busy = (
            select(EquipmentRental.equipment_id)
            .where(
                EquipmentRental.status == RentalStatus.CONFIRMED.value,
                EquipmentRental.start_date < end_date,
                EquipmentRental.end_date > start_date,
            )
            .subquery()
        )
        conditions.append(~Equipment.id.in_(select(busy.c.equipment_id)))
        # A machine under maintenance is not available either — the same exclusion a
        # confirmed rental gets, so a farmer never books a machine being serviced.
        servicing = (
            select(EquipmentMaintenance.equipment_id)
            .where(
                EquipmentMaintenance.status == "scheduled",
                EquipmentMaintenance.start_date < end_date,
                EquipmentMaintenance.end_date > start_date,
            )
            .subquery()
        )
        conditions.append(~Equipment.id.in_(select(servicing.c.equipment_id)))

    total = db.scalar(select(func.count()).select_from(Equipment).where(*conditions)) or 0
    items = db.scalars(
        select(Equipment)
        .where(*conditions)
        .order_by(Equipment.daily_rate.asc(), Equipment.id.asc())
        .limit(limit)
        .offset(offset)
    ).all()
    return EquipmentPage(
        items=[_equipment_read(e) for e in items], total=total, limit=limit, offset=offset
    )


@router.get(
    "/equipment/{equipment_id}",
    response_model=EquipmentDetail,
    summary="Read a machine with its availability for a date window (farmers)",
    responses={404: {"description": "Equipment not found, paused, or not visible"}},
)
def read_equipment(
    equipment_id: int,
    farmer: FarmerUser,
    db: DbSession,
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> EquipmentDetail:
    equipment = _equipment_or_404(db, equipment_id)
    if equipment.status != EquipmentStatus.ACTIVE.value:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Equipment not found")

    today = today_utc()
    window_start = start_date or today
    window_end = end_date or (window_start + timedelta(days=DEFAULT_WINDOW_DAYS))
    if window_end <= window_start:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="end_date must be after start_date"
        )
    if (window_end - window_start).days > 366:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="availability window is too long"
        )

    detail = _detail_read(db, equipment)
    detail.availability = _availability(db, equipment, window_start, window_end)
    return detail


@router.post(
    "/equipment-rentals",
    response_model=RentalRead,
    status_code=status.HTTP_201_CREATED,
    summary="Request a rental (farmers)",
    responses={
        404: {"description": "Equipment not found or paused"},
        409: {"description": "Those dates are already confirmed for this machine"},
        422: {"description": "Invalid date range"},
    },
)
def request_rental(
    payload: RentalCreate, farmer: FarmerUser, db: DbSession
) -> EquipmentRental:
    equipment = db.get(Equipment, payload.equipment_id)
    if equipment is None or equipment.status != EquipmentStatus.ACTIVE.value:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Equipment not found")

    if payload.start_date < today_utc():
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="start_date cannot be in the past"
        )

    # Operator-led services (e.g. drone spraying) are a job priced by quote, not a machine a
    # farmer self-rents. Refuse an hourly/daily self-rental so the service-quote route is the
    # only way in; the owner's service quote already carries the agreed price.
    if EquipmentType(equipment.equipment_type) in OPERATOR_SERVICE_TYPES:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                "This is an operator-led service (e.g. drone spraying). Request a service "
                "quote instead of booking the machine directly."
            ),
        )

    # Fail fast with a clear message when the dates are already taken. This is a
    # courtesy check only — confirmation re-checks under the row lock.
    assert_bookable(db, equipment, payload.start_date, payload.end_date)
    # Maintenance blocks bookings just as a confirmed rental does.
    maintenance_service.assert_not_under_maintenance(
        db, equipment.id, payload.start_date, payload.end_date
    )

    days = payload.days
    pricing_unit = payload.pricing_unit or PricingUnit.DAY
    if pricing_unit == PricingUnit.HOUR:
        if equipment.hourly_rate is None:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail="This machine has no hourly rate; book it by the day",
            )
        total = quote_hourly(equipment.hourly_rate, payload.hours or 0, equipment.minimum_hours)
    else:
        total = quote_total(equipment.daily_rate, days)

    rental = EquipmentRental(
        equipment_id=equipment.id,
        renter_id=farmer.id,
        owner_id=equipment.owner_id,
        equipment_name=equipment.name,
        equipment_type=equipment.equipment_type,
        district=equipment.district,
        # Quote snapshot: later rate edits do not change this booking.
        daily_rate=equipment.daily_rate,
        total_amount=total,
        pricing_unit=pricing_unit.value,
        hourly_rate=equipment.hourly_rate if pricing_unit == PricingUnit.HOUR else None,
        rented_hours=payload.hours if pricing_unit == PricingUnit.HOUR else None,
        start_date=payload.start_date,
        end_date=payload.end_date,
        status=RentalStatus.REQUESTED.value,
    )
    db.add(rental)
    db.commit()
    db.refresh(rental)
    return rental


@router.get(
    "/equipment-rentals/mine",
    response_model=RentalPage,
    summary="List your own rental requests and bookings (farmers)",
)
def my_rentals(
    farmer: FarmerUser,
    db: DbSession,
    status_filter: Annotated[RentalStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RentalPage:
    conditions = [EquipmentRental.renter_id == farmer.id]
    if status_filter:
        conditions.append(EquipmentRental.status == status_filter.value)
    total = db.scalar(select(func.count()).select_from(EquipmentRental).where(*conditions)) or 0
    items = db.scalars(
        select(EquipmentRental)
        .where(*conditions)
        .order_by(EquipmentRental.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return RentalPage(items=list(items), total=total, limit=limit, offset=offset)


# --- owner: manage listings -------------------------------------------------


@router.post(
    "/equipment",
    response_model=EquipmentRead,
    status_code=status.HTTP_201_CREATED,
    summary="Publish a machine (equipment owners)",
    responses={403: {"description": "Account lacks the equipment_owner role"}},
)
def create_equipment(payload: EquipmentCreate, owner: OwnerUser, db: DbSession) -> Equipment:
    equipment = Equipment(
        owner_id=owner.id,
        name=payload.name,
        equipment_type=payload.equipment_type.value,
        district=payload.district,
        description=payload.description,
        daily_rate=payload.daily_rate,
        hourly_rate=payload.hourly_rate,
        minimum_hours=payload.minimum_hours,
        status=EquipmentStatus.ACTIVE.value,
    )
    db.add(equipment)
    db.commit()
    db.refresh(equipment)
    return _equipment_read(equipment)


@router.get(
    "/equipment/mine/manage",
    response_model=EquipmentPage,
    summary="List the owner's own listings",
)
def my_equipment(
    owner: OwnerUser,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> EquipmentPage:
    conditions = [Equipment.owner_id == owner.id]
    total = db.scalar(select(func.count()).select_from(Equipment).where(*conditions)) or 0
    items = db.scalars(
        select(Equipment)
        .where(*conditions)
        .order_by(Equipment.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return EquipmentPage(
        items=[_equipment_read(e) for e in items], total=total, limit=limit, offset=offset
    )


@router.patch(
    "/equipment/{equipment_id}",
    response_model=EquipmentRead,
    summary="Edit or pause/resume your machine (equipment owners)",
    responses={
        404: {"description": "Equipment not found or owned by another account"},
    },
)
def update_equipment(
    equipment_id: int, payload: EquipmentUpdate, owner: OwnerUser, db: DbSession
) -> Equipment:
    # Lock first so a pause cannot interleave with a confirmation for the same machine.
    lock_equipment(db, equipment_id)
    equipment = _owned_equipment(db, equipment_id, owner.id)

    if payload.name is not None:
        equipment.name = " ".join(payload.name.split())
    if payload.equipment_type is not None:
        equipment.equipment_type = payload.equipment_type.value
    if payload.district is not None:
        equipment.district = payload.district
    if "description" in payload.model_fields_set:
        equipment.description = payload.description
    if payload.daily_rate is not None:
        if payload.daily_rate.as_tuple().exponent < -2:
            raise HTTPException(422, detail="daily_rate supports at most 2 decimal places")
        equipment.daily_rate = payload.daily_rate
    if "hourly_rate" in payload.model_fields_set:
        if payload.hourly_rate is not None and payload.hourly_rate.as_tuple().exponent < -2:
            raise HTTPException(422, detail="hourly_rate supports at most 2 decimal places")
        equipment.hourly_rate = payload.hourly_rate
    if "minimum_hours" in payload.model_fields_set:
        equipment.minimum_hours = payload.minimum_hours
    if payload.status is not None:
        # Pausing blocks new bookings and confirmations; existing confirmations remain.
        equipment.status = payload.status.value

    db.commit()
    db.refresh(equipment)
    return _equipment_read(equipment)


@router.get(
    "/equipment/{equipment_id}/calendar",
    response_model=EquipmentAvailability,
    summary="Booked date ranges for your machine (owner)",
    responses={404: {"description": "Equipment not found or not yours"}},
)
def equipment_calendar(
    equipment_id: int,
    owner: OwnerUser,
    db: DbSession,
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> EquipmentAvailability:
    equipment = _owned_equipment(db, equipment_id, owner.id)
    today = today_utc()
    window_start = start_date or today
    window_end = end_date or (window_start + timedelta(days=DEFAULT_WINDOW_DAYS))
    if window_end <= window_start:
        raise HTTPException(422, detail="end_date must be after start_date")
    return _availability(db, equipment, window_start, window_end)


# --- rentals: owner decisions ----------------------------------------------


@router.get(
    "/equipment-rentals/owner",
    response_model=RentalPage,
    summary="Rental requests for the owner's machines",
)
def owner_rentals(
    owner: OwnerUser,
    db: DbSession,
    status_filter: Annotated[RentalStatus | None, Query(alias="status")] = None,
    equipment_id: Annotated[int | None, Query(gt=0)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RentalPage:
    conditions = [EquipmentRental.owner_id == owner.id]
    if status_filter:
        conditions.append(EquipmentRental.status == status_filter.value)
    if equipment_id:
        conditions.append(EquipmentRental.equipment_id == equipment_id)
    total = db.scalar(select(func.count()).select_from(EquipmentRental).where(*conditions)) or 0
    items = db.scalars(
        select(EquipmentRental)
        .where(*conditions)
        .order_by(EquipmentRental.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return RentalPage(items=list(items), total=total, limit=limit, offset=offset)


@router.post(
    "/equipment-rentals/{rental_id}/confirm",
    response_model=RentalRead,
    summary="Confirm a rental request (owning equipment owner)",
    responses={
        404: {"description": "Rental not found or not on your machine"},
        409: {"description": "Dates already booked, machine paused, or rental cancelled"},
    },
)
def confirm(rental_id: int, owner: OwnerUser, db: DbSession) -> EquipmentRental:
    rental = _rental_or_404(db, rental_id)
    if rental.owner_id != owner.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Rental not found")

    confirm_rental(db, rental, owner.id)
    db.commit()
    db.refresh(rental)
    return rental


@router.get(
    "/equipment-rentals/{rental_id}",
    response_model=RentalRead,
    summary="Read a rental (renter or owning equipment owner)",
    responses={404: {"description": "Rental not found or not visible to the caller"}},
)
def read_rental(rental_id: int, current_user: CurrentUser, db: DbSession) -> EquipmentRental:
    rental = _rental_or_404(db, rental_id)
    _rental_role(current_user, rental)
    return rental


@router.post(
    "/equipment-rentals/{rental_id}/cancel",
    response_model=RentalRead,
    summary="Cancel a confirmed rental before its start date (either party)",
    responses={
        404: {"description": "Rental not found or not visible to the caller"},
        409: {"description": "Already cancelled, pending, or the start date has arrived"},
    },
)
def cancel(rental_id: int, current_user: CurrentUser, db: DbSession) -> EquipmentRental:
    rental = _rental_or_404(db, rental_id)
    role = _rental_role(current_user, rental)
    if rental.status == RentalStatus.REQUESTED.value:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail="Only confirmed rentals can be cancelled; this request is still pending",
        )
    cancel_rental(db, rental, "owner" if role == "owner" else "renter")
    db.commit()
    db.refresh(rental)
    return rental


@router.post(
    "/equipment-rentals/{rental_id}/complete",
    response_model=RentalRead,
    summary="Return / complete a confirmed rental, freeing its dates (either party)",
    responses={
        200: {"description": "Already completed — returned unchanged"},
        404: {"description": "Rental not found or not visible to the caller"},
        409: {"description": "Not confirmed, cancelled, or the rental has not started yet"},
    },
)
def complete(rental_id: int, current_user: CurrentUser, db: DbSession) -> EquipmentRental:
    """Close a rental on return. Only ``confirmed`` rentals block the calendar, so this frees
    the dates for other renters without touching any unrelated reservation."""
    rental = _rental_or_404(db, rental_id)
    role = _rental_role(current_user, rental)
    complete_rental(db, rental, "owner" if role == "owner" else "renter")
    db.commit()
    db.refresh(rental)
    return rental


# --- maintenance blocks (Phase 31) -------------------------------------------
#
# Owner-only, on their own machine. Dates are half-open like rentals, and the equipment
# row lock is taken before any overlap decision, so scheduling and confirming a rental
# cannot both succeed for overlapping dates.


@router.get(
    "/equipment/{equipment_id}/maintenance",
    response_model=list[MaintenanceRead],
    summary="Maintenance history for your own machine, cancelled blocks included (owner)",
    responses={404: {"description": "Equipment not found, or not yours"}},
)
def list_maintenance(
    equipment_id: int,
    owner: OwnerUser,
    db: DbSession,
    status_filter: Annotated[str | None, Query(alias="status", pattern="^(scheduled|cancelled)$")] = None,
) -> list[MaintenanceRead]:
    equipment = maintenance_service.owned_equipment(db, equipment_id, owner)
    blocks = maintenance_service.list_blocks(db, equipment_id=equipment.id)
    if status_filter is not None:
        blocks = [b for b in blocks if b.status == status_filter]
    return [MaintenanceRead.model_validate(b) for b in blocks]


@router.post(
    "/equipment/{equipment_id}/maintenance",
    response_model=MaintenanceRead,
    status_code=status.HTTP_201_CREATED,
    summary="Schedule maintenance on your own machine (owner)",
    responses={
        404: {"description": "Equipment not found, or not yours"},
        409: {
            "description": (
                "These dates overlap a confirmed rental, or another active maintenance block"
            )
        },
        422: {"description": "end_date must be after start_date"},
    },
)
def schedule_maintenance(
    equipment_id: int, payload: MaintenanceCreate, owner: OwnerUser, db: DbSession
) -> MaintenanceRead:
    block = maintenance_service.schedule_maintenance(
        db,
        owner,
        equipment_id=equipment_id,
        reason=payload.reason,
        start=payload.start_date,
        end=payload.end_date,
    )
    db.commit()
    db.refresh(block)
    return MaintenanceRead.model_validate(block)


@router.post(
    "/equipment/maintenance/{maintenance_id}/cancel",
    response_model=MaintenanceRead,
    summary="Cancel a maintenance block, releasing its dates (owner)",
    responses={404: {"description": "Maintenance block not found, or not yours"}},
)
def cancel_maintenance(
    maintenance_id: int, owner: OwnerUser, db: DbSession
) -> MaintenanceRead:
    block = maintenance_service.cancel_maintenance(db, owner, maintenance_id=maintenance_id)
    db.commit()
    db.refresh(block)
    return MaintenanceRead.model_validate(block)


@router.get(
    "/equipment/{equipment_id}/availability",
    response_model=EquipmentAvailability,
    summary="Availability for a renter: booked and maintenance date ranges (farmer)",
    responses={404: {"description": "Equipment not found or not active"}},
)
def renter_availability(
    equipment_id: int,
    farmer: FarmerUser,
    db: DbSession,
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> EquipmentAvailability:
    """The same calendar the owner sees, minus every internal note.

    Maintenance windows are reported as date ranges only — a farmer learns that the
    machine is unavailable, never why.
    """
    equipment = db.get(Equipment, equipment_id)
    if equipment is None or equipment.status != EquipmentStatus.ACTIVE.value:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Equipment not found")

    today = today_utc()
    start = start_date or today
    end = end_date or (start + timedelta(days=DEFAULT_WINDOW_DAYS))
    if end <= start:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="end_date must be after start_date"
        )
    return _availability(db, equipment, start, end)
