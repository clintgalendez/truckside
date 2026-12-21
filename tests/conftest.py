import os
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from truckside.app import create_app
from truckside.cli import migrate
from truckside.config import Settings
from truckside.db import Base
from truckside.models import WorkOrder

FSM_WEBHOOK_SECRET = "test-fsm-webhook-secret-0123456789abcdef"
CAPTURE_LINK_SECRET = "test-capture-link-secret-0123456789abcdef"
OFFICE_PASSWORD = "test-office-password"
FSM_API_TOKEN = "test-fsm-api-token-0123"

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://truckside:truckside@localhost:5433/truckside_test"
)


@pytest.fixture(scope="session")
def settings(tmp_path_factory: pytest.TempPathFactory) -> Settings:
    return Settings(
        _env_file=None,
        database_url=TEST_DATABASE_URL,
        log_format="console",
        fsm_webhook_secret=FSM_WEBHOOK_SECRET,
        capture_link_secret=CAPTURE_LINK_SECRET,
        office_password=OFFICE_PASSWORD,
        session_secret="test-session-secret-0123456789abcdefghij",
        fsm_base_url="http://fsm.test",
        fsm_api_token=FSM_API_TOKEN,
        media_dir=tmp_path_factory.mktemp("media"),
        timezone="America/Chicago",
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


@pytest.fixture
def work_order(session: Session) -> WorkOrder:
    work_order = WorkOrder(
        external_id="WO-10001",
        status="scheduled",
        customer_name="Rowan Ashby",
        site_address="14 Larch Lane, Millbrook",
        trade="hvac",
        summary="Upstairs unit runs but does not cool.",
        technician_name="Dana Okafor",
        scheduled_start=datetime(2026, 12, 2, 15, 0, tzinfo=UTC),
        fsm_updated_at=datetime(2026, 12, 1, 8, 0, tzinfo=UTC),
    )
    session.add(work_order)
    session.commit()
    return work_order


@pytest.fixture
def office(client: TestClient) -> TestClient:
    """The test client, signed in to the office."""
    response = client.post(
        "/office/sign-in", data={"username": "office", "password": OFFICE_PASSWORD}
    )
    assert response.status_code == 200, response.text
    return client
