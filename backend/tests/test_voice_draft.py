"""Phase 6A tests: Hindi voice-to-listing drafts.

The AI provider is replaced by an in-process fake, so extraction behaviour is
deterministic and no network or API key is involved.
"""

import io
import wave
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
DRAFT_URL = "/api/v1/ai/listing-draft"
LISTINGS = "/api/v1/listings"
PASSWORD = "S3cure-Passw0rd"


def _d(n: int) -> str:
    return (date.today() + timedelta(days=n)).isoformat()


def _wav(seconds: float = 1.0, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(rate * seconds))
    return buf.getvalue()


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


def _post_audio(client: TestClient, token: str, data: bytes | None = None, name="clip.wav", ctype="audio/wav"):
    return client.post(
        DRAFT_URL,
        files={"audio": (name, data if data is not None else _wav(), ctype)},
        headers=_auth(token),
    )


class FakeProvider:
    """Stand-in for the AI provider: returns a canned transcript + extraction."""

    name = "fake"

    def __init__(self, transcript="...", extraction=None, raises=None):
        from app.services.ai import Extraction, ProviderResult

        self._Result = ProviderResult
        self._Extraction = Extraction
        self.transcript = transcript
        self.extraction = extraction or {}
        self.raises = raises
        self.calls = []

    def draft_from_audio(self, audio_path, *, mime_type, language="hi"):
        from app.services import ai

        self.calls.append({"exists": audio_path.exists(), "mime": mime_type, "lang": language})
        if self.raises is not None:
            raise self.raises
        return self._Result(
            transcript=self.transcript,
            extraction=self._Extraction(**self.extraction),
            provider=self.name,
        )


@pytest.fixture
def fake_ai():
    from app.services import ai

    def install(**kwargs) -> FakeProvider:
        provider = FakeProvider(**kwargs)
        ai.set_provider(provider)
        return provider

    yield install
    ai.set_provider(None)


@pytest.fixture
def farmer_token(client: TestClient) -> str:
    return _token(client, _register(client, "vf@example.com", ["farmer"], "Farmer"))


# --- Hindi / Hinglish extraction -------------------------------------------


def test_hindi_extraction_with_quintal_conversions(client: TestClient, farmer_token, fake_ai) -> None:
    """20 quintals @ 2400/quintal -> 2000 kg @ 24/kg."""
    fake_ai(
        transcript="मेरे पास बीस क्विंटल प्याज है, नासिक में, रेट चौबीस सौ रुपये क्विंटल",
        extraction={
            "crop": "प्याज",
            "grade": "A",
            "quantity": 20,
            "unit": "quintal",
            "price": 2400,
            "price_unit": "quintal",
            "district": "नासिक",
            "pickup_date": _d(10),
        },
    )
    r = _post_audio(client, farmer_token)
    assert r.status_code == 200, r.text
    body = r.json()
    s = body["suggestions"]

    assert s["crop"] == "onion"
    assert s["district"] == "nashik"
    assert s["quantity"] == "20"
    assert s["unit"] == "quintal"
    assert s["quantity_kg"] == "2000"
    assert s["price_per_kg"] == "24"
    assert s["price_entered"] == "2400"
    assert s["pickup_date"] == _d(10)
    assert body["missing"] == []
    assert body["ambiguous"] == []
    assert any("per quintal" in n for n in body["notes"])
    assert body["transcript"].startswith("मेरे")


def test_hinglish_extraction(client: TestClient, farmer_token, fake_ai) -> None:
    fake_ai(
        transcript="bhai paanch quintal pyaz hai, rate 18.50 rupaye kilo, Nashik",
        extraction={
            "crop": "pyaz",
            "grade": "B",
            "quantity": "5",
            "unit": "quintal",
            "price": "18.50",
            "price_unit": "kg",
            "district": "Nashik",
            "pickup_date": _d(5),
        },
    )
    r = _post_audio(client, farmer_token)
    assert r.status_code == 200, r.text
    s = r.json()["suggestions"]
    assert (s["crop"], s["district"]) == ("onion", "nashik")
    assert s["quantity_kg"] == "500"
    assert s["price_per_kg"] == "18.5"  # Decimal normalisation, not float rounding


def test_quantity_in_kg_is_not_converted(client: TestClient, farmer_token, fake_ai) -> None:
    fake_ai(
        transcript="do sau kilo tamatar",
        extraction={"crop": "tamatar", "quantity": 200, "unit": "kg", "price": 15,
                    "price_unit": "kg", "district": "pune", "pickup_date": _d(3)},
    )
    s = _post_audio(client, farmer_token).json()["suggestions"]
    assert s["quantity_kg"] == "200"
    assert s["price_per_kg"] == "15"


def test_grade_and_catalogues_are_normalised(client: TestClient, farmer_token, fake_ai) -> None:
    fake_ai(
        transcript="gehu grade A",
        extraction={"crop": "Gehu", "grade": "grade a", "quantity": 1, "unit": "quintal",
                    "price": 2500, "price_unit": "quintal", "district": "Ludhiana",
                    "pickup_date": _d(7)},
    )
    s = _post_audio(client, farmer_token).json()["suggestions"]
    assert s["crop"] == "wheat"
    assert s["grade"] == "A"
    assert s["district"] == "ludhiana"


# --- ambiguity --------------------------------------------------------------


def test_unclear_price_unit_is_flagged_not_guessed(client: TestClient, farmer_token, fake_ai) -> None:
    fake_ai(
        transcript="das quintal pyaz, rate char sau rupaye",
        extraction={"crop": "onion", "quantity": 10, "unit": "quintal", "price": 2400,
                    "price_unit": None, "district": "nashik", "pickup_date": _d(4)},
    )
    body = _post_audio(client, farmer_token).json()
    # No price_per_kg: guessing kg vs quintal would be a 100x error.
    assert body["suggestions"]["price_per_kg"] is None
    assert "price_unit" in body["ambiguous"]
    assert "price" in body["missing"] or "price_unit" in body["ambiguous"]


def test_relative_date_is_ambiguous(client: TestClient, farmer_token, fake_ai) -> None:
    fake_ai(
        transcript="kal pickup",
        extraction={"crop": "onion", "quantity": 10, "unit": "quintal",
                    "price": 24, "price_unit": "kg", "district": "nashik",
                    "pickup_date": "kal"},
    )
    body = _post_audio(client, farmer_token).json()
    assert body["suggestions"]["pickup_date"] is None
    assert "pickup_date" in body["ambiguous"]


def test_past_date_flagged(client: TestClient, farmer_token, fake_ai) -> None:
    fake_ai(
        transcript="old date",
        extraction={"crop": "onion", "quantity": 10, "unit": "quintal",
                    "price": 24, "price_unit": "kg", "district": "nashik",
                    "pickup_date": "2020-01-01"},
    )
    body = _post_audio(client, farmer_token).json()
    assert body["suggestions"]["pickup_date"] is None
    assert "pickup_date" in body["ambiguous"]


def test_unknown_crop_and_district_flagged(client: TestClient, farmer_token, fake_ai) -> None:
    fake_ai(
        transcript="something odd",
        extraction={"crop": "dragonfruit", "quantity": 1, "unit": "kg",
                    "price": 50, "price_unit": "kg", "district": "Karnataka",
                    "pickup_date": _d(2)},
    )
    body = _post_audio(client, farmer_token).json()
    assert body["suggestions"]["crop"] is None
    assert body["suggestions"]["district"] is None
    assert "crop" in body["ambiguous"]
    assert "district" in body["ambiguous"]


def test_missing_fields_are_reported(client: TestClient, farmer_token, fake_ai) -> None:
    fake_ai(transcript="pyaz bechna hai", extraction={})
    body = _post_audio(client, farmer_token).json()
    for name in ("crop", "grade", "quantity", "price", "district", "pickup_date"):
        assert name in body["missing"]


def test_price_without_quantity_unit_is_flagged(client: TestClient, farmer_token, fake_ai) -> None:
    fake_ai(
        transcript="bees pyaz",
        extraction={"crop": "onion", "quantity": 20, "unit": None, "price": 24,
                    "price_unit": "kg", "district": "nashik", "pickup_date": _d(3)},
    )
    body = _post_audio(client, farmer_token).json()
    assert body["suggestions"]["quantity_kg"] is None
    assert "unit" in body["ambiguous"]


# --- validation, access, failure -------------------------------------------


def test_invalid_audio_rejected(client: TestClient, farmer_token, fake_ai) -> None:
    provider = fake_ai(transcript="x", extraction={})
    r = _post_audio(client, farmer_token, data=b"this is definitely not audio", name="x.wav")
    assert r.status_code == 415
    assert "not a supported audio" in r.json()["detail"]
    # The provider must not be called for unusable audio.
    assert provider.calls == []


def test_empty_audio_rejected(client: TestClient, farmer_token, fake_ai) -> None:
    fake_ai(transcript="x", extraction={})
    r = _post_audio(client, farmer_token, data=b"")
    assert r.status_code in (415, 422)


def test_oversized_audio_rejected(client: TestClient, farmer_token, fake_ai, monkeypatch) -> None:
    from app.core.config import settings as app_settings

    monkeypatch.setattr(app_settings, "voice_max_bytes", 2000)
    provider = fake_ai(transcript="x", extraction={})
    r = _post_audio(client, farmer_token, data=_wav(1.0))
    assert r.status_code == 413
    assert "exceeds" in r.json()["detail"]
    assert provider.calls == []


def test_too_long_audio_rejected(client: TestClient, farmer_token, fake_ai, monkeypatch) -> None:
    from app.core.config import settings as app_settings

    monkeypatch.setattr(app_settings, "voice_max_seconds", 2)
    fake_ai(transcript="x", extraction={})
    r = _post_audio(client, farmer_token, data=_wav(5.0))
    assert r.status_code == 413
    assert "limit is 2 seconds" in r.json()["detail"]


def test_non_farmer_rejected(client: TestClient, fake_ai) -> None:
    fake_ai(transcript="x", extraction={})
    buyer = _token(client, _register(client, "vb@example.com", ["buyer"], "Buyer"))
    r = _post_audio(client, buyer)
    assert r.status_code == 403
    assert "farmer" in r.json()["detail"]


def test_anonymous_rejected(client: TestClient, fake_ai) -> None:
    fake_ai(transcript="x", extraction={})
    r = client.post(DRAFT_URL, files={"audio": ("a.wav", _wav(), "audio/wav")})
    assert r.status_code == 401


def test_provider_not_configured_returns_503(client: TestClient, farmer_token) -> None:
    from app.services import ai

    ai.set_provider(None)
    r = _post_audio(client, farmer_token)
    assert r.status_code == 503
    assert "manually" in r.json()["detail"]


def test_provider_failure_returns_clear_error(client: TestClient, farmer_token, fake_ai) -> None:
    from app.services.ai import AIProviderError

    fake_ai(raises=AIProviderError("AI provider returned HTTP 500"))
    r = _post_audio(client, farmer_token)
    assert r.status_code == 502
    assert "Voice transcription failed" in r.json()["detail"]


def test_provider_timeout_returns_504(client: TestClient, farmer_token, fake_ai) -> None:
    from app.services.ai import AIProviderError

    fake_ai(raises=AIProviderError("The AI provider timed out or is unreachable"))
    r = _post_audio(client, farmer_token)
    assert r.status_code == 504


def test_temporary_audio_is_cleaned_up(client: TestClient, farmer_token, fake_ai) -> None:
    """The clip is written to a temp dir and gone once the response returns."""
    from app.services import ai

    seen = {}

    class PathSpy(FakeProvider):
        def draft_from_audio(self, audio_path, *, mime_type, language="hi"):
            seen["path"] = audio_path
            seen["existed"] = audio_path.exists()
            return super().draft_from_audio(audio_path, mime_type=mime_type, language=language)

    ai.set_provider(PathSpy(transcript="x", extraction={}))
    assert _post_audio(client, farmer_token).status_code == 200
    assert seen["existed"] is True
    assert not seen["path"].exists()
    assert not seen["path"].parent.exists()
    ai.set_provider(None)


def test_audio_cleaned_up_on_provider_failure(client: TestClient, farmer_token, fake_ai) -> None:
    from app.services import ai

    seen = {}

    class FailSpy(FakeProvider):
        def draft_from_audio(self, audio_path, *, mime_type, language="hi"):
            seen["path"] = audio_path
            raise ai.AIProviderError("boom")

    ai.set_provider(FailSpy())
    assert _post_audio(client, farmer_token).status_code == 502
    assert not seen["path"].exists()
    ai.set_provider(None)


# --- suggestions only -------------------------------------------------------


def test_generating_a_draft_creates_zero_listings(client: TestClient, farmer_token, fake_ai) -> None:
    fake_ai(
        transcript="bees quintal pyaz nashik",
        extraction={"crop": "onion", "grade": "A", "quantity": 20, "unit": "quintal",
                    "price": 2400, "price_unit": "quintal", "district": "nashik",
                    "pickup_date": _d(9)},
    )
    before = client.get(f"{LISTINGS}/mine", headers=_auth(farmer_token)).json()["total"]
    assert _post_audio(client, farmer_token).status_code == 200
    after = client.get(f"{LISTINGS}/mine", headers=_auth(farmer_token)).json()["total"]
    assert before == after == 0


def test_suggestions_publish_through_existing_listing_endpoint(
    client: TestClient, farmer_token, fake_ai
) -> None:
    """End-to-end: draft suggestions prefill a body the normal endpoint accepts."""
    fake_ai(
        transcript="bees quintal pyaz, 24 rupaye kilo, nashik",
        extraction={"crop": "onion", "grade": "A", "quantity": 20, "unit": "quintal",
                    "price": 24, "price_unit": "kg", "district": "nashik",
                    "pickup_date": _d(9)},
    )
    s = _post_audio(client, farmer_token).json()["suggestions"]

    r = client.post(
        LISTINGS,
        json={
            "crop": s["crop"],
            "grade": s["grade"],
            "quantity": s["quantity"],
            "unit": s["unit"],
            "price_per_kg": s["price_per_kg"],  # "24"
            "district": s["district"],
            "pickup_date": s["pickup_date"],
        },
        headers=_auth(farmer_token),
    )
    assert r.status_code == 201, r.text
    listing = r.json()
    assert listing["quantity_kg"] == "2000.000"
    assert listing["price_per_kg"] == "24.00"


# --- deterministic conversion unit tests ------------------------------------


@pytest.mark.parametrize(
    ("quantity", "unit", "expected_kg"),
    [(20, "quintal", "2000"), (1, "quintal", "100"), ("2.5", "quintal", "250"), (750, "kg", "750")],
)
def test_quantity_conversions(quantity, unit, expected_kg) -> None:
    from app.services.voice_draft import normalize_extraction

    draft = normalize_extraction(
        crop="onion", grade="A", quantity=quantity, unit=unit,
        price=24, price_unit="kg", district="nashik", pickup_date=_d(3),
        provider_ambiguous=[], provider_notes=None,
    )
    assert draft.quantity_kg == expected_kg
    assert Decimal(draft.quantity_kg) == Decimal(expected_kg)


@pytest.mark.parametrize(
    ("price", "price_unit", "expected"),
    [(2400, "quintal", "24"), (24, "kg", "24"), (1850, "quintal", "18.5"), (18.5, "kg", "18.5")],
)
def test_price_conversions(price, price_unit, expected) -> None:
    from app.services.voice_draft import normalize_extraction

    draft = normalize_extraction(
        crop="onion", grade="A", quantity=1, unit="kg",
        price=price, price_unit=price_unit, district="nashik", pickup_date=_d(3),
        provider_ambiguous=[], provider_notes=None,
    )
    assert draft.price_per_kg == expected


def test_audio_inspection_helper() -> None:
    from app.core.audio import inspect_audio

    info = inspect_audio(_wav(2.0), max_bytes=10_000_000, max_seconds=60, declared_type="audio/wav")
    assert info.container == "wav"
    assert info.duration_seconds == pytest.approx(2.0, abs=0.05)


# --- live provider (only when configured) -----------------------------------


def test_live_provider_smoke(client: TestClient, farmer_token) -> None:
    """Live AI smoke test, run only when a provider key is configured."""
    from app.core.config import settings as app_settings
    from app.services import ai

    ai.set_provider(None)
    if not app_settings.ai_enabled:
        pytest.skip("No AI provider configured (AI_PROVIDER / AI_API_KEY unset)")

    import pathlib

    clip = pathlib.Path("/tmp/hindi-voice-smoke.wav")
    if not clip.exists():
        pytest.skip("No synthetic Hindi clip available at /tmp/hindi-voice-smoke.wav")

    r = _post_audio(client, farmer_token, data=clip.read_bytes())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["transcript"]
    assert body["provider"]
