"""Application configuration loaded from environment variables / .env file."""

from functools import lru_cache

from pydantic import Field, computed_field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Schemes a SQLAlchemy database URL may use with the bundled psycopg 3 driver.
_ALLOWED_DB_SCHEMES = ("postgresql+psycopg://", "postgresql://")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "KRISHIMA API"
    environment: str = "local"
    debug: bool = False
    # Built React assets. Unset in local development (Vite serves them); set to
    # ``/app/static`` in the container so FastAPI serves the same-origin SPA.
    frontend_dist_dir: str | None = None

    postgres_user: str = "krishima"
    postgres_password: str = "krishima"
    postgres_db: str = "krishima"
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    # Optional explicit override; when set it wins over the POSTGRES_* fields.
    database_url: str | None = None

    jwt_secret_key: str = Field(min_length=32)
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = Field(default=30, gt=0)

    # ---- Supabase Storage (Phase 5D video uploads) ----
    # The service-role key stays on the server: it is only used to sign upload and
    # playback URLs. It must never be sent to the browser.
    supabase_url: str | None = None
    supabase_service_role_key: str | None = None
    supabase_storage_bucket: str = "krishima-videos"
    # First-release upload limit for one MP4 per post.
    video_max_bytes: int = Field(default=25 * 1024 * 1024, gt=0)
    # Short-lived signed URLs.
    video_upload_url_ttl_seconds: int = Field(default=600, gt=0)
    video_playback_url_ttl_seconds: int = Field(default=300, gt=0)

    # ---- Delivery proof photos (Phase 11) ----
    # A separate, private bucket, configured for images only, so delivery photos never
    # share a policy with post videos.
    supabase_proof_bucket: str = "krishima-delivery-proof"
    proof_max_bytes: int = Field(default=8 * 1024 * 1024, gt=0)
    proof_url_ttl_seconds: int = Field(default=300, gt=0)

    # ---- Soil health report attachments (Phase 16) ----
    # A dedicated private bucket for Soil Health Cards / lab reports (PDF, JPEG, PNG).
    # Separate from post videos and delivery proofs so each has its own policy.
    supabase_soil_bucket: str = "krishima-soil-reports"
    soil_report_max_bytes: int = Field(default=8 * 1024 * 1024, gt=0)
    soil_report_url_ttl_seconds: int = Field(default=300, gt=0)

    # ---- Post photos (Photo posts) ----
    # A dedicated private bucket for post images (JPEG, PNG, WebP), separate from the
    # video bucket so an image-only policy can never be applied to MP4s by mistake.
    supabase_post_photo_bucket: str = "krishima-post-photos"
    post_photo_max_bytes: int = Field(default=8 * 1024 * 1024, gt=0)
    post_photo_url_ttl_seconds: int = Field(default=300, gt=0)

    # ---- Crop listing photos (Sell My Crops) ----
    # A dedicated private bucket for crop-listing photos (JPEG, PNG, WebP). Buyers see them
    # only through short-lived signed URLs, exactly like post and delivery-proof photos.
    supabase_listing_photo_bucket: str = "krishima-listing-photos"
    listing_photo_max_bytes: int = Field(default=8 * 1024 * 1024, gt=0)
    listing_photo_url_ttl_seconds: int = Field(default=300, gt=0)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def storage_enabled(self) -> bool:
        return bool(self.supabase_url and self.supabase_service_role_key)

    # ---- Mandi (market) prices (Buyer Workspace) ----
    # Official source URL. Unset means "no integration": the API reports mandi prices as
    # blocked rather than returning sample numbers as if they were current.
    mandi_price_source_url: str | None = None

    # ---- AI voice-to-listing (Phase 6A) ----
    # Provider credentials live here only; they are never sent to the browser.
    ai_provider: str | None = None
    ai_api_key: str | None = None
    ai_api_base_url: str | None = None
    ai_transcribe_model: str = "whisper-1"
    ai_extract_model: str = "gpt-4o-mini"
    ai_timeout_seconds: int = Field(default=30, gt=0)
    # Voice draft recording limits.
    voice_max_seconds: int = Field(default=60, gt=0)
    voice_max_bytes: int = Field(default=10 * 1024 * 1024, gt=0)

    # ---- Pilot support (Phase 9) ----
    # Comma-separated user ids of the pilot operator(s) allowed to read feedback and
    # issues on /api/v1/support/*. Configuration, not a role: nobody can grant
    # themselves access through registration. Empty means nobody.
    support_operator_ids: str = ""
    # ---- Content moderation (Phase 12) ----
    # Separate, dedicated allowlist for staff allowed to review reports and hide or
    # restore posts. Kept apart from SUPPORT_OPERATOR_IDS on purpose: handling order
    # issues is not the same authority as removing published content. Empty means
    # nobody (the moderation page is closed). Enforced in FastAPI on every route.
    moderator_user_ids: str = ""
    # ---- Pilot deployment guard (pre-migration) ----
    # The Supabase project reference of the dedicated pilot project. The container
    # entrypoint refuses to run migrations when the effective DATABASE_URL does not
    # identify this project, so a dev or local database is never migrated as pilot.
    pilot_db_project_ref: str | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def support_operator_id_set(self) -> frozenset[int]:
        ids: set[int] = set()
        for chunk in self.support_operator_ids.split(","):
            text = chunk.strip()
            if not text:
                continue
            if not text.isdigit():
                raise ValueError(
                    f"SUPPORT_OPERATOR_IDS must be comma-separated user ids; got {text!r}"
                )
            ids.add(int(text))
        return frozenset(ids)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def moderator_id_set(self) -> frozenset[int]:
        ids: set[int] = set()
        for chunk in self.moderator_user_ids.split(","):
            text = chunk.strip()
            if not text:
                continue
            if not text.isdigit():
                raise ValueError(
                    f"MODERATOR_USER_IDS must be comma-separated user ids; got {text!r}"
                )
            ids.add(int(text))
        return frozenset(ids)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def ai_enabled(self) -> bool:
        return bool(self.ai_provider and self.ai_api_key)

    @field_validator("database_url", mode="before")
    @classmethod
    def validate_database_url(cls, value: object) -> object:
        """Reject values that SQLAlchemy cannot use, instead of silently ignoring them.

        Pydantic otherwise coerces an invalid value to ``None`` when the field is
        typed ``str | None``, which would quietly fall back to the local database.
        """
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("DATABASE_URL must be a string")
        url = value.strip()
        if not url:
            # An empty value means "not configured"; fall back to POSTGRES_*.
            return None
        if not url.startswith(_ALLOWED_DB_SCHEMES):
            raise ValueError(
                "DATABASE_URL must be a PostgreSQL connection string starting with "
                "'postgresql+psycopg://' (e.g. the Supabase session-pooler URL from "
                "Project Settings -> Database). A project REST URL such as "
                "'https://<ref>.supabase.co' is not a database connection string."
            )
        if "<" in url or ">" in url:
            raise ValueError(
                "DATABASE_URL still contains a <placeholder>; replace it with the "
                "project's database password."
            )
        return url

    @computed_field  # type: ignore[prop-decorator]
    @property
    def sqlalchemy_database_uri(self) -> str:
        if self.database_url:
            return self.database_url
        return (
            f"postgresql+psycopg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
