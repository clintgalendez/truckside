import hashlib
import hmac

import pytest

from truckside.signatures import SignatureError, sign, verify

SECRET = "s" * 32
BODY = b'{"hello": "world"}'


def test_signature_matches_the_documented_algorithm() -> None:
    # Independent of the module: HMAC-SHA256 over "<timestamp>.<body>", hex encoded.
    expected = hmac.new(SECRET.encode(), b"1700000000." + BODY, hashlib.sha256).hexdigest()
    assert sign(SECRET, BODY, timestamp=1_700_000_000) == f"t=1700000000,v1={expected}"


def test_accepts_a_fresh_valid_signature() -> None:
    verify(SECRET, sign(SECRET, BODY, timestamp=1000), BODY, now=1000 + 299)


def test_accepts_any_matching_v1_so_senders_can_rotate_secrets() -> None:
    header = sign(SECRET, BODY, timestamp=1000)
    old = sign("o" * 32, BODY, timestamp=1000).split(",")[1]
    verify(SECRET, f"t=1000,{old},{header.split(',')[1]}", BODY, now=1000)


@pytest.mark.parametrize(
    ("header", "body", "now", "reason"),
    [
        (None, BODY, 1000, "missing signature"),
        ("", BODY, 1000, "missing signature"),
        ("v1=abc", BODY, 1000, "malformed signature"),
        ("t=soon,v1=abc", BODY, 1000, "malformed signature"),
        (sign(SECRET, BODY, timestamp=1000), BODY, 1000 + 301, "timestamp outside tolerance"),
        (sign(SECRET, BODY, timestamp=1000), BODY, 1000 - 301, "timestamp outside tolerance"),
        (sign(SECRET, BODY, timestamp=1000), BODY + b" ", 1000, "signature mismatch"),
        (sign("x" * 32, BODY, timestamp=1000), BODY, 1000, "signature mismatch"),
        ("t=1000", BODY, 1000, "signature mismatch"),
    ],
)
def test_rejects(header: str | None, body: bytes, now: int, reason: str) -> None:
    with pytest.raises(SignatureError, match=reason):
        verify(SECRET, header, body, now=now)
