"""Settings read from environment variables (and `.env` in development)."""

from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class ConfigError(Exception):
    """Configuration is missing or invalid; the message names each problem."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    # Shared with the FSM; it signs every webhook it sends to us.
    fsm_webhook_secret: SecretStr = Field(min_length=32)
    # Signs technicians' capture links; rotating it invalidates every link.
    capture_link_secret: SecretStr = Field(min_length=32)
    media_dir: Path = Path("media")
    # Times are stored in UTC and shown in the business's time zone.
    timezone: str = "UTC"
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


def load_settings() -> Settings:
    """Load settings, turning validation errors into one readable message."""
    try:
        return Settings()
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc']).upper()}: {error['msg']}"
            for error in exc.errors()
        )
        raise ConfigError(f"Invalid configuration: {problems}") from None
