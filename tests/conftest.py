import os
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from truckside import models  # noqa: F401  # registers tables for TRUNCATE
from truckside.app import create_app
from truckside.cli import migrate
from truckside.config import Settings
from truckside.db import Base

FSM_WEBHOOK_SECRET = "test-fsm-webhook-secret-0123456789abcdef"

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://truckside:truckside@localhost:5433/truckside_test"
)


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url=TEST_DATABASE_URL,
        log_format="console",
        fsm_webhook_secret=FSM_WEBHOOK_SECRET,
    )


@pytest.fixture(scope="session")
def engine(settings: Settings) -> Iterator[Engine]:
    """A clean schema with every migration applied, once per test session."""
    engine = create_engine(settings.database_url)
    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    migrate(settings)
    yield engine
    engine.dispose()


@pytest.fixture
def database(engine: Engine) -> None:
    """Empty tables before each test that uses the database."""
    tables = ", ".join(table.name for table in Base.metadata.sorted_tables)
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))


@pytest.fixture
def session(engine: Engine, database: None) -> Iterator[Session]:
    with Session(engine) as session:
        yield session


@pytest.fixture
def app(settings: Settings, database: None) -> FastAPI:
    return create_app(settings)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client
