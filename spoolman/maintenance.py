"""Maintenance mode: the API answers 503 while a restore replaces the data.

Only the restore itself, /info and /health stay available, so clients can see what is going on
and wait. Background jobs (notifications, scheduled backups) skip their runs meanwhile.
"""

import asyncio
import json
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Final

from starlette.types import ASGIApp, Receive, Scope, Send

ALLOWED_SUFFIXES: Final = ("/info", "/health", "/backups/status")
RETRY_AFTER: Final = "30"

_reason: str | None = None
_in_flight = 0


def active() -> str | None:
    """Return why the server is in maintenance mode, or None."""
    return _reason


@contextmanager
def enter(reason: str) -> Iterator[None]:
    """Hold maintenance mode for the duration of a block."""
    global _reason  # noqa: PLW0603
    if _reason is not None:
        raise RuntimeError(f"Maintenance is already in progress: {_reason}")
    _reason = reason
    try:
        yield
    finally:
        _reason = None


async def wait_for_requests(own: int = 1, timeout: float = 10.0) -> bool:
    """Wait until only `own` requests are running (the caller's). False on timeout."""
    deadline = time.monotonic() + timeout
    while _in_flight > own:
        if time.monotonic() > deadline:
            return False
        await asyncio.sleep(0.05)
    return True


class MaintenanceMiddleware:
    """Refuse requests during maintenance, and count the ones running. Pure ASGI."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap an ASGI app."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Answer 503, close websockets, or pass the request on."""
        global _in_flight  # noqa: PLW0603
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if _reason is not None and not path.endswith(ALLOWED_SUFFIXES):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1013})
                return
            body = json.dumps({"message": "The server is restoring a backup. Try again shortly.", "maintenance": True})
            await send(
                {
                    "type": "http.response.start",
                    "status": 503,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"retry-after", RETRY_AFTER.encode()),
                    ],
                },
            )
            await send({"type": "http.response.body", "body": body.encode()})
            return
        if scope["type"] == "websocket":
            await self.app(scope, receive, send)
            return
        _in_flight += 1
        try:
            await self.app(scope, receive, send)
        finally:
            _in_flight -= 1
