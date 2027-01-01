"""Permission gates for API routes.

HTTP routes are gated by adding ``dependencies=[Depends(require_level(Level.X))]`` to
the route decorator. Websocket routes cannot use that mechanism -- see
:func:`ws_authenticated` for why -- and are gated with a decorator instead.

Both mechanisms tag the callable they produce with :data:`AUTH_LEVEL_ATTR`, which is
what :mod:`spoolman.auth.coverage` reads to prove at import time that no route was left
ungated.
"""

import contextvars
import functools
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Final, ParamSpec, TypeVar

from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request
from starlette.responses import Response
from starlette.websockets import WebSocket

from spoolman import context as change_context
from spoolman import env, security
from spoolman.auth import apikey, cookies
from spoolman.auth.levels import Level, parse_level
from spoolman.auth.principal import ANONYMOUS_READER, UNRESTRICTED, Principal, PrincipalKind
from spoolman.database import auth_api_key as auth_api_key_db
from spoolman.database import auth_session as auth_session_db
from spoolman.database import auth_user as auth_user_db
from spoolman.database import models
from spoolman.database.database import get_db_session
from spoolman.exceptions import AuthenticationRequiredError, ItemNotFoundError, PermissionDeniedError
from spoolman.settings import parse_setting

logger = logging.getLogger(__name__)

AUTH_LEVEL_ATTR: Final = "__spoolman_auth_level__"

# Websocket close codes. The codebase's convention is 4000 plus the HTTP status it
# stands in for, following the existing 4040 in spoolman/api/v1/setting.py.
WS_UNAUTHENTICATED: Final = 4401
WS_FORBIDDEN: Final = 4403

# Set while a handshake is being answered with the basic challenge; see RefusedHandshakeLogFilter.
_handshake_refused_on_purpose: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "handshake_refused_on_purpose",
    default=False,
)

# What uvicorn logs when an ASGI app returns from a websocket scope without accepting it.
UVICORN_UNFINISHED_HANDSHAKE: Final = "ASGI callable returned without completing handshake."


class RefusedHandshakeLogFilter(logging.Filter):
    """Drop uvicorn's error line for a handshake that was answered with the basic challenge.

    uvicorn's websockets-sansio protocol only marks a handshake complete when it was
    accepted. A handshake answered on purpose with an HTTP response through
    ``send_denial_response`` stays "incomplete" to it, so it logs an ERROR once the
    handler returns, although the 401 already reached the client and nothing else is
    sent. Every Fluidd reload with sign-in on would leave such a line behind.

    The line is dropped only for a handshake ws_authenticated refused this way, which it
    marks in a context variable. uvicorn logs it from the task that ran the app, so the
    mark is still visible. Every other occurrence still reaches the log: it means a
    handler returned without answering, and that is a bug worth seeing.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        """Determine whether the record is logged."""
        return not (record.getMessage() == UVICORN_UNFINISHED_HANDSHAKE and _handshake_refused_on_purpose.get())


# Installed here, next to the gate that sets the mark, so the two cannot drift apart: whatever
# serves a gated websocket has imported this module.
logging.getLogger("uvicorn.error").addFilter(RefusedHandshakeLogFilter())


# What a websocket handshake from a listed foreign origin is asked for; see ws_authenticated.
BASIC_CHALLENGE: Final = 'Basic realm="Spoolman", charset="UTF-8"'

# Where a resolved principal is cached, so several gates on one request cost one lookup.
REQUEST_STATE_ATTR: Final = "spoolman_principal"

P = ParamSpec("P")
R = TypeVar("R")


ANONYMOUS_READ_SETTING: Final = "auth_anonymous_read"


@asynccontextmanager
async def _db_session() -> AsyncIterator[AsyncSession]:
    """Open a database session outside FastAPI's dependency system.

    ``get_db_session`` is an async generator. Driving it with ``async for`` and then
    breaking or returning leaves it suspended at its yield, so the ``finally`` that
    closes the session never runs on the event loop -- the garbage collector reaches it
    later and SQLAlchemy raises out of a context where it cannot await. Closing the
    generator explicitly keeps that deterministic.

    Note this skips the generator's own trailing commit, which is deliberate: callers
    here commit explicitly where they mean to write.

    Yields:
        AsyncSession: The database session.

    """
    generator = get_db_session()
    session = await anext(generator)
    try:
        yield session
    finally:
        await generator.aclose()


async def anonymous_read_enabled() -> bool:
    """Check the setting that grants unauthenticated read access.

    Fails closed. Any problem reaching the setting -- the database being unavailable,
    the row holding something that is not a boolean -- denies access rather than
    granting it, because the failure mode of guessing wrong here is serving the whole
    database to anonymous callers.
    """
    # Imported lazily: spoolman.database.setting pulls in the websocket manager, and at
    # module scope that would drag it into every import of this package, including the
    # command line tool.
    from spoolman.database import setting as setting_db  # noqa: PLC0415

    definition = parse_setting(ANONYMOUS_READ_SETTING)
    try:
        async with _db_session() as db:
            try:
                row = await setting_db.get(db, definition)
            except ItemNotFoundError:
                # Never set, so it holds its default of false.
                return False
            return json.loads(row.value) is True
    except Exception:
        logger.exception("Failed to read the %s setting, denying anonymous access.", ANONYMOUS_READ_SETTING)
        return False


def _principal_for_user(user: models.AuthUser, session_id: int) -> Principal:
    """Build a principal from a user row and the session that authenticated it."""
    return Principal(
        kind=PrincipalKind.USER,
        level=parse_level(user.level),
        user_id=user.id,
        username=user.username,
        is_admin=user.is_admin,
        is_owner=user.is_owner,
        session_id=session_id,
    )


def _principal_for_api_key(key: models.AuthApiKey, user: models.AuthUser) -> Principal:
    """Build a principal from an API key and the user it belongs to.

    A key never carries administrative rights, however senior its owner. Everything
    behind :func:`require_admin` -- creating users, reading the audit log, minting
    further keys -- therefore needs a signed-in session. That means a leaked key cannot
    be used to entrench itself by creating another account or another key, and it keeps
    the blast radius of the credential that lives in a printer's config file to the data
    it was issued for.

    The one exception is opt-in and narrow: a key its administrator owner allowed to edit
    workflows passes :func:`require_workflow_admin`, so the FiloQ app can edit workflows
    with the key it signs in with. Users, keys, credentials, webhooks, backups and the audit
    log still need a session.
    """
    return Principal(
        kind=PrincipalKind.APIKEY,
        level=apikey.effective_level(parse_level(key.level), parse_level(user.level)),
        user_id=user.id,
        username=user.username,
        is_admin=False,
        is_owner=False,
        api_key_id=key.id,
        api_key_name=key.name,
        edits_workflows=bool(key.edit_workflows) and user.is_admin,
        edits_sensors=bool(key.edit_sensors) and user.is_admin,
    )


async def api_key_principal(conn: Request | WebSocket) -> Principal | None:
    """Resolve an API key, ignoring every other kind of credential.

    Separate from :func:`resolve_principal` because /metrics needs exactly this and
    nothing else: a scraper presents a key or a shared token, never a cookie, and
    honouring a session there would quietly make the endpoint readable by any browser
    tab that happens to be signed in.

    Args:
        conn: The request or websocket being authenticated.

    Returns:
        Optional[Principal]: The principal, or None if no usable key was presented.

    """
    presented = apikey.presented_key(conn)
    if not presented:
        return None
    async with _db_session() as db:
        key = await auth_api_key_db.resolve(db, presented)
        if key is None:
            return None
        user = await auth_user_db.get_by_id(db, key.user_id)
        if not user.is_active:
            return None
        return _principal_for_api_key(key, user)


async def resolve_principal(conn: Request | WebSocket) -> Principal | None:
    """Work out who is making a request.

    Resolution order is an API key sent as X-API-Key or bearer token, then the session
    cookie, then an API key in a basic authorization header, then anonymous read if the
    setting allows it. Certificates join this list in phase 5.

    An explicitly presented key wins over the cookie a browser attaches by itself. The
    ordering only matters when both are present, which in practice is a signed-in
    operator testing a key from the browser's console; resolving to the key is what makes
    that test tell them the truth about what the key can do.

    A key in a basic header is different: a browser that was once given basic
    credentials for this address (the Fluidd and Mainsail live updates ask for them)
    attaches them to every later request by itself, just like the cookie. Letting that
    key win would quietly run the signed-in user's whole web client as the key, so a
    valid session wins over it.

    This opens its own short-lived database session rather than depending on
    ``get_db_session``. A route-level dependency is solved before the handler's own
    parameters, so declaring one here would open a session on every request -- including
    /health and /info, which currently need no database at all and would start failing
    when the database is down.

    Args:
        conn: The request or websocket being authenticated.

    Returns:
        Optional[Principal]: The principal, or None if no credential was accepted.

    """
    cached = getattr(conn.state, REQUEST_STATE_ATTR, None) if hasattr(conn, "state") else None
    if cached is not None:
        return cached

    by_basic = apikey.presented_by_basic(conn)
    principal: Principal | None = None if by_basic else await api_key_principal(conn)

    if principal is None:
        token = conn.cookies.get(cookies.SESSION_COOKIE, "")
        if token:
            async with _db_session() as db:
                session = await auth_session_db.resolve(db, token)
                if session is not None:
                    user = await auth_user_db.get_by_id(db, session.user_id)
                    if user.is_active:
                        principal = _principal_for_user(user, session.id)

    if principal is None and by_basic:
        principal = await api_key_principal(conn)

    if principal is None and await anonymous_read_enabled():
        principal = ANONYMOUS_READER

    if principal is not None and hasattr(conn, "state"):
        setattr(conn.state, REQUEST_STATE_ATTR, principal)
    return principal


def require_level(
    level: Level,
    *,
    allow_anonymous: bool = True,
) -> Callable[[Request], Awaitable[Principal]]:
    """Build a dependency that admits requests at or above a permission level.

    Args:
        level: The level required.
        allow_anonymous: Whether the anonymous-read setting can satisfy this route.
            Turned off for endpoints that expose the database in bulk.

    Returns:
        Callable: A FastAPI dependency yielding the principal.

    """

    async def gate(request: Request) -> Principal:
        if not env.is_auth_enabled():
            change_context.attach_principal(UNRESTRICTED)
            return UNRESTRICTED

        principal = await resolve_principal(request)
        if principal is None:
            raise AuthenticationRequiredError("Authentication required.")
        if principal.kind is PrincipalKind.ANONYMOUS and not allow_anonymous:
            raise AuthenticationRequiredError("Authentication required.")
        if not principal.covers(level):
            raise PermissionDeniedError(f"This operation requires the '{level}' permission level.")
        if principal.kind is PrincipalKind.USER and not cookies.verify_csrf(request):
            # 403 rather than 401 on purpose: the credential is valid, so telling the
            # client it is unauthenticated would sign the user out over what is usually
            # a stale tab rather than an attack.
            #
            # Only USER is checked. A session cookie is ambient -- the browser attaches
            # it to a cross-site form post without being asked -- which is the entire
            # premise of CSRF. An API key is not: it lives in a header that a page on
            # another origin has no way to set, so demanding a second factor of a
            # machine credential would only break every non-browser client for nothing.
            raise PermissionDeniedError("CSRF token missing or invalid.")
        change_context.attach_principal(principal)
        return principal

    setattr(gate, AUTH_LEVEL_ATTR, level)
    return gate


def require_user() -> Callable[[Request], Awaitable[Principal]]:
    """Build a dependency that requires a real signed-in user.

    This is the gate for anything that acts on the account itself -- changing its
    password, minting or revoking its API keys. An API key is refused even though it
    belongs to a user, because a credential that can mint another credential can never
    really be revoked: whoever holds a leaked key would simply issue themselves a fresh
    one before the original was withdrawn.

    Returns:
        Callable: A FastAPI dependency yielding the principal.

    """
    inner = require_level(Level.READ, allow_anonymous=False)

    async def gate(request: Request) -> Principal:
        principal = await inner(request)
        if principal.kind is PrincipalKind.ANONYMOUS:
            raise AuthenticationRequiredError("Authentication required.")
        if principal.kind is PrincipalKind.APIKEY:
            # 403, not 401: the key is a perfectly valid credential, it is simply the
            # wrong kind for this. Answering 401 would tell the client to go and get a
            # credential it already has.
            raise PermissionDeniedError("This operation requires a signed-in user, not an API key.")
        return principal

    setattr(gate, AUTH_LEVEL_ATTR, Level.READ)
    return gate


def require_admin() -> Callable[[Request], Awaitable[Principal]]:
    """Build a dependency that requires administrator rights.

    Returns:
        Callable: A FastAPI dependency yielding the principal.

    """
    inner = require_level(Level.MANAGE, allow_anonymous=False)

    async def gate(request: Request) -> Principal:
        principal = await inner(request)
        if not env.is_auth_enabled():
            return principal
        if not principal.is_admin:
            raise PermissionDeniedError("This operation requires administrator rights.")
        return principal

    setattr(gate, AUTH_LEVEL_ATTR, Level.MANAGE)
    return gate


def require_workflow_admin() -> Callable[[Request], Awaitable[Principal]]:
    """Build a dependency for creating and changing workflows.

    Like :func:`require_admin`, but an API key passes too if its administrator owner
    allowed it to edit workflows (and it still has the manage level). Workflow
    credentials and webhooks stay behind :func:`require_admin`.

    Returns:
        Callable: A FastAPI dependency yielding the principal.

    """
    inner = require_level(Level.MANAGE, allow_anonymous=False)

    async def gate(request: Request) -> Principal:
        principal = await inner(request)
        if not env.is_auth_enabled():
            return principal
        if not principal.can_edit_workflows:
            raise PermissionDeniedError("This operation requires administrator rights.")
        return principal

    setattr(gate, AUTH_LEVEL_ATTR, Level.MANAGE)
    return gate


def require_sensor_admin() -> Callable[[Request], Awaitable[Principal]]:
    """Build a dependency for the sensor setup: sources, assignments and the import.

    Like :func:`require_workflow_admin`: an administrator, or an API key its administrator
    owner allowed to set up sensors (with the manage level), so the FiloQ app can set up
    the server's sensors with the key it signs in with.

    Returns:
        Callable: A FastAPI dependency yielding the principal.

    """
    inner = require_level(Level.MANAGE, allow_anonymous=False)

    async def gate(request: Request) -> Principal:
        principal = await inner(request)
        if not env.is_auth_enabled():
            return principal
        if not principal.can_edit_sensors:
            raise PermissionDeniedError("This operation requires administrator rights.")
        return principal

    setattr(gate, AUTH_LEVEL_ATTR, Level.MANAGE)
    return gate


def _presents_credentials(websocket: WebSocket) -> bool:
    """Determine whether a handshake carries any credential, valid or not."""
    return bool(apikey.presented_key(websocket) or websocket.cookies.get(cookies.SESSION_COOKIE))


def _should_challenge(websocket: WebSocket) -> bool:
    """Determine whether a refused handshake gets a basic challenge instead of a 4401.

    Only a handshake with no credential at all, from a listed foreign origin, and only on a
    server that can answer a handshake with an HTTP response. A handshake that presented a
    credential and was still refused gets the 4401: asking again would only make the
    browser repeat what was already wrong.
    """
    if "websocket.http.response" not in websocket.scope.get("extensions", {}):
        return False
    if _presents_credentials(websocket):
        return False
    return security.is_listed_foreign_origin(websocket)


def ws_authenticated(level: Level) -> Callable[[Callable[P, Awaitable[R]]], Callable[P, Awaitable[R]]]:
    """Gate a websocket handler.

    The handshake is accepted *before* any rejection close, which looks wrong and is
    deliberate. uvicorn translates a close sent before the accept into an HTTP 403
    handshake rejection and discards the close code entirely, and Starlette routes
    WebSocketException raised from a dependency through that same path. Neither can
    deliver 4401 or 4403 to the client. Accepting first and then closing is the only
    way the browser observes the real code, which is what lets the client tell "you are
    signed out, stop retrying" apart from "the network blipped, back off and retry".

    A socket that is accepted and immediately closed never joins the websocket manager,
    so it costs nothing.

    One exception answers the handshake with an HTTP 401 and a basic challenge instead:
    a handshake that carries no credential at all, from another site the operator listed
    by name in ``SPOOLMAN_CORS_ORIGIN``. That is Fluidd or Mainsail opening a live-update
    socket. They build its URL from Moonraker's ``[spoolman] server``, which already holds
    the API key as ``http://moonraker:<key>@host``, but a browser keeps such credentials
    back until the server asks for them, and the browser websocket API cannot set a header
    of its own. The challenge is what makes the browser send the key it was given.

    Why only there: a browser remembers credentials it sent after a challenge and offers
    them again to that host. Challenging every origin would let any website a user visits
    reuse what their Fluidd tab once sent. Limited to origins listed by name, the only
    pages that can trigger the challenge are ones the operator vouched for, and the
    wildcard, which names no one, never does. Spoolman's own web client is not affected:
    it is same-origin, so it keeps receiving 4401.

    Decorated handlers must not call ``websocket.accept()`` themselves.

    Args:
        level: The level required to subscribe.

    Returns:
        Callable: The decorator.

    """

    def decorate(func: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
        @functools.wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R | None:
            websocket = kwargs["websocket"]
            assert isinstance(websocket, WebSocket)  # noqa: S101

            principal = await resolve_principal(websocket) if env.is_auth_enabled() else None
            if env.is_auth_enabled() and principal is None and _should_challenge(websocket):
                _handshake_refused_on_purpose.set(True)
                await websocket.send_denial_response(
                    Response(
                        status_code=401,
                        headers={"WWW-Authenticate": BASIC_CHALLENGE},
                    ),
                )
                return None

            await websocket.accept()

            if env.is_auth_enabled():
                if principal is None:
                    await websocket.close(code=WS_UNAUTHENTICATED, reason="Authentication required.")
                    return None
                if not principal.covers(level):
                    await websocket.close(code=WS_FORBIDDEN, reason="Insufficient permission level.")
                    return None

            return await func(*args, **kwargs)

        setattr(wrapper, AUTH_LEVEL_ATTR, level)
        return wrapper  # type: ignore[return-value]

    return decorate
