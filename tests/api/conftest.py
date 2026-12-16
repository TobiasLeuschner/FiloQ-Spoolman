"""In-process API tests against a real SQLite database.

The integration suite (tests_integration) runs the built image against all four databases and
needs Docker. These tests exercise the same HTTP surface in-process, so they run in a second
with `pytest tests`: the schema is created by running the real alembic migrations once per
session into a template file, and each test gets a fresh copy of it.

Two clients are offered:

* ``api``: authentication switched off, the way most installations used to run.
* ``as_user`` / ``as_key``: authentication on, signed in as a user with a session (admin or not)
  or presenting an API key, for permission tests.
"""

import os
import shutil
import subprocess
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

ROOT = Path(__file__).parent.parent.parent


@pytest.fixture(scope="session")
def template_db(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Build the schema once with the real migrations."""
    folder = tmp_path_factory.mktemp("template")
    env = {**os.environ, "SPOOLMAN_DB_TYPE": "sqlite", "SPOOLMAN_DIR_DATA": str(folder)}
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-3000:]
    return folder / "spoolman.db"


@pytest_asyncio.fixture
async def database(template_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Path]:
    """Set up a fresh copy of the migrated database as the server's database."""
    data = tmp_path / "data"
    data.mkdir()
    shutil.copy(template_db, data / "spoolman.db")
    monkeypatch.setenv("SPOOLMAN_DB_TYPE", "sqlite")
    monkeypatch.setenv("SPOOLMAN_DIR_DATA", str(data))
    monkeypatch.setenv("SPOOLMAN_DIR_BACKUPS", str(tmp_path / "backups"))
    monkeypatch.setenv("SPOOLMAN_AUTH_ENABLED", "false")

    from spoolman.auth import secret  # noqa: PLC0415
    from spoolman.database import database as db_module  # noqa: PLC0415

    secret.reset_cache()
    db_module.setup_db(db_module.get_connection_url())
    yield data / "spoolman.db"
    await db_module.get_engine().dispose()
    secret.reset_cache()


def _client(headers: dict[str, str] | None = None, cookies: dict[str, str] | None = None) -> httpx.AsyncClient:
    from spoolman.api.v1.router import app  # noqa: PLC0415

    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers=headers or {},
        cookies=cookies or {},
    )


@pytest_asyncio.fixture
async def api(database: Path) -> AsyncIterator[httpx.AsyncClient]:  # noqa: ARG001
    """Yield a client against a server with authentication off."""
    async with _client() as client:
        yield client


async def _session_db():  # noqa: ANN202
    from spoolman.database.database import get_db_session  # noqa: PLC0415

    generator = get_db_session()
    return generator, await anext(generator)


@pytest_asyncio.fixture
async def as_user(
    database: Path,  # noqa: ARG001
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[Callable[..., Awaitable[httpx.AsyncClient]]]:
    """Make clients signed in as users of a given level, with authentication on."""
    from spoolman.auth.levels import Level  # noqa: PLC0415
    from spoolman.database import auth_session, auth_user  # noqa: PLC0415

    monkeypatch.setenv("SPOOLMAN_AUTH_ENABLED", "true")
    clients: list[httpx.AsyncClient] = []

    async def make(name: str = "alice", level: str = "manage", *, admin: bool = False) -> httpx.AsyncClient:
        generator, db = await _session_db()
        try:
            user = await auth_user.get_by_username(db, name)
            if user is None:
                user = await auth_user.create(
                    db=db,
                    username=name,
                    password_hash=None,
                    level=Level(level),
                    is_admin=admin,
                )
            _, token = await auth_session.create(db=db, user_id=user.id, remember=False)
        finally:
            await generator.aclose()
        client = _client(
            headers={"X-CSRF-Token": "csrf-test"},
            cookies={"spoolman_session": token, "spoolman_csrf": "csrf-test"},
        )
        clients.append(client)
        return client

    yield make
    for client in clients:
        await client.aclose()


@pytest_asyncio.fixture
async def as_key(
    database: Path,  # noqa: ARG001
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[Callable[..., Awaitable[httpx.AsyncClient]]]:
    """Make clients presenting an API key of a given level, with authentication on."""
    from spoolman.auth.levels import Level  # noqa: PLC0415
    from spoolman.database import auth_api_key, auth_user  # noqa: PLC0415

    monkeypatch.setenv("SPOOLMAN_AUTH_ENABLED", "true")
    clients: list[httpx.AsyncClient] = []

    async def make(name: str = "Voron", level: str = "edit", *, user_agent: str | None = None) -> httpx.AsyncClient:
        generator, db = await _session_db()
        try:
            owner = await auth_user.get_by_username(db, "keyowner")
            if owner is None:
                owner = await auth_user.create(db=db, username="keyowner", password_hash=None, level=Level.MANAGE)
            _, plaintext = await auth_api_key.create(db=db, user_id=owner.id, name=name, level=Level(level))
        finally:
            await generator.aclose()
        headers = {"X-Api-Key": plaintext}
        if user_agent:
            headers["User-Agent"] = user_agent
        client = _client(headers=headers)
        clients.append(client)
        return client

    yield make
    for client in clients:
        await client.aclose()


async def make_spool(api: httpx.AsyncClient, **spool: object) -> dict:
    """Create a vendor, a filament and a spool, returning the spool."""
    vendor = (await api.post("/vendor", json={"name": "Prusament"})).json()
    filament = (
        await api.post(
            "/filament",
            json={
                "name": "Galaxy Black",
                "vendor_id": vendor["id"],
                "material": "PLA",
                "density": 1.24,
                "diameter": 1.75,
                "weight": 1000,
                "spool_weight": 200,
                "price": 25,
                "color_hex": "222222",
            },
        )
    ).json()
    response = await api.post("/spool", json={"filament_id": filament["id"], **spool})
    assert response.status_code == 200, response.text
    return response.json()
