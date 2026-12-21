"""Automated accessibility checks (axe-core) on every page, and keyboard-only use."""

from typing import Any

import pytest
from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import Locator, Page, expect
from sqlalchemy.orm import Session

from tests.conftest import OFFICE_PASSWORD
from tests.e2e.conftest import Stack, sign_in
from tests.factories import add_closeout
from truckside.capture import capture_path
from truckside.config import Settings
from truckside.demo import SAMPLE_MEDIA, DemoProvider
from truckside.models import Closeout, WorkOrder
from truckside.worker import process_one

AXE = Axe()
# WCAG 2.2 A and AA rules. Any violation fails the test, whatever its impact.
WCAG = {"runOnly": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]}


def assert_accessible(page: Page) -> None:
    results = AXE.run(page, options=WCAG)
    violations: list[dict[str, Any]] = results.response["violations"]
    assert not violations, results.generate_report()


@pytest.fixture
def reviewable(session: Session, settings: Settings, work_order: WorkOrder) -> Closeout:
    """A closeout with the WO-20418 sample, processed and waiting for review (with a warning)."""
    closeout = add_closeout(session, settings, work_order, sample="wo-20418")
    process_one(session, DemoProvider(), settings.media_dir)
    return closeout


def test_technician_pages(
    page: Page, stack: Stack, settings: Settings, work_order: WorkOrder
) -> None:
    page.goto(stack.url + capture_path(settings, work_order.id))
    assert_accessible(page)

    page.get_by_role("button", name="Send closeout").click()  # nothing chosen: errors
    expect(page.get_by_role("alert")).to_be_visible()
    assert_accessible(page)

    page.get_by_label("Voice note").set_input_files(SAMPLE_MEDIA / "wo-20417-voice-note.m4a")
    page.get_by_role("button", name="Send closeout").click()
    expect(page.get_by_role("heading", name="Closeout sent")).to_be_visible()
    assert_accessible(page)

    page.goto(f"{stack.url}/capture/{work_order.id}/not-the-token")
    assert_accessible(page)


def test_office_pages(page: Page, stack: Stack, reviewable: Closeout) -> None:
    page.goto(f"{stack.url}/office/sign-in")
    assert_accessible(page)
    page.get_by_label("Username").fill("office")
    page.get_by_label("Password").fill("wrong password")
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("alert")).to_be_visible()
    assert_accessible(page)

    sign_in(page, stack)
    assert_accessible(page)  # the queue
    page.get_by_role("link", name="Work orders").click()
    assert_accessible(page)

    page.goto(f"{stack.url}/office/closeouts/{reviewable.id}")
    expect(page.get_by_text("Automatic check:")).to_be_visible()
    assert_accessible(page)
    page.get_by_label("Summary for the customer").fill("")
    page.get_by_role("button", name="Approve and sync").click()
    expect(page.get_by_role("alert")).to_be_visible()
    assert_accessible(page)  # with errors

    page.get_by_label("Summary for the customer").fill("We relit your water heater.")
    page.get_by_role("button", name="Approve and sync").click()
    expect(page.get_by_role("status")).to_be_visible()
    assert_accessible(page)  # the queue, with the confirmation

    page.goto(f"{stack.url}/office/closeouts/{reviewable.id}")
    expect(page.get_by_role("heading", name="Approved closeout")).to_be_visible()
    assert_accessible(page)  # approved, read-only


def tab_to(page: Page, target: Locator, limit: int = 40) -> None:
    """Press Tab until ``target`` has focus, failing if it is not reachable by keyboard."""
    for _ in range(limit):
        page.keyboard.press("Tab")
        if target.evaluate("element => element === document.activeElement"):
            return
    pytest.fail(f"could not reach {target} with the Tab key")


def test_skip_link_is_first_and_moves_focus_to_the_content(
    page: Page, stack: Stack, settings: Settings, work_order: WorkOrder
) -> None:
    page.goto(stack.url + capture_path(settings, work_order.id))
    page.keyboard.press("Tab")
    skip = page.get_by_role("link", name="Skip to main content")
    expect(skip).to_be_focused()
    expect(skip).to_be_visible()  # visible when focused, not only to screen readers
    page.keyboard.press("Enter")
    expect(page.locator("main")).to_be_focused()


def test_capture_with_the_keyboard_only(
    page: Page, stack: Stack, settings: Settings, work_order: WorkOrder
) -> None:
    page.goto(stack.url + capture_path(settings, work_order.id))
    tab_to(page, page.get_by_label("Voice note"))
    with page.expect_file_chooser() as chooser:
        page.keyboard.press("Space")
    chooser.value.set_files(SAMPLE_MEDIA / "wo-20417-voice-note.m4a")
    tab_to(page, page.get_by_role("button", name="Send closeout"))
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", name="Closeout sent")).to_be_visible()


def test_sign_in_and_approve_with_the_keyboard_only(
    page: Page, stack: Stack, reviewable: Closeout
) -> None:
    page.goto(f"{stack.url}/office/closeouts/{reviewable.id}")  # redirects to sign-in
    tab_to(page, page.get_by_label("Username"))
    page.keyboard.type("office")
    page.keyboard.press("Tab")
    page.keyboard.type(OFFICE_PASSWORD)
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", name="Check and approve")).to_be_visible()

    tab_to(page, page.get_by_label("Serial number"))
    page.keyboard.press("ControlOrMeta+A")
    page.keyboard.type("W23-118842")
    tab_to(page, page.get_by_role("button", name="Approve and sync"), limit=60)
    page.keyboard.press("Enter")
    expect(page.get_by_role("status")).to_contain_text("Approved WO-10001")
