import re

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.media import image, wav
from truckside.capture import capture_path, capture_token
from truckside.config import Settings
from truckside.models import Closeout, CloseoutStatus, Photo, WorkOrder

Files = list[tuple[str, tuple[str, bytes, str]]]


def submit(client: TestClient, path: str, files: Files) -> Response:
    return client.post(path, files=files, follow_redirects=False)


def voice_note(data: bytes | None = None) -> tuple[str, tuple[str, bytes, str]]:
    return ("voice_note", ("note.wav", wav() if data is None else data, "audio/wav"))


def photo(data: bytes | None = None) -> tuple[str, tuple[str, bytes, str]]:
    return ("photos", ("photo.jpg", image() if data is None else data, "image/jpeg"))


def media_files(settings: Settings) -> set[str]:
    return {path.name for path in settings.media_dir.iterdir()}


def count(session: Session, model: type[Closeout] | type[Photo]) -> int:
    return session.scalar(select(func.count()).select_from(model)) or 0


@pytest.fixture
def path(settings: Settings, work_order: WorkOrder) -> str:
    return capture_path(settings, work_order.id)


def test_capture_page_shows_the_job_in_local_time(client: TestClient, path: str) -> None:
    page = client.get(path)

    assert page.status_code == 200
    assert "Close out WO-10001" in page.text
    assert "14 Larch Lane, Millbrook" in page.text
    assert "Wed 2 Dec 2026, 9:00 AM" in page.text  # 15:00 UTC in America/Chicago
    assert page.headers["Cache-Control"] == "no-store"
    assert page.headers["Referrer-Policy"] == "no-referrer"


def test_valid_submission_stores_files_and_queues_a_closeout(
    client: TestClient, session: Session, settings: Settings, path: str
) -> None:
    before = media_files(settings)

    response = submit(client, path, [voice_note(), photo(), photo(image("PNG"))])

    assert response.status_code == 303
    assert response.headers["location"] == path
    closeout = session.scalars(select(Closeout)).one()
    assert closeout.status == CloseoutStatus.QUEUED
    assert closeout.audio_file.endswith(".wav")
    assert [p.position for p in closeout.photos] == [0, 1]
    assert all(p.file.endswith(".jpg") for p in closeout.photos)
    assert media_files(settings) - before == {
        closeout.audio_file,
        *(p.file for p in closeout.photos),
    }
    assert (settings.media_dir / closeout.audio_file).read_bytes() == wav()

    page = client.get(path)
    assert "Closeout sent" in page.text
    assert "2 photos" in page.text
    assert "Waiting for processing" in page.text
    assert "<form" not in page.text


def test_photos_are_optional(client: TestClient, session: Session, path: str) -> None:
    assert submit(client, path, [voice_note()]).status_code == 303
    assert count(session, Closeout) == 1
    assert count(session, Photo) == 0


@pytest.mark.parametrize(
    "token_change",
    [
        lambda token: token[:-1] + ("A" if token[-1] != "A" else "B"),
        lambda token: "",
        lambda token: capture_token("another-secret-entirely-of-32-chars!", 1),
        lambda token: token[:-1] + "é",  # non-ASCII must not crash the comparison
    ],
)
def test_wrong_tokens_get_a_404_page(
    client: TestClient, work_order: WorkOrder, settings: Settings, token_change: object
) -> None:
    token = capture_token(settings.capture_link_secret.get_secret_value(), work_order.id)
    bad = token_change(token)  # type: ignore[operator]
    response = client.get(f"/capture/{work_order.id}/{bad}", headers={"Accept": "text/html"})
    assert response.status_code == 404
    assert "Page not found" in response.text


def test_missing_and_unauthorised_work_orders_look_the_same(
    client: TestClient, settings: Settings, work_order: WorkOrder
) -> None:
    missing = client.get(capture_path(settings, 999))
    wrong = client.get(f"/capture/{work_order.id}/wrong")
    assert missing.status_code == wrong.status_code == 404
    assert missing.text == wrong.text


def test_a_token_is_only_valid_for_its_own_work_order(
    client: TestClient, session: Session, settings: Settings, work_order: WorkOrder
) -> None:
    other = WorkOrder(
        external_id="WO-10002",
        status="scheduled",
        customer_name="Sam Whitlow",
        site_address="2 Quarry Road",
        trade="plumbing",
        summary="Leak under sink.",
        technician_name="Dana Okafor",
        scheduled_start=work_order.scheduled_start,
        fsm_updated_at=work_order.fsm_updated_at,
    )
    session.add(other)
    session.commit()
    token = capture_path(settings, work_order.id).rsplit("/", 1)[1]
    response = submit(client, f"/capture/{other.id}/{token}", [voice_note()])
    assert response.status_code == 404
    assert count(session, Closeout) == 0


@pytest.mark.parametrize(
    ("files", "field", "message"),
    [
        ([], "voice_note", "Record a voice note or choose an audio file."),
        ([voice_note(b"just some text")], "voice_note", "must be an audio file"),
        ([voice_note(), photo(b"not an image")], "photos", "could not be read"),
        ([voice_note(), photo(image("GIF"))], "photos", "JPEG, PNG or WebP"),
        ([voice_note(), *[photo()] * 7], "photos", "Add at most 6 photos."),
        ([voice_note(), photo(b"\xff" * (10 * 1024 * 1024 + 1))], "photos", "10 MB or less"),
    ],
)
def test_invalid_submissions_are_rejected_and_nothing_is_stored(
    client: TestClient,
    session: Session,
    settings: Settings,
    path: str,
    files: Files,
    field: str,
    message: str,
) -> None:
    before = media_files(settings)

    response = submit(client, path, files)

    assert response.status_code == 422
    assert message in response.text
    assert f'<a href="#{field}">' in response.text  # error summary links to the field
    assert re.search(rf'id="{field}"[^>]*aria-invalid="true"', response.text, re.S)
    assert f'aria-describedby="{field}-hint {field}-error"' in response.text
    assert response.text.count("<title>Error: ") == 1
    assert count(session, Closeout) == 0
    assert media_files(settings) == before


def test_second_submission_shows_already_sent(
    client: TestClient, session: Session, path: str
) -> None:
    submit(client, path, [voice_note()])

    response = submit(client, path, [voice_note(), photo()])

    assert response.status_code == 409
    assert "Closeout sent" in response.text
    assert count(session, Closeout) == 1
    assert count(session, Photo) == 0


def test_capture_pages_send_security_headers(client: TestClient, path: str) -> None:
    headers = client.get(path).headers
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert headers["X-Content-Type-Options"] == "nosniff"


def test_static_assets_are_cacheable(client: TestClient) -> None:
    response = client.get("/static/app.css")
    assert response.status_code == 200
    assert "Cache-Control" not in response.headers


def test_media_dir_is_not_publicly_served(client: TestClient, settings: Settings) -> None:
    (settings.media_dir / "secret.wav").write_bytes(wav())
    assert client.get("/media/secret.wav").status_code == 404
    assert client.get("/static/../media/secret.wav").status_code == 404
