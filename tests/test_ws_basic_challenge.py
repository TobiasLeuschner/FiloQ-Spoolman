"""Tests for the basic challenge a websocket handshake from a listed foreign origin receives.

Fluidd and Mainsail open their live-update socket from the printer's address, with the API
key in the URL as ``ws://moonraker:<key>@host``. A browser only sends those credentials after
the server asks for them, so the gate has to answer such a handshake with a 401 -- and must
keep answering every other unauthenticated handshake with the 4401 close it always did.
"""

import base64

import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketDenialResponse
from starlette.websockets import WebSocketDisconnect

from spoolman import env, security
from spoolman.auth import dependencies
from spoolman.auth.levels import Level
from spoolman.auth.principal import UNRESTRICTED, Principal

FLUIDD = "http://192.168.1.50"
KEY = "spoolman_test.key"


def _basic(user: str, password: str) -> str:
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


async def _fake_resolve(conn: WebSocket) -> Principal | None:
    """Accept exactly one credential: KEY, in any of the forms presented_key understands."""
    return UNRESTRICTED if dependencies.apikey.presented_key(conn) == KEY else None


@pytest.fixture(autouse=True)
def _auth_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(env, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(dependencies, "resolve_principal", _fake_resolve)
    monkeypatch.setenv("SPOOLMAN_CORS_ORIGIN", FLUIDD)
    monkeypatch.delenv("SPOOLMAN_DEBUG_MODE", raising=False)
    security._warn_all_origins_trusted.cache_clear()  # noqa: SLF001


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()

    @app.websocket("/ws")
    @dependencies.ws_authenticated(Level.READ)
    async def handler(websocket: WebSocket) -> None:
        await websocket.send_text("hello")
        await websocket.close()

    return TestClient(app)


def _close_code(client: TestClient, **headers: str) -> int | None:
    """Open the socket; return the close code it was refused with, or None if it worked."""
    try:
        with client.websocket_connect("/ws", headers=headers) as ws:
            assert ws.receive_text() == "hello"
    except WebSocketDenialResponse:
        raise
    except WebSocketDisconnect as exc:
        return exc.code
    return None


def test_listed_foreign_origin_without_credentials_is_challenged(client: TestClient):
    with pytest.raises(WebSocketDenialResponse) as exc:
        _close_code(client, origin=FLUIDD)
    assert exc.value.status_code == 401
    assert exc.value.headers["www-authenticate"].startswith("Basic ")


def test_listed_foreign_origin_with_the_key_in_basic_gets_through(client: TestClient):
    """What the browser sends after the challenge, from ws://moonraker:<key>@host."""
    assert _close_code(client, origin=FLUIDD, authorization=_basic("moonraker", KEY)) is None


def test_listed_foreign_origin_with_a_wrong_key_is_closed_not_challenged_again(client: TestClient):
    code = _close_code(client, origin=FLUIDD, authorization=_basic("moonraker", "wrong"))
    assert code == dependencies.WS_UNAUTHENTICATED


def test_listed_foreign_origin_with_a_stale_cookie_is_closed_not_challenged(client: TestClient):
    code = _close_code(client, origin=FLUIDD, cookie="spoolman_session=stale")
    assert code == dependencies.WS_UNAUTHENTICATED


def test_own_web_client_still_gets_4401(client: TestClient):
    """Same-origin: the signed-out web client must keep seeing 4401, so it stops retrying."""
    assert _close_code(client, origin="http://testserver") == dependencies.WS_UNAUTHENTICATED


def test_own_origin_listed_in_cors_still_gets_4401(monkeypatch: pytest.MonkeyPatch, client: TestClient):
    monkeypatch.setenv("SPOOLMAN_CORS_ORIGIN", f"{FLUIDD},http://testserver")
    assert _close_code(client, origin="http://testserver") == dependencies.WS_UNAUTHENTICATED


def test_client_without_origin_still_gets_4401(client: TestClient):
    """Moonraker and scripts send no Origin; nothing changes for them."""
    assert _close_code(client) == dependencies.WS_UNAUTHENTICATED


def test_wildcard_never_challenges(monkeypatch: pytest.MonkeyPatch, client: TestClient):
    """'*' names no one, so no page may make the browser hand over remembered credentials."""
    monkeypatch.setenv("SPOOLMAN_CORS_ORIGIN", "*")
    assert _close_code(client, origin=FLUIDD) == dependencies.WS_UNAUTHENTICATED


def test_unlisted_foreign_origin_is_not_challenged(monkeypatch: pytest.MonkeyPatch, client: TestClient):
    """The origin guard normally refuses these first; the gate must not challenge them either."""
    monkeypatch.setenv("SPOOLMAN_CORS_ORIGIN", "http://192.168.1.99")
    assert _close_code(client, origin=FLUIDD) == dependencies.WS_UNAUTHENTICATED


def test_auth_disabled_never_challenges(monkeypatch: pytest.MonkeyPatch, client: TestClient):
    monkeypatch.setattr(env, "is_auth_enabled", lambda: False)
    assert _close_code(client, origin=FLUIDD) is None
