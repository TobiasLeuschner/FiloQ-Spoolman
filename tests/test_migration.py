"""Tests for spoolman.migration: reading a source instance and importing it.

Uses its own in-memory SQLite engine, like test_tag_autocreate.py, and an httpx
MockTransport standing in for the source instance.
"""

import json
from collections.abc import AsyncGenerator

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from spoolman import migration
from spoolman.database import models

VENDOR = {"id": 3, "registered": "2024-01-02T10:00:00Z", "name": "Prusament", "extra": {"url": '"https://prusa3d.com"'}}
FILAMENT = {
    "id": 7,
    "registered": "2024-01-02T10:05:00Z",
    "name": "Galaxy Black",
    "vendor": VENDOR,
    "material": "PLA",
    "density": 1.24,
    "diameter": 1.75,
    "weight": 1000,
    "color_hex": "3D3E3D",
    "extra": {},
}
SPOOLS = [
    {
        "id": 12,
        "registered": "2024-02-01T08:00:00Z",
        "first_used": "2024-02-03T09:30:00Z",
        "last_used": "2024-03-01T18:00:00Z",
        "filament": FILAMENT,
        "used_weight": 312.5,
        "remaining_weight": 687.5,
        "location": "Shelf A",
        "lot_nr": "L123",
        "archived": False,
        "extra": {"dried": '"2024-02-02"'},
    },
    {
        "id": 40,
        "registered": "2024-02-01T08:00:00Z",
        "filament": FILAMENT,
        "used_weight": 1000,
        "archived": True,
        "extra": {},
        "tags": [{"uid": "04A2B3C4D5E6F7", "format": "ntag", "added": "2024-04-01T00:00:00Z"}],
    },
]
SETTINGS = {
    "currency": {"value": '"CHF"', "is_set": True, "type": "string"},
    "base_url": {"value": '"http://old-host:7912"', "is_set": True, "type": "string"},
    "round_prices": {"value": "false", "is_set": False, "type": "boolean"},
    "some_future_setting": {"value": '"x"', "is_set": True, "type": "string"},
    "extra_fields_spool": {
        "value": json.dumps([{"key": "dried", "name": "Dried", "field_type": "text", "order": 0}]),
        "is_set": True,
        "type": "array",
    },
}


def source_handler(request: httpx.Request) -> httpx.Response:
    routes = {
        "/api/v1/info": {"version": "0.22.1", "debug_mode": False},
        "/api/v1/vendor": [VENDOR],
        "/api/v1/filament": [FILAMENT],
        "/api/v1/spool": SPOOLS,
        "/api/v1/setting/": SETTINGS,
    }
    if request.url.path == "/api/v1/spool":
        assert request.url.params.get("allow_archived") == "true"
    if request.url.path in routes:
        return httpx.Response(200, json=routes[request.url.path])
    return httpx.Response(404, json={"detail": "Not Found"})


@pytest.fixture(autouse=True)
def _mock_source(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(migration, "source_transport", httpx.MockTransport(source_handler))


@pytest_asyncio.fixture
async def db() -> AsyncGenerator[AsyncSession, None]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(models.Base.metadata.create_all)
    session_maker = async_sessionmaker(engine, autocommit=False, autoflush=True, expire_on_commit=False)
    async with session_maker() as session:
        yield session
    await engine.dispose()


async def fetch(url: str = "http://old-pi:7912/api/v1/") -> migration.SourceData:
    async with migration.SourceClient(url) as client:
        assert client.base == "http://old-pi:7912"
        return await client.fetch()


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("old-pi:7912", "http://old-pi:7912"),
        ("https://spoolman.example.org/", "https://spoolman.example.org"),
        ("http://host/spoolman/api/v1", "http://host/spoolman"),
    ],
)
def test_normalize_source_url(typed: str, expected: str):
    assert migration.normalize_source_url(typed) == expected


def test_normalize_source_url_rejects_garbage():
    with pytest.raises(migration.MigrationError) as e:
        migration.normalize_source_url("ftp://x")
    assert e.value.code == "invalid_url"


@pytest.mark.asyncio
async def test_preview_counts():
    counts = migration.count(await fetch())
    assert counts.vendors == 1
    assert counts.filaments == 1
    assert counts.spools == 2
    assert counts.archived_spools == 1
    assert counts.tags == 1
    # currency only: base_url is instance-specific, unknown keys and unset values are skipped.
    assert counts.settings == 1
    assert counts.extra_fields == 1


@pytest.mark.asyncio
async def test_run_keeps_ids_and_values(db: AsyncSession):
    result = await migration.run(db, await fetch())
    assert result.spools == 2

    spool = await db.get(models.Spool, 12)
    assert spool is not None
    assert spool.filament_id == 7
    assert spool.used_weight == 312.5
    assert spool.location == "Shelf A"
    assert spool.first_used is not None
    assert spool.first_used.isoformat() == "2024-02-03T09:30:00"
    archived = await db.get(models.Spool, 40)
    assert archived is not None
    assert archived.archived is True

    filament = await db.get(models.Filament, 7)
    assert filament is not None
    assert filament.vendor_id == 3

    fields = (await db.execute(select(models.SpoolField))).scalars().all()
    assert [(f.spool_id, f.key, f.value) for f in fields] == [(12, "dried", '"2024-02-02"')]

    tag = (await db.execute(select(models.Tag))).scalar_one()
    assert (tag.uid, tag.target_type, tag.spool_id) == ("04A2B3C4D5E6F7", "spool", 40)

    settings = {s.key: s.value for s in (await db.execute(select(models.Setting))).scalars()}
    assert settings["currency"] == '"CHF"'
    assert "base_url" not in settings
    assert json.loads(settings["extra_fields_spool"])[0]["key"] == "dried"


@pytest.mark.asyncio
async def test_existing_extra_fields_are_kept(db: AsyncSession):
    mine = [{"key": "dried", "name": "Getrocknet", "field_type": "datetime", "order": 0}]
    db.add(models.Setting(key="extra_fields_spool", value=json.dumps(mine), last_updated=migration.datetime.utcnow()))
    await db.commit()
    result = await migration.run(db, await fetch())
    assert result.extra_fields == 0
    row = await db.get(models.Setting, "extra_fields_spool")
    assert row is not None
    assert json.loads(row.value) == mine


@pytest.mark.asyncio
async def test_refuses_non_empty_target(db: AsyncSession):
    db.add(models.Vendor(id=1, registered=migration.datetime.utcnow(), name="Mine"))
    await db.commit()
    with pytest.raises(migration.MigrationError) as e:
        await migration.run(db, await fetch())
    assert e.value.code == "target_not_empty"
    assert await db.get(models.Spool, 12) is None


@pytest.mark.asyncio
async def test_failed_import_changes_nothing(db: AsyncSession):
    source = await fetch()
    source.spools.append({**SPOOLS[0], "id": 99, "filament": {"id": 12345}})
    # SQLite only enforces foreign keys when asked to.
    await db.execute(migration.text("PRAGMA foreign_keys=ON"))
    with pytest.raises(migration.MigrationError) as e:
        await migration.run(db, source)
    assert e.value.code == "import_failed"
    assert await migration.target_counts(db) == {"vendors": 0, "filaments": 0, "spools": 0}


@pytest.mark.asyncio
async def test_unreachable_and_not_spoolman(monkeypatch: pytest.MonkeyPatch):
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    monkeypatch.setattr(migration, "source_transport", httpx.MockTransport(refuse))
    with pytest.raises(migration.MigrationError) as e:
        await fetch()
    assert e.value.code == "unreachable"

    monkeypatch.setattr(
        migration, "source_transport", httpx.MockTransport(lambda _: httpx.Response(200, text="<html>"))
    )
    with pytest.raises(migration.MigrationError) as e:
        await fetch()
    assert e.value.code == "not_spoolman"


@pytest.mark.asyncio
async def test_source_requiring_sign_in(monkeypatch: pytest.MonkeyPatch):
    seen: list[str | None] = []

    def guarded(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("authorization"))
        if request.headers.get("authorization") != "Bearer spoolman_k":
            return httpx.Response(401, json={"message": "Authentication required."})
        return source_handler(request)

    monkeypatch.setattr(migration, "source_transport", httpx.MockTransport(guarded))
    with pytest.raises(migration.MigrationError) as e:
        await fetch()
    assert e.value.code == "unauthorized"
    async with migration.SourceClient("old-pi:7912", "spoolman_k") as client:
        assert (await client.fetch()).version == "0.22.1"


# A FiloQ Spoolman source with stable location ids: Shelf A holds two (a merge), and
# "Old box" no longer has spools but its labels are still around.
LOCATION_IDS = [{"id": 3, "name": "Shelf A"}, {"id": 5, "name": "Shelf A"}, {"id": 9, "name": "Old box"}]


def filoq_source_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/v1/location-id":
        assert request.url.params.get("all") == "true"
        return httpx.Response(200, json=LOCATION_IDS)
    return source_handler(request)


@pytest.mark.asyncio
async def test_location_ids_are_kept(db: AsyncSession, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(migration, "source_transport", httpx.MockTransport(filoq_source_handler))
    # An id this empty instance handed out before: replaced by the source's numbering.
    db.add(models.LocationId(id=3, name="Leftover"))
    await db.commit()

    await migration.run(db, await fetch())

    rows = (await db.execute(select(models.LocationId).order_by(models.LocationId.id))).scalars().all()
    assert [(r.id, r.name) for r in rows] == [(3, "Shelf A"), (5, "Shelf A"), (9, "Old box")]


@pytest.mark.asyncio
async def test_source_without_location_ids(db: AsyncSession):
    # Original Spoolman has no /location-id: nothing to take over, nothing fails.
    source = await fetch()
    assert source.location_ids == []
    await migration.run(db, source)
    assert (await db.execute(select(models.LocationId))).scalars().all() == []
