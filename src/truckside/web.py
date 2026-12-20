"""Shared pieces for server-rendered pages."""

from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from truckside.config import Settings

PACKAGE_DIR = Path(__file__).parent

STATUS_LABELS = {
    "queued": "Waiting for processing",
    "processing": "Processing",
    "needs_review": "Ready for review",
    "approved": "Approved, waiting to sync",
    "syncing": "Syncing",
    "synced": "Synced",
    "failed": "Failed",
}


def make_templates(settings: Settings) -> Jinja2Templates:
    templates = Jinja2Templates(directory=PACKAGE_DIR / "templates")
    zone = ZoneInfo(settings.timezone)

    def local_time(value: datetime) -> str:
        return value.astimezone(zone).strftime("%a %-d %b %Y, %-I:%M %p")

    templates.env.filters["local_time"] = local_time
    templates.env.filters["status_label"] = lambda status: STATUS_LABELS.get(str(status), status)
    return templates


def render(
    request: Request, template: str, context: dict[str, Any], status_code: int = 200
) -> HTMLResponse:
    templates: Jinja2Templates = request.app.state.templates
    return templates.TemplateResponse(request, template, context, status_code=status_code)
