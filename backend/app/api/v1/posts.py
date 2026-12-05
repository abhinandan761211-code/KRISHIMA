"""Farming posts and the Learn feed (Phase 5D).

Any authenticated account (all eight roles) can author posts. A post is a draft until
its author publishes it.

- **Drafts** are visible only to their author. ``GET /posts/{id}`` returns 404 to anyone
  else, so drafts are not enumerable.
- **Feed** returns published posts only, with title search, category/language filters and a
  ``kind`` filter for text, photo and video posts.
- **Video** and **Photo** posts follow the same two-step flow: the author requests a signed
  upload URL for a server-generated path, uploads the file directly to Supabase Storage
  (video and photo use separate private buckets), then asks the API to verify the stored
  object (existence, size, and format). Publishing is refused until the upload is verified.
- **Media URLs** are short-lived signed links, issued for published posts and for the
  author's own draft preview. Unpublishing stops issuing them.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, DbSession, is_moderator
from app.core.config import settings
from app.core.moderation import ModerationStatus
from app.models.post import (
    CATEGORIES,
    LANGUAGES,
    FarmingPost,
    PostKind,
    PostStatus,
    UploadStatus,
)
from app.models.user import User
from app.schemas.post import (
    CategoryOut,
    LanguageOut,
    PostCreate,
    PostDetail,
    PostPage,
    PostRead,
    PostUpdate,
    UploadTicket,
    UploadVerification,
)
from app.services import storage

router = APIRouter(tags=["posts"])


# --- helpers ----------------------------------------------------------------


def _post_or_404(db: Session, post_id: int) -> FarmingPost:
    post = db.get(FarmingPost, post_id)
    if post is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Post not found")
    return post


def _owned_post(db: Session, post_id: int, author: User) -> FarmingPost:
    post = _post_or_404(db, post_id)
    if post.author_id != author.id:
        # 404 rather than 403: do not confirm that someone else's draft exists.
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Post not found")
    return post


def _is_upload_ready(post: FarmingPost) -> bool:
    """A post can be published: text is always ready; media needs a verified upload."""
    if post.kind == PostKind.TEXT:
        return True
    return post.upload_status == UploadStatus.READY.value


def _playback_url(post: FarmingPost) -> tuple[str | None, int | None]:
    """Signed playback URL for a video post, or ``(None, None)``.

    A **hidden** post issues no new URL at all — not even to its author or a moderator:
    hiding stops new access, and URLs already handed out simply expire on their TTL.
    """
    if post.kind != PostKind.VIDEO or post.upload_status != UploadStatus.READY.value:
        return None, None
    if post.moderation_status == ModerationStatus.HIDDEN.value:
        return None, None
    if not post.storage_path or not storage.storage_configured():
        return None, None
    try:
        url = storage.create_signed_playback_url(post.storage_path)
    except storage.StorageError:
        return None, None
    return url, settings.video_playback_url_ttl_seconds


def _image_url(post: FarmingPost) -> tuple[str | None, int | None]:
    """Signed image read URL for a photo post, or ``(None, None)``.

    Same visibility rule as video: a hidden post issues no new link, and the link is signed
    from the dedicated post-photo bucket, never the video bucket.
    """
    if post.kind != PostKind.PHOTO or post.upload_status != UploadStatus.READY.value:
        return None, None
    if post.moderation_status == ModerationStatus.HIDDEN.value:
        return None, None
    if not post.storage_path or not storage.post_photo_storage_configured():
        return None, None
    try:
        url = storage.create_signed_playback_url(
            post.storage_path, bucket=settings.supabase_post_photo_bucket
        )
    except storage.StorageError:
        return None, None
    return url, settings.post_photo_url_ttl_seconds


def _to_detail(db: Session, post: FarmingPost, viewer: User, *, preview: bool) -> PostDetail:
    is_owner = post.author_id == viewer.id
    data = PostDetail.model_validate(post)
    data.is_owner = is_owner
    data.can_publish = _is_upload_ready(post)
    data.hidden_by_moderation = post.moderation_status == ModerationStatus.HIDDEN.value
    # Media for published posts to anyone; for drafts only to the author's preview.
    if post.status == PostStatus.PUBLISHED.value or (is_owner and preview):
        if post.kind == PostKind.PHOTO:
            url, ttl = _image_url(post)
            data.image_url = url
            data.image_expires_in = ttl
            if url is not None:
                data.media_kind = PostKind.PHOTO.value
        else:
            url, ttl = _playback_url(post)
            data.playback_url = url
            data.playback_expires_in = ttl
            if url is not None:
                data.media_kind = PostKind.VIDEO.value
    return data


def _validate_catalogue(category: str | None, language: str | None) -> None:
    if category is not None and category not in CATEGORIES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"unknown category {category!r}; see GET /api/v1/posts/categories",
        )
    if language is not None and language not in LANGUAGES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"unsupported language {language!r}; see GET /api/v1/posts/languages",
        )


# --- catalogues -------------------------------------------------------------


@router.get(
    "/posts/categories",
    response_model=list[CategoryOut],
    summary="Post categories",
)
def list_categories() -> list[CategoryOut]:
    return [CategoryOut(slug=k, label=v) for k, v in CATEGORIES.items()]


@router.get(
    "/posts/languages",
    response_model=list[LanguageOut],
    summary="Supported post languages",
)
def list_languages() -> list[LanguageOut]:
    return [LanguageOut(code=k, label=v) for k, v in LANGUAGES.items()]


# --- feed -------------------------------------------------------------------


@router.get(
    "/posts",
    response_model=PostPage,
    summary="The Learn feed: published posts (all signed-in accounts)",
)
def list_posts(
    current_user: CurrentUser,
    db: DbSession,
    q: Annotated[str | None, Query(description="Title search")] = None,
    category: Annotated[str | None, Query()] = None,
    language: Annotated[str | None, Query()] = None,
    kind: Annotated[
        PostKind | None,
        Query(description="Post type: text, photo or video (omitted = all)"),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PostPage:
    _validate_catalogue(category, language)
    # A hidden post is gone from the feed and from title search alike: visibility is
    # one condition, not a filter applied afterwards.
    conditions = [
        FarmingPost.status == PostStatus.PUBLISHED.value,
        FarmingPost.moderation_status == ModerationStatus.VISIBLE.value,
    ]
    if kind is not None:
        conditions.append(FarmingPost.kind == kind.value)
    if q and q.strip():
        conditions.append(FarmingPost.title.ilike(f"%{q.strip()}%"))
    if category:
        conditions.append(FarmingPost.category == category)
    if language:
        conditions.append(FarmingPost.language == language)

    total = db.scalar(select(func.count()).select_from(FarmingPost).where(*conditions)) or 0
    items = db.scalars(
        select(FarmingPost)
        .where(*conditions)
        .order_by(FarmingPost.published_at.desc(), FarmingPost.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return PostPage(items=list(items), total=total, limit=limit, offset=offset)


@router.get(
    "/posts/mine",
    response_model=PostPage,
    summary="Your own posts, drafts included",
)
def my_posts(
    current_user: CurrentUser,
    db: DbSession,
    status_filter: Annotated[PostStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PostPage:
    conditions = [FarmingPost.author_id == current_user.id]
    if status_filter:
        conditions.append(FarmingPost.status == status_filter.value)
    total = db.scalar(select(func.count()).select_from(FarmingPost).where(*conditions)) or 0
    items = db.scalars(
        select(FarmingPost)
        .where(*conditions)
        .order_by(FarmingPost.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return PostPage(items=list(items), total=total, limit=limit, offset=offset)


@router.get(
    "/posts/{post_id}",
    response_model=PostDetail,
    summary="Read a post: published for everyone, drafts only for the author",
    responses={404: {"description": "Post not found, or a draft owned by someone else"}},
)
def read_post(
    post_id: int,
    current_user: CurrentUser,
    db: DbSession,
    preview: Annotated[bool, Query(description="Author's draft preview")] = False,
) -> PostDetail:
    post = _post_or_404(db, post_id)
    is_owner = post.author_id == current_user.id
    # A hidden post is 404 for readers exactly like an unpublished draft. The author and
    # moderators can still open it (the author sees WHY it is gone).
    if post.status != PostStatus.PUBLISHED.value and not is_owner:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Post not found")
    if post.moderation_status == ModerationStatus.HIDDEN.value and not (
        is_owner or is_moderator(current_user, db)
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Post not found")
    return _to_detail(db, post, current_user, preview=preview or is_owner)


# --- authoring --------------------------------------------------------------


@router.post(
    "/posts",
    response_model=PostDetail,
    status_code=status.HTTP_201_CREATED,
    summary="Create a draft post (any signed-in account)",
)
def create_post(payload: PostCreate, author: CurrentUser, db: DbSession) -> PostDetail:
    _validate_catalogue(payload.category, payload.language)
    post = FarmingPost(
        author_id=author.id,
        title=payload.title,
        category=payload.category,
        language=payload.language,
        kind=payload.kind.value,
        body=payload.body if payload.kind == PostKind.TEXT else None,
        caption=payload.caption if payload.kind != PostKind.TEXT else None,
        status=PostStatus.DRAFT.value,
        upload_status=UploadStatus.NONE.value,
    )
    db.add(post)
    db.commit()
    db.refresh(post)
    return _to_detail(db, post, author, preview=True)


@router.patch(
    "/posts/{post_id}",
    response_model=PostDetail,
    summary="Edit your own post",
    responses={404: {"description": "Post not found or not yours"}},
)
def update_post(
    post_id: int, payload: PostUpdate, author: CurrentUser, db: DbSession
) -> PostDetail:
    post = _owned_post(db, post_id, author)
    _validate_catalogue(payload.category, payload.language)

    if payload.title is not None:
        post.title = " ".join(payload.title.split())
    if payload.category is not None:
        post.category = payload.category
    if payload.language is not None:
        post.language = payload.language
    if "body" in payload.model_fields_set and post.kind == PostKind.TEXT:
        body = (payload.body or "").strip()
        if not body:
            raise HTTPException(422, detail="a text post needs a body")
        post.body = body
    if "caption" in payload.model_fields_set and post.kind in (PostKind.VIDEO, PostKind.PHOTO):
        caption = (payload.caption or "").strip()
        if not caption:
            raise HTTPException(422, detail=f"a {post.kind} post needs a caption")
        post.caption = caption

    db.commit()
    db.refresh(post)
    return _to_detail(db, post, author, preview=True)


@router.post(
    "/posts/{post_id}/publish",
    response_model=PostDetail,
    summary="Publish your post",
    responses={
        404: {"description": "Post not found or not yours"},
        409: {"description": "A video post's upload is not verified yet"},
    },
)
def publish_post(post_id: int, author: CurrentUser, db: DbSession) -> PostDetail:
    post = _owned_post(db, post_id, author)

    if post.kind in (PostKind.VIDEO, PostKind.PHOTO) and post.upload_status != UploadStatus.READY.value:
        what = "Video" if post.kind == PostKind.VIDEO else "Photo"
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                f"{what} upload is not verified yet; upload the file and verify it "
                "before publishing"
            ),
        )

    if post.moderation_status == ModerationStatus.HIDDEN.value:
        # Publication state and moderation state are separate: publishing a hidden post
        # would put it straight back in front of readers, bypassing the decision.
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                "This post was hidden by moderation. It cannot be published until a "
                "moderator restores it."
            ),
        )

    if post.status != PostStatus.PUBLISHED.value:
        post.status = PostStatus.PUBLISHED.value
        # The first publication timestamp is kept on re-publication.
        post.published_at = post.published_at or datetime.now(UTC)
        db.commit()
        db.refresh(post)
    return _to_detail(db, post, author, preview=True)


@router.delete(
    "/posts/{post_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete your own post (and its video)",
    responses={404: {"description": "Post not found or not yours"}},
)
def delete_post(post_id: int, author: CurrentUser, db: DbSession) -> None:
    post = _owned_post(db, post_id, author)
    path = post.storage_path
    db.delete(post)
    db.commit()
    # Remove the stored MP4 too, so deleting a post does not leave an orphan.
    if path:
        storage.delete_object(path)


@router.post(
    "/posts/{post_id}/unpublish",
    response_model=PostDetail,
    summary="Move a published post back to draft",
    responses={
        404: {"description": "Post not found or not yours"},
        409: {"description": "Post is already a draft"},
    },
)
def unpublish_post(post_id: int, author: CurrentUser, db: DbSession) -> PostDetail:
    post = _owned_post(db, post_id, author)
    if post.status != PostStatus.PUBLISHED.value:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Post is already a draft")
    post.status = PostStatus.DRAFT.value
    # Unpublishing stops new playback links; existing ones expire on their own TTL.
    db.commit()
    db.refresh(post)
    return _to_detail(db, post, author, preview=True)


# --- video upload -----------------------------------------------------------


@router.post(
    "/posts/{post_id}/video/upload-url",
    response_model=UploadTicket,
    summary="Issue a signed upload URL for a video post (author only)",
    responses={
        404: {"description": "Post not found, not yours, or not a video post"},
        409: {"description": "This post already has a verified upload"},
        503: {"description": "Video storage is not configured"},
    },
)
def create_upload_url(post_id: int, author: CurrentUser, db: DbSession) -> UploadTicket:
    post = _owned_post(db, post_id, author)
    if post.kind != PostKind.VIDEO:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Post not found")
    if post.upload_status == UploadStatus.READY.value:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail="This post already has a verified video",
        )
    storage.require_configured()

    # The server chooses the path: one MP4 per post, unguessable name.
    path = storage.build_object_path(post.id)
    try:
        upload_url = storage.create_signed_upload_url(path)
    except storage.StorageError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=f"Storage error: {exc}") from exc

    # A pending upload invalidates any previously verified file.
    previous_path = post.storage_path
    post.storage_path = path
    post.upload_status = UploadStatus.PENDING.value
    post.upload_verified_at = None
    post.size_bytes = None
    post.mime_type = None
    db.commit()

    # Re-uploading replaces the file; remove the old object so it is not orphaned.
    if previous_path and previous_path != path:
        storage.delete_object(previous_path)

    return UploadTicket(
        post_id=post.id,
        upload_url=upload_url,
        storage_path=path,
        expires_in=settings.video_upload_url_ttl_seconds,
        max_bytes=settings.video_max_bytes,
        mime_type=storage.ALLOWED_MIME,
    )


@router.post(
    "/posts/{post_id}/video/verify",
    response_model=UploadVerification,
    summary="Verify the uploaded object (size and format) and mark it ready",
    responses={
        404: {"description": "Post not found, not yours, or not a video post"},
        422: {"description": "Uploaded file is missing, oversized, or not an MP4"},
        503: {"description": "Video storage is not configured"},
    },
)
def verify_upload(post_id: int, author: CurrentUser, db: DbSession) -> UploadVerification:
    post = _owned_post(db, post_id, author)
    if post.kind != PostKind.VIDEO or not post.storage_path:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Post not found")
    storage.require_configured()

    try:
        info = storage.object_info(post.storage_path)
    except storage.StorageError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=f"Storage error: {exc}") from exc

    def reject(reason: str) -> None:
        post.upload_status = UploadStatus.REJECTED.value
        post.upload_verified_at = None
        db.commit()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=reason)

    if info is None or not info.get("size"):
        reject("No uploaded file found for this post; upload the MP4 before verifying")

    size = int(info["size"])
    mime = (info.get("mimetype") or "").lower()

    if size > settings.video_max_bytes:
        reject(
            f"Video is {size / (1024 * 1024):.1f} MB, which exceeds the "
            f"{settings.video_max_bytes / (1024 * 1024):.0f} MB limit"
        )
    if mime != storage.ALLOWED_MIME:
        reject(f"Unsupported media type {mime or 'unknown'!r}; only video/mp4 is accepted")

    head = storage.read_object_head(post.storage_path)
    if not storage.looks_like_mp4(head):
        reject("The uploaded file is not a valid MP4 video")

    post.upload_status = UploadStatus.READY.value
    post.upload_verified_at = datetime.now(UTC)
    post.size_bytes = size
    post.mime_type = storage.ALLOWED_MIME
    db.commit()

    return UploadVerification(
        post_id=post.id,
        upload_status=UploadStatus(post.upload_status),
        size_bytes=post.size_bytes,
        mime_type=post.mime_type,
        can_publish=True,
    )


@router.get(
    "/posts/{post_id}/playback-url",
    response_model=PostDetail,
    summary="Get a short-lived signed playback URL",
    responses={404: {"description": "Post not found, not published, and not yours"}},
)
def playback_url(post_id: int, current_user: CurrentUser, db: DbSession) -> PostDetail:
    post = _post_or_404(db, post_id)
    is_owner = post.author_id == current_user.id
    if post.status != PostStatus.PUBLISHED.value and not is_owner:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Post not found")
    if post.moderation_status == ModerationStatus.HIDDEN.value and not (
        is_owner or is_moderator(current_user, db)
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Post not found")
    return _to_detail(db, post, current_user, preview=is_owner)



# --- photo upload (Photo posts) ---------------------------------------------
#
# Same two-step flow as video: a server-generated path in a dedicated private bucket, a
# signed PUT the browser uses directly, then a server-side verify that reads the stored
# object and sniffs its real header. Only a verified photo may be published.


@router.post(
    "/posts/{post_id}/photo/upload-url",
    response_model=UploadTicket,
    summary="Issue a signed upload URL for a photo post (author only)",
    responses={
        404: {"description": "Post not found, not yours, or not a photo post"},
        409: {"description": "This post already has a verified photo"},
        503: {"description": "Photo storage is not configured"},
    },
)
def create_photo_upload_url(post_id: int, author: CurrentUser, db: DbSession) -> UploadTicket:
    post = _owned_post(db, post_id, author)
    if post.kind != PostKind.PHOTO:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Post not found")
    if post.upload_status == UploadStatus.READY.value:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail="This post already has a verified photo",
        )
    storage.require_post_photo_storage()

    # The server chooses the path. The extension is fixed here as jpg; the verified type is
    # confirmed from the bytes at verify time, so a mislabelled file is still rejected.
    path = storage.build_photo_path(post.id, "jpg")
    try:
        upload_url = storage.create_signed_upload_url(
            path, bucket=settings.supabase_post_photo_bucket
        )
    except storage.StorageError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=f"Storage error: {exc}") from exc

    # A pending upload invalidates any previously verified file.
    previous_path = post.storage_path
    post.storage_path = path
    post.upload_status = UploadStatus.PENDING.value
    post.upload_verified_at = None
    post.size_bytes = None
    post.mime_type = None
    db.commit()

    # Re-uploading replaces the file; remove the old object so it is not orphaned.
    if previous_path and previous_path != path:
        storage.delete_object(previous_path, bucket=settings.supabase_post_photo_bucket)

    return UploadTicket(
        post_id=post.id,
        upload_url=upload_url,
        storage_path=path,
        expires_in=settings.video_upload_url_ttl_seconds,
        max_bytes=settings.post_photo_max_bytes,
        mime_type=list(storage.PHOTO_ALLOWED_MIME),
        bucket=settings.supabase_post_photo_bucket,
    )


@router.post(
    "/posts/{post_id}/photo/verify",
    response_model=UploadVerification,
    summary="Verify the uploaded photo (size and image format) and mark it ready",
    responses={
        404: {"description": "Post not found, not yours, or not a photo post"},
        422: {"description": "Uploaded file is missing, oversized, or not a JPEG/PNG/WebP"},
        503: {"description": "Photo storage is not configured"},
    },
)
def verify_photo_upload(post_id: int, author: CurrentUser, db: DbSession) -> UploadVerification:
    post = _owned_post(db, post_id, author)
    if post.kind != PostKind.PHOTO or not post.storage_path:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Post not found")
    storage.require_post_photo_storage()

    bucket = settings.supabase_post_photo_bucket
    try:
        info = storage.object_info(post.storage_path, bucket=bucket)
    except storage.StorageError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=f"Storage error: {exc}") from exc

    def reject(reason: str) -> None:
        post.upload_status = UploadStatus.REJECTED.value
        post.upload_verified_at = None
        db.commit()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=reason)

    if info is None or not info.get("size"):
        reject("No uploaded file found for this post; upload an image before verifying")

    size = int(info["size"])
    mime = (info.get("mimetype") or "").lower()

    if size > settings.post_photo_max_bytes:
        reject(
            f"Image is {size / (1024 * 1024):.1f} MB, which exceeds the "
            f"{settings.post_photo_max_bytes / (1024 * 1024):.0f} MB limit"
        )
    if mime not in storage.PHOTO_ALLOWED_MIME:
        reject(
            f"Unsupported media type {mime or 'unknown'!r}; only "
            "image/jpeg, image/png and image/webp are accepted"
        )

    # Trust the bytes, not the declared type: sniff the real header.
    head = storage.read_object_head(post.storage_path, bucket=bucket)
    ok, sniffed = storage.looks_like_image(head)
    if not ok or sniffed is None:
        reject("The uploaded file is not a valid JPEG, PNG or WebP image")
    # The declared MIME and the sniffed one must agree (a .png that is really a JPEG is fine
    # only if both say JPEG; a text file renamed .png is rejected above).
    if sniffed != mime:
        reject(
            f"Declared media type {mime!r} does not match the file's actual type {sniffed!r}"
        )

    post.upload_status = UploadStatus.READY.value
    post.upload_verified_at = datetime.now(UTC)
    post.size_bytes = size
    post.mime_type = sniffed
    db.commit()

    return UploadVerification(
        post_id=post.id,
        upload_status=UploadStatus(post.upload_status),
        size_bytes=post.size_bytes,
        mime_type=post.mime_type,
        can_publish=True,
    )


@router.get(
    "/posts/{post_id}/image-url",
    response_model=PostDetail,
    summary="Get a short-lived signed image read URL",
    responses={404: {"description": "Post not found, not published, and not yours"}},
)
def image_url(post_id: int, current_user: CurrentUser, db: DbSession) -> PostDetail:
    post = _post_or_404(db, post_id)
    is_owner = post.author_id == current_user.id
    if post.status != PostStatus.PUBLISHED.value and not is_owner:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Post not found")
    # A hidden post is 404 to readers here exactly like the detail page; the author and a
    # moderator can still open it, but no new image link is issued for it (see ``_image_url``).
    if post.moderation_status == ModerationStatus.HIDDEN.value and not (
        is_owner or is_moderator(current_user, db)
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Post not found")
    return _to_detail(db, post, current_user, preview=is_owner)
