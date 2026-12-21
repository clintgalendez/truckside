"""Outbound HTTP calls made while syncing, and how their failures are classified."""

import json
from typing import Any

import httpx2

# 408 timeout, 409 a request with the same key is still in flight, 429 rate limited.
RETRYABLE_STATUSES = frozenset({408, 409, 429})


class TransientSyncError(Exception):
    """Worth retrying: the other system was unreachable, slow, overloaded or erroring."""


class PermanentSyncError(Exception):
    """The other system rejected the request; retrying the same request will not help."""


def post_json(
    http: httpx2.Client,
    url: str,
    *,
    content: bytes,
    headers: dict[str, str],
    label: str | None = None,
) -> httpx2.Response:
    """POST a JSON body and return the response, or raise a classified error.

    Error messages start with ``label`` (default ``POST <url>``) and are shown to the office.
    """
    label = label or f"POST {url}"
    try:
        response = http.post(
            url, content=content, headers={"Content-Type": "application/json", **headers}
        )
    except httpx2.TransportError as exc:  # connection refused, DNS, timeouts
        raise TransientSyncError(f"{label}: {type(exc).__name__}") from exc
    if response.is_success:
        return response
    detail = f"{label}: HTTP {response.status_code}: {response.text[:200]}"
    if response.status_code >= 500 or response.status_code in RETRYABLE_STATUSES:
        raise TransientSyncError(detail)
    raise PermanentSyncError(detail)


def json_bytes(body: dict[str, Any]) -> bytes:
    return json.dumps(body, separators=(",", ":")).encode()
