"""Phase 12 tests: post reporting and content moderation.

Covered:

* **Reporting** — any signed-in reader; one open report per reader per post (a retry
  answers 200 with the same report); your own post is a 409; drafts and hidden posts are
  404; unknown reasons are 422.
* **Reporter privacy** — a reader's report confirmation contains no reporter data, the
  post detail page never exposes reporters, and only moderators get the queue.
* **Moderator access** — the dedicated ``MODERATOR_USER_IDS`` allowlist; ordinary
  accounts (and pilot operators who are not on the moderation list) get 403.
* **Hide / restore** — hidden posts vanish from the feed, search and reader detail, the
  author and moderators can still open them, open reports are closed as ``actioned``,
  the action is audited, and the author is notified.
* **Publication vs moderation** — an author cannot republish a hidden post back into the
  feed, and restoring makes an already-published post visible again without a re-publish.
* **Playback** — no new signed playback URL is issued for a hidden video (storage is not
  configured locally, so the assertion is on the post detail, which carries the URL).
"""

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.models.moderation import PostModerationAction, PostReport

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
POSTS = "/api/v1/posts"
MOD = "/api/v1/moderation"

PASSWORD = "S3cure-Passw0rd"


def _register(client: TestClient, email: str, name: str = "User") -> int:
    r = client.post(
        REGISTER, json={"name": name, "email": email, "password": PASSWORD, "roles": ["buyer"]}
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _token(client: TestClient, email: str) -> str:
    return client.post(LOGIN, json={"email": email, "password": PASSWORD}).json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def cast(client: TestClient) -> dict:
    author_id = _register(client, "author12@example.com", "Author")
    _register(client, "reader12@example.com", "Reader")
    _register(client, "reader12b@example.com", "Second Reader")
    moderator_id = _register(client, "mod12@example.com", "Moderator")
    operator_id = _register(client, "op12@example.com", "Pilot Operator")
    return {
        "author_id": author_id,
        "author": _token(client, "author12@example.com"),
        "reader": _token(client, "reader12@example.com"),
        "reader2": _token(client, "reader12b@example.com"),
        "moderator_id": moderator_id,
        "moderator": _token(client, "mod12@example.com"),
        "operator": _token(client, "op12@example.com"),
        "operator_id": operator_id,
    }


@pytest.fixture
def moderator(cast: dict, monkeypatch: pytest.MonkeyPatch) -> dict:
    """Make the moderator account one through configuration, like SUPPORT_OPERATOR_IDS."""
    monkeypatch.setattr(
        type(settings),
        "moderator_id_set",
        property(lambda self: frozenset({cast["moderator_id"]})),
    )
    return cast


def _publish(client: TestClient, token: str, *, title: str = "Rainwater harvesting basics") -> dict:
    post = client.post(
        POSTS,
        json={"title": title, "category": "irrigation", "language": "en", "kind": "text", "body": "Use a trench."},
        headers=_auth(token),
    ).json()
    r = client.post(f"{POSTS}/{post['id']}/publish", headers=_auth(token))
    assert r.status_code == 200, r.text
    return post


def _report(client: TestClient, token: str, post_id: int, reason: str = "spam", note=None):
    body = {"reason": reason}
    if note is not None:
        body["note"] = note
    return client.post(f"{POSTS}/{post_id}/report", json=body, headers=_auth(token))


# --- reporting --------------------------------------------------------------


def test_reader_reports_a_published_post(client: TestClient, cast: dict) -> None:
    post = _publish(client, cast["author"])
    r = _report(client, cast["reader"], post["id"], "misleading", "Wrong dosage for neem spray")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["post_id"] == post["id"]
    assert body["status"] == "open"
    assert body["already_reported"] is False
    # The confirmation says nothing about who else reported.
    assert set(body) == {"report_id", "post_id", "status", "reason", "created_at", "already_reported"}


def test_duplicate_report_is_safe(client: TestClient, cast: dict) -> None:
    post = _publish(client, cast["author"])
    first = _report(client, cast["reader"], post["id"], "spam")
    assert first.status_code == 201
    again = _report(client, cast["reader"], post["id"], "harassment", "second tap, different reason")
    assert again.status_code == 200
    assert again.json()["report_id"] == first.json()["report_id"]
    assert again.json()["already_reported"] is True
    # A different reader still gets their own report.
    assert _report(client, cast["reader2"], post["id"], "spam").status_code == 201


def test_report_rules(client: TestClient, cast: dict) -> None:
    post = _publish(client, cast["author"])
    # Your own post is not reportable.
    assert _report(client, cast["author"], post["id"], "spam").status_code == 409
    # Unknown reason, empty reason, over-long note.
    assert client.post(f"{POSTS}/{post['id']}/report", json={"reason": "boring"}, headers=_auth(cast["reader"])).status_code == 422
    assert client.post(f"{POSTS}/{post['id']}/report", json={"reason": "spam", "note": "x" * 501}, headers=_auth(cast["reader"])).status_code == 422
    # Anonymous callers are rejected.
    assert client.post(f"{POSTS}/{post['id']}/report", json={"reason": "spam"}).status_code == 401
    # A draft cannot be reported, nor a missing post.
    draft = client.post(
        POSTS,
        json={"title": "Draft only", "category": "irrigation", "language": "en", "kind": "text", "body": "x"},
        headers=_auth(cast["author"]),
    ).json()
    assert _report(client, cast["reader"], draft["id"]).status_code == 404
    assert _report(client, cast["reader"], 999999).status_code == 404


# --- moderator access -------------------------------------------------------


def test_only_moderators_get_the_queue(client: TestClient, moderator: dict) -> None:
    post = _publish(client, moderator["author"])
    _report(client, moderator["reader"], post["id"], "spam")
    # A plain reader, and even a pilot support operator, is refused.
    assert client.get(f"{MOD}/reports", headers=_auth(moderator["reader"])).status_code == 403
    assert client.get(f"{MOD}/reports", headers=_auth(moderator["operator"])).status_code == 403
    assert client.get(f"{MOD}/reports").status_code == 401
    # The moderator sees it, with the reporter.
    queue = client.get(f"{MOD}/reports", headers=_auth(moderator["moderator"]))
    assert queue.status_code == 200, queue.text
    body = queue.json()
    assert body["open_count"] >= 1
    row = next(i for i in body["items"] if i["post_id"] == post["id"])
    assert row["reason"] == "spam"
    assert row["reporter_name"] == "Reader"
    assert row["post"]["title"] == post["title"]
    assert row["open_reports_on_post"] == 1


def test_moderator_without_configuration_gets_403(client: TestClient, cast: dict) -> None:
    # No fixture applied: the moderation list is empty.
    post = _publish(client, cast["author"])
    _report(client, cast["reader"], post["id"])
    assert client.get(f"{MOD}/reports", headers=_auth(cast["moderator"])).status_code == 403
    assert client.post(f"{MOD}/posts/{post['id']}/hide", json={}, headers=_auth(cast["moderator"])).status_code == 403


def test_reporter_identity_is_never_exposed_to_readers(client: TestClient, moderator: dict) -> None:
    post = _publish(client, moderator["author"])
    _report(client, moderator["reader"], post["id"], "harassment", "abusive comment")
    detail = client.get(f"{POSTS}/{post['id']}", headers=_auth(moderator["reader"]))
    assert detail.status_code == 200
    text = detail.text
    assert "reporter" not in text and "reader12@" not in text
    assert "Report" not in [k for k in detail.json()]
    # The author's own view does not list reports either.
    author_view = client.get(f"{POSTS}/{post['id']}", headers=_auth(moderator["author"])).json()
    assert "reports" not in author_view


# --- hide / restore ---------------------------------------------------------


def test_hide_removes_the_post_from_readers(client: TestClient, moderator: dict) -> None:
    post = _publish(client, moderator["author"], title="Unverified pesticide claim")
    _report(client, moderator["reader"], post["id"], "misleading", "No citation")
    _report(client, moderator["reader2"], post["id"], "misleading", "Dangerous advice")

    # Visible first.
    assert any(p["id"] == post["id"] for p in client.get(POSTS, headers=_auth(moderator["reader2"])).json()["items"])

    hidden = client.post(
        f"{MOD}/posts/{post['id']}/hide",
        json={"reason": "Unverified pesticide advice"},
        headers=_auth(moderator["moderator"]),
    )
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["moderation_status"] == "hidden"
    assert hidden.json()["changed"] is True
    assert hidden.json()["action"]["action"] == "hide"
    assert hidden.json()["action"]["moderator_id"] == moderator["moderator_id"]
    assert hidden.json()["open_reports"] == 0  # all closed as actioned

    # Gone from the feed and from search for everyone else.
    feed = client.get(POSTS, headers=_auth(moderator["reader2"])).json()
    assert all(p["id"] != post["id"] for p in feed["items"])
    searched = client.get(POSTS, params={"q": "pesticide"}, headers=_auth(moderator["reader2"])).json()
    assert searched["total"] == 0
    # Reader detail 404, the reporter included.
    assert client.get(f"{POSTS}/{post['id']}", headers=_auth(moderator["reader"])).status_code == 404
    assert _report(client, moderator["reader2"], post["id"]).status_code == 404

    # The author still sees it, flagged as hidden by moderation (not as a draft).
    author_view = client.get(f"{POSTS}/{post['id']}", headers=_auth(moderator["author"])).json()
    assert author_view["status"] == "published"
    assert author_view["hidden_by_moderation"] is True
    assert author_view["moderation_status"] == "hidden"
    # And it stays in their own list.
    mine = client.get(f"{POSTS}/mine", headers=_auth(moderator["author"])).json()
    assert any(p["id"] == post["id"] for p in mine["items"])

    # The author was notified once; reports are actioned.
    notes = client.get("/api/v1/notifications", headers=_auth(moderator["author"])).json()["items"]
    assert [n["kind"] for n in notes].count("post_hidden") == 1


def test_author_cannot_republish_a_hidden_post(client: TestClient, moderator: dict) -> None:
    post = _publish(client, moderator["author"])
    client.post(f"{MOD}/posts/{post['id']}/hide", json={}, headers=_auth(moderator["moderator"]))
    r = client.post(f"{POSTS}/{post['id']}/publish", headers=_auth(moderator["author"]))
    assert r.status_code == 409
    assert "hidden by moderation" in r.json()["detail"]
    # It is still absent from the feed after the attempt.
    feed = client.get(POSTS, headers=_auth(moderator["reader"])).json()
    assert all(p["id"] != post["id"] for p in feed["items"])


def test_restore_brings_it_back(client: TestClient, moderator: dict) -> None:
    post = _publish(client, moderator["author"], title="Restored post about drip lines")
    client.post(f"{MOD}/posts/{post['id']}/hide", json={"reason": "Reported by mistake"}, headers=_auth(moderator["moderator"]))
    assert client.get(f"{POSTS}/{post['id']}", headers=_auth(moderator["reader"])).status_code == 404

    restored = client.post(f"{MOD}/posts/{post['id']}/restore", json={}, headers=_auth(moderator["moderator"]))
    assert restored.status_code == 200, restored.text
    assert restored.json()["moderation_status"] == "visible"
    # Already published: visible again WITHOUT the author republishing.
    assert client.get(f"{POSTS}/{post['id']}", headers=_auth(moderator["reader"])).status_code == 200
    assert any(p["id"] == post["id"] for p in client.get(POSTS, headers=_auth(moderator["reader"])).json()["items"])
    # The author is told it is back.
    notes = client.get("/api/v1/notifications", headers=_auth(moderator["author"])).json()["items"]
    assert [n["kind"] for n in notes].count("post_restored") == 1

    # The audit has both actions, in order, with the moderator and timestamps.
    history = client.get(f"{MOD}/posts/{post['id']}/history", headers=_auth(moderator["moderator"])).json()
    assert [a["action"] for a in history] == ["hide", "restore"]
    assert all(a["moderator_id"] == moderator["moderator_id"] for a in history)
    assert all(a["created_at"] for a in history)


def test_hide_and_restore_are_idempotent(client: TestClient, moderator: dict, db_session) -> None:
    post = _publish(client, moderator["author"])
    first = client.post(f"{MOD}/posts/{post['id']}/hide", json={}, headers=_auth(moderator["moderator"]))
    again = client.post(f"{MOD}/posts/{post['id']}/hide", json={}, headers=_auth(moderator["moderator"]))
    assert first.json()["changed"] is True
    assert again.status_code == 200 and again.json()["changed"] is False
    # Restoring a visible post is a no-op too.
    client.post(f"{MOD}/posts/{post['id']}/restore", json={}, headers=_auth(moderator["moderator"]))
    third = client.post(f"{MOD}/posts/{post['id']}/restore", json={}, headers=_auth(moderator["moderator"]))
    assert third.json()["changed"] is False
    # Exactly two audit rows (one hide, one restore), not four.
    assert db_session.query(PostModerationAction).count() == 2


def test_dismiss_keeps_the_post_visible(client: TestClient, moderator: dict) -> None:
    post = _publish(client, moderator["author"])
    report = _report(client, moderator["reader"], post["id"], "other", "Just a note").json()
    r = client.post(f"{MOD}/reports/{report['report_id']}/dismiss", headers=_auth(moderator["moderator"]))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "dismissed"
    assert r.json()["reviewed_by"] == moderator["moderator_id"]
    # The post is untouched.
    assert client.get(f"{POSTS}/{post['id']}", headers=_auth(moderator["reader"])).status_code == 200
    # The reporter may report again after a dismissal (it is a new open report).
    assert _report(client, moderator["reader"], post["id"], "spam").status_code == 201


def test_hidden_post_gets_no_playback_url(client: TestClient, moderator: dict) -> None:
    # A video post that has been through an upload is needed for a real URL; storage is
    # unavailable here, so the assertion is that the detail carries no playback URL once
    # hidden, for the author included.
    post = client.post(
        POSTS,
        json={"title": "Video claim", "category": "irrigation", "language": "en", "kind": "video", "caption": "Look"},
        headers=_auth(moderator["author"]),
    ).json()
    client.post(f"{MOD}/posts/{post['id']}/hide", json={}, headers=_auth(moderator["moderator"]))
    author_view = client.get(f"{POSTS}/{post['id']}", headers=_auth(moderator["author"])).json()
    assert author_view["playback_url"] is None
    assert client.get(f"{POSTS}/{post['id']}/playback-url", headers=_auth(moderator["author"])).json()["playback_url"] is None


def test_reports_are_audited_in_the_database(client: TestClient, moderator: dict, db_session) -> None:
    post = _publish(client, moderator["author"])
    _report(client, moderator["reader"], post["id"], "spam")
    client.post(f"{MOD}/posts/{post['id']}/hide", json={"reason": "Spam"}, headers=_auth(moderator["moderator"]))
    report = db_session.query(PostReport).filter_by(post_id=post["id"]).one()
    assert report.status == "actioned"
    assert report.reviewed_by == moderator["moderator_id"]
    assert report.reviewed_at is not None
