"""Tests for archiving spools that run empty (the auto_archive_empty_spools setting)."""

import json
from collections.abc import AsyncGenerator
from datetime import datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from spoolman.database import models
from spoolman.database import setting as setting_db
from spoolman.database import spool as spool_db
from spoolman.database import stocktake as st
from spoolman.settings import parse_setting

NOW = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc).replace(tzinfo=None)  # stored naive, as UTC
TARE = 250

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def db() -> AsyncGenerator[AsyncSession, None]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(models.Base.metadata.create_all)
    session_maker = async_sessionmaker(engine, autocommit=False, autoflush=True, expire_on_commit=False)
    async with session_maker() as session:
        yield session
    await engine.dispose()


async def _enable(db: AsyncSession) -> None:
    await setting_db.update(db=db, definition=parse_setting("auto_archive_empty_spools"), value=json.dumps(obj=True))


async def _spool(db: AsyncSession, *, full: float | None = 1000, used: float = 900) -> int:
    filament = models.Filament(registered=NOW, density=1.24, diameter=1.75, weight=full, spool_weight=TARE)
    spool = models.Spool(registered=NOW, filament=filament, initial_weight=full, used_weight=used, location="A")
    db.add(spool)
    await db.commit()
    spool_id = spool.id
    db.expunge_all()  # every request has a session of its own
    return spool_id


async def _archived(db: AsyncSession, spool_id: int) -> bool:
    db.expunge_all()
    return bool((await spool_db.get_by_id(db, spool_id)).archived)


async def test_off_by_default(db: AsyncSession):
    spool_id = await _spool(db)
    await spool_db.use_weight(db, spool_id, 100)
    assert not await _archived(db, spool_id)


@pytest.mark.parametrize(("weight", "archived"), [(50, False), (99.9, False), (99.96, True), (100, True), (150, True)])
async def test_use_weight(db: AsyncSession, weight: float, archived: bool):  # noqa: FBT001
    await _enable(db)
    spool_id = await _spool(db)
    result = await spool_db.use_weight(db, spool_id, weight)
    assert bool(result.archived) is archived
    assert await _archived(db, spool_id) is archived


async def test_use_length(db: AsyncSession):
    await _enable(db)
    spool_id = await _spool(db)
    await spool_db.use_length(db, spool_id, 1_000_000)
    assert await _archived(db, spool_id)


@pytest.mark.parametrize(("gross", "archived"), [(TARE + 40, False), (TARE, True), (TARE - 10, True)])
async def test_measure(db: AsyncSession, gross: float, archived: bool):  # noqa: FBT001
    await _enable(db)
    spool_id = await _spool(db)
    await spool_db.measure(db, spool_id, gross)
    assert await _archived(db, spool_id) is archived


@pytest.mark.parametrize(
    ("data", "archived"),
    [
        ({"remaining_weight": 0}, True),
        ({"used_weight": 1000}, True),
        ({"remaining_weight": 10}, False),
        ({"remaining_weight": 0, "archived": False}, False),
        # The full weight is saved while it is typed, so it must not count.
        ({"initial_weight": 1}, False),
        ({"comment": "x"}, False),
    ],
)
async def test_update(db: AsyncSession, data: dict, archived: bool):  # noqa: FBT001
    await _enable(db)
    spool_id = await _spool(db)
    await spool_db.update(db=db, spool_id=spool_id, data=data)
    assert await _archived(db, spool_id) is archived


async def test_unarchived_empty_spool_stays(db: AsyncSession):
    """A spool taken back out of the archive does not go back on its own."""
    await _enable(db)
    spool_id = await _spool(db)
    await spool_db.use_weight(db, spool_id, 100)
    db.expunge_all()
    await spool_db.update(db=db, spool_id=spool_id, data={"archived": False})
    db.expunge_all()
    await spool_db.use_weight(db, spool_id, 5)
    db.expunge_all()
    await spool_db.update(db=db, spool_id=spool_id, data={"used_weight": 1000})
    assert not await _archived(db, spool_id)


async def test_unknown_full_weight(db: AsyncSession):
    await _enable(db)
    spool_id = await _spool(db, full=None, used=0)
    await spool_db.use_weight(db, spool_id, 5000)
    assert not await _archived(db, spool_id)


async def test_stocktake_reports_it(db: AsyncSession):
    await _enable(db)
    spool_id = await _spool(db)
    stocktake = await st.create(db=db, locations=None, comment=None, weight_tolerance=None, username=None)
    item = stocktake.items[0]
    item.status = st.ITEM_FOUND
    item.found_location = "A"
    item.measured_gross_weight = TARE
    item.apply_weight = True
    await db.commit()

    await st.finish(db=db, stocktake=stocktake, defaults=st.FinishDefaults(), username=None)

    assert item.applied == "weight,archived"
    assert await _archived(db, spool_id)
