"""Photo posts: a third post kind (migration 0037).

A photo post is a **JPEG, PNG or WebP** image up to **8 MB** with a text caption, uploaded
through the same signed two-step flow as video (server-generated path, signed PUT, then a
server-side verify), but into its **own private bucket**. Publishing is refused until the
stored file is verified, and image read links follow the same visibility rules as video.

Covered here:

* **photo flow** — create a draft, get a signed upload ticket for the photo bucket, verify a
  valid image, publish, and read a signed image link;
* **invalid files** — a text file, a wrong declared MIME, a mismatched sniffed type, an
  oversized image, and a missing object are each rejected (422) and block publishing;
* **draft privacy** — a photo draft is 404 to everyone but its author, even its image link;
* **hidden posts** — a hidden photo issues no new image link and leaves the feed;
* **feed filter** — ``?kind=text|photo|video`` narrows the feed, no filter returns all;
* **the existing flows** — Text and Video still create, publish and filter as before.

Upload tests use a deterministic fake storage layer (no network); a live round trip is skipped
unless Supabase Storage is configured.
"""

import uuid

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
POSTS = "/api/v1/posts"
MOD = "/api/v1/moderation"
PASSWORD = "S3cure-Passw0rd"

PHOTO_BUCKET = "krishima-post-photos"
PHOTO_MAX = 8 * 1024 * 1024

# Minimal real headers for each accepted format.
JPEG_HEAD = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01" + b"\x00" * 40
PNG_HEAD = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40
WEBP_HEAD = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 40


# --- helpers ----------------------------------------------------------------


def _register(client: TestClient, email: str, roles: list[str], name: str = "User") -> str:
    r = client.post(
        REGISTER, json={"name": name, "email": email, "password": PASSWORD, "roles": roles}
    )
    assert r.status_code == 201, r.text
    return email


def _token(client: TestClient, email: str) -> str:
    r = client.post(LOGIN, json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _text_post(client: TestClient, token: str, *, title: str = "Mulching basics") -> dict:
    r = client.post(
        POSTS,
        json={
            "kind": "text",
            "title": title,
            "category": "soil_health",
            "language": "en",
            "body": "Spread a 5 cm mulch layer after sowing.",
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _photo_post(
    client: TestClient, token: str, *, title: str = "Healthy seedling", caption: str = "Day 6"
) -> dict:
    r = client.post(
        POSTS,
        json={
            "kind": "photo",
            "title": title,
            "category": "crop_management",
            "language": "en",
            "caption": caption,
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _video_post(client: TestClient, token: str, *, title: str = "Drip line setup") -> dict:
    r = client.post(
        POSTS,
        json={
            "kind": "video",
            "title": title,
            "category": "irrigation",
            "language": "hi",
            "caption": "How we laid drip lines.",
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _publish(client: TestClient, token: str, post_id: int):
    return client.post(f"{POSTS}/{post_id}/publish", headers=_auth(token))


def _photo_ticket(client: TestClient, token: str, post_id: int):
    return client.post(f"{POSTS}/{post_id}/photo/upload-url", headers=_auth(token))


def _photo_verify(client: TestClient, token: str, post_id: int):
    return client.post(f"{POSTS}/{post_id}/photo/verify", headers=_auth(token))


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "farmer": _token(client, _register(client, "phf@example.com", ["farmer"], "Farmer")),
        "creator": _token(
            client, _register(client, "phc@example.com", ["content_creator"], "Creator")
        ),
        "buyer": _token(client, _register(client, "phb@example.com", ["buyer"], "Buyer")),
        "worker": _token(client, _register(client, "phw@example.com", ["worker"], "Worker")),
    }


@pytest.fixture
def fake_storage(monkeypatch):
    """Deterministic stand-in for Supabase Storage, aware of the photo bucket.

    ``state['info']`` is what ``object_info`` returns, ``state['head']`` the object's first
    bytes. Every call records which bucket it was for, so the tests can prove photo uploads
    never touch the video bucket.
    """
    from app.services import storage as storage_mod

    state = {
        "info": {"size": 512 * 1024, "mimetype": "image/jpeg"},
        "head": JPEG_HEAD,
        "deleted": [],
        "info_buckets": [],
        "upload_buckets": [],
    }

    monkeypatch.setattr(storage_mod, "storage_configured", lambda: True)
    monkeypatch.setattr(storage_mod, "post_photo_storage_configured", lambda: True)
    monkeypatch.setattr(
        storage_mod,
        "build_photo_path",
        lambda post_id, ext: f"posts/{post_id}/{uuid.uuid4().hex}.{ext}",
    )

    def _upload(path, bucket=None):
        state["upload_buckets"].append(bucket)
        return f"https://storage.test/upload/{bucket or 'videos'}/{path}?token=fake"

    def _info(path, bucket=None):
        state["info_buckets"].append(bucket)
        return state["info"]

    def _head(path, length=32, bucket=None):
        return state["head"]

    def _delete(path, bucket=None):
        state["deleted"].append((bucket, path))

    monkeypatch.setattr(storage_mod, "create_signed_upload_url", _upload)
    monkeypatch.setattr(
        storage_mod,
        "create_signed_playback_url",
        lambda path, expires_in=None, bucket=None: (
            f"https://storage.test/play/{bucket or 'videos'}/{path}?token=fake"
        ),
    )
    monkeypatch.setattr(storage_mod, "object_info", _info)
    monkeypatch.setattr(storage_mod, "read_object_head", _head)
    monkeypatch.setattr(storage_mod, "delete_object", _delete)
    return state


@pytest.fixture
def moderator(cast: dict, monkeypatch: pytest.MonkeyPatch, client: TestClient) -> dict:
    """Enable the moderation allowlist for the worker account."""
    from app.core.config import settings

    me = client.get("/api/v1/users/me", headers=_auth(cast["worker"])).json()
    monkeypatch.setattr(
        type(settings), "moderator_id_set", property(lambda self: frozenset({me["id"]}))
    )
    return cast


# --- the photo field and content rules --------------------------------------


def test_photo_post_needs_a_caption(client: TestClient, cast: dict) -> None:
    r = client.post(
        POSTS,
        json={
            "kind": "photo",
            "title": "No caption photo",
            "category": "crop_management",
            "language": "en",
        },
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422
    assert "needs a caption" in r.text


def test_photo_post_rejects_body(client: TestClient, cast: dict) -> None:
    r = client.post(
        POSTS,
        json={
            "kind": "photo",
            "title": "Body instead",
            "category": "crop_management",
            "language": "en",
            "caption": "ok",
            "body": "not allowed on a photo",
        },
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


def test_all_eight_roles_can_create_a_photo_draft(client: TestClient) -> None:
    roles = [
        "farmer",
        "buyer",
        "retailer",
        "transporter",
        "warehouse_operator",
        "worker",
        "content_creator",
        "equipment_owner",
    ]
    for i, role in enumerate(roles):
        token = _token(
            client,
            _register(client, f"ph-all-{i}@example.com", [role], role),
        )
        post = _photo_post(client, token, title=f"Photo by {role}")
        assert post["kind"] == "photo"
        assert post["status"] == "draft"


# --- the photo upload and publish flow --------------------------------------


def test_photo_upload_and_publish(client: TestClient, cast: dict, fake_storage) -> None:
    post = _photo_post(client, cast["farmer"])
    assert post["kind"] == "photo"
    assert post["upload_status"] == "none"
    assert post["can_publish"] is False

    ticket = _photo_ticket(client, cast["farmer"], post["id"])
    assert ticket.status_code == 200, ticket.text
    body = ticket.json()
    assert body["bucket"] == PHOTO_BUCKET
    assert body["storage_path"].startswith(f"posts/{post['id']}/")
    assert body["storage_path"].endswith(".jpg")
    assert body["max_bytes"] == PHOTO_MAX
    assert set(body["mime_type"]) == {"image/jpeg", "image/png", "image/webp"}
    # The signed upload was requested for the photo bucket, never the video one.
    assert fake_storage["upload_buckets"] == [PHOTO_BUCKET]

    verify = _photo_verify(client, cast["farmer"], post["id"])
    assert verify.status_code == 200, verify.text
    assert verify.json()["upload_status"] == "ready"
    assert verify.json()["can_publish"] is True
    assert verify.json()["mime_type"] == "image/jpeg"
    assert fake_storage["info_buckets"] == [PHOTO_BUCKET]

    pub = _publish(client, cast["farmer"], post["id"])
    assert pub.status_code == 200, pub.text
    assert pub.json()["status"] == "published"
    assert pub.json()["media_kind"] == "photo"


def test_png_and_webp_are_accepted(client: TestClient, cast: dict, fake_storage) -> None:
    for mime, head in (("image/png", PNG_HEAD), ("image/webp", WEBP_HEAD)):
        fake_storage["info"] = {"size": 400 * 1024, "mimetype": mime}
        fake_storage["head"] = head
        post = _photo_post(client, cast["farmer"], title=f"{mime} photo")
        _photo_ticket(client, cast["farmer"], post["id"])
        verify = _photo_verify(client, cast["farmer"], post["id"])
        assert verify.status_code == 200, verify.text
        assert verify.json()["mime_type"] == mime


def test_publish_blocked_before_verification(client: TestClient, cast: dict, fake_storage) -> None:
    post = _photo_post(client, cast["farmer"])
    # No upload at all.
    r = _publish(client, cast["farmer"], post["id"])
    assert r.status_code == 409
    assert "not verified" in r.json()["detail"].lower()

    # A ticket without a verify is still not publishable.
    _photo_ticket(client, cast["farmer"], post["id"])
    assert _publish(client, cast["farmer"], post["id"]).status_code == 409


def test_photo_draft_preview_has_a_link(client: TestClient, cast: dict, fake_storage) -> None:
    post = _photo_post(client, cast["farmer"])
    _photo_ticket(client, cast["farmer"], post["id"])
    _photo_verify(client, cast["farmer"], post["id"])

    mine = client.get(f"{POSTS}/{post['id']}", params={"preview": "true"}, headers=_auth(cast["farmer"]))
    assert mine.status_code == 200
    assert mine.json()["image_url"].startswith("https://storage.test/play/")
    assert PHOTO_BUCKET in mine.json()["image_url"]
    assert mine.json()["image_expires_in"] == 300


def test_published_photo_link_visible_to_readers(client: TestClient, cast: dict, fake_storage) -> None:
    post = _photo_post(client, cast["farmer"])
    _photo_ticket(client, cast["farmer"], post["id"])
    _photo_verify(client, cast["farmer"], post["id"])
    _publish(client, cast["farmer"], post["id"])

    link = client.get(f"{POSTS}/{post['id']}/image-url", headers=_auth(cast["buyer"]))
    assert link.status_code == 200, link.text
    assert link.json()["image_url"].startswith("https://storage.test/play/")
    assert PHOTO_BUCKET in link.json()["image_url"]


# --- invalid image files -----------------------------------------------------


def test_text_file_is_not_a_valid_image(client: TestClient, cast: dict, fake_storage) -> None:
    fake_storage["info"] = {"size": 2048, "mimetype": "image/png"}  # declared as a PNG
    fake_storage["head"] = b"This is plain text, not an image.\n"
    post = _photo_post(client, cast["farmer"])
    _photo_ticket(client, cast["farmer"], post["id"])
    r = _photo_verify(client, cast["farmer"], post["id"])
    assert r.status_code == 422
    assert "not a valid" in r.json()["detail"]
    assert _publish(client, cast["farmer"], post["id"]).status_code == 409


def test_wrong_declared_media_type_rejected(client: TestClient, cast: dict, fake_storage) -> None:
    fake_storage["info"] = {"size": 2048, "mimetype": "image/gif"}
    fake_storage["head"] = JPEG_HEAD
    post = _photo_post(client, cast["farmer"])
    _photo_ticket(client, cast["farmer"], post["id"])
    r = _photo_verify(client, cast["farmer"], post["id"])
    assert r.status_code == 422
    assert "Unsupported media type" in r.json()["detail"]


def test_declared_and_actual_type_must_match(client: TestClient, cast: dict, fake_storage) -> None:
    """A file declared PNG whose bytes are actually a JPEG is rejected."""
    fake_storage["info"] = {"size": 2048, "mimetype": "image/png"}
    fake_storage["head"] = JPEG_HEAD
    post = _photo_post(client, cast["farmer"])
    _photo_ticket(client, cast["farmer"], post["id"])
    r = _photo_verify(client, cast["farmer"], post["id"])
    assert r.status_code == 422
    assert "does not match" in r.json()["detail"]


def test_oversized_image_rejected(client: TestClient, cast: dict, fake_storage) -> None:
    fake_storage["info"] = {"size": 9 * 1024 * 1024, "mimetype": "image/jpeg"}
    post = _photo_post(client, cast["farmer"])
    _photo_ticket(client, cast["farmer"], post["id"])
    r = _photo_verify(client, cast["farmer"], post["id"])
    assert r.status_code == 422
    assert "exceeds" in r.json()["detail"]
    assert _publish(client, cast["farmer"], post["id"]).status_code == 409


def test_missing_object_rejected(client: TestClient, cast: dict, fake_storage) -> None:
    fake_storage["info"] = None
    post = _photo_post(client, cast["farmer"])
    _photo_ticket(client, cast["farmer"], post["id"])
    r = _photo_verify(client, cast["farmer"], post["id"])
    assert r.status_code == 422
    assert "No uploaded file" in r.json()["detail"]


def test_video_upload_url_on_photo_is_404(client: TestClient, cast: dict, fake_storage) -> None:
    post = _photo_post(client, cast["farmer"])
    r = client.post(f"{POSTS}/{post['id']}/video/upload-url", headers=_auth(cast["farmer"]))
    assert r.status_code == 404


def test_photo_upload_url_on_text_is_404(client: TestClient, cast: dict, fake_storage) -> None:
    post = _text_post(client, cast["farmer"])
    assert _photo_ticket(client, cast["farmer"], post["id"]).status_code == 404


def test_other_user_cannot_upload_or_verify_photo(
    client: TestClient, cast: dict, fake_storage
) -> None:
    post = _photo_post(client, cast["farmer"])
    assert _photo_ticket(client, cast["creator"], post["id"]).status_code == 404
    # Issue a ticket as the owner, then a stranger still cannot verify it.
    _photo_ticket(client, cast["farmer"], post["id"])
    assert _photo_verify(client, cast["creator"], post["id"]).status_code == 404


def test_photo_storage_unconfigured_returns_503(
    client: TestClient, cast: dict, monkeypatch
) -> None:
    from app.services import storage as storage_mod

    monkeypatch.setattr(storage_mod, "post_photo_storage_configured", lambda: False)
    post = _photo_post(client, cast["farmer"])
    r = _photo_ticket(client, cast["farmer"], post["id"])
    assert r.status_code == 503
    assert "not configured" in r.json()["detail"]


# --- draft privacy -----------------------------------------------------------


def test_photo_draft_hidden_from_others(client: TestClient, cast: dict, fake_storage) -> None:
    post = _photo_post(client, cast["farmer"])
    _photo_ticket(client, cast["farmer"], post["id"])
    _photo_verify(client, cast["farmer"], post["id"])

    # Another account cannot read the draft...
    assert client.get(f"{POSTS}/{post['id']}", headers=_auth(cast["buyer"])).status_code == 404
    # ...nor its image link.
    assert (
        client.get(f"{POSTS}/{post['id']}/image-url", headers=_auth(cast["buyer"])).status_code
        == 404
    )
    # The author can.
    assert client.get(f"{POSTS}/{post['id']}", headers=_auth(cast["farmer"])).status_code == 200


def test_photo_draft_not_in_feed(client: TestClient, cast: dict, fake_storage) -> None:
    post = _photo_post(client, cast["farmer"])
    _photo_ticket(client, cast["farmer"], post["id"])
    _photo_verify(client, cast["farmer"], post["id"])
    assert client.get(POSTS, headers=_auth(cast["buyer"])).json()["total"] == 0


# --- hidden posts ------------------------------------------------------------


def test_hidden_photo_leaves_feed_and_issues_no_link(
    client: TestClient, moderator: dict, fake_storage
) -> None:
    post = _photo_post(client, moderator["farmer"])
    _photo_ticket(client, moderator["farmer"], post["id"])
    _photo_verify(client, moderator["farmer"], post["id"])
    _publish(client, moderator["farmer"], post["id"])
    assert client.get(POSTS, headers=_auth(moderator["buyer"])).json()["total"] == 1

    hidden = client.post(f"{MOD}/posts/{post['id']}/hide", json={}, headers=_auth(moderator["worker"]))
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["moderation_status"] == "hidden"

    # Gone from the feed for readers.
    assert client.get(POSTS, headers=_auth(moderator["buyer"])).json()["total"] == 0
    # Reader detail and link are 404.
    assert client.get(f"{POSTS}/{post['id']}", headers=_auth(moderator["buyer"])).status_code == 404
    assert (
        client.get(f"{POSTS}/{post['id']}/image-url", headers=_auth(moderator["buyer"])).status_code
        == 404
    )
    # The author still sees the post, but no image link is issued while it is hidden.
    author = client.get(f"{POSTS}/{post['id']}", headers=_auth(moderator["farmer"])).json()
    assert author["hidden_by_moderation"] is True
    assert author["image_url"] is None
    assert (
        client.get(f"{POSTS}/{post['id']}/image-url", headers=_auth(moderator["farmer"])).json()[
            "image_url"
        ]
        is None
    )


# --- feed filter -------------------------------------------------------------


def test_feed_filters_by_post_type(client: TestClient, cast: dict, fake_storage) -> None:
    text = _text_post(client, cast["farmer"], title="A text lesson")
    _publish(client, cast["farmer"], text["id"])

    photo = _photo_post(client, cast["farmer"], title="A photo lesson")
    _photo_ticket(client, cast["farmer"], photo["id"])
    _photo_verify(client, cast["farmer"], photo["id"])
    _publish(client, cast["farmer"], photo["id"])

    video = _video_post(client, cast["farmer"], title="A video lesson")
    # No video storage in this fixture's shape: publish via the video flow needs verify;
    # instead assert the kind filter on the two published kinds, and that the video draft
    # is not in the feed at all.
    assert video["kind"] == "video"

    # No filter: every visible published post.
    all_posts = client.get(POSTS, headers=_auth(cast["buyer"])).json()
    assert all_posts["total"] == 2
    assert {p["kind"] for p in all_posts["items"]} == {"text", "photo"}

    texts = client.get(POSTS, params={"kind": "text"}, headers=_auth(cast["buyer"])).json()
    assert [p["title"] for p in texts["items"]] == ["A text lesson"]

    photos = client.get(POSTS, params={"kind": "photo"}, headers=_auth(cast["buyer"])).json()
    assert [p["title"] for p in photos["items"]] == ["A photo lesson"]

    videos = client.get(POSTS, params={"kind": "video"}, headers=_auth(cast["buyer"])).json()
    assert videos["total"] == 0


def test_feed_filter_rejects_unknown_kind(client: TestClient, cast: dict) -> None:
    r = client.get(POSTS, params={"kind": "audio"}, headers=_auth(cast["buyer"]))
    assert r.status_code == 422


def test_feed_threads_kind_with_other_filters(client: TestClient, cast: dict, fake_storage) -> None:
    a = _photo_post(client, cast["farmer"], title="Pest photo")
    client.patch(
        f"{POSTS}/{a['id']}", json={"category": "pest_control"}, headers=_auth(cast["farmer"])
    )
    _photo_ticket(client, cast["farmer"], a["id"])
    _photo_verify(client, cast["farmer"], a["id"])
    _publish(client, cast["farmer"], a["id"])

    b = _text_post(client, cast["farmer"], title="Pest notes")
    client.patch(
        f"{POSTS}/{b['id']}", json={"category": "pest_control"}, headers=_auth(cast["farmer"])
    )
    _publish(client, cast["farmer"], b["id"])

    both = client.get(
        POSTS, params={"category": "pest_control", "kind": "photo"}, headers=_auth(cast["buyer"])
    ).json()
    assert [p["title"] for p in both["items"]] == ["Pest photo"]


# --- the existing Text and Video flows are untouched -------------------------


def test_text_flow_still_works(client: TestClient, cast: dict) -> None:
    post = _text_post(client, cast["farmer"])
    assert post["kind"] == "text"
    assert post["status"] == "draft"
    pub = _publish(client, cast["farmer"], post["id"])
    assert pub.status_code == 200
    assert pub.json()["status"] == "published"
    assert pub.json()["media_kind"] is None
    assert client.get(POSTS, headers=_auth(cast["buyer"])).json()["total"] == 1


def test_video_flow_still_works(client: TestClient, cast: dict, fake_storage, monkeypatch) -> None:
    """The video two-step flow (now sharing one verification lifecycle) is unchanged."""
    from app.services import storage as storage_mod

    # The shared fake only wires the photo path builder; point the video one at it too, and
    # describe a valid MP4 for verify.
    monkeypatch.setattr(
        storage_mod,
        "build_object_path",
        lambda post_id: f"posts/{post_id}/{uuid.uuid4().hex}.mp4",
    )
    fake_storage["info"] = {"size": 2 * 1024 * 1024, "mimetype": "video/mp4"}
    fake_storage["head"] = b"\x00\x00\x00\x18ftypmp42"

    post = _video_post(client, cast["farmer"])
    ticket = client.post(f"{POSTS}/{post['id']}/video/upload-url", headers=_auth(cast["farmer"]))
    assert ticket.status_code == 200, ticket.text
    assert ticket.json()["storage_path"].endswith(".mp4")

    verify = client.post(f"{POSTS}/{post['id']}/video/verify", headers=_auth(cast["farmer"]))
    assert verify.status_code == 200, verify.text
    assert verify.json()["upload_status"] == "ready"

    pub = _publish(client, cast["farmer"], post["id"])
    assert pub.status_code == 200, pub.text
    assert pub.json()["media_kind"] == "video"
    assert client.get(f"{POSTS}/{post['id']}/playback-url", headers=_auth(cast["buyer"])).status_code == 200


# --- live storage round trip -------------------------------------------------


def test_live_photo_roundtrip(client: TestClient, cast: dict) -> None:
    """End-to-end against real Supabase Storage (skipped when not configured)."""
    from app.services import storage as storage_mod

    if not storage_mod.post_photo_storage_configured():
        pytest.skip("Supabase photo storage is not configured")

    import urllib.request

    post = _photo_post(client, cast["farmer"], title="Live photo roundtrip")
    ticket = _photo_ticket(client, cast["farmer"], post["id"])
    if ticket.status_code == 503:
        pytest.skip("Supabase photo storage is not configured")
    if ticket.status_code == 502:
        pytest.skip("Supabase photo bucket is not provisioned (could not sign an upload URL)")
    assert ticket.status_code == 200, ticket.text
    upload_url = ticket.json()["upload_url"]
    path = ticket.json()["storage_path"]

    req = urllib.request.Request(upload_url, data=PNG_HEAD + b"\x00" * 64, method="PUT")
    req.add_header("Content-Type", "image/png")
    with urllib.request.urlopen(req, timeout=60) as resp:
        assert resp.status in (200, 201)

    verify = _photo_verify(client, cast["farmer"], post["id"])
    assert verify.status_code == 200, verify.text
    assert verify.json()["upload_status"] == "ready"

    assert _publish(client, cast["farmer"], post["id"]).status_code == 200

    storage_mod.delete_object(path, bucket=PHOTO_BUCKET)
