import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session

from tests.conftest import OFFICE_PASSWORD
from tests.factories import add_closeout
from truckside.config import Settings
from truckside.demo import DemoProvider
from truckside.models import Closeout, CloseoutStatus, WorkOrder
from truckside.worker import process_one


@pytest.fixture
def reviewable(session: Session, settings: Settings, work_order: WorkOrder) -> Closeout:
    """The WO-20418 demo sample, processed and waiting for review (its serial is misread)."""
    closeout = add_closeout(session, settings, work_order, sample="wo-20418")
    assert process_one(session, DemoProvider(), settings.media_dir)
    session.expire_all()
    return session.get_one(Closeout, closeout.id)


def valid_form(**changes: str | list[str]) -> dict[str, str | list[str]]:
    form: dict[str, str | list[str]] = {
        "customer_summary": "We replaced the thermocouple.",
        "work_performed": "Replaced thermocouple; burner holding.",
        "part_name": ["Universal thermocouple, 24 in", ""],
        "part_quantity": ["1", ""],
        "make": "Kestrelford Water Heaters",
        "model_number": "KWH-40G-NV",
        "serial_number": "W23-118842",
        "follow_up_needed": "yes",
        "follow_up_reason": "Replace the relief valve.",
        "follow_up_urgency": "soon",
    }
    return form | changes


@pytest.mark.parametrize(
    "path",
    [
        "/office/closeouts",
        "/office/closeouts?view=failed",
        "/office/work-orders",
        "/office/closeouts/1",
        "/office/media/anything.jpg",
    ],
)
def test_office_pages_redirect_to_sign_in(client: TestClient, path: str) -> None:
    response = client.get(path, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"].startswith("/office/sign-in?next=/office/")


def test_posts_redirect_to_sign_in_and_change_nothing(
    client: TestClient, session: Session, reviewable: Closeout
) -> None:
    response = client.post(
        f"/office/closeouts/{reviewable.id}", data=valid_form(), follow_redirects=False
    )
    assert response.status_code == 303
    session.refresh(reviewable)
    assert reviewable.status == CloseoutStatus.NEEDS_REVIEW


def test_root_redirects_to_the_queue(client: TestClient) -> None:
    assert client.get("/", follow_redirects=False).headers["location"] == "/office/closeouts"


def test_sign_in_returns_to_the_requested_page(client: TestClient) -> None:
    response = client.post(
        "/office/sign-in",
        data={"username": "office", "password": OFFICE_PASSWORD, "next": "/office/work-orders"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/office/work-orders"
    cookie = response.headers["set-cookie"]
    assert "httponly" in cookie.lower()
    assert "samesite=lax" in cookie.lower()


@pytest.mark.parametrize("next_path", ["https://evil.example", "//evil.example", "/\\evil.example"])
def test_sign_in_never_redirects_off_site(client: TestClient, next_path: str) -> None:
    response = client.post(
        "/office/sign-in",
        data={"username": "office", "password": OFFICE_PASSWORD, "next": next_path},
        follow_redirects=False,
    )
    assert response.headers["location"] == "/office/closeouts"


@pytest.mark.parametrize(
    ("username", "password"),
    [("office", "wrong-password"), ("admin", OFFICE_PASSWORD), ("", "")],
)
def test_wrong_credentials_are_rejected(client: TestClient, username: str, password: str) -> None:
    response = client.post("/office/sign-in", data={"username": username, "password": password})
    assert response.status_code == 401
    assert "Enter a correct username and password." in response.text
    assert client.get("/office/closeouts", follow_redirects=False).status_code == 303


def test_same_origin_posts_are_accepted(client: TestClient) -> None:
    # Browsers send Origin on form posts; it must match this site.
    response = client.post(
        "/office/sign-in",
        data={"username": "office", "password": OFFICE_PASSWORD},
        headers={"Origin": "http://testserver"},
        follow_redirects=False,
    )
    assert response.headers["location"] == "/office/closeouts"


@pytest.mark.parametrize("origin", ["https://evil.example", "null"])
def test_cross_site_posts_are_refused(
    office: TestClient, reviewable: Closeout, origin: str
) -> None:
    response = office.post(
        f"/office/closeouts/{reviewable.id}",
        data=valid_form(),
        headers={"Origin": origin},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"].startswith("/office/sign-in")


def test_sign_out_ends_the_session(office: TestClient) -> None:
    office.post("/office/sign-out")
    assert office.get("/office/closeouts", follow_redirects=False).status_code == 303


def test_queue_lists_closeouts_needing_review_with_counts(
    office: TestClient, reviewable: Closeout
) -> None:
    page = office.get("/office/closeouts")
    assert page.status_code == 200
    assert 'aria-current="page">Needs review <span class="count">(1)</span>' in page.text
    assert f'href="/office/closeouts/{reviewable.id}">WO-10001</a>' in page.text
    assert "1 to check" in page.text
    assert "No closeouts here." in office.get("/office/closeouts?view=synced").text
    assert office.get("/office/closeouts?view=bogus").status_code == 404


def test_work_orders_page_shows_absolute_capture_links(
    office: TestClient, settings: Settings, work_order: WorkOrder
) -> None:
    from truckside.capture import capture_path

    page = office.get("/office/work-orders")
    assert f'href="http://testserver{capture_path(settings, work_order.id)}"' in page.text
    assert "Not submitted" in page.text


def test_detail_shows_evidence_checks_and_the_draft(
    office: TestClient, reviewable: Closeout
) -> None:
    page = office.get(f"/office/closeouts/{reviewable.id}").text

    assert f'src="/office/media/{reviewable.audio_file}"' in page
    assert "Work order 2418, no hot water." in page
    assert "<code>W23-118842</code>" in page  # what the photo says
    assert 'value="W23-118824"' in page  # what the draft says
    assert "Automatic check:</strong> Serial number W23-118824 does not appear" in page
    assert "AI note:</strong> The technician did not say" in page
    assert 'id="part_name_0" name="part_name" value="Universal thermocouple, 24 in"' in page
    assert 'id="part_name_2"' in page  # two blank rows for extra parts
    assert "Approve and sync" in page


def test_approving_stores_the_edit_and_who_approved(
    office: TestClient, session: Session, reviewable: Closeout
) -> None:
    response = office.post(
        f"/office/closeouts/{reviewable.id}", data=valid_form(), follow_redirects=False
    )

    assert response.status_code == 303
    session.refresh(reviewable)
    assert reviewable.status == CloseoutStatus.APPROVED
    assert reviewable.approved_by == "office"
    assert reviewable.approved_at is not None
    assert reviewable.final is not None
    assert reviewable.final["equipment"]["serial_number"] == "W23-118842"
    assert reviewable.final["parts_used"] == [
        {"name": "Universal thermocouple, 24 in", "quantity": 1}
    ]
    assert reviewable.final["follow_up"] == {
        "needed": True,
        "reason": "Replace the relief valve.",
        "urgency": "soon",
    }
    assert reviewable.draft is not None
    assert reviewable.draft["equipment"]["serial_number"] == "W23-118824"  # AI version kept
    assert "Approved WO-10001" in office.get("/office/closeouts").text


def test_invalid_edits_re_render_with_linked_errors_and_keep_input(
    office: TestClient, session: Session, reviewable: Closeout
) -> None:
    form = valid_form(
        customer_summary="  ",
        part_name=["Thermocouple", "Gas valve"],
        part_quantity=["0", "1"],
        follow_up_urgency="",
        serial_number="W23-118842",
    )
    response = office.post(f"/office/closeouts/{reviewable.id}", data=form)

    assert response.status_code == 422
    page = response.text
    assert page.count("<title>Error: ") == 1
    for field_id in ("customer_summary", "part_quantity_0", "follow_up_urgency"):
        assert f'<a href="#{field_id}">' in page
        assert re.search(rf'id="{field_id}"[^>]*aria-invalid="true"', page)
    assert 'value="Gas valve"' in page  # input kept
    assert 'value="W23-118842"' in page
    session.refresh(reviewable)
    assert reviewable.status == CloseoutStatus.NEEDS_REVIEW
    assert reviewable.final is None


def test_approving_twice_changes_nothing_the_second_time(
    office: TestClient, session: Session, reviewable: Closeout
) -> None:
    office.post(f"/office/closeouts/{reviewable.id}", data=valid_form())
    response = office.post(
        f"/office/closeouts/{reviewable.id}",
        data=valid_form(serial_number="SOMETHING-ELSE"),
        follow_redirects=False,
    )
    assert response.headers["location"] == f"/office/closeouts/{reviewable.id}"
    session.refresh(reviewable)
    assert reviewable.final is not None
    assert reviewable.final["equipment"]["serial_number"] == "W23-118842"
    assert "no longer waiting for review" in office.get(response.headers["location"]).text


def test_approved_closeouts_are_read_only(office: TestClient, reviewable: Closeout) -> None:
    office.post(f"/office/closeouts/{reviewable.id}", data=valid_form())
    page = office.get(f"/office/closeouts/{reviewable.id}").text
    assert '<fieldset class="stack" disabled>' in page
    assert "Approve and sync" not in page
    assert "Approved by office" in page


def test_failed_processing_can_be_retried(
    office: TestClient, session: Session, reviewable: Closeout
) -> None:
    session.execute(
        update(Closeout).values(
            status=CloseoutStatus.FAILED, draft=None, last_error="transcription: HTTP 400"
        )
    )
    session.commit()
    page = office.get(f"/office/closeouts/{reviewable.id}").text
    assert "Processing failed" in page
    assert "transcription: HTTP 400" in page

    office.post(f"/office/closeouts/{reviewable.id}/retry")

    session.refresh(reviewable)
    assert reviewable.status == CloseoutStatus.QUEUED
    assert reviewable.attempts == 0
    assert reviewable.last_error is None


def test_retry_only_applies_to_failed_closeouts(
    office: TestClient, session: Session, reviewable: Closeout
) -> None:
    office.post(f"/office/closeouts/{reviewable.id}/retry")
    session.refresh(reviewable)
    assert reviewable.status == CloseoutStatus.NEEDS_REVIEW


def test_media_is_served_to_the_office_only_for_safe_names(
    office: TestClient, reviewable: Closeout
) -> None:
    audio = office.get(f"/office/media/{reviewable.audio_file}")
    assert audio.status_code == 200
    assert audio.headers["content-type"] == "audio/mp4"
    photo = office.get(f"/office/media/{reviewable.photos[0].file}")
    assert photo.headers["content-type"] == "image/jpeg"
    for bad in ["..%2Fpyproject.toml", "missing.jpg", "notes.txt"]:
        assert office.get(f"/office/media/{bad}").status_code == 404


def test_unknown_closeout_is_404(office: TestClient) -> None:
    assert office.get("/office/closeouts/999").status_code == 404
