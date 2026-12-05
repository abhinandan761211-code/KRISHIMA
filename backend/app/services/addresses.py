"""Saved addresses: CRUD, and turning one into an order's pickup details.

Every saved address belongs to exactly one account, and every query is scoped by that
``user_id`` — another account's address is a **404**, never a 403, so ids are not
confirmed to strangers.

The pickup copy is deliberately a **snapshot**: :func:`address_lines` renders a saved
address into the free-text ``address`` / ``contact_note`` the pickup already stores. The
order therefore keeps the details it was given, and editing or deleting the saved address
later changes nothing about an order already in flight.
"""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.crops import SUPPORTED_DISTRICTS, normalize_district
from app.models.address import SavedAddress
from app.models.user import User


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail="Address not found")


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def owned_address(db: Session, address_id: int, user: User) -> SavedAddress:
    """The caller's own saved address, or 404."""
    address = db.get(SavedAddress, address_id)
    if address is None or address.user_id != user.id:
        raise _not_found()
    return address


def list_addresses(db: Session, user: User) -> list[SavedAddress]:
    return list(
        db.scalars(
            select(SavedAddress)
            .where(SavedAddress.user_id == user.id)
            .order_by(SavedAddress.created_at.desc(), SavedAddress.id.desc())
        ).all()
    )


def check_district(value: str) -> str:
    district = normalize_district(value)
    if district not in SUPPORTED_DISTRICTS:
        raise _unprocessable(
            f"unsupported district {value!r}; see GET /api/v1/listings/districts"
        )
    return district


def create_address(
    db: Session,
    user: User,
    *,
    label: str,
    address: str,
    village_or_city: str,
    district: str,
    pin_code: str,
    contact_number: str | None,
) -> SavedAddress:
    row = SavedAddress(
        user_id=user.id,
        label=label.strip(),
        address=address.strip(),
        village_or_city=village_or_city.strip(),
        district=check_district(district),
        pin_code=pin_code.strip(),
        contact_number=(contact_number or "").strip() or None,
    )
    db.add(row)
    db.flush()
    return row


def update_address(
    db: Session,
    address: SavedAddress,
    *,
    label: str | None = None,
    address_text: str | None = None,
    village_or_city: str | None = None,
    district: str | None = None,
    pin_code: str | None = None,
    contact_number: str | None = None,
    contact_provided: bool = False,
) -> SavedAddress:
    """Edit in place. ``contact_provided`` distinguishes "clear it" from "leave it"."""
    if label is not None:
        address.label = label.strip()
    if address_text is not None:
        address.address = address_text.strip()
    if village_or_city is not None:
        address.village_or_city = village_or_city.strip()
    if district is not None:
        address.district = check_district(district)
    if pin_code is not None:
        address.pin_code = pin_code.strip()
    if contact_provided:
        address.contact_number = (contact_number or "").strip() or None
    db.flush()
    return address


def delete_address(db: Session, address: SavedAddress) -> None:
    """Remove a saved address. Existing pickups keep their copied details."""
    db.delete(address)
    db.flush()


# --- turning an address into pickup text --------------------------------------


def address_lines(address: SavedAddress) -> tuple[str, str | None]:
    """Render a saved address as the pickup's ``(address, contact_note)``.

    The pickup stores one free-text address, so the structured parts are folded in. The
    result is written onto the order and never recomputed, which is what makes later
    edits to the saved address harmless to existing pickups.
    """
    parts = [address.address.strip()]
    locality = ", ".join(
        p for p in (address.village_or_city.strip(), address.district.title()) if p
    )
    if locality:
        parts.append(locality)
    parts.append(f"PIN {address.pin_code}")
    rendered = ", ".join(parts)

    contact = (address.contact_number or "").strip() or None
    note = f"Call {contact}" if contact else None
    return rendered, note
