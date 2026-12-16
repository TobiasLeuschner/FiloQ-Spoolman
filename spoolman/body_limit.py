"""An upper bound for request bodies.

FastAPI reads a JSON body completely before the permission gate of a route runs, so without a
bound anyone who can reach the server could make it hold an arbitrarily large body in memory,
signed in or not. The largest legitimate body is a CSV import (10 MB, base64-encoded in JSON);
the limit leaves ample room for that. Backup uploads stream to disk with their own limit
(SPOOLMAN_BACKUP_UPLOAD_LIMIT_MB) and are exempt.
"""

import json
from typing import Final

from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_BODY: Final = 32 * 1024 * 1024
EXEMPT_SUFFIXES: Final = ("/backups/upload",)


class BodyTooLargeError(Exception):
    """The body grew past the limit while it was being read."""


class BodyLimitMiddleware:
    """Answer 413 to a request whose body is larger than the limit."""

    def __init__(self, app: ASGIApp, limit: int = MAX_BODY) -> None:
        """Wrap an ASGI app."""
        self.app = app
        self.limit = limit

    async def _refuse(self, send: Send) -> None:
        body = json.dumps({"message": f"The request body is larger than {self.limit // (1024 * 1024)} MB."})
        await send(
            {"type": "http.response.start", "status": 413, "headers": [(b"content-type", b"application/json")]},
        )
        await send({"type": "http.response.body", "body": body.encode()})

    def _declared_too_large(self, scope: Scope) -> bool:
        for name, value in scope.get("headers", []):
            if name == b"content-length" and value.isdigit() and int(value) > self.limit:
                return True
        return False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Check the declared length, then count what actually arrives."""
        if scope["type"] != "http" or scope.get("path", "").endswith(EXEMPT_SUFFIXES):
            await self.app(scope, receive, send)
            return
        if self._declared_too_large(scope):
            await self._refuse(send)
            return

        received = 0
        started = False

        async def counting_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.limit:
                    raise BodyTooLargeError
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counting_receive, tracking_send)
        except BodyTooLargeError:
            if not started:
                await self._refuse(send)
