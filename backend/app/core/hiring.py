"""Job hiring status machines and the shared half-open date rule (Phase 5B).

Dates are **half-open**: a job or hire runs ``[start_date, end_date)``. The start day
is inclusive, the end day is exclusive, so a job ending on 2026-12-05 does **not**
conflict with one starting on 2026-12-05 — a worker can move straight from one to the
next.
"""

from datetime import date
from enum import StrEnum


class JobStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


class ApplicationStatus(StrEnum):
    """An application is the worker's interest; a hire is the employer's decision.

    ``invited`` is the mirror of ``applied``: the employer is interested and is waiting on the
    worker, who accepts (→ ``hired``) or declines (→ ``rejected``). An invitation is stored on
    the same ``job_applications`` row, so the existing capacity and overlap checks apply to it
    unchanged and a worker can never be hired twice for one job.
    """

    APPLIED = "applied"
    INVITED = "invited"
    HIRED = "hired"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


class ApplicationSource(StrEnum):
    APPLICATION = "application"
    INVITATION = "invitation"


class RateUnit(StrEnum):
    DAILY = "daily"
    HOURLY = "hourly"


class HireCancelledBy(StrEnum):
    EMPLOYER = "employer"
    WORKER = "worker"


# Statuses that occupy a job position.
FILLED_STATUSES = (ApplicationStatus.HIRED.value,)

# Statuses a worker may still withdraw from.
WITHDRAWABLE_STATUSES = (ApplicationStatus.APPLIED.value,)

# Statuses that claim a (job, worker) pair — mirrored by the partial unique index.
ACTIVE_APPLICATION_STATUSES = (
    ApplicationStatus.APPLIED.value,
    ApplicationStatus.INVITED.value,
    ApplicationStatus.HIRED.value,
)


def ranges_overlap(a_start: date, a_end: date, b_start: date, b_end: date) -> bool:
    """Half-open overlap test: ``[a_start, a_end)`` vs ``[b_start, b_end)``.

    Adjacent ranges (``a_end == b_start``) do **not** overlap.
    """
    return a_start < b_end and b_start < a_end
