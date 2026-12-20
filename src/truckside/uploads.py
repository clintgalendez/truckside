"""Validate uploaded voice notes and photos by their content, and store them."""

import secrets
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import BinaryIO

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_AUDIO_BYTES = 25 * 1024 * 1024  # the transcription API's upload limit
MAX_PHOTO_BYTES = 10 * 1024 * 1024
MAX_PHOTOS = 6
MAX_PHOTO_PIXELS = 40_000_000  # refuse decompression bombs before decoding
PHOTO_LONG_EDGE = 2048  # enough detail to read a nameplate; keeps storage and AI costs down


class UploadError(Exception):
    """The upload is not acceptable; the message is safe to show to the user."""


@dataclass(frozen=True)
class Audio:
    data: bytes
    extension: str


def read_limited(file: BinaryIO, limit: int, too_big: str) -> bytes:
    data = file.read(limit + 1)
    if len(data) > limit:
        raise UploadError(too_big)
    return data


def check_audio(data: bytes) -> Audio:
    """Accept the formats the transcription API supports, identified by their magic bytes."""
    if not data:
        raise UploadError("Record a voice note or choose an audio file.")
    extension = _audio_extension(data[:12])
    if extension is None:
        raise UploadError(
            "The voice note must be an audio file (M4A, MP3, WAV, WebM, Ogg or FLAC)."
        )
    return Audio(data, extension)


def _audio_extension(head: bytes) -> str | None:
    if head[4:8] == b"ftyp":
        return ".m4a"
    if head.startswith(b"RIFF") and head[8:12] == b"WAVE":
        return ".wav"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return ".webm"
    if head.startswith(b"OggS"):
        return ".ogg"
    if head.startswith(b"fLaC"):
        return ".flac"
    if head.startswith(b"ID3") or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0):
        return ".mp3"
    return None


def normalise_photo(data: bytes) -> bytes:
    """Return the photo as an upright JPEG without metadata, at most PHOTO_LONG_EDGE wide.

    Re-encoding proves the file is a real image, applies the phone's rotation flag and drops
    EXIF data such as GPS coordinates before the photo is stored or sent anywhere.
    """
    try:
        with Image.open(BytesIO(data)) as image:
            if image.format not in {"JPEG", "PNG", "WEBP"}:
                raise UploadError("Photos must be JPEG, PNG or WebP images.")
            width, height = image.size
            if width * height > MAX_PHOTO_PIXELS:
                raise UploadError("A photo is too large. Use a photo under 40 megapixels.")
            upright = ImageOps.exif_transpose(image).convert("RGB")
    except UnidentifiedImageError, OSError, Image.DecompressionBombError:
        raise UploadError("A photo could not be read. Use a JPEG, PNG or WebP image.") from None
    upright.thumbnail((PHOTO_LONG_EDGE, PHOTO_LONG_EDGE))
    output = BytesIO()
    upright.save(output, "JPEG", quality=85, optimize=True)
    return output.getvalue()


def store(media_dir: Path, data: bytes, extension: str) -> str:
    """Write ``data`` under a random name and return that name."""
    name = secrets.token_hex(16) + extension
    (media_dir / name).write_bytes(data)
    return name
