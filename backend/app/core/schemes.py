"""Government scheme catalog vocabulary and status rules.

Pure functions and a small vocabulary, so the model ``CHECK`` constraints, the service and
the UI all agree on what a scheme means:

* :class:`SchemeCategory` — the four farmer-facing categories this release supports.
* :class:`SchemeLevel` — **national** (all of India) and **state** (one state). A national
  scheme is shown for every verified state; a state scheme is shown only inside its state.
* :class:`SchemeApplicationStatus` — what a farmer can do *right now*. ``open``,
  ``closed`` and ``unverified`` are the only values in this release. A scheme is
  **unverified** whenever an official source has not confirmed its status, and the UI must
  never imply it is open in that case.
* :class:`SchemeStatus` — the staff-side publishing state: ``draft`` -> ``published`` ->
  ``archived``. Only ``published`` rows are visible to farmers.

Every published scheme must carry an official source URL and the date a person last
verified it (:func:`validate_publishable`). This is what stops an unverified entry from
going live: it is a guard in the service, not only a note in the UI.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from urllib.parse import urlparse


class SchemeCategory(StrEnum):
    INCOME_SUPPORT = "income_support"
    CROP_INSURANCE = "crop_insurance"
    IRRIGATION = "irrigation"
    EQUIPMENT_SUBSIDY = "equipment_subsidy"


SCHEME_CATEGORIES: tuple[str, ...] = tuple(c.value for c in SchemeCategory)

CATEGORY_LABEL: dict[str, str] = {
    SchemeCategory.INCOME_SUPPORT.value: "Income Support",
    SchemeCategory.CROP_INSURANCE.value: "Crop Insurance",
    SchemeCategory.IRRIGATION.value: "Irrigation",
    SchemeCategory.EQUIPMENT_SUBSIDY.value: "Equipment Subsidy",
}


class SchemeLevel(StrEnum):
    NATIONAL = "national"
    STATE = "state"


SCHEME_LEVELS: tuple[str, ...] = tuple(level.value for level in SchemeLevel)


class SchemeApplicationStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"
    UNVERIFIED = "unverified"


APPLICATION_STATUSES: tuple[str, ...] = tuple(s.value for s in SchemeApplicationStatus)


class SchemeStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"


SCHEME_STATUSES: tuple[str, ...] = tuple(s.value for s in SchemeStatus)


@dataclass(frozen=True)
class PublishProblems:
    """Why a catalog entry may not be published yet (empty list means it may)."""

    problems: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:  # pragma: no cover - trivial
        return bool(self.problems)


def is_http_url(value: str | None) -> bool:
    """True for an absolute ``http(s)`` URL (the only kind an official source may be)."""
    if not value:
        return False
    parsed = urlparse(value.strip())
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def validate_publishable(*, source_url: str | None, last_verified_on: date | None) -> list[str]:
    """Return the reasons a scheme cannot be published; empty when it can.

    Both checks are hard requirements for a *published* entry:

    * an **official source URL** (an absolute http(s) link), and
    * the **date** that source was last checked by a person.

    A draft may be saved without either — that is how unverified research is parked — but
    it can never become visible to a farmer until both are present.
    """
    problems: list[str] = []
    if not is_http_url(source_url):
        problems.append("An official source URL (http or https) is required to publish")
    if last_verified_on is None:
        problems.append("A last-verified date is required to publish")
    return problems


def action_for(status: str, apply_url: str | None, has_instructions: bool) -> str:
    """The single action a farmer can take for a scheme, used by the API and the UI.

    * ``apply_online`` — open, with an official online channel;
    * ``offline`` — open, but applied in person / through an office (verified instructions);
    * ``closed`` — applications confirmed closed;
    * ``check_source`` — status not verified; point the farmer at the official source and
      never suggest applications are open.

    An unverified scheme never yields ``apply_online`` or ``offline``: the caller cannot
    reach a channel we have not confirmed.
    """
    if status == SchemeApplicationStatus.OPEN.value:
        if is_http_url(apply_url):
            return "apply_online"
        if has_instructions:
            return "offline"
        # Open but no channel recorded is still an open scheme the farmer should follow
        # up on; the source link is the honest next step.
        return "check_source"
    if status == SchemeApplicationStatus.CLOSED.value:
        return "closed"
    return "check_source"


__all__ = [
    "APPLICATION_STATUSES",
    "CATEGORY_LABEL",
    "PublishProblems",
    "SCHEME_CATEGORIES",
    "SCHEME_LEVELS",
    "SCHEME_STATUSES",
    "SchemeApplicationStatus",
    "SchemeCategory",
    "SchemeLevel",
    "SchemeStatus",
    "action_for",
    "is_http_url",
    "validate_publishable",
]
