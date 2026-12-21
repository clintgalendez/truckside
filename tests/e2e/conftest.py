"""A live stack for browser tests: the app, the worker and the FSM sandbox, each in a thread.

Each test gets a fresh stack and empty tables. Run with ``uv run pytest -m e2e`` after
``uv run playwright install chromium``.
"""

import socket
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import httpx2
import pytest
import uvicorn
from fastapi import FastAPI
from playwright.sync_api import Page
from sqlalchemy import Engine

from tests.conftest import FSM_API_TOKEN, OFFICE_PASSWORD
from truckside.app import create_app
from truckside.config import Settings
from truckside.db import make_session_factory
from truckside.demo import DemoProvider
from truckside.fsm import FieldServiceClient
from truckside.fsm_sandbox import create_sandbox
from truckside.worker import run


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "tests/e2e/" in item.nodeid:
            item.add_marker(pytest.mark.e2e)


class Server:
    """Serve an ASGI app with uvicorn on a free local port, in a background thread."""

    def __init__(self, app: FastAPI) -> None:
        self._socket = socket.socket()
        self._socket.bind(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self._socket.getsockname()[1]}"
        self._server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False))
        self._thread = threading.Thread(
            target=self._server.run, kwargs={"sockets": [self._socket]}, daemon=True
        )

    def __enter__(self) -> Server:
        self._thread.start()
        deadline = time.monotonic() + 10
        while not self._server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("server did not start")
            time.sleep(0.02)
        return self

    def __exit__(self, *_: object) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=10)
        self._socket.close()


@dataclass
class Stack:
    url: str
    fsm: httpx2.Client

    def fsm_work_order(self, external_id: str) -> dict[str, Any]:
        response = self.fsm.get(f"/work-orders/{external_id}")
        response.raise_for_status()
        result: dict[str, Any] = response.json()
        return result


@pytest.fixture
def stack(settings: Settings, engine: Engine, database: None) -> Iterator[Stack]:
    sandbox = create_sandbox(FSM_API_TOKEN, ["WO-10001", "WO-10002"])
    with Server(create_app(settings)) as web, Server(sandbox) as fsm_server:
        auth = {"Authorization": f"Bearer {FSM_API_TOKEN}"}
        fsm_http = httpx2.Client(base_url=fsm_server.url, headers=auth, timeout=5)
        stop = threading.Event()
        worker = threading.Thread(
            target=run,
            args=(
                make_session_factory(engine),
                DemoProvider(),
                FieldServiceClient(fsm_http),
                settings.media_dir,
                stop,
            ),
            daemon=True,
        )
        worker.start()
        try:
            yield Stack(url=web.url, fsm=fsm_http)
        finally:
            stop.set()
            worker.join(timeout=10)
            fsm_http.close()


def sign_in(page: Page, stack: Stack) -> None:
    page.goto(f"{stack.url}/office/sign-in")
    page.get_by_label("Username").fill("office")
    page.get_by_label("Password").fill(OFFICE_PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    page.get_by_role("heading", name="Closeouts").wait_for()
