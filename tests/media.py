"""Small, valid media files built in memory for tests."""

import io
import math
import struct
import wave

from PIL import Image


def wav(seconds: float = 0.2) -> bytes:
    frames = int(8000 * seconds)
    samples = b"".join(
        struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / 8000))) for i in range(frames)
    )
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(samples)
    return buffer.getvalue()


def image(
    fmt: str = "JPEG", size: tuple[int, int] = (64, 48), exif: Image.Exif | None = None
) -> bytes:
    buffer = io.BytesIO()
    picture = Image.new("RGB", size, (200, 30, 30))
    picture.save(buffer, fmt, **({"exif": exif} if exif is not None else {}))
    return buffer.getvalue()
