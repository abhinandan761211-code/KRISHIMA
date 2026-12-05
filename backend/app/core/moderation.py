"""Content moderation rules for farming posts (Phase 12).

Two vocabularies, one status:

:class:`ReportReason`
    ``spam``, ``harassment``, ``misleading``, ``other`` — what a reader can report.

:class:`ReportStatus`
    ``open`` -> ``dismissed`` | ``actioned``.

:class:`ModerationStatus`
    ``visible`` (the default) or ``hidden``. This is **separate** from the author's
    ``status`` (``draft``/``published``): a hidden post keeps its published state so the
    author can see it was published and then hidden, and hiding a draft is meaningless.
    Visibility for readers is ``status = 'published' AND moderation_status = 'visible'``.
"""

from enum import StrEnum


class ReportReason(StrEnum):
    SPAM = "spam"
    HARASSMENT = "harassment"
    MISLEADING = "misleading"
    OTHER = "other"


REPORT_REASONS: tuple[str, ...] = tuple(r.value for r in ReportReason)

REPORT_REASON_LABELS: dict[str, str] = {
    "spam": "Spam or unwanted commercial content",
    "harassment": "Harassment or abuse",
    "misleading": "Misleading information",
    "other": "Something else",
}


class ReportStatus(StrEnum):
    OPEN = "open"
    DISMISSED = "dismissed"
    ACTIONED = "actioned"


REPORT_STATUSES: tuple[str, ...] = tuple(s.value for s in ReportStatus)


class ModerationStatus(StrEnum):
    VISIBLE = "visible"
    HIDDEN = "hidden"


MODERATION_STATUSES: tuple[str, ...] = tuple(s.value for s in ModerationStatus)

REPORT_NOTE_MAX_LENGTH = 500
MODERATION_REASON_MAX_LENGTH = 240
