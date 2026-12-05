"""Schemas for the Government Schemes catalog and a farmer's saved schemes.

Read schemas expose exactly what a farmer needs: the benefit summary, eligibility,
document checklist, application status, the **single action** (``apply_online`` /
``offline`` / ``closed`` / ``check_source``), the official source, and the last-verified
date. A deadline is only ever present when the row carries one, and the model forbids a
deadline on a non-open scheme.

Staff write schemas validate the same shape but do not decide publishing — the service
re-checks the official-source and verification-date requirements when the entry is
published.
"""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.schemes import (
    SchemeApplicationStatus,
    SchemeCategory,
    SchemeLevel,
    SchemeStatus,
    is_http_url,
)


def _clean_list(values: list[str] | None) -> list[str]:
    """Trim, drop blanks, and keep order (a checklist reads in the order staff wrote it)."""
    if not values:
        return []
    return [" ".join(v.split()) for v in values if v and v.strip()]


# --- read -------------------------------------------------------------------


class SchemeRead(BaseModel):
    """One scheme as a farmer sees it, including the derived single action."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    category: SchemeCategory
    level: SchemeLevel
    state: str | None
    districts: list[str]
    benefit_summary: str
    eligibility_summary: str
    eligibility_criteria: list[str]
    required_documents: list[str]

    application_status: SchemeApplicationStatus
    deadline: date | None
    apply_url: str | None
    offline_instructions: str | None

    source_name: str
    source_url: str
    last_verified_on: date

    # The single next action the UI should show. See ``core.schemes.action_for``.
    action: str
    # True when the caller has this scheme in their saved list.
    saved: bool = False


class SchemePage(BaseModel):
    items: list[SchemeRead]
    total: int


class SavedSchemeRead(BaseModel):
    """A saved scheme, carrying the same read shape plus when it was saved."""

    scheme: SchemeRead
    saved_at: datetime


class SavedSchemePage(BaseModel):
    items: list[SavedSchemeRead]
    total: int


class SavedSchemeDeleteResult(BaseModel):
    scheme_id: int
    removed: bool


class SchemeCoverageOption(BaseModel):
    """A state and its districts, so the farmer filter has real values to pick from."""

    state: str
    districts: list[str]


class SchemeCoverage(BaseModel):
    """The states/districts/categories that have at least one published scheme."""

    states: list[SchemeCoverageOption]
    categories: list[str]


# --- staff write ------------------------------------------------------------


class SchemeWrite(BaseModel):
    """Create or edit a catalog entry. Publishing requirements are checked separately."""

    name: str = Field(min_length=2, max_length=160)
    category: SchemeCategory
    level: SchemeLevel
    state: str | None = Field(default=None, max_length=64)
    districts: list[str] = Field(default_factory=list)
    benefit_summary: str = Field(min_length=1, max_length=4000)
    eligibility_summary: str = Field(min_length=1, max_length=2000)
    eligibility_criteria: list[str] = Field(default_factory=list)
    required_documents: list[str] = Field(default_factory=list)
    application_status: SchemeApplicationStatus
    deadline: date | None = None
    apply_url: str | None = Field(default=None, max_length=500)
    offline_instructions: str | None = Field(default=None, max_length=4000)
    source_name: str = Field(min_length=1, max_length=160)
    source_url: str = Field(min_length=1, max_length=500)
    last_verified_on: date

    @field_validator("name", "benefit_summary", "eligibility_summary", "source_name")
    @classmethod
    def strip(cls, value: str) -> str:
        text = " ".join(value.split())
        if not text:
            raise ValueError("must not be blank")
        return text

    @field_validator("state")
    @classmethod
    def normalise_state(cls, value: str | None) -> str | None:
        return " ".join(value.split()).lower() or None if value else None

    @field_validator("districts")
    @classmethod
    def normalise_districts(cls, values: list[str]) -> list[str]:
        cleaned = [" ".join(v.split()).lower() for v in values if v and v.strip()]
        # De-duplicate while keeping order.
        seen: set[str] = set()
        result: list[str] = []
        for d in cleaned:
            if d not in seen:
                seen.add(d)
                result.append(d)
        return result

    @field_validator("eligibility_criteria", "required_documents")
    @classmethod
    def clean_lists(cls, values: list[str]) -> list[str]:
        return _clean_list(values)

    @field_validator("apply_url")
    @classmethod
    def check_apply_url(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        text = value.strip()
        if not is_http_url(text):
            raise ValueError("apply_url must be an http(s) link")
        return text

    @field_validator("source_url")
    @classmethod
    def check_source_url(cls, value: str) -> str:
        text = value.strip()
        if not is_http_url(text):
            raise ValueError("source_url must be an http(s) link")
        return text

    @model_validator(mode="after")
    def level_matches_state(self) -> "SchemeWrite":
        if self.level == SchemeLevel.STATE and not self.state:
            raise ValueError("a state scheme needs its state")
        if self.level == SchemeLevel.NATIONAL and self.state:
            raise ValueError("a national scheme must not set a state")
        if self.deadline is not None and self.application_status != SchemeApplicationStatus.OPEN:
            raise ValueError("a deadline is only allowed for an open scheme")
        return self


class SchemePublishResult(BaseModel):
    """Outcome of a publish attempt.

    On failure the entry stays a draft and ``problems`` says what is missing, so staff
    know exactly what could not be verified instead of guessing.
    """

    id: int
    status: SchemeStatus
    published: bool
    problems: list[str] = Field(default_factory=list)


class StaffSchemeRead(SchemeRead):
    """The catalog entry as staff see it: includes drafts and archived rows."""

    status: SchemeStatus
    created_at: datetime
    updated_at: datetime


class StaffSchemePage(BaseModel):
    items: list[StaffSchemeRead]
    total: int


__all__ = [
    "SavedSchemeDeleteResult",
    "SavedSchemePage",
    "SavedSchemeRead",
    "SchemeCoverage",
    "SchemeCoverageOption",
    "SchemePage",
    "SchemePublishResult",
    "SchemeRead",
    "SchemeWrite",
    "StaffSchemePage",
    "StaffSchemeRead",
]
