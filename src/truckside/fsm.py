"""Client for the field service management (FSM) system's REST API.

Every write carries an ``Idempotency-Key`` derived from the closeout and the step, so a retried
sync never creates a second note or follow-up (ADR 10).
"""

from typing import Any

import httpx2
import structlog

from truckside.review import FinalCloseout

log = structlog.get_logger(__name__)

# 408 timeout, 409 a request with the same key is still in flight, 429 rate limited.
RETRYABLE_STATUSES = frozenset({408, 409, 429})


class TransientFsmError(Exception):
    """Worth retrying: the FSM was unreachable, slow, overloaded or erroring."""


class PermanentFsmError(Exception):
    """The FSM rejected the request; retrying the same request will not help."""


class FieldServiceClient:
    def __init__(self, http: httpx2.Client) -> None:
        # ``http`` carries the base URL, bearer token and timeouts (see ``make_fsm_client``).
        self._http = http

    def sync_closeout(self, closeout_id: int, work_order: str, final: FinalCloseout) -> None:
        """Write an approved closeout: a note, completion, and a follow-up request if needed."""
        base = f"/work-orders/{work_order}"
        key = f"truckside-closeout-{closeout_id}"
        self._post(
            f"{base}/notes",
            {"body": f"Closeout approved in Truckside.\n\n{final.work_performed}"},
            f"{key}-note",
        )
        self._post(
            f"{base}/complete",
            {
                "summary": final.customer_summary,
                "work_performed": final.work_performed,
                "parts": [p.model_dump() for p in final.parts_used],
                "equipment": final.equipment.model_dump(),
            },
            f"{key}-complete",
        )
        if final.follow_up.needed:
            self._post(
                f"{base}/follow-ups",
                {"reason": final.follow_up.reason, "urgency": final.follow_up.urgency},
                f"{key}-follow-up",
            )

    def _post(self, path: str, body: dict[str, Any], idempotency_key: str) -> None:
        try:
            response = self._http.post(
                path, json=body, headers={"Idempotency-Key": idempotency_key}
            )
        except httpx2.TransportError as exc:  # connection refused, DNS, timeouts
            raise TransientFsmError(f"POST {path}: {type(exc).__name__}") from exc
        if response.is_success:
            replayed = response.headers.get("Idempotent-Replayed") == "true"
            log.info("fsm_write", path=path, status=response.status_code, replayed=replayed)
            return
        detail = f"POST {path}: HTTP {response.status_code}: {response.text[:200]}"
        if response.status_code >= 500 or response.status_code in RETRYABLE_STATUSES:
            raise TransientFsmError(detail)
        raise PermanentFsmError(detail)


def make_fsm_client(base_url: str, token: str, timeout: float) -> FieldServiceClient:
    return FieldServiceClient(
        httpx2.Client(
            base_url=base_url,
            headers={"Authorization": f"Bearer {token}"},
            timeout=timeout,
        )
    )
