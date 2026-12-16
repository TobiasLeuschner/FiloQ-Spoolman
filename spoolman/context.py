"""Who is making a change, and where it comes from.

The spool history (see spoolman.database.spool_event) records for every change who made it
and from where: a person in the web client, the FiloQ app, Moonraker, a scale, a stocktake, an
import. Threading that through every database function would change dozens of signatures that
third parties' plugins never see but our own call sites do, so it travels in a context variable
instead, set once per request.

Two places fill it in:

* :class:`ChangeContextMiddleware` creates the context for each HTTP request and reads the
  optional headers a client may send (``X-Spoolman-Source``, ``X-Spoolman-Printer``,
  ``X-Spoolman-Job``, ``X-Request-Id``) and the user agent.
* The permission gate (``spoolman.auth.dependencies.require_level``) attaches the principal
  once it is known.

Nothing here is required of a client: without the headers the source is derived from the
credential and the user agent, so Moonraker, OctoPrint and every other existing integration is
attributed without changing anything on their side.

Internal operations override parts of the context for their duration with :func:`change_scope`,
for example a stocktake applying its corrections, or an import.
"""

import contextlib
import contextvars
import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from typing import Final

from starlette.types import ASGIApp, Receive, Scope, Send

from spoolman.auth.principal import Principal, PrincipalKind

SOURCE_HEADER: Final = "x-spoolman-source"
PRINTER_HEADER: Final = "x-spoolman-printer"
JOB_HEADER: Final = "x-spoolman-job"
REASON_HEADER: Final = "x-spoolman-reason"
COMMENT_HEADER: Final = "x-spoolman-comment"
REQUEST_ID_HEADER: Final = "x-request-id"
USER_AGENT_HEADER: Final = "user-agent"

# Sources. Free strings rather than an enum on purpose: a client may name itself, and a new
# integration should not need a server release to be told apart. These are the ones the server
# assigns itself.
SOURCE_WEB: Final = "web"
SOURCE_API: Final = "api"
SOURCE_APP: Final = "filoq-app"
SOURCE_MOONRAKER: Final = "moonraker"
SOURCE_OCTOPRINT: Final = "octoprint"
SOURCE_HOME_ASSISTANT: Final = "home-assistant"
SOURCE_SCALE: Final = "scale"
SOURCE_STOCKTAKE: Final = "stocktake"
SOURCE_IMPORT: Final = "import"
SOURCE_BULK: Final = "bulk"
SOURCE_RESTORE: Final = "restore"
SOURCE_SYSTEM: Final = "system"

# Recognised user agents, lowercase substring to source. Order matters: the first match wins.
_USER_AGENTS: Final = (
    ("moonraker", SOURCE_MOONRAKER),
    ("octoprint", SOURCE_OCTOPRINT),
    ("filoq", SOURCE_APP),
    ("home assistant", SOURCE_HOME_ASSISTANT),
    ("homeassistant", SOURCE_HOME_ASSISTANT),
    ("spoolmanscale", SOURCE_SCALE),
)

_SAFE = re.compile(r"[^a-z0-9._-]+")
MAX_SOURCE: Final = 32
MAX_LABEL: Final = 64
MAX_JOB: Final = 128
MAX_CLIENT: Final = 128
MAX_COMMENT: Final = 1024
# Categories a client may give a weight change with X-Spoolman-Reason. Kept in step with
# spoolman.database.spool_event.WEIGHT_CATEGORIES, which this module cannot import.
REASONS: Final = ("consumption", "correction", "refill", "stocktake")


def clean_source(value: str | None) -> str | None:
    """Normalise a client-supplied source name: lowercase, safe characters only, bounded."""
    if not value:
        return None
    cleaned = _SAFE.sub("-", value.strip().lower()).strip("-")
    return cleaned[:MAX_SOURCE] or None


def clean_label(value: str | None, limit: int = MAX_LABEL) -> str | None:
    """Trim free text from a header to something safe to store and show."""
    if value is None:
        return None
    # Control characters have no business in a printer name and would garble a CSV export.
    cleaned = "".join(ch for ch in value if ch.isprintable()).strip()
    return cleaned[:limit] or None


def _reason(value: str | None) -> str | None:
    reason = (value or "").strip().lower()
    return reason if reason in REASONS else None


@dataclass
class ChangeContext:
    """The origin of the changes made while handling one request or one internal operation."""

    principal: Principal | None = None
    source: str | None = None
    """Explicitly given source (header or internal operation). See :meth:`effective_source`."""
    default_source: str | None = None
    """Source to use when none was given and the credential says nothing more specific."""
    user_agent: str | None = None
    printer: str | None = None
    job: str | None = None
    request_id: str | None = None
    comment: str | None = None
    batch_id: str | None = None
    category: str | None = None
    """Forces the history category of weight changes, e.g. ``stocktake`` for corrections."""
    extra: dict[str, str] = field(default_factory=dict)

    def effective_source(self) -> str:
        """Work out where the change comes from.

        An explicit source wins. Otherwise a recognised user agent, then the credential: a
        signed-in browser session is the web client, an API key a machine.
        """
        if self.source:
            return self.source
        agent = (self.user_agent or "").lower()
        for needle, source in _USER_AGENTS:
            if needle in agent:
                return source
        if agent.startswith("dart/"):
            # Flutter's HTTP client, which is what the FiloQ app sends unless it names itself.
            return SOURCE_APP
        if self.default_source:
            return self.default_source
        if self.principal is not None and self.principal.kind is PrincipalKind.USER:
            return SOURCE_WEB
        return SOURCE_API

    def actor_kind(self) -> str:
        """How the actor was authenticated."""
        if self.principal is None:
            return str(PrincipalKind.ANONYMOUS)
        return str(self.principal.kind)

    def actor_name(self) -> str | None:
        """Return a readable name for the actor: the user name, or the API key's name."""
        if self.principal is None:
            return None
        if self.principal.kind is PrincipalKind.APIKEY and self.principal.api_key_name:
            return self.principal.api_key_name
        return self.principal.username


_current: contextvars.ContextVar[ChangeContext | None] = contextvars.ContextVar("spoolman_change_context", default=None)


def current() -> ChangeContext:
    """Return the context of the running request or operation, or an empty system one."""
    ctx = _current.get()
    if ctx is None:
        return ChangeContext(source=SOURCE_SYSTEM)
    return ctx


def attach_principal(principal: Principal) -> None:
    """Record the principal of the running request. Called by the permission gate."""
    ctx = _current.get()
    if ctx is None:
        return
    ctx.principal = principal


@contextlib.contextmanager
def change_scope(**overrides: str | None) -> Iterator[ChangeContext]:
    """Override parts of the current context for the duration of a block.

    The principal and request details carry over, so an import run by a user is still
    attributed to that user.
    """
    base = _current.get() or ChangeContext()
    ctx = replace(base, extra=dict(base.extra), **{k: v for k, v in overrides.items() if v is not None})
    token = _current.set(ctx)
    try:
        yield ctx
    finally:
        _current.reset(token)


def new_batch_id() -> str:
    """Return a new id grouping the events of one import or bulk operation."""
    return uuid.uuid4().hex


class ChangeContextMiddleware:
    """Create a change context for every HTTP request. Pure ASGI, so streaming is unaffected."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap an ASGI app."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Run the request inside its own change context."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        ctx = ChangeContext(
            source=clean_source(headers.get(SOURCE_HEADER)),
            user_agent=clean_label(headers.get(USER_AGENT_HEADER), MAX_CLIENT),
            printer=clean_label(headers.get(PRINTER_HEADER)),
            job=clean_label(headers.get(JOB_HEADER), MAX_JOB),
            request_id=clean_label(headers.get(REQUEST_ID_HEADER)),
            comment=clean_label(headers.get(COMMENT_HEADER), MAX_COMMENT),
            category=_reason(headers.get(REASON_HEADER)),
        )
        token = _current.set(ctx)
        try:
            await self.app(scope, receive, send)
        finally:
            _current.reset(token)
