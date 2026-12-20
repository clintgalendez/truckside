"""Regenerate the synthetic sample media in src/truckside/demo/media/.

Voice notes are spoken by the macOS speech synthesiser (`say`) and encoded with `afconvert`, so
this script runs on macOS only. Photos are drawn with Pillow. Every name, brand, model and
serial number is invented. The generated files are committed, so nobody needs to run this
unless they change the samples.

    uv run python scripts/make_sample_media.py
"""

import random
import subprocess
import tempfile
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from truckside.uploads import normalise_photo

OUT = Path(__file__).resolve().parents[1] / "src" / "truckside" / "demo" / "media"

VOICE_NOTES = {
    "wo-20417-voice-note.m4a": (
        "Closing out twenty four seventeen. The outdoor unit's dual run capacitor was bulged and "
        "testing at thirty microfarads on the herm side, rated forty five. I replaced it with a "
        "new forty five plus five microfarad, four forty volt dual run capacitor. Compressor and "
        "fan started right up, and supply air came down to fifty four degrees after fifteen "
        "minutes. Nameplate photo is attached. The condenser coil is packed with cottonwood, so "
        "I'd recommend a coil cleaning visit in the spring. Not urgent."
    ),
    "wo-20418-voice-note.m4a": (
        "Work order twenty four eighteen, no hot water. The pilot wouldn't stay lit, so I "
        "replaced the thermocouple with a twenty four inch universal thermocouple, relit the "
        "pilot and the burner is holding. Water was at a hundred and twenty degrees at the "
        "kitchen tap when I left. The temperature and pressure relief valve is weeping a little "
        "into the drain line. It should be replaced soon, I'd say within a couple of weeks."
    ),
}

# name: (background, plate box, plate colour, text colour, lines)
PLATES = {
    "wo-20417-nameplate.jpg": (
        (92, 98, 104),
        (180, 170, 1420, 1030),
        (206, 210, 212),
        (25, 25, 28),
        [
            "ALDERMOOR CLIMATE",
            "SPLIT SYSTEM HEAT PUMP",
            "MODEL  AHP-4024S",
            "SERIAL  2219K0447",
            "VOLTS 208/230  PH 1  HZ 60",
            "REFRIGERANT R-454B  4.2 LB",
        ],
    ),
    "wo-20417-new-capacitor.jpg": (
        (232, 228, 214),
        (520, 80, 1080, 1120),
        (28, 30, 34),
        (240, 240, 240),
        ["DUAL RUN", "CAPACITOR", "45 + 5 uF", "+/-6%", "440 VAC", "HERM FAN C"],
    ),
    "wo-20418-nameplate.jpg": (
        (38, 92, 84),
        (120, 420, 1500, 1120),
        (214, 182, 104),
        (40, 30, 12),
        [
            "KESTRELFORD WATER HEATERS",
            "MODEL  KWH-40G-NV",
            "SERIAL  W23-118842",
            "INPUT 40,000 BTU/HR  NAT GAS",
        ],
    ),
}


def make_voice_note(name: str, text: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        aiff = Path(tmp) / "note.aiff"
        say = ["say", "-v", "Samantha", "-r", "175", "-o", str(aiff), text]
        encode = ["afconvert", "-f", "m4af", "-d", "aac", "-b", "48000", str(aiff), str(OUT / name)]
        subprocess.run(say, check=True)  # noqa: S603  # fixed arguments, macOS tools
        subprocess.run(encode, check=True)  # noqa: S603


def make_plate(
    name: str,
    background: tuple[int, int, int],
    box: tuple[int, int, int, int],
    plate: tuple[int, int, int],
    ink: tuple[int, int, int],
    lines: list[str],
) -> None:
    rng = random.Random(name)  # noqa: S311  # deterministic tilt per file, not security
    photo = Image.new("RGB", (1600, 1200), background)
    draw = ImageDraw.Draw(photo)
    draw.rounded_rectangle(box, radius=24, fill=plate)
    left, top, right, bottom = box
    for x, y in [(left + 40, top + 40), (right - 40, top + 40), (left + 40, bottom - 40)]:
        draw.ellipse((x - 14, y - 14, x + 14, y + 14), fill=background)
    font = ImageFont.load_default(size=58)
    for row, line in enumerate(lines):
        draw.text((left + 80, top + 90 + row * 110), line, font=font, fill=ink)
    tilt = rng.uniform(-4, 4)
    photo = photo.rotate(tilt, resample=Image.Resampling.BICUBIC, fillcolor=background)
    photo = photo.filter(ImageFilter.GaussianBlur(1.2))
    noise = Image.effect_noise(photo.size, 18).convert("RGB")
    photo = Image.blend(photo, noise, 0.06)
    buffer = BytesIO()
    photo.save(buffer, "JPEG", quality=90)
    # Store exactly what the capture page would store for this photo.
    (OUT / name).write_bytes(normalise_photo(buffer.getvalue()))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, text in VOICE_NOTES.items():
        make_voice_note(name, text)
    for name, (background, box, plate, ink, lines) in PLATES.items():
        make_plate(name, background, box, plate, ink, lines)
    for path in sorted(OUT.iterdir()):
        print(f"{path.name}: {path.stat().st_size} bytes")


if __name__ == "__main__":
    main()
