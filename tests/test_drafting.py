from pathlib import Path

import pytest

from truckside.ai import (
    CloseoutDraft,
    DraftRequest,
    Equipment,
    FollowUp,
    JobContext,
    Part,
    PermanentAIError,
    PhotoFinding,
    TransientAIError,
)
from truckside.demo import SAMPLE_MEDIA, DemoProvider
from truckside.drafting import check_against_evidence, process

JOB = JobContext(work_order="WO-20417", trade="hvac", summary="Heat pump blows cold air.")
NAMEPLATE = PhotoFinding(
    kind="nameplate",
    description="Heat pump data plate.",
    make="Aldermoor Climate",
    model_number="AHP-4024S",
    serial_number="2219K0447",
    legible=True,
)


def draft(
    model_number: str | None = None,
    serial_number: str | None = None,
    parts: list[Part] | None = None,
) -> CloseoutDraft:
    return CloseoutDraft(
        customer_summary="Replaced a capacitor.",
        work_performed="Replaced capacitor.",
        parts_used=parts or [],
        equipment=Equipment(
            make="Aldermoor Climate", model_number=model_number, serial_number=serial_number
        ),
        follow_up=FollowUp(needed=False, reason=None, urgency="none"),
        review_notes=[],
    )


def test_serial_copied_from_a_nameplate_photo_is_not_flagged() -> None:
    assert check_against_evidence(draft("AHP-4024S", "2219K0447"), "", [NAMEPLATE]) == []


def test_invented_serial_is_flagged() -> None:
    [warning] = check_against_evidence(draft("AHP-4024S", "2219K0474"), "", [NAMEPLATE])
    assert warning.startswith("Serial number 2219K0474 does not appear")


def test_model_number_from_the_transcript_counts_as_evidence() -> None:
    transcript = "The unit is an HX-4024, nameplate was painted over."
    assert check_against_evidence(draft("HX-4024"), transcript, []) == []


@pytest.mark.parametrize("spoken", ["hx 4024", "HX4024", "h.x. 40-24", "Hx-4024"])
def test_matching_ignores_case_spaces_and_punctuation(spoken: str) -> None:
    assert check_against_evidence(draft("HX-4024"), f"model {spoken}", []) == []


def test_identifiers_without_letters_or_digits_are_flagged() -> None:
    assert len(check_against_evidence(draft(serial_number="--"), "anything", [])) == 1


def test_missing_identifiers_are_not_flagged() -> None:
    assert check_against_evidence(draft(None, None), "", []) == []


def test_zero_quantities_are_flagged() -> None:
    parts = [Part(name="Capacitor", quantity=1), Part(name="Contactor", quantity=0)]
    assert check_against_evidence(draft(parts=parts), "", []) == [
        "Part 'Contactor' has quantity 0."
    ]


def test_partly_legible_nameplates_are_flagged() -> None:
    blurry = NAMEPLATE.model_copy(update={"legible": False, "serial_number": None})
    [warning] = check_against_evidence(draft("AHP-4024S"), "", [blurry])
    assert "only partly legible" in warning


def test_pipeline_with_the_demo_samples() -> None:
    result = process(
        DemoProvider(),
        JOB,
        SAMPLE_MEDIA / "wo-20417-voice-note.m4a",
        [SAMPLE_MEDIA / "wo-20417-nameplate.jpg", SAMPLE_MEDIA / "wo-20417-new-capacitor.jpg"],
    )

    assert result.transcript.startswith("Closing out 2417.")
    assert [f.kind for f in result.findings] == ["nameplate", "completed_work"]
    assert result.draft.equipment.serial_number == "2219K0447"
    assert result.draft.follow_up.urgency == "routine"
    assert result.warnings == []


def test_demo_sample_with_a_misread_serial_is_caught() -> None:
    result = process(
        DemoProvider(),
        JOB,
        SAMPLE_MEDIA / "wo-20418-voice-note.m4a",
        [SAMPLE_MEDIA / "wo-20418-nameplate.jpg"],
    )
    assert result.warnings == [
        "Serial number W23-118824 does not appear in the voice note or the photos. "
        "Check it against the nameplate."
    ]


class FailingProvider:
    """Fails at one step and records which steps ran."""

    def __init__(self, failing_step: str, error: Exception) -> None:
        self.failing_step = failing_step
        self.error = error
        self.calls: list[str] = []

    def _step(self, name: str) -> None:
        self.calls.append(name)
        if name == self.failing_step:
            raise self.error

    def transcribe(self, audio: Path, job: JobContext) -> str:
        self._step("transcribe")
        return "Replaced the capacitor."

    def analyse_photo(self, photo: Path, job: JobContext) -> PhotoFinding:
        self._step("analyse_photo")
        return NAMEPLATE

    def draft_closeout(self, request: DraftRequest) -> CloseoutDraft:
        self._step("draft_closeout")
        return draft()


@pytest.mark.parametrize(
    ("step", "ran"),
    [
        ("transcribe", ["transcribe"]),
        ("analyse_photo", ["transcribe", "analyse_photo"]),
        ("draft_closeout", ["transcribe", "analyse_photo", "analyse_photo", "draft_closeout"]),
    ],
)
@pytest.mark.parametrize("error", [TransientAIError("timeout"), PermanentAIError("refused")])
def test_pipeline_stops_at_the_failing_step_and_keeps_the_error(
    step: str, ran: list[str], error: Exception
) -> None:
    provider = FailingProvider(step, error)
    with pytest.raises(type(error)):
        process(provider, JOB, Path("note.m4a"), [Path("a.jpg"), Path("b.jpg")])
    assert provider.calls == ran
