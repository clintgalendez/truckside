"""The main journeys in a real browser, against a live app, worker and FSM sandbox."""

from playwright.sync_api import Locator, Page, expect
from sqlalchemy.orm import Session

from tests.e2e.conftest import Stack, sign_in
from tests.factories import another_work_order
from truckside.capture import capture_path
from truckside.config import Settings
from truckside.demo import SAMPLE_MEDIA
from truckside.models import WorkOrder

PROCESSING_TIMEOUT = 20_000  # ms; the worker polls every 2 s


def test_capture_review_approve_and_sync(
    page: Page, stack: Stack, settings: Settings, work_order: WorkOrder
) -> None:
    # The technician sends a voice note and photos from the capture link.
    page.goto(stack.url + capture_path(settings, work_order.id))
    expect(page.get_by_role("heading", name="Close out WO-10001")).to_be_visible()
    page.get_by_label("Voice note").set_input_files(SAMPLE_MEDIA / "wo-20417-voice-note.m4a")
    page.get_by_label("Photos").set_input_files(sorted(SAMPLE_MEDIA.glob("wo-20417-*.jpg")))
    page.get_by_role("button", name="Send closeout").click()
    expect(page.get_by_role("heading", name="Closeout sent")).to_be_visible()
    expect(page.get_by_text("with a voice note and 2 photos")).to_be_visible()

    # The office waits for the draft, checks the evidence and edits the summary.
    sign_in(page, stack)
    queue_link = page.get_by_role("link", name="WO-10001")
    reload_until(page, queue_link)
    queue_link.click()
    expect(page.get_by_role("heading", name="Check and approve")).to_be_visible()
    expect(page.get_by_text("dual run capacitor was bulged", exact=False)).to_be_visible()
    expect(page.get_by_label("Serial number")).to_have_value("2219K0447")
    summary = page.get_by_label("Summary for the customer")
    summary.fill("We replaced a failed capacitor on your heat pump. Heating is working again.")
    detail = page.url
    page.get_by_role("button", name="Approve and sync").click()
    expect(page.get_by_role("status")).to_contain_text("Approved WO-10001")

    # Approval returns to the queue; the worker then writes the closeout to the FSM.
    page.goto(detail)
    reload_until(page, page.get_by_text("Written to the field service system on"))
    record = stack.fsm_work_order("WO-10001")
    assert record["status"] == "completed"
    assert record["completion"]["summary"].startswith("We replaced a failed capacitor")
    assert record["completion"]["equipment"]["serial_number"] == "2219K0447"


def reload_until(page: Page, target: Locator) -> None:
    """Reload until ``target`` appears: the worker updates closeouts in the background."""
    for _ in range(PROCESSING_TIMEOUT // 1000):
        if target.count():
            return
        page.wait_for_timeout(1000)
        page.reload()
    expect(target).to_be_visible()


def test_the_office_sees_the_evidence_check_and_must_fix_invalid_edits(
    page: Page, stack: Stack, settings: Settings, session: Session, work_order: WorkOrder
) -> None:
    other = another_work_order(session, work_order, "WO-10002")
    page.goto(stack.url + capture_path(settings, other.id))
    page.get_by_label("Voice note").set_input_files(SAMPLE_MEDIA / "wo-20418-voice-note.m4a")
    page.get_by_label("Photos").set_input_files(SAMPLE_MEDIA / "wo-20418-nameplate.jpg")
    page.get_by_role("button", name="Send closeout").click()
    expect(page.get_by_role("heading", name="Closeout sent")).to_be_visible()

    sign_in(page, stack)
    queue_link = page.get_by_role("link", name="WO-10002")
    reload_until(page, queue_link)
    queue_link.click()

    # The draft's transposed serial number is flagged against the photo.
    expect(page.get_by_text("Automatic check:")).to_be_visible()
    expect(page.locator(".checklist")).to_contain_text("W23-118824")

    # An invalid edit is refused with an error summary that takes focus.
    page.get_by_label("Summary for the customer").fill("")
    page.get_by_role("button", name="Approve and sync").click()
    alert = page.get_by_role("alert")
    expect(alert).to_be_focused()
    expect(alert).to_contain_text("Enter a summary for the customer.")

    # Fixing the serial number and the summary lets it through.
    page.get_by_label("Serial number").fill("W23-118842")
    page.get_by_label("Summary for the customer").fill("We relit your water heater.")
    detail = page.url
    page.get_by_role("button", name="Approve and sync").click()
    expect(page.get_by_role("status")).to_contain_text("Approved WO-10002")
    page.goto(detail)
    reload_until(page, page.get_by_text("Written to the field service system on"))
    record = stack.fsm_work_order("WO-10002")
    assert record["completion"]["equipment"]["serial_number"] == "W23-118842"
