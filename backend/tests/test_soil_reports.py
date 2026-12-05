"""Phase 16 tests: optional report attachments on soil health records.

Ownership, invalid files and upload verification all run against a real PostgreSQL database
with Supabase Storage replaced by an in-memory fake, so the checks are the real ones without
any network call:

* the signed-upload ticket is only issued for the caller's **own** test;
* a link is only minted for the caller's own test;
* the stored object must exist, be non-empty, be within 8 MB, and its **bytes** must really
  be PDF/JPEG/PNG — not merely uploaded as one.
"""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.services import storage

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
FARMS = "/api/v1/farms"
SOIL = "/api/v1/soil-tests"

TODAY = date.today()
PASSWORD = "S3cure-Passw0rd"

PDF = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< >>\n%%EOF\n"
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + b"\x00" * 64
PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + b"\x00" * 64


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


def _farm(client: TestClient, token: str, name: str = "Bhosari farm") -> dict:
    r = client.post(
        FARMS,
        json={"name": name, "village": "Bhosari", "district": "Nashik", "area": "5"},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _soil_test(client: TestClient, token: str, farm_id: int) -> dict:
    r = client.post(
        SOIL,
        json={"farm_id": farm_id, "sample_date": str(TODAY), "ph": "6.8"},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


class FakeStorage:
    """In-memory stand-in for the Supabase Storage REST calls used by the API."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}
        self.deleted: list[str] = []

    # --- fake API behind the service helpers ---
    def sign_upload(self, path, bucket=None):
        return f"https://fake.storage/upload/{path}"

    def sign_playback(self, path, expires_in=None, bucket=None):
        return f"https://fake.storage/get/{path}"

    def info(self, path, bucket=None):
        if (bucket, path) not in self.objects:
            return None
        data = self.objects[(bucket, path)]
        return {"size": len(data), "mimetype": "application/octet-stream"}

    def head(self, path, length=32, bucket=None):
        return self.objects.get((bucket, path), b"")[:length]

    def delete(self, path, bucket=None):
        self.deleted.append(path)
        self.objects.pop((bucket, path), None)

    # HTTP-level storage calls must never run in tests.
    def block(self):
        storage._request = lambda *a, **k: (_ for _ in ()).throw(  # type: ignore[assignment]
            AssertionError("real storage call attempted")
        )


@pytest.fixture
def fake_storage(monkeypatch) -> FakeStorage:
    fake = FakeStorage()
    monkeypatch.setattr(storage, "create_signed_upload_url", fake.sign_upload)
    monkeypatch.setattr(storage, "create_signed_playback_url", fake.sign_playback)
    monkeypatch.setattr(storage, "object_info", fake.info)
    monkeypatch.setattr(storage, "read_object_head", fake.head)
    monkeypatch.setattr(storage, "delete_object", fake.delete)
    monkeypatch.setattr(storage, "soil_report_storage_configured", lambda: True)
    fake.block()
    return fake


@pytest.fixture
def cast(client: TestClient) -> dict[str, str]:
    return {
        "farmer": _token(client, _register(client, "att-farmer@example.com", ["farmer"], "F")),
        "other": _token(client, _register(client, "att-other@example.com", ["farmer"], "O")),
        "buyer": _token(client, _register(client, "att-buyer@example.com", ["buyer"], "B")),
    }


def _ticket(client: TestClient, token: str, test_id: int, mime: str = "application/pdf"):
    return client.post(
        f"{SOIL}/{test_id}/report/upload-url", json={"mime_type": mime}, headers=_auth(token)
    )


def _put(fake: FakeStorage, ticket: dict, data: bytes) -> None:
    fake.objects[(settings.supabase_soil_bucket, ticket["storage_path"])] = data


def _attach(client: TestClient, token: str, test_id: int, path: str):
    return client.post(
        f"{SOIL}/{test_id}/report", json={"storage_path": path}, headers=_auth(token)
    )


# --- issuing upload links ---------------------------------------------------


def test_upload_ticket_uses_dedicated_private_bucket_and_server_path(
    client: TestClient, cast: dict, fake_storage: FakeStorage
) -> None:
    farm = _farm(client, cast["farmer"])
    test = _soil_test(client, cast["farmer"], farm["id"])

    r = _ticket(client, cast["farmer"], test["id"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["storage_path"].startswith(f"soil/{farm['id']}/{test['id']}/")
    assert body["storage_path"].endswith(".pdf")
    assert body["mime_type"] == "application/pdf"
    assert body["max_bytes"] == 8 * 1024 * 1024
    assert body["upload_url"].startswith("https://fake.storage/upload/")
    # Never the video or proof bucket.
    assert settings.supabase_soil_bucket == "krishima-soil-reports"


def test_path_extension_comes_from_type_not_filename(
    client: TestClient, cast: dict, fake_storage: FakeStorage
) -> None:
    farm = _farm(client, cast["farmer"])
    test = _soil_test(client, cast["farmer"], farm["id"])
    for mime, ext in (("image/jpeg", ".jpg"), ("image/png", ".png")):
        body = _ticket(client, cast["farmer"], test["id"], mime).json()
        assert body["storage_path"].endswith(ext)


@pytest.mark.parametrize("mime", ["video/mp4", "application/zip", "text/plain", "image/webp"])
def test_unsupported_declared_type_rejected(
    client: TestClient, cast: dict, fake_storage: FakeStorage, mime: str
) -> None:
    farm = _farm(client, cast["farmer"])
    test = _soil_test(client, cast["farmer"], farm["id"])
    assert _ticket(client, cast["farmer"], test["id"], mime).status_code == 422


# --- wrong account ----------------------------------------------------------


def test_other_farmer_cannot_get_upload_ticket(
    client: TestClient, cast: dict, fake_storage: FakeStorage
) -> None:
    farm = _farm(client, cast["farmer"])
    test = _soil_test(client, cast["farmer"], farm["id"])
    assert _ticket(client, cast["other"], test["id"]).status_code == 404


def test_other_farmer_cannot_attach(
    client: TestClient, cast: dict, fake_storage: FakeStorage
) -> None:
    farm = _farm(client, cast["farmer"])
    test = _soil_test(client, cast["farmer"], farm["id"])
    ticket = _ticket(client, cast["farmer"], test["id"]).json()
    _put(fake_storage, ticket, PDF)

    r = _attach(client, cast["other"], test["id"], ticket["storage_path"])
    assert r.status_code == 404
    # The owner still has no attachment.
    assert client.get(f"{SOIL}/{test['id']}", headers=_auth(cast["farmer"])).json()["has_attachment"] is False


def test_other_farmer_cannot_read_report_link(
    client: TestClient, cast: dict, fake_storage: FakeStorage
) -> None:
    farm = _farm(client, cast["farmer"])
    test = _soil_test(client, cast["farmer"], farm["id"])
    ticket = _ticket(client, cast["farmer"], test["id"]).json()
    _put(fake_storage, ticket, PDF)
    assert _attach(client, cast["farmer"], test["id"], ticket["storage_path"]).status_code == 200

    assert client.get(f"{SOIL}/{test['id']}/report", headers=_auth(cast["other"])).status_code == 404
    assert client.get(f"{SOIL}/{test['id']}/report", headers=_auth(cast["buyer"])).status_code == 403


def test_cannot_point_at_another_tests_path(
    client: TestClient, cast: dict, fake_storage: FakeStorage
) -> None:
    """A verified object for one test cannot be attached to a different one."""
    farm = _farm(client, cast["farmer"])
    a = _soil_test(client, cast["farmer"], farm["id"])
    b = _soil_test(client, cast["farmer"], farm["id"])
    ticket = _ticket(client, cast["farmer"], a["id"]).json()
    _put(fake_storage, ticket, PDF)

    r = _attach(client, cast["farmer"], b["id"], ticket["storage_path"])
    assert r.status_code == 422
    assert "does not belong" in r.json()["detail"]


def test_path_traversal_rejected(client: TestClient, cast: dict, fake_storage: FakeStorage) -> None:
    farm = _farm(client, cast["farmer"])
    test = _soil_test(client, cast["farmer"], farm["id"])
    r = _attach(client, cast["farmer"], test["id"], f"soil/{farm['id']}/{test['id']}/../x.pdf")
    assert r.status_code == 422


# --- upload verification ----------------------------------------------------


def test_attach_fails_when_nothing_was_uploaded(
    client: TestClient, cast: dict, fake_storage: FakeStorage
) -> None:
    farm = _farm(client, cast["farmer"])
    test = _soil_test(client, cast["farmer"], farm["id"])
    ticket = _ticket(client, cast["farmer"], test["id"]).json()
    # Ticket issued but no PUT happened.
    r = _attach(client, cast["farmer"], test["id"], ticket["storage_path"])
    assert r.status_code == 422
    assert "upload it first" in r.json()["detail"]


def test_attach_fails_on_empty_object(
    client: TestClient, cast: dict, fake_storage: FakeStorage
) -> None:
    farm = _farm(client, cast["farmer"])
    test = _soil_test(client, cast["farmer"], farm["id"])
    ticket = _ticket(client, cast["farmer"], test["id"]).json()
    _put(fake_storage, ticket, b"")
    assert _attach(client, cast["farmer"], test["id"], ticket["storage_path"]).status_code == 422


def test_attach_rejects_oversized_file_and_removes_it(
    client: TestClient, cast: dict, fake_storage: FakeStorage
) -> None:
    farm = _farm(client, cast["farmer"])
    test = _soil_test(client, cast["farmer"], farm["id"])
    ticket = _ticket(client, cast["farmer"], test["id"]).json()
    _put(fake_storage, ticket, PDF + b"0" * (8 * 1024 * 1024))

    r = _attach(client, cast["farmer"], test["id"], ticket["storage_path"])
    assert r.status_code == 413
    # The oversized object is cleaned up, not left in the bucket.
    assert ticket["storage_path"] in fake_storage.deleted


@pytest.mark.parametrize(
    ("mime", "content", "label"),
    [
        ("application/pdf", b"this is plain text, not a pdf", "text as pdf"),
        ("image/png", PDF, "pdf uploaded as png"),
        ("application/pdf", JPEG, "jpeg uploaded as pdf"),
        ("image/jpeg", b"<html><body>nope</body></html>", "html as jpeg"),
    ],
)
def test_attach_rejects_files_whose_bytes_are_wrong(
    client: TestClient, cast: dict, fake_storage: FakeStorage, mime: str, content: bytes, label: str
) -> None:
    farm = _farm(client, cast["farmer"])
    test = _soil_test(client, cast["farmer"], farm["id"])
    ticket = _ticket(client, cast["farmer"], test["id"], mime).json()
    _put(fake_storage, ticket, content)

    r = _attach(client, cast["farmer"], test["id"], ticket["storage_path"])
    assert r.status_code == 422, label
    # A rejected file does not linger.
    assert ticket["storage_path"] in fake_storage.deleted
    record = client.get(f"{SOIL}/{test['id']}", headers=_auth(cast["farmer"])).json()
    assert record["has_attachment"] is False


@pytest.mark.parametrize(("mime", "content"), [("application/pdf", PDF), ("image/jpeg", JPEG), ("image/png", PNG)])
def test_attach_accepts_real_pdf_jpeg_png(
    client: TestClient, cast: dict, fake_storage: FakeStorage, mime: str, content: bytes
) -> None:
    farm = _farm(client, cast["farmer"])
    test = _soil_test(client, cast["farmer"], farm["id"])
    ticket = _ticket(client, cast["farmer"], test["id"], mime).json()
    _put(fake_storage, ticket, content)

    r = _attach(client, cast["farmer"], test["id"], ticket["storage_path"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["has_attachment"] is True
    assert body["attachment_mime"] == mime
    assert body["attachment_size"] == len(content)
    assert body["attachment_uploaded_at"] is not None


def test_open_report_returns_short_lived_link(
    client: TestClient, cast: dict, fake_storage: FakeStorage
) -> None:
    farm = _farm(client, cast["farmer"])
    test = _soil_test(client, cast["farmer"], farm["id"])
    ticket = _ticket(client, cast["farmer"], test["id"]).json()
    _put(fake_storage, ticket, PDF)
    _attach(client, cast["farmer"], test["id"], ticket["storage_path"])

    r = client.get(f"{SOIL}/{test['id']}/report", headers=_auth(cast["farmer"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["url"] == f"https://fake.storage/get/{ticket['storage_path']}"
    assert body["mime_type"] == "application/pdf"
    assert body["size_bytes"] == len(PDF)
    assert body["expires_in"] == settings.soil_report_url_ttl_seconds


def test_open_report_404_when_none_attached(
    client: TestClient, cast: dict, fake_storage: FakeStorage
) -> None:
    farm = _farm(client, cast["farmer"])
    test = _soil_test(client, cast["farmer"], farm["id"])
    assert client.get(f"{SOIL}/{test['id']}/report", headers=_auth(cast["farmer"])).status_code == 404


def test_replacing_a_report_removes_the_previous_object(
    client: TestClient, cast: dict, fake_storage: FakeStorage
) -> None:
    farm = _farm(client, cast["farmer"])
    test = _soil_test(client, cast["farmer"], farm["id"])
    first = _ticket(client, cast["farmer"], test["id"]).json()
    _put(fake_storage, first, PDF)
    _attach(client, cast["farmer"], test["id"], first["storage_path"])

    second = _ticket(client, cast["farmer"], test["id"], "image/png").json()
    _put(fake_storage, second, PNG)
    assert _attach(client, cast["farmer"], test["id"], second["storage_path"]).status_code == 200

    assert first["storage_path"] in fake_storage.deleted
    assert client.get(f"{SOIL}/{test['id']}", headers=_auth(cast["farmer"])).json()["attachment_mime"] == "image/png"


def test_remove_report_is_idempotent(
    client: TestClient, cast: dict, fake_storage: FakeStorage
) -> None:
    farm = _farm(client, cast["farmer"])
    test = _soil_test(client, cast["farmer"], farm["id"])
    ticket = _ticket(client, cast["farmer"], test["id"]).json()
    _put(fake_storage, ticket, PDF)
    _attach(client, cast["farmer"], test["id"], ticket["storage_path"])

    assert client.delete(f"{SOIL}/{test['id']}/report", headers=_auth(cast["farmer"])).status_code == 200
    again = client.delete(f"{SOIL}/{test['id']}/report", headers=_auth(cast["farmer"]))
    assert again.status_code == 200
    assert again.json()["has_attachment"] is False


def test_report_storage_unconfigured_returns_503(
    client: TestClient, cast: dict, monkeypatch
) -> None:
    monkeypatch.setattr(storage, "soil_report_storage_configured", lambda: False)
    farm = _farm(client, cast["farmer"])
    test = _soil_test(client, cast["farmer"], farm["id"])
    assert _ticket(client, cast["farmer"], test["id"]).status_code == 503


def test_attachment_survives_in_the_list_for_its_farm(
    client: TestClient, cast: dict, fake_storage: FakeStorage
) -> None:
    farm = _farm(client, cast["farmer"])
    other = _farm(client, cast["farmer"], name="Second farm")
    test = _soil_test(client, cast["farmer"], farm["id"])
    _soil_test(client, cast["farmer"], other["id"])
    ticket = _ticket(client, cast["farmer"], test["id"]).json()
    _put(fake_storage, ticket, PDF)
    _attach(client, cast["farmer"], test["id"], ticket["storage_path"])

    body = client.get(f"{FARMS}/{farm['id']}/soil-tests", headers=_auth(cast["farmer"])).json()
    assert body["items"][0]["has_attachment"] is True
    other_body = client.get(f"{FARMS}/{other['id']}/soil-tests", headers=_auth(cast["farmer"])).json()
    assert other_body["items"][0]["has_attachment"] is False
