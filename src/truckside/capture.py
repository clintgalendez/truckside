"""The technician's capture page: a voice note and photos for one work order.

The technician is not signed in. The link itself is the credential: it carries an HMAC of the
work order id, so it cannot be guessed for other work orders (ADR 5).
"""

import base64
import hashlib
import hmac
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.datastructures import FormData, UploadFile

from truckside.config import Settings
from truckside.db import DbSession
from truckside.models import Closeout, Photo, WorkOrder
from truckside.uploads import (
    MAX_AUDIO_BYTES,
    MAX_PHOTO_BYTES,
    MAX_PHOTOS,
    UploadError,
    check_audio,
    normalise_photo,
    read_limited,
    store,
)
from truckside.web import render

log = structlog.get_logger(__name__)
router = APIRouter(prefix="/capture", include_in_schema=False)

# Room for multipart overhead on top of the largest valid submission.
MAX_SUBMISSION_BYTES = MAX_AUDIO_BYTES + MAX_PHOTOS * MAX_PHOTO_BYTES + 1024 * 1024


def capture_token(secret: str, work_order_id: int) -> str:
    message = f"capture:{work_order_id}".encode()
    digest = hmac.new(secret.encode(), message, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def capture_path(settings: Settings, work_order_id: int) -> str:
    token = capture_token(settings.capture_link_secret.get_secret_value(), work_order_id)
    return f"/capture/{work_order_id}/{token}"


def _authorised_work_order(
    request: Request, session: DbSession, work_order_id: int, token: str
) -> WorkOrder:
    settings: Settings = request.app.state.settings
    expected = capture_token(settings.capture_link_secret.get_secret_value(), work_order_id)
    work_order = session.get(WorkOrder, work_order_id)
    # The same 404 for a wrong token and a missing work order, so links cannot be probed.
    # Compare bytes: compare_digest raises TypeError for non-ASCII str, which would be a 500.
    if not hmac.compare_digest(token.encode(), expected.encode()) or work_order is None:
        raise HTTPException(status_code=404)
    return work_order


AuthorisedWorkOrder = Annotated[WorkOrder, Depends(_authorised_work_order)]


async def _form(request: Request) -> AsyncIterator[FormData]:
    # A few extra files are allowed so too many photos gets a friendly message, not a 400.
    form = await request.form(max_files=MAX_PHOTOS + 4, max_fields=10)
    try:
        yield form
    finally:
        await form.close()  # deletes the spooled temporary files


def _existing(session: Session, work_order: WorkOrder) -> Closeout | None:
    return session.scalar(select(Closeout).where(Closeout.work_order_id == work_order.id))


def _page(
    request: Request,
    work_order: WorkOrder,
    closeout: Closeout | None,
    errors: dict[str, str] | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    context = {
        "work_order": work_order,
        "closeout": closeout,
        "errors": errors or {},
        "max_photos": MAX_PHOTOS,
    }
    return render(request, "capture.html", context, status_code)


@router.get("/{work_order_id}/{token}", response_class=HTMLResponse)
def capture_form(
    request: Request, session: DbSession, work_order: AuthorisedWorkOrder
) -> HTMLResponse:
    return _page(request, work_order, _existing(session, work_order))


@router.post("/{work_order_id}/{token}", max_body_size=MAX_SUBMISSION_BYTES)
def submit_capture(
    request: Request,
    session: DbSession,
    work_order: AuthorisedWorkOrder,
    form: Annotated[FormData, Depends(_form)],
) -> Response:
    if (closeout := _existing(session, work_order)) is not None:
        return _page(request, work_order, closeout, status_code=409)

    errors: dict[str, str] = {}
    audio = None
    voice_note = form.get("voice_note")
    try:
        if not isinstance(voice_note, UploadFile):
            raise UploadError("Record a voice note or choose an audio file.")
        audio = check_audio(
            read_limited(voice_note.file, MAX_AUDIO_BYTES, "The voice note must be 25 MB or less.")
        )
    except UploadError as exc:
        errors["voice_note"] = str(exc)

    # An empty file input still submits one part, with no file name.
    uploads = [f for f in form.getlist("photos") if isinstance(f, UploadFile) and f.filename]
    photos: list[bytes] = []
    try:
        if len(uploads) > MAX_PHOTOS:
            raise UploadError(f"Add at most {MAX_PHOTOS} photos.")
        for upload in uploads:
            data = read_limited(upload.file, MAX_PHOTO_BYTES, "Each photo must be 10 MB or less.")
            photos.append(normalise_photo(data))
    except UploadError as exc:
        errors["photos"] = str(exc)

    if errors or audio is None:
        log.info("capture_rejected", work_order=work_order.external_id, fields=sorted(errors))
        return _page(request, work_order, None, errors, status_code=422)

    settings: Settings = request.app.state.settings
    written = [store(settings.media_dir, audio.data, audio.extension)]
    written += [store(settings.media_dir, photo, ".jpg") for photo in photos]
    session.add(
        Closeout(
            work_order_id=work_order.id,
            audio_file=written[0],
            photos=[Photo(position=i, file=name) for i, name in enumerate(written[1:])],
        )
    )
    try:
        session.commit()
    except IntegrityError:
        # A second submission won the race; keep its files and discard ours.
        session.rollback()
        _remove(settings.media_dir, written)
        return _page(request, work_order, _existing(session, work_order), status_code=409)
    except Exception:
        _remove(settings.media_dir, written)
        raise

    log.info("closeout_submitted", work_order=work_order.external_id, photos=len(photos))
    return RedirectResponse(request.url.path, status_code=303)


def _remove(media_dir: Path, names: list[str]) -> None:
    for name in names:
        (media_dir / name).unlink(missing_ok=True)
