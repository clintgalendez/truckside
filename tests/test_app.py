from fastapi import FastAPI
from fastapi.testclient import TestClient
from structlog.testing import capture_logs

from truckside.app import create_app
from truckside.config import Settings


def test_healthz(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_when_the_database_answers(client: TestClient) -> None:
    response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_when_the_database_is_unreachable(settings: Settings) -> None:
    unreachable = settings.model_copy(
        update={"database_url": "postgresql+psycopg://u:p@127.0.0.1:1/none"}
    )
    with TestClient(create_app(unreachable)) as client, capture_logs() as logs:
        response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
    assert any(entry["event"] == "database_unavailable" for entry in logs)


def test_unhandled_errors_return_json_without_details_and_are_logged(
    app: FastAPI, client: TestClient
) -> None:
    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError("secret internal detail")

    with capture_logs() as logs:
        response = client.get("/boom")

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    assert "secret" not in response.text
    error = next(entry for entry in logs if entry["event"] == "unhandled_error")
    assert error["route"] == "/boom"
    assert error["exc_info"] is True


def test_requests_are_logged_with_the_route_template_not_the_path(
    app: FastAPI, client: TestClient
) -> None:
    @app.get("/things/{token}")
    def thing(token: str) -> dict[str, int]:
        return {"length": len(token)}

    with capture_logs() as logs:
        client.get("/things/s3cr3t-token")

    request = next(entry for entry in logs if entry["event"] == "request")
    assert request["route"] == "/things/{token}"
    assert request["status"] == 200
    assert request["method"] == "GET"
    assert isinstance(request["duration_ms"], float)
    assert "s3cr3t-token" not in repr(logs)


def test_request_id_is_echoed_when_safe_and_generated_otherwise(client: TestClient) -> None:
    assert client.get("/healthz", headers={"X-Request-ID": "abc-123"}).headers["X-Request-ID"] == (
        "abc-123"
    )
    generated = client.get("/healthz", headers={"X-Request-ID": "bad id\twith tab"})
    assert generated.headers["X-Request-ID"] != "bad id\twith tab"
    assert len(generated.headers["X-Request-ID"]) == 32
