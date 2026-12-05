"""Lifecycle values for farming posts (Phase 5D)."""

from enum import StrEnum


class PostKind(StrEnum):
    TEXT = "text"
    VIDEO = "video"
    PHOTO = "photo"


class PostStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"


class UploadStatus(StrEnum):
    NONE = "none"
    PENDING = "pending"  # a signed upload URL was issued
    READY = "ready"  # the stored object was verified by the server
    REJECTED = "rejected"  # verification failed (size/format/missing)
