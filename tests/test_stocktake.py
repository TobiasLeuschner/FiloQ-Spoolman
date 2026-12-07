"""Tests for spoolman.database.stocktake.

Like test_tag_autocreate.py, this builds its own throwaway in-memory SQLite engine: the
whole point of a stocktake is comparing rows against what was counted, so it needs a real
session. Websocket notifications from the spool updates go nowhere, which is fine.
"""

import json
from collections.abc import AsyncGenerator
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from spoolman.database import models
from spoolman.database import spool as spool_db
from spoolman.database import stocktake as st
from spoolman.exceptions import ItemCreateError

NOW = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc).replace(tzinfo=None)  # stored naive, as UTC


@pytest_asyncio.fixture
async def db() -> AsyncGenerator[AsyncSession, None]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(models.Base.metadata.create_all)
    session_maker = async_sessionmaker(engine, autocommit=False, autoflush=True, expire_on_commit=False)
    async with session_maker() as session:
        yield session
    await engine.dispose()


async def _spools(db: AsyncSession) -> dict[str, models.Spool]:
    vendor = models.Vendor(registered=NOW, name="Prusament", empty_spool_weight=200)
    filament = models.Filament(
        registered=NOW,
        name="Galaxy Black",
        vendor=vendor,
        material="PLA",
        price=25,
        density=1.24,
        diameter=1.75,
        weight=1000,
        spool_weight=250,
    )
    spools = {
        "a1": models.Spool(registered=NOW, filament=filament, used_weight=200, location="Shelf A"),
        "a2": models.Spool(registered=NOW, filament=filament, used_weight=0, location="Shelf A", price=40),
        "b1": models.Spool(registered=NOW, filament=filament, used_weight=500, location="Shelf B"),
        "none": models.Spool(registered=NOW, filament=filament, used_weight=0, location=None),
        "old": models.Spool(registered=NOW, filament=filament, used_weight=1000, location="Shelf A", archived=True),
    }
    db.add_all(spools.values())
    await db.commit()
    return spools


@pytest.mark.asyncio
async def test_create_snapshots_spools_in_scope(db: AsyncSession):
    spools = await _spools(db)

    stocktake = await st.create(db=db, locations=["Shelf A"], comment=None, weight_tolerance=None, username="admin")

    assert stocktake.status == st.STATUS_OPEN
    assert stocktake.weight_tolerance == 20  # the setting's default
    assert st.parse_locations(stocktake) == ["Shelf A"]
    # Archived spools are not expected.
    assert sorted(i.spool_id for i in stocktake.items) == sorted([spools["a1"].id, spools["a2"].id])
    a1 = next(i for i in stocktake.items if i.spool_id == spools["a1"].id)
    assert a1.expected_location == "Shelf A"
    assert a1.expected_weight == 800
    assert a1.expected_value == pytest.approx(20)  # 25 for 1000 g, 800 g left
    assert a1.spool_label == f"#{spools['a1'].id} Prusament Galaxy Black PLA"
    assert all(i.status == st.ITEM_PENDING for i in stocktake.items)


@pytest.mark.asyncio
async def test_create_all_and_no_location(db: AsyncSession):
    spools = await _spools(db)

    everything = await st.create(db=db, locations=None, comment=None, weight_tolerance=5, username=None)
    assert len(everything.items) == 4
    assert st.parse_locations(everything) is None

    unassigned = await st.create(db=db, locations=[""], comment=None, weight_tolerance=5, username=None)
    assert [i.spool_id for i in unassigned.items] == [spools["none"].id]
    assert unassigned.items[0].expected_location == ""

    with pytest.raises(ItemCreateError):
        await st.create(db=db, locations=[], comment=None, weight_tolerance=5, username=None)


@pytest.mark.asyncio
async def test_count_expected_and_unexpected(db: AsyncSession):
    spools = await _spools(db)
    stocktake = await st.create(db=db, locations=["Shelf A"], comment=None, weight_tolerance=20, username=None)

    item = await st.count(
        db=db,
        stocktake=stocktake,
        spool_id=spools["a1"].id,
        location=None,
        gross_weight=1000,
        condition="damp",
        note=None,
        username="tobias",
    )
    assert item.status == st.ITEM_FOUND
    assert item.found_location == "Shelf A"
    assert item.counted_by == "tobias"
    # The spool has no tare of its own, so the filament's 250 g is subtracted.
    assert item.measured_weight == 750
    assert st.weight_deviation(item) == -50
    assert st.deviates(item, stocktake.weight_tolerance)
    assert not st.is_misplaced(item)
    assert item.condition == "damp"

    # A spool from another shelf, found here.
    stray = await st.count(
        db=db,
        stocktake=stocktake,
        spool_id=spools["b1"].id,
        location="Shelf A",
        gross_weight=None,
        condition=None,
        note=None,
        username=None,
    )
    assert not stray.expected
    assert stray.expected_location == "Shelf B"
    assert st.is_misplaced(stray)

    # Counting again updates the item rather than adding one.
    await st.count(
        db=db,
        stocktake=stocktake,
        spool_id=spools["b1"].id,
        location=None,
        gross_weight=None,
        condition=None,
        note="on top",
        username=None,
    )
    assert len(stocktake.items) == 3
    assert stray.found_location == "Shelf A"
    assert stray.note == "on top"


@pytest.mark.asyncio
async def test_uncount(db: AsyncSession):
    spools = await _spools(db)
    stocktake = await st.create(db=db, locations=["Shelf A"], comment=None, weight_tolerance=20, username=None)
    kwargs = {"location": None, "gross_weight": 900, "condition": None, "note": None, "username": None}
    expected = await st.count(db=db, stocktake=stocktake, spool_id=spools["a1"].id, **kwargs)
    stray = await st.count(db=db, stocktake=stocktake, spool_id=spools["b1"].id, **kwargs)

    await st.uncount(db=db, stocktake=stocktake, item_id=expected.id)
    await st.uncount(db=db, stocktake=stocktake, item_id=stray.id)

    assert expected.status == st.ITEM_PENDING
    assert expected.measured_weight is None
    assert stray not in stocktake.items


@pytest.mark.asyncio
async def test_finish_applies_corrections(db: AsyncSession):
    spools = await _spools(db)
    stocktake = await st.create(db=db, locations=["Shelf A"], comment=None, weight_tolerance=20, username=None)
    kwargs = {"condition": None, "note": None, "username": None}

    # a1: found where expected, weighing 100 g less than expected -> weight applied.
    await st.count(db=db, stocktake=stocktake, spool_id=spools["a1"].id, location=None, gross_weight=950, **kwargs)
    # b1: found on Shelf A -> moved there.
    b1_id = spools["b1"].id
    await st.count(db=db, stocktake=stocktake, spool_id=b1_id, location="Shelf A", gross_weight=None, **kwargs)
    # old: archived but found -> unarchived.
    await st.count(db=db, stocktake=stocktake, spool_id=spools["old"].id, location=None, gross_weight=None, **kwargs)
    # a2 is not counted, and missing ones are archived.

    await st.finish(
        db=db,
        stocktake=stocktake,
        defaults=st.FinishDefaults(missing_action=st.ACTION_ARCHIVE),
        username="admin",
    )

    assert stocktake.status == st.STATUS_FINISHED
    assert stocktake.finished_by == "admin"
    by_spool = {i.spool_id: i for i in stocktake.items}
    assert by_spool[spools["a2"].id].status == st.ITEM_MISSING
    assert by_spool[spools["a2"].id].applied == "archived"
    assert by_spool[spools["a1"].id].applied == "weight"
    assert by_spool[spools["b1"].id].applied == "moved"
    assert by_spool[spools["old"].id].applied == "unarchived"

    a1 = await spool_db.get_by_id(db, spools["a1"].id)
    assert a1.used_weight == 300  # 1000 g + 250 g tare - 950 g on the scale
    a2 = await spool_db.get_by_id(db, spools["a2"].id)
    assert a2.archived
    b1 = await spool_db.get_by_id(db, spools["b1"].id)
    assert b1.location == "Shelf A"
    old = await spool_db.get_by_id(db, spools["old"].id)
    assert not old.archived

    # Finished means closed.
    with pytest.raises(ItemCreateError):
        await st.count(db=db, stocktake=stocktake, spool_id=spools["a1"].id, location=None, gross_weight=None, **kwargs)


@pytest.mark.asyncio
async def test_item_choices_override_defaults(db: AsyncSession):
    spools = await _spools(db)
    stocktake = await st.create(db=db, locations=["Shelf A"], comment=None, weight_tolerance=20, username=None)
    kwargs = {"condition": None, "note": None, "username": None}
    a1 = await st.count(db=db, stocktake=stocktake, spool_id=spools["a1"].id, location=None, gross_weight=950, **kwargs)
    stray = await st.count(
        db=db,
        stocktake=stocktake,
        spool_id=spools["b1"].id,
        location="Shelf A",
        gross_weight=None,
        **kwargs,
    )
    a2 = next(i for i in stocktake.items if i.spool_id == spools["a2"].id)

    await st.update_item(db=db, stocktake=stocktake, item_id=a1.id, data={"apply_weight": False})
    await st.update_item(db=db, stocktake=stocktake, item_id=stray.id, data={"action": st.ACTION_KEEP})
    await st.update_item(db=db, stocktake=stocktake, item_id=a2.id, data={"action": st.ACTION_CLEAR_LOCATION})

    await st.finish(db=db, stocktake=stocktake, defaults=st.FinishDefaults(), username=None)

    assert a1.applied is None
    assert stray.applied is None
    assert a2.applied == "location_cleared"
    assert (await spool_db.get_by_id(db, spools["b1"].id)).location == "Shelf B"
    assert (await spool_db.get_by_id(db, spools["a2"].id)).location is None
    assert (await spool_db.get_by_id(db, spools["a1"].id)).used_weight == 200


@pytest.mark.asyncio
async def test_cancel_changes_nothing(db: AsyncSession):
    spools = await _spools(db)
    stocktake = await st.create(db=db, locations=None, comment=None, weight_tolerance=20, username=None)
    await st.cancel(db=db, stocktake=stocktake, username=None)
    assert stocktake.status == st.STATUS_CANCELLED
    assert all(i.status == st.ITEM_PENDING for i in stocktake.items)
    assert not (await spool_db.get_by_id(db, spools["a2"].id)).archived


@pytest.mark.asyncio
async def test_deleting_a_spool_keeps_the_snapshot(db: AsyncSession):
    spools = await _spools(db)
    stocktake = await st.create(db=db, locations=["Shelf B"], comment=None, weight_tolerance=20, username=None)
    label = stocktake.items[0].spool_label

    await spool_db.delete(db, spools["b1"].id)
    await db.refresh(stocktake.items[0])

    assert stocktake.items[0].spool_id is None
    assert stocktake.items[0].spool_label == label
    # Finishing with an item whose spool is gone still works.
    await st.finish(db=db, stocktake=stocktake, defaults=st.FinishDefaults(), username=None)
    assert stocktake.items[0].status == st.ITEM_MISSING


@pytest.mark.asyncio
async def test_due(db: AsyncSession):
    await _spools(db)
    db.add(models.Setting(key="stocktake_interval_days", value=json.dumps(30), last_updated=NOW))
    db.add(models.Setting(key="stocktake_location_intervals", value=json.dumps({"Shelf B": 0}), last_updated=NOW))
    db.add(models.Setting(key="locations", value=json.dumps(["Empty box"]), last_updated=NOW))
    await db.commit()

    stocktake = await st.create(db=db, locations=["Shelf A"], comment=None, weight_tolerance=20, username=None)
    await st.finish(db=db, stocktake=stocktake, defaults=st.FinishDefaults(), username=None)
    stocktake.finished = NOW
    await db.commit()

    rows = {d.location: d for d in await st.due(db, now=NOW + timedelta(days=10))}
    assert list(rows) == ["Empty box", "Shelf A", "Shelf B", ""]
    assert rows["Shelf A"].last_stocktake == NOW
    assert rows["Shelf A"].next_due == NOW + timedelta(days=30)
    assert not rows["Shelf A"].due
    assert rows["Shelf B"].interval_days == 0
    assert not rows["Shelf B"].due  # reminder switched off for it
    assert rows[""].due  # never counted
    assert not rows["Empty box"].due  # nothing in it to count

    later = {d.location: d for d in await st.due(db, now=NOW + timedelta(days=31))}
    assert later["Shelf A"].due


@pytest.mark.asyncio
async def test_new_spool_counts_as_full(db: AsyncSession):
    spools = await _spools(db)
    stocktake = await st.create(db=db, locations=["Shelf A"], comment=None, weight_tolerance=20, username=None)

    # a1 has 200 g used in the database, but is found sealed.
    item = await st.count(
        db=db,
        stocktake=stocktake,
        spool_id=spools["a1"].id,
        location=None,
        gross_weight=None,
        condition=st.CONDITION_NEW,
        note=None,
        username=None,
    )
    assert item.measured_weight == 1000
    assert st.weight_deviation(item) == 200
    assert st.deviates(item, stocktake.weight_tolerance)

    # Taking the mark back drops the weight it implied.
    await st.update_item(db=db, stocktake=stocktake, item_id=item.id, data={"condition": None})
    assert item.measured_weight is None
    await st.update_item(db=db, stocktake=stocktake, item_id=item.id, data={"condition": st.CONDITION_NEW})

    await st.finish(db=db, stocktake=stocktake, defaults=st.FinishDefaults(), username=None)

    assert item.applied == "weight"
    assert (await spool_db.get_by_id(db, spools["a1"].id)).used_weight == 0


@pytest.mark.asyncio
async def test_a_weighing_beats_the_new_mark(db: AsyncSession):
    spools = await _spools(db)
    stocktake = await st.create(db=db, locations=["Shelf A"], comment=None, weight_tolerance=20, username=None)
    item = await st.count(
        db=db,
        stocktake=stocktake,
        spool_id=spools["a1"].id,
        location=None,
        gross_weight=1150,
        condition=st.CONDITION_NEW,
        note=None,
        username=None,
    )
    assert item.measured_weight == 900  # 1150 g minus the filament's 250 g tare
    assert not st.is_new(item)
