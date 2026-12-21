"""Office sign-in: one shared account from the environment and a signed session cookie."""

import hashlib
import hmac
from typing import Annotated
from urllib.parse import quote, urlsplit

import structlog
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from truckside.config import Settings
from truckside.web import render

log = structlog.get_logger(__name__)
router = APIRouter(prefix="/office", include_in_schema=False)

SESSION_USER = "user"


class SignInRequired(Exception):
    def __init__(self, next_path: str) -> None:
        self.next_path = next_path


async def sign_in_redirect(request: Request, exc: Exception) -> Response:
    assert isinstance(exc, SignInRequired)  # noqa: S101  # registered for this type only
    return RedirectResponse(f"/office/sign-in?next={quote(exc.next_path)}", status_code=303)


def current_user(request: Request) -> str:
    """Dependency for office pages: the signed-in user, or a redirect to sign in."""
    user = request.session.get(SESSION_USER)
    if not isinstance(user, str):
        raise SignInRequired(request.url.path)
    return user


OfficeUser = Annotated[str, Depends(current_user)]


def same_origin(request: Request) -> None:
    """Refuse form posts from other sites, on top of the SameSite=Lax cookie."""
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.url.netloc:
        log.warning("cross_origin_post_refused", route=request.url.path)
        raise SignInRequired(request.url.path)


def _matches(given: str, expected: str) -> bool:
    # Hash first so the comparison takes the same time whatever the lengths.
    return hmac.compare_digest(
        hashlib.sha256(given.encode()).digest(), hashlib.sha256(expected.encode()).digest()
    )


def _safe_next(path: str | None) -> str:
    """Only redirect to paths on this site, never to another host."""
    if path and path.startswith("/") and not path.startswith("//") and "\\" not in path:
        return path
    return "/office/closeouts"


@router.get("/sign-in", response_class=HTMLResponse)
def sign_in_form(request: Request, next: str | None = None) -> HTMLResponse:
    return render(request, "office/sign_in.html", {"next": _safe_next(next), "errors": {}})


@router.post("/sign-in", dependencies=[Depends(same_origin)], response_model=None)
def sign_in(
    request: Request,
    username: Annotated[str, Form(max_length=200)] = "",
    password: Annotated[str, Form(max_length=200)] = "",
    next: Annotated[str, Form(max_length=2000)] = "",
) -> Response:
    settings: Settings = request.app.state.settings
    # Evaluate both, so a wrong username takes as long as a wrong password.
    valid_user = _matches(username, settings.office_username)
    valid_password = _matches(password, settings.office_password.get_secret_value())
    if not (valid_user and valid_password):
        log.info("sign_in_failed")
        errors = {"username": "Enter a correct username and password."}
        context = {"next": _safe_next(next), "errors": errors, "username": username}
        return render(request, "office/sign_in.html", context, status_code=401)
    request.session.clear()
    request.session[SESSION_USER] = settings.office_username
    log.info("signed_in", user=settings.office_username)
    return RedirectResponse(_safe_next(next), status_code=303)


@router.post("/sign-out", dependencies=[Depends(same_origin)])
def sign_out(request: Request) -> RedirectResponse:
    request.session.clear()
    return RedirectResponse("/office/sign-in", status_code=303)
