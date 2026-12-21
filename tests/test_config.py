from pathlib import Path

import pytest

from truckside.cli import main
from truckside.config import ConfigError, Settings, load_settings


@pytest.fixture(autouse=True)
def _no_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in (
        "DATABASE_URL",
        "FSM_WEBHOOK_SECRET",
        "CAPTURE_LINK_SECRET",
        "TIMEZONE",
        "AI_PROVIDER",
        "OPENAI_API_KEY",
        "OFFICE_PASSWORD",
        "SESSION_SECRET",
        "FSM_BASE_URL",
        "FSM_API_TOKEN",
        "AUTOMATION_WEBHOOK_URL",
        "AUTOMATION_WEBHOOK_SECRET",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)  # so a developer's .env is not picked up


def test_missing_settings_are_all_named() -> None:
    with pytest.raises(ConfigError) as error:
        load_settings()
    assert "DATABASE_URL: Field required" in str(error.value)
    assert "FSM_WEBHOOK_SECRET: Field required" in str(error.value)
    assert "CAPTURE_LINK_SECRET: Field required" in str(error.value)


def test_unknown_time_zones_are_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TIMEZONE", "Mars/Olympus_Mons")
    with pytest.raises(ConfigError, match=r"TIMEZONE: Value error, must be an IANA time zone"):
        load_settings()


def test_short_secrets_are_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@db/app")
    monkeypatch.setenv("FSM_WEBHOOK_SECRET", "too-short")
    with pytest.raises(ConfigError, match=r"FSM_WEBHOOK_SECRET: .*at least 32"):
        load_settings()


def test_cli_exits_with_the_configuration_problem() -> None:
    with pytest.raises(SystemExit, match=r"Invalid configuration: DATABASE_URL"):
        main(["serve"])


@pytest.mark.parametrize(
    "url",
    ["postgres://u:p@db/app", "postgresql://u:p@db/app", "postgresql+psycopg://u:p@db/app"],
)
def test_postgres_urls_use_psycopg(url: str) -> None:
    settings = Settings(
        _env_file=None,
        database_url=url,
        fsm_webhook_secret="s" * 32,
        capture_link_secret="c" * 32,
        office_password="p" * 12,
        session_secret="x" * 32,
        fsm_base_url="http://fsm.test",
        fsm_api_token="t" * 16,
    )
    assert settings.database_url == "postgresql+psycopg://u:p@db/app"


def test_rejects_other_databases(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "mysql://u:p@db/app")
    with pytest.raises(ConfigError, match=r"DATABASE_URL: Value error, must be a PostgreSQL URL"):
        load_settings()


def set_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@db/app")
    monkeypatch.setenv("FSM_WEBHOOK_SECRET", "s" * 32)
    monkeypatch.setenv("CAPTURE_LINK_SECRET", "c" * 32)
    monkeypatch.setenv("OFFICE_PASSWORD", "p" * 12)
    monkeypatch.setenv("SESSION_SECRET", "x" * 32)
    monkeypatch.setenv("FSM_BASE_URL", "http://fsm.test")
    monkeypatch.setenv("FSM_API_TOKEN", "t" * 16)


def test_openai_provider_needs_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    set_required(monkeypatch)
    monkeypatch.setenv("AI_PROVIDER", "openai")
    with pytest.raises(ConfigError, match=r"OPENAI_API_KEY is required when AI_PROVIDER is openai"):
        load_settings()


def test_automation_webhook_url_needs_a_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    set_required(monkeypatch)
    monkeypatch.setenv("AUTOMATION_WEBHOOK_URL", "https://hooks.example.test/x")
    with pytest.raises(ConfigError, match="AUTOMATION_WEBHOOK_SECRET is required"):
        load_settings()
    monkeypatch.setenv("AUTOMATION_WEBHOOK_SECRET", "w" * 32)
    assert load_settings().automation_webhook_url is not None


def test_empty_optional_settings_count_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    set_required(monkeypatch)
    monkeypatch.setenv("AUTOMATION_WEBHOOK_URL", "")
    assert load_settings().automation_webhook_url is None
