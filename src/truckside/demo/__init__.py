"""Offline stand-in for the AI provider, with scripted results for the bundled sample media."""

import hashlib
import json
from pathlib import Path

from PIL import Image

from truckside.ai import JobContext, PhotoFinding

DEMO_DIR = Path(__file__).parent
SAMPLE_MEDIA = DEMO_DIR / "media"

NOT_TRANSCRIBED = (
    "[Demo mode] This voice note was not transcribed because no AI provider is configured. "
    "Set AI_PROVIDER=openai and OPENAI_API_KEY to transcribe real recordings."
)
NOT_ANALYSED = PhotoFinding(
    kind="other",
    description="[Demo mode] This photo was not analysed because no AI provider is configured.",
    make=None,
    model_number=None,
    serial_number=None,
    legible=False,
)
# Fingerprints within this many differing bits (of 256) count as the same picture.
MAX_FINGERPRINT_DISTANCE = 16


def fingerprint(photo: Path) -> int:
    """256-bit average hash: survives re-encoding, unlike a byte hash.

    The capture page re-encodes every photo, so an uploaded copy of a sample photo has different
    bytes from the bundled file but the same fingerprint.
    """
    with Image.open(photo) as image:
        small = image.convert("L").resize((16, 16), Image.Resampling.BOX)
    pixels = list(small.tobytes())  # one byte per pixel in mode "L"
    mean = sum(pixels) / len(pixels)
    return sum(1 << i for i, value in enumerate(pixels) if value > mean)


class DemoProvider:
    """Returns scripted results for the sample media and a labelled placeholder otherwise.

    It never pretends to have understood a file it does not know.
    """

    def __init__(self, script: Path = DEMO_DIR / "script.json", media: Path = SAMPLE_MEDIA):
        data = json.loads(script.read_text())
        self._transcripts: dict[str, str] = {
            _sha256(media / name): entry["transcript"]
            for name, entry in data["voice_notes"].items()
        }
        self._findings = [
            (fingerprint(media / name), PhotoFinding.model_validate(finding))
            for name, finding in data["photos"].items()
        ]

    def transcribe(self, audio: Path, job: JobContext) -> str:
        return self._transcripts.get(_sha256(audio), NOT_TRANSCRIBED)

    def analyse_photo(self, photo: Path, job: JobContext) -> PhotoFinding:
        target = fingerprint(photo)
        for known, finding in self._findings:
            if (target ^ known).bit_count() <= MAX_FINGERPRINT_DISTANCE:
                return finding
        return NOT_ANALYSED


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
