import json
from pathlib import Path

import pytest

from tests.media import image, wav
from truckside.ai import DraftRequest, JobContext
from truckside.demo import (
    DEMO_DIR,
    NOT_ANALYSED,
    NOT_DRAFTED,
    NOT_TRANSCRIBED,
    SAMPLE_MEDIA,
    DemoProvider,
)
from truckside.uploads import normalise_photo

JOB = JobContext(work_order="WO-20417", trade="hvac", summary="Heat pump blows warm air.")


@pytest.fixture(scope="module")
def demo() -> DemoProvider:
    return DemoProvider()


def test_every_scripted_file_exists_and_every_sample_is_scripted() -> None:
    script = json.loads((DEMO_DIR / "script.json").read_text())
    scripted = set(script["voice_notes"]) | set(script["photos"])
    assert scripted == {path.name for path in SAMPLE_MEDIA.iterdir()}


def test_sample_voice_note_gets_its_scripted_transcript(demo: DemoProvider) -> None:
    transcript = demo.transcribe(SAMPLE_MEDIA / "wo-20417-voice-note.m4a", JOB)
    assert transcript.startswith("Closing out 2417.")


def test_unknown_audio_is_labelled_not_transcribed(demo: DemoProvider, tmp_path: Path) -> None:
    audio = tmp_path / "note.wav"
    audio.write_bytes(wav())
    assert demo.transcribe(audio, JOB) == NOT_TRANSCRIBED


def test_sample_photo_gets_its_scripted_finding(demo: DemoProvider) -> None:
    finding = demo.analyse_photo(SAMPLE_MEDIA / "wo-20418-nameplate.jpg", JOB)
    assert finding.serial_number == "W23-118842"


def test_sample_photo_is_recognised_after_the_capture_page_re_encodes_it(
    demo: DemoProvider, tmp_path: Path
) -> None:
    uploaded = tmp_path / "uploaded.jpg"
    uploaded.write_bytes(normalise_photo((SAMPLE_MEDIA / "wo-20417-nameplate.jpg").read_bytes()))
    assert uploaded.read_bytes() != (SAMPLE_MEDIA / "wo-20417-nameplate.jpg").read_bytes()

    assert demo.analyse_photo(uploaded, JOB).serial_number == "2219K0447"


@pytest.mark.parametrize("size", [(64, 48), (1600, 1200)])
def test_unknown_photos_are_labelled_not_analysed(
    demo: DemoProvider, tmp_path: Path, size: tuple[int, int]
) -> None:
    photo = tmp_path / "photo.jpg"
    photo.write_bytes(image(size=size))
    assert demo.analyse_photo(photo, JOB) == NOT_ANALYSED


def test_unknown_transcripts_get_a_labelled_empty_draft(demo: DemoProvider) -> None:
    draft = demo.draft_closeout(DraftRequest(job=JOB, transcript="Something else.", photos=[]))
    assert draft == NOT_DRAFTED
    assert draft.review_notes[0].startswith("Demo mode")
