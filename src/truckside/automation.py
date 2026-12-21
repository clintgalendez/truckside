"""Signed outbound webhooks that let workflow tools (n8n, Make, Zapier) react to Truckside.

Events are sent by the worker after a closeout is written to the FSM. Delivery is at least
once: a retried sync sends the event again with the same ``id``, so receivers dedupe on it.
"""

from typing import Any

import httpx2
import structlog

from truckside.models import Closeout
from truckside.outbound import json_bytes, post_json
from truckside.review import FinalCloseout
from truckside.signatures import sign

log = structlog.get_logger(__name__)

SIGNATURE_HEADER = "Truckside-Signature"


def closeout_synced(closeout: Closeout, final: FinalCloseout) -> dict[str, Any]:
    """The ``closeout.synced`` event. Built from stored data only, so every retry is identical."""
    work_order = closeout.work_order
    return {
        "id": f"evt_closeout_{closeout.id}_synced",
        "type": "closeout.synced",
        "data": {
            "closeout_id": closeout.id,
            "work_order": work_order.external_id,
            "trade": work_order.trade,
            "customer": {"name": work_order.customer_name, "address": work_order.site_address},
            "technician": work_order.technician_name,
            "approved_by": closeout.approved_by,
            "approved_at": closeout.approved_at.isoformat() if closeout.approved_at else None,
            "closeout": final.model_dump(mode="json"),
        },
    }


class AutomationWebhook:
    def __init__(self, http: httpx2.Client, url: str, secret: str) -> None:
        self._http = http
        self._url = url
        self._secret = secret

    def send(self, event: dict[str, Any]) -> None:
        body = json_bytes(event)
        post_json(
            self._http,
            self._url,
            content=body,
            headers={SIGNATURE_HEADER: sign(self._secret, body)},
            # The URL can embed a secret path, so errors and logs name the hook instead.
            label="Automation webhook",
        )
        log.info("automation_event_sent", event_id=event["id"], event_type=event["type"])
