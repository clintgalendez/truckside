"""Office pages: work orders, the review queue, and editing and approving closeouts."""

import re
from collections.abc import AsyncIterator
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from sqlalchemy import func, select, update
from sqlalchemy.orm import selectinload
from starlette.datastructures import FormData

from truckside.auth import OfficeUser, same_origin
from truckside.capture import capture_path
from truckside.config import Settings
from truckside.db import DbSession
from truckside.models import Closeout, CloseoutStatus, WorkOrder
from truckside.review import MAX_PARTS, URGENCIES, form_values, parse_review
from truckside.web import render

log = structlog.get_logger(__name__)
router = APIRouter(include_in_schema=False)

S = CloseoutStatus
# Queue tabs: URL value, label, statuses shown.
VIEWS = {
    "needs_review": ("Needs review", (S.NEEDS_REVIEW,)),
    "in_progress": ("Processing", (S.QUEUED, S.PROCESSING)),
    "approved": ("Approved", (S.APPROVED, S.SYNCING)),
    "synced": ("Synced", (S.SYNCED,)),
    "failed": ("Failed", (S.FAILED,)),
}
MEDIA_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}\.(jpg|m4a|mp3|wav|webm|ogg|flac)")
MEDIA_TYPES = {
    "jpg": "image/jpeg",
    "m4a": "audio/mp4",
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "webm": "audio/webm",
    "ogg": "audio/ogg",
    "flac": "audio/flac",
}
BLANK_PART_ROWS = 2


def _page(
    request: Request, template: str, context: dict[str, Any], status_code: int = 200
) -> HTMLResponse:
    """Render an office page, with any one-off message saved before a redirect."""
    context = {"flash": request.session.pop("flash", None), **context}
    return render(request, template, context, status_code)


@router.get("/")
def home() -> RedirectResponse:
    return RedirectResponse("/office/closeouts", status_code=303)


@router.get("/office/work-orders", response_class=HTMLResponse)
def work_orders(request: Request, session: DbSession, user: OfficeUser) -> HTMLResponse:
    settings: Settings = request.app.state.settings
    rows = session.execute(
        select(WorkOrder, Closeout.status)
        .outerjoin(Closeout, Closeout.work_order_id == WorkOrder.id)
        .order_by(WorkOrder.scheduled_start.desc(), WorkOrder.id.desc())
    ).all()
    base = str(request.base_url).rstrip("/")
    items = [
        (work_order, status, base + capture_path(settings, work_order.id))
        for work_order, status in rows
    ]
    return _page(request, "office/work_orders.html", {"user": user, "items": items})


@router.get("/office/closeouts", response_class=HTMLResponse)
def closeouts(
    request: Request, session: DbSession, user: OfficeUser, view: str = "needs_review"
) -> HTMLResponse:
    if view not in VIEWS:
        raise HTTPException(status_code=404)
    counts = dict(
        session.execute(select(Closeout.status, func.count()).group_by(Closeout.status)).all()
    )
    tabs = [
        (key, label, sum(counts.get(status, 0) for status in statuses))
        for key, (label, statuses) in VIEWS.items()
    ]
    items = session.scalars(
        select(Closeout)
        .where(Closeout.status.in_(VIEWS[view][1]))
        .options(selectinload(Closeout.work_order))
        .order_by(Closeout.submitted_at)
    ).all()
    context = {"user": user, "tabs": tabs, "view": view, "items": items}
    return _page(request, "office/closeouts.html", context)


def _closeout(session: DbSession, closeout_id: int) -> Closeout:
    closeout = session.scalars(
        select(Closeout)
        .where(Closeout.id == closeout_id)
        .options(selectinload(Closeout.work_order), selectinload(Closeout.photos))
    ).one_or_none()
    if closeout is None:
        raise HTTPException(status_code=404)
    return closeout


def _detail(
    request: Request,
    closeout: Closeout,
    user: str,
    values: dict[str, Any] | None = None,
    errors: dict[str, str] | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    source = closeout.final or closeout.draft
    values = values or (form_values(source) if source else None)
    if values is not None:
        blank_rows = min(BLANK_PART_ROWS, MAX_PARTS - len(values["parts"]))
        values = {**values, "parts": [*values["parts"], *[("", "")] * max(blank_rows, 0)]}
    context = {
        "user": user,
        "closeout": closeout,
        "work_order": closeout.work_order,
        "values": values,
        "errors": errors or {},
        "review_notes": (closeout.draft or {}).get("review_notes", []),
        "urgencies": URGENCIES,
    }
    return _page(request, "office/closeout.html", context, status_code)


@router.get("/office/closeouts/{closeout_id}", response_class=HTMLResponse)
def closeout_detail(
    request: Request, session: DbSession, user: OfficeUser, closeout_id: int
) -> HTMLResponse:
    return _detail(request, _closeout(session, closeout_id), user)


async def _form(request: Request) -> AsyncIterator[FormData]:
    form = await request.form(max_files=0, max_fields=100)
    try:
        yield form
    finally:
        await form.close()


@router.post(
    "/office/closeouts/{closeout_id}",
    dependencies=[Depends(same_origin)],
    max_body_size=256 * 1024,
)
def approve(
    request: Request,
    session: DbSession,
    user: OfficeUser,
    closeout_id: int,
    form: Annotated[FormData, Depends(_form)],
) -> Response:
    closeout = _closeout(session, closeout_id)
    values, final, errors = parse_review(form)
    if final is None:
        return _detail(request, closeout, user, values, errors, status_code=422)

    approved = session.execute(
        update(Closeout)
        .where(Closeout.id == closeout_id, Closeout.status == S.NEEDS_REVIEW)
        .values(
            status=S.APPROVED,
            final=final.model_dump(mode="json"),
            approved_by=user,
            approved_at=func.now(),
            attempts=0,
            next_attempt_at=func.now(),
            last_error=None,
            updated_at=func.now(),
        )
        .returning(Closeout.id)
    ).one_or_none()
    session.commit()
    if approved:
        log.info("closeout_approved", closeout=closeout_id, user=user)
        number = closeout.work_order.external_id
        request.session["flash"] = f"Approved {number}. It will sync shortly."
        return RedirectResponse("/office/closeouts", status_code=303)
    # Someone else approved it, or it changed state, while this form was open.
    request.session["flash"] = "This closeout is no longer waiting for review. Nothing was changed."
    return RedirectResponse(f"/office/closeouts/{closeout_id}", status_code=303)


@router.post("/office/closeouts/{closeout_id}/retry", dependencies=[Depends(same_origin)])
def retry(
    request: Request, session: DbSession, user: OfficeUser, closeout_id: int
) -> RedirectResponse:
    closeout = _closeout(session, closeout_id)
    # Failed after approval means the sync failed; before that, the AI processing did.
    target = S.APPROVED if closeout.final is not None else S.QUEUED
    retried = session.execute(
        update(Closeout)
        .where(Closeout.id == closeout_id, Closeout.status == S.FAILED)
        .values(
            status=target,
            attempts=0,
            next_attempt_at=func.now(),
            last_error=None,
            updated_at=func.now(),
        )
        .returning(Closeout.id)
    ).one_or_none()
    session.commit()
    if retried:
        log.info("closeout_retried", closeout=closeout_id, user=user, status=target)
        request.session["flash"] = "Queued again."
    return RedirectResponse(f"/office/closeouts/{closeout_id}", status_code=303)


@router.get("/office/media/{name}")
def media(request: Request, user: OfficeUser, name: str) -> FileResponse:
    settings: Settings = request.app.state.settings
    match = MEDIA_NAME.fullmatch(name)
    path = settings.media_dir / name
    if match is None or not path.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(path, media_type=MEDIA_TYPES[match.group(1)])
