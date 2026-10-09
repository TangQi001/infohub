"""Runtime configuration.

Everything is read from the environment (or a .env file next to the compose
file), so the same image runs unchanged on any host. No absolute host paths and
no credentials are baked into the source tree.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="INFOHUB_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # -- deployment ----------------------------------------------------------
    database_url: str = "postgresql+psycopg://infohub:infohub@db:5432/infohub"
    data_dir: Path = Path("/data")
    # Machine credential for the host-side runners (ops/*.py, pipeline/*.mjs):
    # `Authorization: Bearer <this>` acts as the admin. People log in instead
    # (services/auth.py). Empty means no machine access at all.
    auth_token: str = ""
    # -- users ---------------------------------------------------------------
    # First admin, created once when the users table is empty. With no password
    # given a random one is generated and written to <data_dir>/initial-admin-password.txt.
    admin_user: str = "admin"
    admin_password: str = ""
    # Send the session cookie only over HTTPS. Turn on once the site sits behind TLS.
    cookie_secure: bool = False
    session_days: int = Field(default=30, ge=1, le=365)
    # Default per-member cap on video tasks per day (Asia/Shanghai). A user's own
    # daily_video_quota overrides it; admins are not capped.
    member_daily_video_quota: int = Field(default=3, ge=0)
    # Shared secret for POST /api/feeds/{id}/entries. Empty disables the route:
    # every other endpoint only reads or edits what is already stored, this one
    # lets an outside process write content, so it must not be open by default.
    push_token: str = ""

    # -- egress --------------------------------------------------------------
    http_proxy: str = ""

    # -- telegram ------------------------------------------------------------
    telegram_enabled: bool = False
    telegram_api_id: int | None = None
    telegram_api_hash: str = ""
    telegram_session_name: str = "infohub"
    telegram_interval_minutes: int = 30
    telegram_batch: int = Field(default=200, ge=1, le=1000)

    # -- ai ------------------------------------------------------------------
    ai_enabled: bool = False
    ai_base_url: str = "https://api.openai.com/v1"
    ai_api_key: str = ""
    ai_model: str = "gpt-4o-mini"

    # -- translation ---------------------------------------------------------
    translate_provider: str = "google"  # google | libre | none
    translate_url: str = ""
    translate_target_lang: str = "zh-CN"

    # -- schedules -----------------------------------------------------------
    rss_interval_minutes: int = 20
    github_interval_minutes: int = 180
    hackernews_interval_minutes: int = 30
    retention_days: int = 180

    @field_validator("telegram_api_id", mode="before")
    @classmethod
    def _blank_is_none(cls, v: object) -> object:
        # .env.example ships these keys empty ("INFOHUB_TELEGRAM_API_ID="), and an
        # empty string is not a valid int. Treat blank as "not configured" so a
        # first run works with the example file copied verbatim.
        if isinstance(v, str) and not v.strip():
            return None
        return v

    @property
    def session_dir(self) -> Path:
        d = self.data_dir / "sessions"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def proxy_or_none(self) -> str | None:
        return self.http_proxy or None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
