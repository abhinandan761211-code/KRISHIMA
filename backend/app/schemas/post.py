"""Pydantic schemas for farming posts (Phase 5D).

A post is ``text``, ``video`` or ``photo``. Video and photo posts get a signed upload URL,
then must be verified before they can be published.
"""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator, model_validator

from app.core.moderation import ModerationStatus
from app.models.post import PostKind, PostStatus, UploadStatus

LanguageCode = Annotated[str, Field(min_length=2, max_length=3, pattern=r"^[a-z]{2,3}$")]


class CategoryOut(BaseModel):
    slug: str
    label: str


class LanguageOut(BaseModel):
    code: str
    label: str


class PostCreate(BaseModel):
    kind: PostKind = Field(default="text", examples=["text", "video", "photo"])
    title: str = Field(min_length=3, max_length=160)
    category: str = Field(min_length=2, max_length=48, examples=["pest_control"])
    language: LanguageCode = Field(examples=["hi"])
    body: str | None = Field(default=None, max_length=20000, description="Text posts")
    caption: str | None = Field(
        default=None, max_length=2000, description="Video and photo posts"
    )

    @field_validator("title")
    @classmethod
    def clean_title(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("title must not be blank")
        return value

    @field_validator("category")
    @classmethod
    def clean_category(cls, value: str) -> str:
        return "_".join(value.strip().lower().replace("-", "_").split())

    @model_validator(mode="after")
    def check_content(self) -> "PostCreate":
        if self.kind == PostKind.TEXT:
            if not (self.body or "").strip():
                raise ValueError("a text post needs a body")
            if self.caption:
                raise ValueError("text posts use body, not caption")
        else:
            # Video and photo posts both carry a caption.
            if not (self.caption or "").strip():
                raise ValueError(f"a {self.kind.value} post needs a caption")
            if self.body:
                raise ValueError(f"{self.kind.value} posts use caption, not body")
        return self


class PostUpdate(BaseModel):
    """Partial edit. ``kind`` cannot change after creation."""

    title: str | None = Field(default=None, min_length=3, max_length=160)
    category: str | None = Field(default=None, min_length=2, max_length=48)
    language: LanguageCode | None = None
    body: str | None = Field(default=None, max_length=20000)
    caption: str | None = Field(default=None, max_length=2000)

    @field_validator("category")
    @classmethod
    def clean_category(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return "_".join(value.strip().lower().replace("-", "_").split())

    @model_validator(mode="after")
    def require_a_field(self) -> "PostUpdate":
        if not self.model_fields_set:
            raise ValueError("provide at least one field to update")
        return self


class PostRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    author_id: int
    title: str
    category: str
    language: str
    kind: PostKind
    body: str | None
    caption: str | None
    status: PostStatus
    # Phase 12: separate from ``status``. Readers never see a hidden post at all.
    moderation_status: ModerationStatus = ModerationStatus.VISIBLE
    published_at: datetime | None
    upload_status: UploadStatus
    upload_verified_at: datetime | None
    size_bytes: int | None
    mime_type: str | None
    created_at: datetime
    updated_at: datetime


class PostDetail(PostRead):
    """Author-only view: adds the draft preview and the upload readiness flag."""

    is_owner: bool = False
    can_publish: bool = False
    # Why an author's post has left the Learn feed: a moderation decision, not a draft.
    hidden_by_moderation: bool = False
    # Short-lived signed playback URL, present for published posts and the author's
    # draft preview of a verified video (``media_kind == video``).
    playback_url: str | None = None
    playback_expires_in: int | None = None
    # Short-lived signed image URL, present for published posts and the author's draft
    # preview of a verified photo (``media_kind == photo``). Same visibility rules.
    image_url: str | None = None
    image_expires_in: int | None = None
    # Which media URL the post carries, for a client that renders either: "video", "photo",
    # or ``None`` for a text post / an upload that is not ready.
    media_kind: str | None = None


class PostPage(BaseModel):
    items: list[PostRead]
    total: int
    limit: int
    offset: int


class UploadTicket(BaseModel):
    """Everything the browser needs to PUT the file straight to Supabase Storage.

    ``bucket`` names the dedicated private bucket the ticket is for (video or photo), so the
    client never has to guess which storage area a post type uses.
    """

    post_id: int
    upload_url: str
    storage_path: str
    expires_in: int
    max_bytes: int
    mime_type: str | list[str]
    bucket: str | None = None


class UploadVerification(BaseModel):
    post_id: int
    upload_status: UploadStatus
    size_bytes: int | None
    mime_type: str | None
    can_publish: bool
