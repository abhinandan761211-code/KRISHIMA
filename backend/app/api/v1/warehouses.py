"""Warehouse storage listings and bookings (Phase 5A).

- Operators create and manage **their own** warehouses.
- Farmers, buyers and retailers browse active warehouses and request storage.
- Operators confirm requests, which reserves **concurrent** capacity.

Record-level access follows the existing convention: a warehouse or booking the
caller may not see returns 404, never 403, so ids are not confirmed to strangers.
"""

from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, DbSession, require_any_role, require_roles
from app.core.capacity import BookingStatus, StorageType, compute_occupancy
from app.core.roles import Role
from app.models.user import User
from app.models.warehouse import Warehouse, WarehouseBooking
from app.models.warehouse_stock import StockLot
from app.schemas.warehouse import (
    BookingCreate,
    BookingPage,
    BookingRead,
    OccupancyDay,
    RequesterStorageSummary,
    StockDispatchCreate,
    StockLotCreate,
    StockLotPage,
    StockLotRead,
    StockMovementPage,
    StockMovementRead,
    WarehouseAvailability,
    WarehouseCreate,
    WarehouseDetail,
    WarehousePage,
    WarehouseRead,
    WarehouseStockSummary,
    WarehouseUpdate,
)
from app.services import warehouse_stock as stock_service
from app.services.warehouses import (
    booking_total,
    cancel_booking,
    confirm_booking,
    confirmed_ranges,
    lock_warehouse,
    today_utc,
)

router = APIRouter(tags=["warehouses"])

OperatorUser = Annotated[User, Depends(require_roles(Role.WAREHOUSE_OPERATOR))]
# Roles allowed to browse and book storage, per the Phase 5A brief.
StorageCustomer = Annotated[User, Depends(require_any_role(Role.FARMER, Role.BUYER, Role.RETAILER))]

AVAILABILITY_WINDOW_DAYS = 60


def _warehouse_or_404(db: Session, warehouse_id: int) -> Warehouse:
    warehouse = db.get(Warehouse, warehouse_id)
    if warehouse is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Warehouse not found")
    return warehouse


def _owned_warehouse(db: Session, warehouse_id: int, operator_id: int) -> Warehouse:
    warehouse = _warehouse_or_404(db, warehouse_id)
    if warehouse.operator_id != operator_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Warehouse not found")
    return warehouse


def _booking_or_404(db: Session, booking_id: int) -> WarehouseBooking:
    booking = db.get(WarehouseBooking, booking_id)
    if booking is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Booking not found")
    return booking


def _booking_role(user: User, booking: WarehouseBooking, db: Session) -> str:
    """'requester' or 'operator' if the user may see this booking, else 404."""
    if booking.requester_id == user.id:
        return "requester"
    warehouse = db.get(Warehouse, booking.warehouse_id)
    if warehouse is not None and warehouse.operator_id == user.id:
        return "operator"
    raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Booking not found")


def _availability(db: Session, warehouse: Warehouse, start: date, end: date) -> WarehouseAvailability:
    ranges = [
        r
        for r in confirmed_ranges(db, warehouse.id)
        if r[0] < end and start < r[1]
    ]
    occupancy = compute_occupancy(ranges, within_start=start, within_end=end)
    days: list[OccupancyDay] = []
    cursor = start
    while cursor < end:
        used = occupancy.per_day.get(cursor, Decimal("0"))
        days.append(
            OccupancyDay(
                day=cursor,
                occupied_kg=used,
                free_kg=max(Decimal("0"), warehouse.capacity_kg - used),
            )
        )
        cursor += timedelta(days=1)
    peak_free = max(Decimal("0"), warehouse.capacity_kg - occupancy.peak_kg)
    return WarehouseAvailability(
        warehouse_id=warehouse.id,
        capacity_kg=warehouse.capacity_kg,
        peak_occupied_kg=occupancy.peak_kg,
        peak_free_kg=peak_free,
        window_start=start,
        window_end=end,
        days=days,
    )


# --- browsing (storage customers) -------------------------------------------


@router.get(
    "/warehouses",
    response_model=WarehousePage,
    summary="Browse active warehouses (farmers, buyers and retailers)",
    responses={403: {"description": "Account lacks a farmer, buyer or retailer role"}},
)
def search_warehouses(
    customer: StorageCustomer,
    db: DbSession,
    district: Annotated[str | None, Query()] = None,
    storage_type: Annotated[StorageType | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> WarehousePage:
    conditions = [Warehouse.is_active.is_(True)]
    if district:
        conditions.append(Warehouse.district == " ".join(district.strip().lower().split()))
    if storage_type:
        conditions.append(Warehouse.storage_type == storage_type.value)

    total = db.scalar(select(func.count()).select_from(Warehouse).where(*conditions)) or 0
    items = db.scalars(
        select(Warehouse)
        .where(*conditions)
        .order_by(Warehouse.rate_per_kg_per_day.asc(), Warehouse.id.asc())
        .limit(limit)
        .offset(offset)
    ).all()
    return WarehousePage(items=list(items), total=total, limit=limit, offset=offset)


@router.get(
    "/warehouses/{warehouse_id}",
    response_model=WarehouseDetail,
    summary="Read a warehouse with a concurrent-occupancy summary",
)
def read_warehouse(
    warehouse_id: int,
    customer: StorageCustomer,
    db: DbSession,
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> WarehouseDetail:
    warehouse = _warehouse_or_404(db, warehouse_id)
    if not warehouse.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Warehouse not found")

    today = today_utc()
    window_start = start_date or today
    window_end = end_date or (window_start + timedelta(days=AVAILABILITY_WINDOW_DAYS))
    if window_end <= window_start:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="end_date must be after start_date"
        )
    if (window_end - window_start).days > 366:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="availability window is too long"
        )

    detail = WarehouseDetail.model_validate(warehouse)
    detail.availability = _availability(db, warehouse, window_start, window_end)
    return detail


# --- operator: manage listings ----------------------------------------------


@router.post(
    "/warehouses",
    response_model=WarehouseRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a storage listing (warehouse operators)",
    responses={403: {"description": "Account lacks the warehouse_operator role"}},
)
def create_warehouse(payload: WarehouseCreate, operator: OperatorUser, db: DbSession) -> Warehouse:
    warehouse = Warehouse(
        operator_id=operator.id,
        name=payload.name,
        description=payload.description,
        district=payload.district,
        storage_type=payload.storage_type.value,
        capacity_kg=payload.capacity_kg,
        rate_per_kg_per_day=payload.rate_per_kg_per_day,
        is_active=True,
    )
    db.add(warehouse)
    db.commit()
    db.refresh(warehouse)
    return warehouse


@router.get(
    "/warehouses/mine/manage",
    response_model=WarehousePage,
    summary="List the operator's own warehouses",
)
def my_warehouses(
    operator: OperatorUser,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> WarehousePage:
    conditions = [Warehouse.operator_id == operator.id]
    total = db.scalar(select(func.count()).select_from(Warehouse).where(*conditions)) or 0
    items = db.scalars(
        select(Warehouse).where(*conditions).order_by(Warehouse.id.desc()).limit(limit).offset(offset)
    ).all()
    return WarehousePage(items=list(items), total=total, limit=limit, offset=offset)


@router.patch(
    "/warehouses/{warehouse_id}",
    response_model=WarehouseRead,
    summary="Edit your own warehouse (operators)",
    responses={
        404: {"description": "Warehouse not found or owned by another operator"},
        409: {"description": "New capacity is below existing confirmed bookings"},
    },
)
def update_warehouse(
    warehouse_id: int, payload: WarehouseUpdate, operator: OperatorUser, db: DbSession
) -> Warehouse:
    # Lock so a capacity edit cannot race a confirmation for the same warehouse.
    lock_warehouse(db, warehouse_id)
    warehouse = _owned_warehouse(db, warehouse_id, operator.id)

    if payload.name is not None:
        warehouse.name = " ".join(payload.name.split())
    if "description" in payload.model_fields_set:
        warehouse.description = payload.description
    if payload.district is not None:
        warehouse.district = payload.district
    if payload.storage_type is not None:
        warehouse.storage_type = payload.storage_type.value
    if payload.rate_per_kg_per_day is not None:
        if payload.rate_per_kg_per_day.as_tuple().exponent < -2:
            raise HTTPException(422, detail="rate_per_kg_per_day supports 2 decimal places")
        warehouse.rate_per_kg_per_day = payload.rate_per_kg_per_day
    if payload.is_active is not None:
        warehouse.is_active = payload.is_active

    if payload.capacity_kg is not None:
        # A reduced capacity must still fit every confirmed booking, measured as
        # peak concurrent occupancy (not the sum across non-overlapping dates).
        peak = compute_occupancy(confirmed_ranges(db, warehouse.id)).peak_kg
        if payload.capacity_kg < peak:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail=(
                    f"capacity cannot be lower than {peak} kg, the peak concurrent amount "
                    "already confirmed for this warehouse"
                ),
            )
        # ...and must also cover what is physically on the floor right now, which booked
        # capacity alone does not capture: stock can outlive the booking it arrived under.
        stock_service.assert_capacity_covers_stock(db, warehouse, payload.capacity_kg)
        warehouse.capacity_kg = payload.capacity_kg

    db.commit()
    db.refresh(warehouse)
    return warehouse


# --- bookings: requesters ---------------------------------------------------


@router.post(
    "/warehouse-bookings",
    response_model=BookingRead,
    status_code=status.HTTP_201_CREATED,
    summary="Request storage (farmers, buyers and retailers)",
    responses={
        403: {"description": "Account lacks a farmer, buyer or retailer role"},
        404: {"description": "Warehouse not found or inactive"},
        422: {"description": "Invalid dates, or quantity exceeds total capacity"},
    },
)
def request_booking(payload: BookingCreate, customer: StorageCustomer, db: DbSession) -> WarehouseBooking:
    warehouse = db.get(Warehouse, payload.warehouse_id)
    if warehouse is None or not warehouse.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Warehouse not found")

    today = today_utc()
    if payload.start_date < today:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="start_date cannot be in the past"
        )
    if payload.quantity_kg > warehouse.capacity_kg:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"quantity_kg exceeds the warehouse's total capacity of {warehouse.capacity_kg} kg"
            ),
        )

    days = payload.days
    booking = WarehouseBooking(
        warehouse_id=warehouse.id,
        requester_id=customer.id,
        warehouse_name=warehouse.name,
        quantity_kg=payload.quantity_kg,
        # Quoted at request time; later rate edits do not change this booking.
        rate_per_kg_per_day=warehouse.rate_per_kg_per_day,
        total_amount=booking_total(payload.quantity_kg, warehouse.rate_per_kg_per_day, days),
        start_date=payload.start_date,
        end_date=payload.end_date,
        status=BookingStatus.REQUESTED.value,
    )
    db.add(booking)
    db.commit()
    db.refresh(booking)
    return booking


@router.get(
    "/warehouse-bookings/mine",
    response_model=BookingPage,
    summary="List your own storage bookings",
)
def my_bookings(
    customer: StorageCustomer,
    db: DbSession,
    status_filter: Annotated[BookingStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> BookingPage:
    conditions = [WarehouseBooking.requester_id == customer.id]
    if status_filter:
        conditions.append(WarehouseBooking.status == status_filter.value)
    total = db.scalar(select(func.count()).select_from(WarehouseBooking).where(*conditions)) or 0
    items = db.scalars(
        select(WarehouseBooking)
        .where(*conditions)
        .order_by(WarehouseBooking.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return BookingPage(items=list(items), total=total, limit=limit, offset=offset)


@router.get(
    "/warehouse-bookings/operator",
    response_model=BookingPage,
    summary="List bookings made against the operator's warehouses",
)
def operator_bookings(
    operator: OperatorUser,
    db: DbSession,
    status_filter: Annotated[BookingStatus | None, Query(alias="status")] = None,
    warehouse_id: Annotated[int | None, Query(gt=0)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> BookingPage:
    stmt = (
        select(WarehouseBooking)
        .join(Warehouse, Warehouse.id == WarehouseBooking.warehouse_id)
        .where(Warehouse.operator_id == operator.id)
    )
    count_stmt = (
        select(func.count())
        .select_from(WarehouseBooking)
        .join(Warehouse, Warehouse.id == WarehouseBooking.warehouse_id)
        .where(Warehouse.operator_id == operator.id)
    )
    if status_filter:
        stmt = stmt.where(WarehouseBooking.status == status_filter.value)
        count_stmt = count_stmt.where(WarehouseBooking.status == status_filter.value)
    if warehouse_id:
        stmt = stmt.where(WarehouseBooking.warehouse_id == warehouse_id)
        count_stmt = count_stmt.where(WarehouseBooking.warehouse_id == warehouse_id)

    total = db.scalar(count_stmt) or 0
    items = db.scalars(
        stmt.order_by(WarehouseBooking.id.desc()).limit(limit).offset(offset)
    ).all()
    return BookingPage(items=list(items), total=total, limit=limit, offset=offset)


@router.get(
    "/warehouse-bookings/{booking_id}",
    response_model=BookingRead,
    summary="Read a booking (requester or warehouse operator)",
    responses={404: {"description": "Booking not found or not visible to the caller"}},
)
def read_booking(booking_id: int, current_user: CurrentUser, db: DbSession) -> WarehouseBooking:
    booking = _booking_or_404(db, booking_id)
    _booking_role(current_user, booking, db)
    return booking


@router.post(
    "/warehouse-bookings/{booking_id}/cancel",
    response_model=BookingRead,
    summary="Cancel a booking before its start date (requester or operator)",
    responses={
        404: {"description": "Booking not found or not visible to the caller"},
        409: {"description": "Already cancelled, or the start date has arrived"},
    },
)
def cancel(booking_id: int, current_user: CurrentUser, db: DbSession) -> WarehouseBooking:
    # Lock the warehouse row so cancellation and a concurrent confirmation serialise.
    booking = _booking_or_404(db, booking_id)
    lock_warehouse(db, booking.warehouse_id)
    db.refresh(booking)

    role = _booking_role(current_user, booking, db)
    cancelled = cancel_booking(db, booking, current_user, role)
    db.commit()
    db.refresh(cancelled)
    return cancelled


@router.post(
    "/warehouse-bookings/{booking_id}/confirm",
    response_model=BookingRead,
    summary="Confirm a booking and reserve capacity (owning operator)",
    responses={
        404: {"description": "Booking not found or not on this operator's warehouse"},
        409: {"description": "Insufficient concurrent capacity, inactive warehouse, or cancelled"},
    },
)
def confirm(booking_id: int, operator: OperatorUser, db: DbSession) -> WarehouseBooking:
    booking = _booking_or_404(db, booking_id)
    warehouse = db.get(Warehouse, booking.warehouse_id)
    if warehouse is None or warehouse.operator_id != operator.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Booking not found")

    confirm_booking(db, booking, operator)
    db.commit()
    db.refresh(booking)
    return booking

# --- physical stock: inward / outward (Phase 28) ------------------------------
#
# Ownership and visibility reuse the booking rules above: an operator sees only stock on
# their own warehouses, and a customer sees only stock received against their own
# bookings. Anything else is a 404, never a 403, so ids are not confirmed to strangers.


def _lot_read(db: Session, lot: StockLot) -> StockLotRead:
    return StockLotRead(
        id=lot.id,
        booking_id=lot.booking_id,
        warehouse_id=lot.warehouse_id,
        requester_id=lot.requester_id,
        crop=lot.crop,
        grade=lot.grade,
        received_kg=lot.received_kg,
        remaining_kg=stock_service.lot_remaining_kg(db, lot),
        received_by=lot.received_by,
        created_at=lot.created_at,
    )


@router.post(
    "/warehouse-bookings/{booking_id}/stock",
    response_model=StockLotRead,
    status_code=status.HTTP_201_CREATED,
    summary="Receive a crop lot against a confirmed booking (owning operator)",
    responses={
        200: {"description": "Replay of an idempotent receipt; returns the original lot"},
        404: {"description": "Booking not found or not on this operator's warehouse"},
        409: {
            "description": (
                "Booking not confirmed, or the booking's reserved quantity or the "
                "warehouse's physical capacity would be exceeded"
            )
        },
    },
)
def receive_stock(
    booking_id: int, payload: StockLotCreate, operator: OperatorUser, db: DbSession
) -> StockLotRead:
    """Both capacity checks and the movement commit together (the service flushes, we commit)."""
    receipt = stock_service.receive_lot(
        db,
        operator,
        booking_id=booking_id,
        crop=payload.crop,
        grade=payload.grade,
        quantity_kg=payload.quantity_kg,
        idempotency_key=payload.idempotency_key,
    )
    db.commit()
    db.refresh(receipt.lot)
    return _lot_read(db, receipt.lot)


@router.post(
    "/warehouse-stock-lots/{lot_id}/dispatch",
    response_model=StockLotRead,
    status_code=status.HTTP_201_CREATED,
    summary="Dispatch part or all of a received lot (owning operator)",
    responses={
        200: {"description": "Replay of an idempotent dispatch"},
        404: {"description": "Lot not found or not on this operator's warehouse"},
        409: {"description": "Quantity exceeds the lot's remaining stock"},
    },
)
def dispatch_stock(
    lot_id: int, payload: StockDispatchCreate, operator: OperatorUser, db: DbSession
) -> StockLotRead:
    receipt = stock_service.dispatch_lot(
        db,
        operator,
        lot_id=lot_id,
        quantity_kg=payload.quantity_kg,
        idempotency_key=payload.idempotency_key,
    )
    db.commit()
    db.refresh(receipt.lot)
    return _lot_read(db, receipt.lot)


@router.get(
    "/warehouse-stock-lots",
    response_model=StockLotPage,
    summary="Stock lots with remaining kg (operator: own warehouses; customer: own bookings)",
    responses={404: {"description": "A filter names a booking the caller cannot see"}},
)
def list_stock_lots(
    current_user: CurrentUser,
    db: DbSession,
    warehouse_id: Annotated[int | None, Query(gt=0)] = None,
    booking_id: Annotated[int | None, Query(gt=0)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> StockLotPage:
    """Scoped by who is asking, so one call serves both sides of a booking."""
    is_operator = Role.WAREHOUSE_OPERATOR in {Role(r.role) for r in current_user.roles}
    if booking_id is not None:
        # Reuse the booking visibility rule rather than inventing a second one.
        booking = _booking_or_404(db, booking_id)
        _booking_role(current_user, booking, db)

    items, total = stock_service.list_lots(
        db,
        warehouse_id=warehouse_id,
        booking_id=booking_id,
        requester_id=None if is_operator else current_user.id,
        operator_id=current_user.id if is_operator else None,
        limit=limit,
        offset=offset,
    )
    return StockLotPage(
        items=[_lot_read(db, lot) for lot in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/warehouse-stock-lots/{lot_id}",
    response_model=StockLotRead,
    summary="One stock lot with its remaining kg (operator or booking customer)",
    responses={404: {"description": "Lot not found or not visible to the caller"}},
)
def read_stock_lot(lot_id: int, current_user: CurrentUser, db: DbSession) -> StockLotRead:
    lot, _role = stock_service.visible_lot(db, lot_id, current_user)
    return _lot_read(db, lot)


@router.get(
    "/warehouse-stock-lots/{lot_id}/movements",
    response_model=StockMovementPage,
    summary="Inward/outward movements of one lot (operator or booking customer)",
    responses={404: {"description": "Lot not found or not visible to the caller"}},
)
def lot_movements(
    lot_id: int,
    current_user: CurrentUser,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> StockMovementPage:
    """A customer's read access to their own movements."""
    stock_service.visible_lot(db, lot_id, current_user)
    items, total = stock_service.list_movements(
        db, lot_id=lot_id, limit=limit, offset=offset
    )
    return StockMovementPage(
        items=[StockMovementRead.model_validate(m) for m in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/warehouse-stock/mine",
    response_model=StockMovementPage,
    summary="Movements on stock received against your own bookings (customers)",
)
def my_stock_movements(
    customer: StorageCustomer,
    db: DbSession,
    booking_id: Annotated[int | None, Query(gt=0)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> StockMovementPage:
    items, total = stock_service.list_movements(
        db,
        requester_id=customer.id,
        booking_id=booking_id,
        limit=limit,
        offset=offset,
    )
    return StockMovementPage(
        items=[StockMovementRead.model_validate(m) for m in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/warehouses/{warehouse_id}/stock",
    response_model=WarehouseStockSummary,
    summary="Physical stock held by one warehouse (owning operator)",
    responses={404: {"description": "Warehouse not found or owned by another operator"}},
)
def warehouse_stock(
    warehouse_id: int, operator: OperatorUser, db: DbSession
) -> WarehouseStockSummary:
    warehouse = _owned_warehouse(db, warehouse_id, operator.id)
    stored = stock_service.warehouse_stored(db, warehouse.id)
    _, lot_count = stock_service.list_lots(db, warehouse_id=warehouse.id, limit=1)
    return WarehouseStockSummary(
        warehouse_id=warehouse.id,
        capacity_kg=warehouse.capacity_kg,
        stored_kg=stored,
        free_kg=max(Decimal("0"), warehouse.capacity_kg - stored),
        lot_count=lot_count,
    )


@router.get(
    "/warehouse-stock/my-storage",
    response_model=RequesterStorageSummary,
    summary="Your own storage position: reserved, stored and dispatched per booking (farmer/customer)",
)
def my_storage(customer: StorageCustomer, db: DbSession) -> RequesterStorageSummary:
    """A farmer's balances across their own confirmed bookings, with totals.

    Scoped to the caller's own bookings only — never another customer's stock.
    """
    summary = stock_service.requester_summary(db, customer.id)
    return RequesterStorageSummary(
        bookings=summary["bookings"],
        reserved_kg=summary["totals"]["reserved_kg"],
        received_kg=sum((b["received_kg"] for b in summary["bookings"]), Decimal("0")),
        dispatched_kg=summary["totals"]["dispatched_kg"],
        stored_kg=summary["totals"]["stored_kg"],
    )
