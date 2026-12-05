"""Phase 5D tests: farming posts, the Learn feed, and video upload verification.

Upload tests use a **fake storage layer** so size/format/missing-object cases are
deterministic and never depend on the network. A separate live-storage smoke test
runs only when Supabase Storage is configured (see ``test_live_storage_roundtrip``).
"""

import io
import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
POSTS = "/api/v1/posts"
PASSWORD = "S3cure-Passw0rd"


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


def _text_post(client: TestClient, token: str, **overrides) -> dict:
    body = {
        "kind": "text",
        "title": "Mulching keeps soil moisture",
        "category": "soil_health",
        "language": "en",
        "body": "Spread a 5 cm mulch layer after sowing to cut evaporation.",
    }
    body.update(overrides)
    r = client.post(POSTS, json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _video_post(client: TestClient, token: str, **overrides) -> dict:
    body = {
        "kind": "video",
        "title": "Drip irrigation setup",
        "category": "irrigation",
        "language": "hi",
        "caption": "How we laid drip lines across two acres.",
    }
    body.update(overrides)
    r = client.post(POSTS, json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _publish(client: TestClient, token: str, post_id: int):
    return client.post(f"{POSTS}/{post_id}/publish", headers=_auth(token))


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "farmer": _token(client, _register(client, "pf@example.com", ["farmer"], "Farmer")),
        "creator": _token(
            client, _register(client, "pc@example.com", ["content_creator"], "Creator")
        ),
        "buyer": _token(client, _register(client, "pb@example.com", ["buyer"], "Buyer")),
        "worker": _token(client, _register(client, "pw@example.com", ["worker"], "Worker")),
    }


# --- authoring from different roles ----------------------------------------


def test_farmer_can_publish_text_post(client: TestClient, cast: dict) -> None:
    post = _text_post(client, cast["farmer"])
    assert post["status"] == "draft"
    assert post["published_at"] is None

    r = _publish(client, cast["farmer"], post["id"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "published"
    assert r.json()["published_at"] is not None


def test_content_creator_can_publish(client: TestClient, cast: dict) -> None:
    post = _text_post(client, cast["creator"], title="Composting basics")
    r = _publish(client, cast["creator"], post["id"])
    assert r.status_code == 200
    assert r.json()["status"] == "published"


@pytest.mark.parametrize("who", ["farmer", "creator", "buyer", "worker"])
def test_every_role_can_author(client: TestClient, cast: dict, who: str) -> None:
    post = _text_post(client, cast[who], title=f"Post by {who}")
    assert post["author_id"] > 0


def test_anonymous_cannot_author(client: TestClient) -> None:
    r = client.post(
        POSTS,
        json={"kind": "text", "title": "x" * 5, "category": "soil_health", "language": "en", "body": "b"},
    )
    assert r.status_code == 401


def test_text_post_requires_body(client: TestClient, cast: dict) -> None:
    r = client.post(
        POSTS,
        json={"kind": "text", "title": "No body", "category": "soil_health", "language": "en"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


def test_video_post_requires_caption(client: TestClient, cast: dict) -> None:
    r = client.post(
        POSTS,
        json={"kind": "video", "title": "No caption", "category": "irrigation", "language": "hi"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


def test_unknown_category_and_language_rejected(client: TestClient, cast: dict) -> None:
    r = client.post(
        POSTS,
        json={"kind": "text", "title": "Bad cat", "category": "nonsense", "language": "en", "body": "b"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422
    r = client.post(
        POSTS,
        json={"kind": "text", "title": "Bad lang", "category": "soil_health", "language": "zz", "body": "b"},
        headers=_auth(cast["farmer"]),
    )
    assert r.status_code == 422


# --- drafts and privacy -----------------------------------------------------


def test_draft_hidden_from_others(client: TestClient, cast: dict) -> None:
    post = _text_post(client, cast["farmer"])
    assert client.get(f"{POSTS}/{post['id']}", headers=_auth(cast["buyer"])).status_code == 404
    # The author can read their own draft.
    assert client.get(f"{POSTS}/{post['id']}", headers=_auth(cast["farmer"])).status_code == 200


def test_draft_not_in_feed(client: TestClient, cast: dict) -> None:
    _text_post(client, cast["farmer"])
    assert client.get(POSTS, headers=_auth(cast["buyer"])).json()["total"] == 0


def test_published_visible_to_all_roles(client: TestClient, cast: dict) -> None:
    post = _text_post(client, cast["farmer"])
    _publish(client, cast["farmer"], post["id"])
    for who in ("buyer", "worker", "creator"):
        body = client.get(POSTS, headers=_auth(cast[who])).json()
        assert body["total"] == 1, who


def test_cross_account_edit_blocked(client: TestClient, cast: dict) -> None:
    post = _text_post(client, cast["farmer"])
    r = client.patch(
        f"{POSTS}/{post['id']}", json={"title": "Hijacked title"}, headers=_auth(cast["creator"])
    )
    assert r.status_code == 404
    mine = client.get(f"{POSTS}/{post['id']}", headers=_auth(cast["farmer"])).json()
    assert mine["title"] == "Mulching keeps soil moisture"


def test_cross_account_publish_and_unpublish_blocked(client: TestClient, cast: dict) -> None:
    post = _text_post(client, cast["farmer"])
    assert _publish(client, cast["creator"], post["id"]).status_code == 404

    _publish(client, cast["farmer"], post["id"])
    r = client.post(f"{POSTS}/{post['id']}/unpublish", headers=_auth(cast["creator"]))
    assert r.status_code == 404


def test_my_posts_includes_drafts(client: TestClient, cast: dict) -> None:
    draft = _text_post(client, cast["farmer"], title="Draft one")
    published = _text_post(client, cast["farmer"], title="Published one")
    _publish(client, cast["farmer"], published["id"])

    body = client.get(f"{POSTS}/mine", headers=_auth(cast["farmer"])).json()
    assert body["total"] == 2
    statuses = {p["id"]: p["status"] for p in body["items"]}
    assert statuses[draft["id"]] == "draft"
    assert statuses[published["id"]] == "published"


# --- feed search and filters ------------------------------------------------


def test_feed_title_search(client: TestClient, cast: dict) -> None:
    a = _text_post(client, cast["farmer"], title="Onion storage tips")
    b = _text_post(client, cast["farmer"], title="Wheat sowing window")
    _publish(client, cast["farmer"], a["id"])
    _publish(client, cast["farmer"], b["id"])

    body = client.get(POSTS, params={"q": "onion"}, headers=_auth(cast["buyer"])).json()
    assert body["total"] == 1
    assert body["items"][0]["title"] == "Onion storage tips"


def test_feed_category_and_language_filters(client: TestClient, cast: dict) -> None:
    a = _text_post(client, cast["farmer"], title="Soil post", category="soil_health", language="en")
    b = _text_post(client, cast["farmer"], title="Water post", category="irrigation", language="hi")
    _publish(client, cast["farmer"], a["id"])
    _publish(client, cast["farmer"], b["id"])

    body = client.get(POSTS, params={"category": "irrigation"}, headers=_auth(cast["buyer"])).json()
    assert body["total"] == 1 and body["items"][0]["title"] == "Water post"

    body = client.get(POSTS, params={"language": "en"}, headers=_auth(cast["buyer"])).json()
    assert body["total"] == 1 and body["items"][0]["title"] == "Soil post"


def test_unknown_filter_values_rejected(client: TestClient, cast: dict) -> None:
    assert client.get(POSTS, params={"category": "nope"}, headers=_auth(cast["buyer"])).status_code == 422
    assert client.get(POSTS, params={"language": "zz"}, headers=_auth(cast["buyer"])).status_code == 422


def test_unpublish_removes_from_feed(client: TestClient, cast: dict) -> None:
    post = _text_post(client, cast["farmer"])
    _publish(client, cast["farmer"], post["id"])
    assert client.get(POSTS, headers=_auth(cast["buyer"])).json()["total"] == 1

    r = client.post(f"{POSTS}/{post['id']}/unpublish", headers=_auth(cast["farmer"]))
    assert r.status_code == 200
    assert r.json()["status"] == "draft"
    assert client.get(POSTS, headers=_auth(cast["buyer"])).json()["total"] == 0
    # Direct view is hidden again too.
    assert client.get(f"{POSTS}/{post['id']}", headers=_auth(cast["buyer"])).status_code == 404


def test_unpublish_draft_conflicts(client: TestClient, cast: dict) -> None:
    post = _text_post(client, cast["farmer"])
    assert client.post(f"{POSTS}/{post['id']}/unpublish", headers=_auth(cast["farmer"])).status_code == 409


def test_republish_keeps_first_publication_time(client: TestClient, cast: dict) -> None:
    post = _text_post(client, cast["farmer"])
    first = _publish(client, cast["farmer"], post["id"]).json()["published_at"]
    client.post(f"{POSTS}/{post['id']}/unpublish", headers=_auth(cast["farmer"]))
    second = _publish(client, cast["farmer"], post["id"]).json()["published_at"]
    assert first == second


def test_catalogues_exposed(client: TestClient) -> None:
    cats = client.get(f"{POSTS}/categories").json()
    langs = client.get(f"{POSTS}/languages").json()
    assert any(c["slug"] == "pest_control" for c in cats)
    assert any(lang["code"] == "hi" for lang in langs)


# --- video upload: verification rules --------------------------------------


@pytest.fixture
def fake_storage(monkeypatch):
    """Deterministic stand-in for Supabase Storage.

    Tests set ``state['info']`` (what ``object_info`` returns) and ``state['head']``
    (the first bytes of the object) to exercise each verification branch.
    """
    from app.services import storage as storage_mod

    state = {
        "info": {"size": 2 * 1024 * 1024, "mimetype": "video/mp4"},
        "head": b"\x00\x00\x00\x18ftypmp42",
        "deleted": [],
    }

    monkeypatch.setattr(storage_mod, "storage_configured", lambda: True)
    monkeypatch.setattr(
        storage_mod,
        "build_object_path",
        lambda post_id: f"posts/{post_id}/{uuid.uuid4().hex}.mp4",
    )
    monkeypatch.setattr(
        storage_mod,
        "create_signed_upload_url",
        lambda path: f"https://storage.test/upload/{path}?token=fake",
    )
    monkeypatch.setattr(
        storage_mod,
        "create_signed_playback_url",
        lambda path, expires_in=None: f"https://storage.test/play/{path}?token=fake",
    )
    monkeypatch.setattr(storage_mod, "object_info", lambda path: state["info"])
    monkeypatch.setattr(storage_mod, "read_object_head", lambda path, length=32: state["head"])
    monkeypatch.setattr(storage_mod, "delete_object", lambda path: state["deleted"].append(path))
    return state


def test_video_upload_flow_marks_ready(client: TestClient, cast: dict, fake_storage) -> None:
    post = _video_post(client, cast["farmer"])
    assert post["upload_status"] == "none"

    ticket = client.post(f"{POSTS}/{post['id']}/video/upload-url", headers=_auth(cast["farmer"]))
    assert ticket.status_code == 200, ticket.text
    body = ticket.json()
    assert body["upload_url"].startswith("https://storage.test/upload/posts/")
    assert body["storage_path"].startswith(f"posts/{post['id']}/")
    assert body["storage_path"].endswith(".mp4")
    assert body["max_bytes"] == 25 * 1024 * 1024
    assert body["mime_type"] == "video/mp4"

    verify = client.post(f"{POSTS}/{post['id']}/video/verify", headers=_auth(cast["farmer"]))
    assert verify.status_code == 200, verify.text
    assert verify.json()["upload_status"] == "ready"
    assert verify.json()["can_publish"] is True
    assert verify.json()["size_bytes"] == 2 * 1024 * 1024


def test_storage_path_is_server_generated(client: TestClient, cast: dict, fake_storage) -> None:
    post = _video_post(client, cast["farmer"])
    a = client.post(f"{POSTS}/{post['id']}/video/upload-url", headers=_auth(cast["farmer"])).json()
    b = client.post(f"{POSTS}/{post['id']}/video/upload-url", headers=_auth(cast["farmer"])).json()
    # The client cannot choose the path, and each ticket gets a fresh name.
    assert a["storage_path"] != b["storage_path"]
    assert a["storage_path"].startswith(f"posts/{post['id']}/")


def test_publish_blocked_before_verification(client: TestClient, cast: dict, fake_storage) -> None:
    post = _video_post(client, cast["farmer"])
    # No upload at all.
    r = _publish(client, cast["farmer"], post["id"])
    assert r.status_code == 409
    assert "not verified" in r.json()["detail"]

    # Ticket issued but not verified.
    client.post(f"{POSTS}/{post['id']}/video/upload-url", headers=_auth(cast["farmer"]))
    assert _publish(client, cast["farmer"], post["id"]).status_code == 409


def test_publish_allowed_after_verification(client: TestClient, cast: dict, fake_storage) -> None:
    post = _video_post(client, cast["farmer"])
    client.post(f"{POSTS}/{post['id']}/video/upload-url", headers=_auth(cast["farmer"]))
    client.post(f"{POSTS}/{post['id']}/video/verify", headers=_auth(cast["farmer"]))
    r = _publish(client, cast["farmer"], post["id"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "published"


def test_oversized_upload_rejected(client: TestClient, cast: dict, fake_storage) -> None:
    fake_storage["info"] = {"size": 30 * 1024 * 1024, "mimetype": "video/mp4"}
    post = _video_post(client, cast["farmer"])
    client.post(f"{POSTS}/{post['id']}/video/upload-url", headers=_auth(cast["farmer"]))

    r = client.post(f"{POSTS}/{post['id']}/video/verify", headers=_auth(cast["farmer"]))
    assert r.status_code == 422
    assert "exceeds" in r.json()["detail"]
    # Still unpublished-able.
    assert _publish(client, cast["farmer"], post["id"]).status_code == 409


def test_wrong_media_type_rejected(client: TestClient, cast: dict, fake_storage) -> None:
    fake_storage["info"] = {"size": 1024, "mimetype": "video/quicktime"}
    post = _video_post(client, cast["farmer"])
    client.post(f"{POSTS}/{post['id']}/video/upload-url", headers=_auth(cast["farmer"]))
    r = client.post(f"{POSTS}/{post['id']}/video/verify", headers=_auth(cast["farmer"]))
    assert r.status_code == 422
    assert "Unsupported media type" in r.json()["detail"]


def test_non_mp4_content_rejected(client: TestClient, cast: dict, fake_storage) -> None:
    fake_storage["head"] = b"\x89PNG\r\n\x1a\n0000000000"  # a PNG, not an MP4
    post = _video_post(client, cast["farmer"])
    client.post(f"{POSTS}/{post['id']}/video/upload-url", headers=_auth(cast["farmer"]))
    r = client.post(f"{POSTS}/{post['id']}/video/verify", headers=_auth(cast["farmer"]))
    assert r.status_code == 422
    assert "not a valid MP4" in r.json()["detail"]


def test_missing_object_rejected(client: TestClient, cast: dict, fake_storage) -> None:
    fake_storage["info"] = None
    post = _video_post(client, cast["farmer"])
    client.post(f"{POSTS}/{post['id']}/video/upload-url", headers=_auth(cast["farmer"]))
    r = client.post(f"{POSTS}/{post['id']}/video/verify", headers=_auth(cast["farmer"]))
    assert r.status_code == 422
    assert "No uploaded file" in r.json()["detail"]


def test_text_post_cannot_request_upload(client: TestClient, cast: dict, fake_storage) -> None:
    post = _text_post(client, cast["farmer"])
    assert client.post(f"{POSTS}/{post['id']}/video/upload-url", headers=_auth(cast["farmer"])).status_code == 404


def test_other_user_cannot_request_upload(client: TestClient, cast: dict, fake_storage) -> None:
    post = _video_post(client, cast["farmer"])
    r = client.post(f"{POSTS}/{post['id']}/video/upload-url", headers=_auth(cast["creator"]))
    assert r.status_code == 404


def test_playback_url_for_published_video(client: TestClient, cast: dict, fake_storage) -> None:
    post = _video_post(client, cast["farmer"])
    client.post(f"{POSTS}/{post['id']}/video/upload-url", headers=_auth(cast["farmer"]))
    client.post(f"{POSTS}/{post['id']}/video/verify", headers=_auth(cast["farmer"]))
    _publish(client, cast["farmer"], post["id"])

    r = client.get(f"{POSTS}/{post['id']}/playback-url", headers=_auth(cast["buyer"]))
    assert r.status_code == 200
    assert r.json()["playback_url"].startswith("https://storage.test/play/")
    assert r.json()["playback_expires_in"] == 300


def test_draft_preview_playback_only_for_author(client: TestClient, cast: dict, fake_storage) -> None:
    post = _video_post(client, cast["farmer"])
    client.post(f"{POSTS}/{post['id']}/video/upload-url", headers=_auth(cast["farmer"]))
    client.post(f"{POSTS}/{post['id']}/video/verify", headers=_auth(cast["farmer"]))

    # Author preview gets a link.
    mine = client.get(f"{POSTS}/{post['id']}", params={"preview": "true"}, headers=_auth(cast["farmer"]))
    assert mine.status_code == 200
    assert mine.json()["playback_url"] is not None

    # A different account cannot even see the draft.
    other = client.get(f"{POSTS}/{post['id']}", headers=_auth(cast["buyer"]))
    assert other.status_code == 404


def test_unpublish_stops_issuing_playback_links(client: TestClient, cast: dict, fake_storage) -> None:
    post = _video_post(client, cast["farmer"])
    client.post(f"{POSTS}/{post['id']}/video/upload-url", headers=_auth(cast["farmer"]))
    client.post(f"{POSTS}/{post['id']}/video/verify", headers=_auth(cast["farmer"]))
    _publish(client, cast["farmer"], post["id"])

    assert client.get(f"{POSTS}/{post['id']}/playback-url", headers=_auth(cast["buyer"])).status_code == 200

    client.post(f"{POSTS}/{post['id']}/unpublish", headers=_auth(cast["farmer"]))
    r = client.get(f"{POSTS}/{post['id']}/playback-url", headers=_auth(cast["buyer"]))
    assert r.status_code == 404


def test_storage_unconfigured_returns_503(client: TestClient, cast: dict, monkeypatch) -> None:
    from app.services import storage as storage_mod

    monkeypatch.setattr(storage_mod, "storage_configured", lambda: False)
    post = _video_post(client, cast["farmer"])
    r = client.post(f"{POSTS}/{post['id']}/video/upload-url", headers=_auth(cast["farmer"]))
    assert r.status_code == 503


# --- live storage round trip ------------------------------------------------


def test_live_storage_roundtrip(client: TestClient, cast: dict) -> None:
    """End-to-end against real Supabase Storage (skipped when not configured)."""
    from app.services import storage as storage_mod

    if not storage_mod.storage_configured():
        pytest.skip("Supabase Storage is not configured")

    post = _video_post(client, cast["farmer"], title="Live storage roundtrip")
    ticket = client.post(f"{POSTS}/{post['id']}/video/upload-url", headers=_auth(cast["farmer"]))
    assert ticket.status_code == 200, ticket.text
    upload_url = ticket.json()["upload_url"]
    path = ticket.json()["storage_path"]

    # Upload a minimal but structurally valid MP4 header directly, as the browser would.
    payload = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 64
    import urllib.request

    req = urllib.request.Request(upload_url, data=payload, method="PUT")
    req.add_header("Content-Type", "video/mp4")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            assert resp.status in (200, 201)
    finally:
        pass

    verify = client.post(f"{POSTS}/{post['id']}/video/verify", headers=_auth(cast["farmer"]))
    assert verify.status_code == 200, verify.text
    assert verify.json()["upload_status"] == "ready"

    pub = _publish(client, cast["farmer"], post["id"])
    assert pub.status_code == 200

    link = client.get(f"{POSTS}/{post['id']}/playback-url", headers=_auth(cast["buyer"]))
    assert link.status_code == 200
    assert link.json()["playback_url"]

    # Clean up the object we created.
    storage_mod.delete_object(path)


def test_reexisting_upload_deletes_previous_object(client: TestClient, cast: dict, fake_storage) -> None:
    """Requesting a new upload URL removes the file it replaces (no orphans)."""
    post = _video_post(client, cast["farmer"])
    first = client.post(f"{POSTS}/{post['id']}/video/upload-url", headers=_auth(cast["farmer"])).json()
    client.post(f"{POSTS}/{post['id']}/video/upload-url", headers=_auth(cast["farmer"]))
    assert fake_storage["deleted"] == [first["storage_path"]]


def test_delete_post_is_author_only(client: TestClient, cast: dict, fake_storage) -> None:
    post = _video_post(client, cast["farmer"])
    client.post(f"{POSTS}/{post['id']}/video/upload-url", headers=_auth(cast["farmer"]))

    assert client.delete(f"{POSTS}/{post['id']}", headers=_auth(cast["creator"])).status_code == 404

    r = client.delete(f"{POSTS}/{post['id']}", headers=_auth(cast["farmer"]))
    assert r.status_code == 204
    # The stored object is cleaned up with the post.
    assert len(fake_storage["deleted"]) == 1
    assert client.get(f"{POSTS}/{post['id']}", headers=_auth(cast["farmer"])).status_code == 404
