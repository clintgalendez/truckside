"""Settings read from environment variables (and `.env` in development)."""

from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, HttpUrl, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class ConfigError(Exception):
    """Configuration is missing or invalid; the message names each problem."""


class Settings(BaseSettings):
    # Empty variables count as unset, so Compose can pass optional ones through as "".
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    database_url: str
    # Shared with the FSM; it signs every webhook it sends to us.
    fsm_webhook_secret: SecretStr = Field(min_length=32)
    # Signs technicians' capture links; rotating it invalidates every link.
    capture_link_secret: SecretStr = Field(min_length=32)
    media_dir: Path = Path("media")

    # The office signs in with one shared account (ADR 9).
    office_username: str = Field(default="office", min_length=1, max_length=100)
    office_password: SecretStr = Field(min_length=12)
    # Signs the office session cookie.
    session_secret: SecretStr = Field(min_length=32)
    # Mark cookies Secure; enable whenever the app is served over HTTPS.
    secure_cookies: bool = False
    # Times are stored in UTC and shown in the business's time zone.
    timezone: str = "UTC"

    # The field service system's REST API, where approved closeouts are written.
    fsm_base_url: HttpUrl
    fsm_api_token: SecretStr = Field(min_length=16)
    fsm_timeout_seconds: float = Field(default=15, gt=0)

    # Optional: where to send signed closeout.synced events (an n8n, Make or Zapier webhook).
    automation_webhook_url: HttpUrl | None = None
    automation_webhook_secret: SecretStr | None = Field(default=None, min_length=32)

    # "demo" returns scripted results for the bundled samples, so no API key is needed.
    ai_provider: Literal["demo", "openai"] = "demo"
    openai_api_key: SecretStr | None = None
    openai_transcription_model: str = "gpt-transcribe"
    openai_vision_model: str = "gpt-6.1-terra"
    openai_draft_model: str = "gpt-6-luna"
    openai_timeout_seconds: float = Field(default=60, gt=0)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["json", "console"] = "json"

    @field_validator("database_url")
    @classmethod
    def _use_psycopg(cls, value: str) -> str:
        # Accept the common postgres:// forms and pin the driver SQLAlchemy should use.
        for prefix in ("postgresql+psycopg://", "postgresql://", "postgres://"):
            if value.startswith(prefix):
                return "postgresql+psycopg://" + value.removeprefix(prefix)
        raise ValueError("must be a PostgreSQL URL (postgresql://user:password@host/db)")

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError, ValueError:
            raise ValueError("must be an IANA time zone such as America/Chicago") from None
        return value

    @model_validator(mode="after")
    def _required_together(self) -> Settings:
        if self.ai_provider == "openai" and self.openai_api_key is None:
            raise ValueError("OPENAI_API_KEY is required when AI_PROVIDER is openai")
        if self.automation_webhook_url and self.automation_webhook_secret is None:
            raise ValueError("AUTOMATION_WEBHOOK_SECRET is required with AUTOMATION_WEBHOOK_URL")
        return self


def load_settings() -> Settings:
    """Load settings, turning validation errors into one readable message."""
    try:
        return Settings()
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc']).upper()}: {error['msg']}"
            if error["loc"]
            else error["msg"]
            for error in exc.errors()
        )
        raise ConfigError(f"Invalid configuration: {problems}") from None
