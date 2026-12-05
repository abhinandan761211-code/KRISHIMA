"""Transporter vehicles and vehicle assignment to shipments (Phase 32).

| `POST`   | `/api/v1/vehicles`                          | transporter — add a vehicle |
| `GET`    | `/api/v1/vehicles`                          | transporter — own fleet (`?include_paused=`) |
| `PATCH`  | `/api/v1/vehicles/{vehicle_id}`             | transporter — edit or pause |
| `PUT`    | `/api/v1/shipments/{shipment_id}/vehicle`   | assigned transporter — assign before pickup |
| `DELETE` | `/api/v1/shipments/{shipment_id}/vehicle`   | assigned transporter — unassign before pickup |

Vehicle management is owner-scoped and another transporter's vehicle is a **404**.
The assigned vehicle's details appear on the shipment itself (``ShipmentRead``), which the
farmer, buyer and assigned transporter all read. Assignment is optional.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import DbSession, require_roles
from app.core.roles import Role
from app.models.user import User
from app.schemas.order import ShipmentRead
from app.schemas.vehicle import (
    VehicleAssignmentCreate,
    VehicleCreate,
    VehicleRead,
    VehicleUpdate,
)
from app.services import vehicles as service

router = APIRouter(tags=["vehicles"])

TransporterUser = Annotated[User, Depends(require_roles(Role.TRANSPORTER))]


@router.post(
    "/vehicles",
    response_model=VehicleRead,
    status_code=status.HTTP_201_CREATED,
    summary="Add a vehicle to your fleet (transporter)",
    responses={
        403: {"description": "Account lacks the transporter role"},
        409: {"description": "That registration number is already registered"},
        422: {"description": "Non-positive capacity, or unknown vehicle type"},
    },
)
def create_vehicle(payload: VehicleCreate, transporter: TransporterUser, db: DbSession) -> VehicleRead:
    vehicle = service.create_vehicle(
        db,
        transporter,
        registration_number=payload.registration_number,
        vehicle_type=payload.vehicle_type,
        capacity_kg=payload.capacity_kg,
    )
    db.commit()
    db.refresh(vehicle)
    return vehicle


@router.get(
    "/vehicles",
    response_model=list[VehicleRead],
    summary="Your fleet, paused vehicles included (transporter)",
)
def list_vehicles(
    transporter: TransporterUser,
    db: DbSession,
    include_paused: Annotated[bool, Query(description="Include paused vehicles")] = True,
) -> list[VehicleRead]:
    vehicles = service.list_vehicles(db, transporter, include_paused=include_paused)
    return [VehicleRead.model_validate(v) for v in vehicles]


@router.patch(
    "/vehicles/{vehicle_id}",
    response_model=VehicleRead,
    summary="Edit or pause one of your vehicles (transporter)",
    responses={404: {"description": "Vehicle not found, or not yours"}},
)
def update_vehicle(
    vehicle_id: int, payload: VehicleUpdate, transporter: TransporterUser, db: DbSession
) -> VehicleRead:
    vehicle = service.update_vehicle(
        db,
        transporter,
        vehicle_id,
        registration_number=payload.registration_number,
        vehicle_type=payload.vehicle_type,
        capacity_kg=payload.capacity_kg,
        is_active=payload.is_active,
    )
    db.commit()
    db.refresh(vehicle)
    return vehicle


@router.put(
    "/shipments/{shipment_id}/vehicle",
    response_model=ShipmentRead,
    summary="Assign one of your active vehicles to your shipment, before pickup",
    responses={
        404: {"description": "Shipment or vehicle not found, or not yours"},
        409: {
            "description": (
                "Vehicle paused, capacity below the shipment weight, or the shipment has "
                "already been picked up"
            )
        },
    },
)
def assign_vehicle(
    shipment_id: int, payload: VehicleAssignmentCreate, transporter: TransporterUser, db: DbSession
) -> ShipmentRead:
    shipment = service.assign_vehicle(
        db, transporter, shipment_id=shipment_id, vehicle_id=payload.vehicle_id
    )
    db.commit()
    db.refresh(shipment)
    return shipment


@router.delete(
    "/shipments/{shipment_id}/vehicle",
    response_model=ShipmentRead,
    summary="Remove the vehicle from your shipment, before pickup",
    responses={
        404: {"description": "Shipment not found, or not yours"},
        409: {"description": "The shipment has already been picked up"},
    },
)
def clear_vehicle(shipment_id: int, transporter: TransporterUser, db: DbSession) -> ShipmentRead:
    shipment = service.clear_vehicle(db, transporter, shipment_id=shipment_id)
    db.commit()
    db.refresh(shipment)
    return shipment
