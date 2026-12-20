import io

import pytest
from PIL import Image

from tests.media import image, wav
from truckside.uploads import (
    MAX_PHOTO_PIXELS,
    PHOTO_LONG_EDGE,
    UploadError,
    check_audio,
    normalise_photo,
    read_limited,
)


@pytest.mark.parametrize(
    ("head", "extension"),
    [
        (b"\x00\x00\x00\x20ftypM4A \x00\x00", ".m4a"),
        (b"\x00\x00\x00\x1cftypisom\x00\x00", ".m4a"),
        (b"RIFF\x24\x00\x00\x00WAVEfmt ", ".wav"),
        (b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01\x42\xf7\x81", ".webm"),
        (b"OggS\x00\x02\x00\x00\x00\x00\x00\x00", ".ogg"),
        (b"fLaC\x00\x00\x00\x22\x10\x00\x10\x00", ".flac"),
        (b"ID3\x04\x00\x00\x00\x00\x00\x00\x00\x00", ".mp3"),
        (b"\xff\xfb\x90\x64\x00\x00\x00\x00\x00\x00\x00\x00", ".mp3"),
    ],
)
def test_audio_is_identified_by_content(head: bytes, extension: str) -> None:
    assert check_audio(head + b"\x00" * 100).extension == extension


def test_real_wav_is_accepted() -> None:
    assert check_audio(wav()).extension == ".wav"


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"Notes: replaced the capacitor",  # text renamed to .m4a
        b"%PDF-1.7\n",
        image(),  # a photo in the voice note field
    ],
)
def test_non_audio_is_rejected(data: bytes) -> None:
    with pytest.raises(UploadError):
        check_audio(data)


def test_read_limited_stops_after_the_limit() -> None:
    assert read_limited(io.BytesIO(b"x" * 10), 10, "too big") == b"x" * 10
    with pytest.raises(UploadError, match="too big"):
        read_limited(io.BytesIO(b"x" * 11), 10, "too big")


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_photos_are_re_encoded_as_jpeg(fmt: str) -> None:
    result = Image.open(io.BytesIO(normalise_photo(image(fmt))))
    assert result.format == "JPEG"
    assert result.size == (64, 48)


def test_photos_are_rotated_upright_and_stripped_of_metadata() -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # orientation: rotate 90 degrees clockwise to display
    exif[0x010F] = "Synthetic Camera Co"  # make
    result = Image.open(io.BytesIO(normalise_photo(image(size=(64, 48), exif=exif))))
    assert result.size == (48, 64)
    assert dict(result.getexif()) == {}


def test_large_photos_are_downscaled() -> None:
    result = Image.open(io.BytesIO(normalise_photo(image(size=(4000, 3000)))))
    assert max(result.size) == PHOTO_LONG_EDGE


@pytest.mark.parametrize(
    "data",
    [
        b"not an image",
        image("GIF"),
        image("BMP"),
        image()[:200],  # truncated
    ],
)
def test_invalid_photos_are_rejected(data: bytes) -> None:
    with pytest.raises(UploadError):
        normalise_photo(data)


def test_decompression_bombs_are_rejected_before_decoding() -> None:
    side = int(MAX_PHOTO_PIXELS**0.5) + 10
    with pytest.raises(UploadError, match="too large"):
        normalise_photo(image("PNG", size=(side, side)))
