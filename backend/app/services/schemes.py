"""Government scheme catalog: discovery, coverage, saving, and staff publishing.

Rules this module owns:

* **Only published rows reach a farmer.** ``list_schemes`` filters ``status = 'published'``;
  drafts and archived entries exist for staff only.
* **Coverage.** A **national** scheme applies everywhere; a **state** scheme applies inside
  its ``state``, optionally narrowed to a list of ``districts`` (empty = whole state). The
  filter is applied in SQL so the database does the narrowing, not the client.
* **Publishing needs verified facts.** :func:`publish_scheme` refuses until an official
  ``source_url`` and a ``last_verified_on`` date are present (:mod:`app.core.schemes`),
  and leaves the entry a draft otherwise, reporting what is missing.
* **Saved schemes are per account.** Every saved read/write is scoped by ``farmer_id``, so
  one farmer can never see or change another farmer's list.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from fastapi import HTTPException, status as http_status
from sqlalchemy import Select, and_, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.schemes import (
    SchemeStatus,
    action_for,
    validate_publishable,
)
from app.models.scheme import SavedScheme, Scheme
from app.models.user import User


def _not_found() -> HTTPException:
    return HTTPException(http_status.HTTP_404_NOT_FOUND, detail="Scheme not found")


# --- read -------------------------------------------------------------------


def read_scheme(db: Session, scheme: Scheme, *, farmer_id: int | None = None) -> dict:
    """The read payload for one scheme, with ``action`` and ``saved`` resolved.

    Kept as a plain dict so the endpoint can validate it into ``SchemeRead`` (same shape as
    ``from_attributes`` would produce) while adding the two derived fields. ``farmer_id``
    is ``None`` for the staff view, where nothing is "saved".
    """
    saved = False
    if farmer_id is not None:
        saved = (
            db.scalar(
                select(SavedScheme.id).where(
                    SavedScheme.farmer_id == farmer_id, SavedScheme.scheme_id == scheme.id
                )
            )
            is not None
        )
    return {
        "id": scheme.id,
        "name": scheme.name,
        "category": scheme.category,
        "level": scheme.level,
        "state": scheme.state,
        "districts": list(scheme.districts or []),
        "benefit_summary": scheme.benefit_summary,
        "eligibility_summary": scheme.eligibility_summary,
        "eligibility_criteria": list(scheme.eligibility_criteria or []),
        "required_documents": list(scheme.required_documents or []),
        "application_status": scheme.application_status,
        "deadline": scheme.deadline,
        "apply_url": scheme.apply_url,
        "offline_instructions": scheme.offline_instructions,
        "source_name": scheme.source_name,
        "source_url": scheme.source_url,
        "last_verified_on": scheme.last_verified_on,
        "action": action_for(
            scheme.application_status,
            scheme.apply_url,
            bool(scheme.offline_instructions),
        ),
        "saved": saved,
    }


def _coverage_clause(state: str, district: str | None) -> object:
    """SQL for "covers this state (and district when given)".

    National schemes always qualify. A state scheme qualifies only in its own state, and —
    when a district is given — only if its ``districts`` list is empty (whole state) or
    contains that district.
    """
    national = Scheme.level == "national"
    state_match = and_(Scheme.level == "state", Scheme.state == state)
    if district is None:
        return or_(national, state_match)
    district_covered = or_(
        func.cardinality(Scheme.districts) == 0,
        text("lower(:district) = ANY (schemes.districts)").bindparams(district=district),
    )
    return or_(national, and_(state_match, district_covered))


def list_schemes(
    db: Session,
    *,
    state: str | None,
    district: str | None,
    category: str | None,
    farmer_id: int | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[Scheme], int]:
    """Published schemes that cover a location, newest/name ordered.

    A state is required: without one there is nothing to check coverage against, and the
    endpoint answers 422 before reaching here.
    """
    if not state:
        raise HTTPException(
            http_status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A state is required to find schemes",
        )

    def _filtered() -> Select:
        stmt = select(Scheme).where(
            Scheme.status == SchemeStatus.PUBLISHED.value,
            _coverage_clause(state.strip().lower(), district.strip().lower() if district else None),
        )
        if category:
            stmt = stmt.where(Scheme.category == category)
        return stmt

    total = int(
        db.scalar(
            select(func.count()).select_from(_filtered().subquery())
        )
        or 0
    )
    items = list(
        db.scalars(
            _filtered()
            # Name within the database; the status grouping is applied below so the order
            # is stable and the SQL stays portable (no untyped ``array_position``).
            .order_by(Scheme.name)
            .limit(limit)
            .offset(offset)
        ).all()
    )
    # Open first, then unsettled (unverified), then closed.
    rank = {"open": 0, "unverified": 1, "closed": 2}
    items.sort(key=lambda s: (rank.get(s.application_status, 3), s.name))
    return items, total


def get_published_scheme(db: Session, scheme_id: int) -> Scheme:
    """One published scheme (404 for drafts, archived rows, or unknown ids)."""
    scheme = db.get(Scheme, scheme_id)
    if scheme is None or scheme.status != SchemeStatus.PUBLISHED.value:
        raise _not_found()
    return scheme


def coverage(db: Session) -> dict:
    """States (with their districts) and categories that have published schemes.

    The district option is what the farmer filter offers, prefilled from the farm but
    changeable — so any district listed by *any* published state scheme is selectable,
    alongside the states themselves.
    """
    rows = db.execute(
        select(Scheme.state, Scheme.districts).where(
            Scheme.status == SchemeStatus.PUBLISHED.value, Scheme.state.is_not(None)
        )
    ).all()
    by_state: dict[str, set[str]] = {}
    for state, districts in rows:
        by_state.setdefault(state, set()).update(districts or [])

    categories = list(
        db.scalars(
            select(Scheme.category)
            .where(Scheme.status == SchemeStatus.PUBLISHED.value)
            .distinct()
            .order_by(Scheme.category)
        ).all()
    )
    return {
        "states": [
            {"state": s, "districts": sorted(by_state[s])} for s in sorted(by_state)
        ],
        "categories": categories,
    }


# --- saved schemes ----------------------------------------------------------


def _assert_published(db: Session, scheme_id: int) -> Scheme:
    return get_published_scheme(db, scheme_id)


def save_scheme(db: Session, farmer: User, *, scheme_id: int) -> tuple[SavedScheme, bool]:
    """Save a scheme for this farmer. Returns ``(row, created)``; a repeat is a no-op."""
    scheme = _assert_published(db, scheme_id)

    existing = db.scalar(
        select(SavedScheme).where(
            SavedScheme.farmer_id == farmer.id, SavedScheme.scheme_id == scheme.id
        )
    )
    if existing is not None:
        return existing, False

    row = SavedScheme(farmer_id=farmer.id, scheme_id=scheme.id)
    savepoint = db.begin_nested()
    db.add(row)
    try:
        savepoint.commit()
    except IntegrityError:
        # uq_saved_schemes_farmer_scheme: a concurrent save won. Return the existing row.
        savepoint.rollback()
        existing = db.scalar(
            select(SavedScheme).where(
                SavedScheme.farmer_id == farmer.id, SavedScheme.scheme_id == scheme.id
            )
        )
        if existing is None:  # pragma: no cover - only reachable on a lost insert
            raise
        return existing, False
    return row, True


def unsave_scheme(db: Session, farmer: User, *, scheme_id: int) -> bool:
    """Remove a saved scheme. Idempotent: removing what is not saved is not an error."""
    row = db.scalar(
        select(SavedScheme).where(
            SavedScheme.farmer_id == farmer.id, SavedScheme.scheme_id == scheme_id
        )
    )
    if row is None:
        return False
    db.delete(row)
    db.flush()
    return True


@dataclass(frozen=True)
class SavedRow:
    scheme: Scheme
    saved_at: datetime


def list_saved(db: Session, farmer: User) -> list[SavedRow]:
    """This farmer's saved schemes, newest first. Archived drafts vanish, never leak."""
    rows = db.execute(
        select(Scheme, SavedScheme.created_at)
        .join(SavedScheme, SavedScheme.scheme_id == Scheme.id)
        .where(
            SavedScheme.farmer_id == farmer.id,
            # A scheme archived after saving simply stops showing for the farmer; the
            # bookmark row stays so an un-archive restores it, but nothing unpublished is
            # ever returned.
            Scheme.status == SchemeStatus.PUBLISHED.value,
        )
        .order_by(SavedScheme.created_at.desc(), SavedScheme.id.desc())
    ).all()
    return [SavedRow(scheme=scheme, saved_at=saved_at) for scheme, saved_at in rows]


# --- staff catalog management ----------------------------------------------


def list_staff_schemes(
    db: Session,
    *,
    status_filter: str | None,
    limit: int,
    offset: int,
) -> tuple[list[Scheme], int]:
    stmt = select(Scheme)
    count_stmt = select(func.count()).select_from(Scheme)
    if status_filter:
        stmt = stmt.where(Scheme.status == status_filter)
        count_stmt = count_stmt.where(Scheme.status == status_filter)
    total = int(db.scalar(count_stmt) or 0)
    items = list(
        db.scalars(
            stmt.order_by(Scheme.updated_at.desc(), Scheme.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return items, total


def get_staff_scheme(db: Session, scheme_id: int) -> Scheme:
    """Any scheme by id (drafts included) for staff; 404 when unknown."""
    scheme = db.get(Scheme, scheme_id)
    if scheme is None:
        raise _not_found()
    return scheme


def _apply_write(scheme: Scheme, payload) -> None:
    scheme.name = payload.name
    scheme.category = payload.category.value
    scheme.level = payload.level.value
    scheme.state = payload.state
    scheme.districts = payload.districts
    scheme.benefit_summary = payload.benefit_summary
    scheme.eligibility_summary = payload.eligibility_summary
    scheme.eligibility_criteria = payload.eligibility_criteria
    scheme.required_documents = payload.required_documents
    scheme.application_status = payload.application_status.value
    scheme.deadline = payload.deadline
    scheme.apply_url = payload.apply_url
    scheme.offline_instructions = payload.offline_instructions
    scheme.source_name = payload.source_name
    scheme.source_url = payload.source_url
    scheme.last_verified_on = payload.last_verified_on


def create_scheme(db: Session, payload) -> Scheme:
    """Create a **draft** entry. Publishing is a separate, checked action."""
    scheme = Scheme(status=SchemeStatus.DRAFT.value)
    _apply_write(scheme, payload)
    db.add(scheme)
    db.flush()
    return scheme


def update_scheme(db: Session, scheme_id: int, payload) -> Scheme:
    scheme = get_staff_scheme(db, scheme_id)
    _apply_write(scheme, payload)
    db.flush()
    return scheme


def publish_scheme(db: Session, scheme_id: int) -> tuple[Scheme, list[str]]:
    """Publish if the entry is verifiable; otherwise keep it a draft and say why.

    An entry with no official source URL or no verification date cannot be published —
    the reason list explains exactly what could not be verified.
    """
    scheme = get_staff_scheme(db, scheme_id)
    problems = validate_publishable(
        source_url=scheme.source_url, last_verified_on=scheme.last_verified_on
    )
    if problems:
        # Leave whatever state it is in; a draft stays a draft.
        return scheme, problems
    scheme.status = SchemeStatus.PUBLISHED.value
    db.flush()
    return scheme, []


def archive_scheme(db: Session, scheme_id: int) -> Scheme:
    scheme = get_staff_scheme(db, scheme_id)
    scheme.status = SchemeStatus.ARCHIVED.value
    db.flush()
    return scheme
