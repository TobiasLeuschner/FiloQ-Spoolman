"""Tests for archiving spools that run empty (the auto_archive_empty_spools setting)."""

import json
from collections.abc import AsyncGenerator
from datetime import datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from spoolman.database import models, spool_event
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


async def _enable(db: AsyncSession, below: float | None = None) -> None:
    await setting_db.update(db=db, definition=parse_setting("auto_archive_empty_spools"), value=json.dumps(obj=True))
    if below is not None:
        await setting_db.update(db=db, definition=parse_setting("auto_archive_below_weight"), value=json.dumps(below))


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


async def _remaining(db: AsyncSession, spool_id: int) -> float:
    db.expunge_all()
    spool = await spool_db.get_by_id(db, spool_id)
    return spool.initial_weight - spool.used_weight


async def _events(db: AsyncSession, spool_id: int) -> list[tuple[str, str, float | None]]:
    items, _ = await spool_event.find(db, spool_id=spool_id, ascending=True)
    return [(e.event_type, e.category, e.weight_delta) for e in items]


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


# Below a weight: the rest is written off (auto_archive_below_weight).


@pytest.mark.parametrize(("weight", "archived"), [(80, False), (90, False), (90.5, True), (95, True), (120, True)])
async def test_below_weight_by_use(db: AsyncSession, weight: float, archived: bool):  # noqa: FBT001
    await _enable(db, below=10)
    spool_id = await _spool(db)  # 100 g left
    await spool_db.use_weight(db, spool_id, weight)
    assert await _archived(db, spool_id) is archived
    if archived:
        assert await _remaining(db, spool_id) == pytest.approx(min(0, 100 - weight))
    else:
        assert await _remaining(db, spool_id) == pytest.approx(100 - weight)


async def test_write_off_is_recorded_apart_from_the_consumption(db: AsyncSession):
    await _enable(db, below=10)
    spool_id = await _spool(db)
    await spool_db.use_weight(db, spool_id, 95)
    events = await _events(db, spool_id)
    assert [(t, c) for t, c, _ in events] == [
        ("consumed", "consumption"),
        ("written_off", "correction"),
        ("archived", "lifecycle"),
    ]
    assert events[0][2] == pytest.approx(-95)
    assert events[1][2] == pytest.approx(-5)


async def test_below_weight_by_measure(db: AsyncSession):
    await _enable(db, below=10)
    spool_id = await _spool(db)
    await spool_db.measure(db, spool_id, TARE + 4)
    assert await _archived(db, spool_id)
    assert await _remaining(db, spool_id) == pytest.approx(0)
    assert [t for t, _, _ in await _events(db, spool_id)] == ["measured", "written_off", "archived"]


@pytest.mark.parametrize(
    ("data", "archived"),
    [
        ({"remaining_weight": 7}, True),
        ({"used_weight": 995}, True),
        ({"remaining_weight": 10}, False),
        ({"remaining_weight": 7, "archived": False}, False),
    ],
)
async def test_below_weight_by_update(db: AsyncSession, data: dict, archived: bool):  # noqa: FBT001
    await _enable(db, below=10)
    spool_id = await _spool(db)
    await spool_db.update(db=db, spool_id=spool_id, data=data)
    assert await _archived(db, spool_id) is archived
    if archived:
        assert await _remaining(db, spool_id) == pytest.approx(0)
        assert [t for t, _, _ in await _events(db, spool_id)] == ["weight_corrected", "written_off", "archived"]


async def test_below_weight_needs_the_switch(db: AsyncSession):
    await setting_db.update(db=db, definition=parse_setting("auto_archive_below_weight"), value=json.dumps(10))
    spool_id = await _spool(db)
    await spool_db.use_weight(db, spool_id, 95)
    assert not await _archived(db, spool_id)
    assert await _remaining(db, spool_id) == pytest.approx(5)


async def test_spool_below_the_limit_already_stays(db: AsyncSession):
    """A spool that was below the limit before (e.g. unarchived again) is not written off."""
    await _enable(db, below=10)
    spool_id = await _spool(db, used=995)
    await spool_db.use_weight(db, spool_id, 2)
    assert not await _archived(db, spool_id)
    assert await _remaining(db, spool_id) == pytest.approx(3)


async def test_empty_spool_has_nothing_to_write_off(db: AsyncSession):
    await _enable(db, below=10)
    spool_id = await _spool(db)
    await spool_db.use_weight(db, spool_id, 100)
    assert [t for t, _, _ in await _events(db, spool_id)] == ["consumed", "archived"]
