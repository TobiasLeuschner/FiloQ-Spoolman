"""Tests for linked extra fields (the extra_field_links setting)."""

import json
from collections.abc import AsyncGenerator
from datetime import datetime

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from spoolman.api.v1 import setting as setting_api
from spoolman.database import filament as filament_db
from spoolman.database import location as location_db
from spoolman.database import models
from spoolman.database import spool as spool_db
from spoolman.database import vendor as vendor_db
from spoolman.extra_field_links import validate_links_setting
from spoolman.extra_fields import (
    EntityType,
    ExtraField,
    add_or_update_extra_field,
    delete_extra_field,
    extra_field_cache,
)

SCALE = '"2026-12-13T14:48:08.678Z"'
APP = '"2026-12-14T08:00:00Z"'
APP_CANONICAL = '"2026-12-14T08:00:00.000Z"'

FIELDS = {
    "last_dried": {"field_type": "text"},
    "filoq_last_dried": {"field_type": "datetime"},
    "dried": {"field_type": "boolean"},
    "shelf": {"field_type": "text"},
    "shelf2": {"field_type": "text"},
    "grams": {"field_type": "integer", "unit": "g"},
    "kilos": {"field_type": "integer", "unit": "kg"},
    "grade": {"field_type": "choice", "choices": ["a", "b"], "multi_choice": False},
    "grade2": {"field_type": "choice", "choices": ["b", "c"], "multi_choice": False},
}


def _pair(a: str, b: str, direction: str = "both") -> dict[str, str]:
    return {"a": a, "b": b, "direction": direction}


LINKS = [
    _pair("last_dried", "filoq_last_dried"),
    _pair("last_dried", "dried"),
    _pair("shelf", "shelf2"),
    _pair("grade", "grade2"),
]

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def db() -> AsyncGenerator[AsyncSession, None]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(models.Base.metadata.create_all)
    session_maker = async_sessionmaker(engine, autocommit=False, autoflush=True, expire_on_commit=False)
    extra_field_cache.clear()
    async with session_maker() as session:
        for entity_type in EntityType:
            for key, params in FIELDS.items():
                field = ExtraField(key=key, name=key, entity_type=entity_type, **params)
                await add_or_update_extra_field(session, entity_type, field)
        yield session
    extra_field_cache.clear()
    await engine.dispose()


async def _link(db: AsyncSession, links: list[dict[str, str]] = LINKS) -> None:
    body = json.dumps({entity_type.value: links for entity_type in EntityType})
    response = await setting_api.update(db, "extra_field_links", body)
    assert getattr(response, "status_code", 200) == 200


async def _spool(db: AsyncSession, extra: dict[str, str | None] | None = None) -> int:
    filament = models.Filament(registered=datetime(2026, 12, 1), density=1.24, diameter=1.75, weight=1000)  # noqa: DTZ001
    db.add(filament)
    await db.commit()
    return (await spool_db.create(db=db, filament_id=filament.id, extra=extra)).id


async def _extra(db: AsyncSession, spool_id: int) -> dict[str, str]:
    db.expunge_all()  # every request has a session of its own
    return {f.key: f.value for f in (await spool_db.get_by_id(db, spool_id)).extra}


async def _write(db: AsyncSession, spool_id: int, **extra: str | None) -> dict[str, str]:
    db.expunge_all()
    await spool_db.update(db=db, spool_id=spool_id, data={"extra": extra})
    return await _extra(db, spool_id)


async def test_nothing_linked_by_default(db: AsyncSession):
    assert await _write(db, await _spool(db), last_dried=SCALE) == {"last_dried": SCALE}


async def test_scale_and_app_stay_in_step(db: AsyncSession):
    await _link(db)
    spool_id = await _spool(db)
    assert await _write(db, spool_id, last_dried=SCALE) == {
        "last_dried": SCALE,
        "filoq_last_dried": SCALE,
        "dried": "true",
    }
    assert await _write(db, spool_id, filoq_last_dried=APP) == {
        "last_dried": APP_CANONICAL,  # the scale needs the UTC instant, with its Z
        "filoq_last_dried": APP,
        "dried": "true",
    }


@pytest.mark.parametrize("empty", ['""', None])
async def test_clearing_clears_the_others(db: AsyncSession, empty: str | None):
    await _link(db)
    spool_id = await _spool(db, {"filoq_last_dried": APP})
    extra = await _write(db, spool_id, last_dried=empty)
    assert "filoq_last_dried" not in extra
    assert extra["dried"] == "false"


async def test_boolean_does_not_touch_the_date(db: AsyncSession):
    await _link(db)
    spool_id = await _spool(db, {"filoq_last_dried": APP})
    extra = await _write(db, spool_id, dried="false")
    assert extra == {"last_dried": APP_CANONICAL, "filoq_last_dried": APP, "dried": "false"}


@pytest.mark.parametrize(
    ("text", "date"),
    [
        ("2026-10-01", "2026-10-01T00:00:00.000Z"),
        ("2026-10-01T02:00:00+02:00", "2026-10-01T00:00:00.000Z"),
        ("2026-10-01T00:00:00", "2026-10-01T00:00:00.000Z"),
    ],
)
async def test_text_to_date(db: AsyncSession, text: str, date: str):
    await _link(db)
    extra = await _write(db, await _spool(db), last_dried=json.dumps(text))
    assert json.loads(extra["filoq_last_dried"]) == date


async def test_value_the_other_field_cannot_hold(db: AsyncSession):
    """The write itself goes through, the linked field keeps what it had."""
    await _link(db)
    spool_id = await _spool(db, {"filoq_last_dried": APP, "grade": '"b"'})
    extra = await _write(db, spool_id, last_dried='"yesterday"', grade='"a"')
    assert extra["last_dried"] == '"yesterday"'
    assert extra["filoq_last_dried"] == APP
    assert (extra["grade"], extra["grade2"]) == ('"a"', '"b"')


async def test_client_that_sends_every_field_back(db: AsyncSession):
    """Only the edited field counts, not the old values sent along with it."""
    await _link(db)
    spool_id = await _spool(db, {"last_dried": SCALE})
    for keys in (("last_dried", "filoq_last_dried"), ("filoq_last_dried", "last_dried")):
        extra = await _extra(db, spool_id)
        sent = {**{k: extra[k] for k in keys}, "filoq_last_dried": APP}
        result = await _write(db, spool_id, **sent)
        assert result["last_dried"] == APP_CANONICAL
        await _write(db, spool_id, last_dried=SCALE)


async def test_client_with_an_outdated_copy(db: AsyncSession):
    """The app sends back every field. An old date among them must not beat the one just entered."""
    await _link(db)
    spool_id = await _spool(db, {"last_dried": '"2026-12-01T11:00:00.000Z"'})
    outdated = await _extra(db, spool_id)
    await _write(db, spool_id, last_dried='"2026-12-05T10:00:00.000Z"')
    for sent in (
        {**outdated, "filoq_last_dried": APP},
        {"filoq_last_dried": APP, "last_dried": outdated["last_dried"]},
    ):
        result = await _write(db, spool_id, **sent)
        assert (result["last_dried"], result["filoq_last_dried"]) == (APP_CANONICAL, APP)
        await _write(db, spool_id, last_dried='"2026-12-05T10:00:00.000Z"')


async def test_create_prefers_a_value_over_an_empty_default(db: AsyncSession):
    await _link(db)
    for extra in ({"last_dried": '""', "filoq_last_dried": APP}, {"filoq_last_dried": APP, "last_dried": '""'}):
        assert (await _extra(db, await _spool(db, extra)))["last_dried"] == APP_CANONICAL


@pytest.mark.parametrize("link", [_pair("shelf", "shelf2", "a_to_b"), _pair("shelf2", "shelf", "b_to_a")])
async def test_one_direction(db: AsyncSession, link: dict[str, str]):
    await _link(db, [link])
    spool_id = await _spool(db)
    assert await _write(db, spool_id, shelf='"A"') == {"shelf": '"A"', "shelf2": '"A"'}
    assert await _write(db, spool_id, shelf2='"B"') == {"shelf": '"A"', "shelf2": '"B"'}
    # Sent along unchanged, the leading field does not undo an edit of the other.
    assert await _write(db, spool_id, shelf='"A"', shelf2='"C"') == {"shelf": '"A"', "shelf2": '"C"'}
    # Edited together, the leading field wins, in whatever order they were sent.
    assert await _write(db, spool_id, shelf2='"X"', shelf='"D"') == {"shelf": '"D"', "shelf2": '"D"'}
    assert await _write(db, spool_id, shelf='"E"', shelf2='"Y"') == {"shelf": '"E"', "shelf2": '"E"'}


async def test_chain_respects_directions(db: AsyncSession):
    await _link(db, [_pair("shelf", "shelf2", "a_to_b"), _pair("shelf2", "last_dried", "a_to_b")])
    spool_id = await _spool(db)
    assert set((await _write(db, spool_id, shelf='"A"')).values()) == {'"A"'}
    assert await _write(db, spool_id, shelf2='"B"') == {"shelf": '"A"', "shelf2": '"B"', "last_dried": '"B"'}


async def test_links_in_a_circle(db: AsyncSession):
    circle = [("shelf", "shelf2"), ("shelf2", "last_dried"), ("last_dried", "shelf")]
    await _link(db, [_pair(a, b, "a_to_b") for a, b in circle])
    extra = await _write(db, await _spool(db), shelf2='"A"')
    assert extra == {"shelf": '"A"', "shelf2": '"A"', "last_dried": '"A"'}


async def test_unreadable_links_are_ignored(db: AsyncSession):
    old = json.dumps({"spool": [["shelf", "shelf2"]]})
    db.add(models.Setting(key="extra_field_links", value=old, last_updated=datetime(2026, 12, 1)))  # noqa: DTZ001
    await db.commit()
    assert await _write(db, await _spool(db), shelf='"A"') == {"shelf": '"A"'}


async def test_rename_value_takes_linked_field_along(db: AsyncSession):
    await _link(db)
    first, second = await _spool(db, {"shelf": '"A"'}), await _spool(db, {"shelf": '"C"'})
    db.expunge_all()
    assert await spool_db.rename_field_value(db=db, field="extra.shelf", value="A", new_value="B") == 1
    assert await _extra(db, first) == {"shelf": '"B"', "shelf2": '"B"'}
    assert await _extra(db, second) == {"shelf": '"C"', "shelf2": '"C"'}


async def test_other_entities(db: AsyncSession):
    await _link(db)
    vendor = await vendor_db.create(db=db, name="V", extra={"shelf": '"A"'})
    vendor = await vendor_db.update(db=db, vendor_id=vendor.id, data={"extra": {"shelf2": '"B"'}})
    assert {f.key: f.value for f in vendor.extra} == {"shelf": '"B"', "shelf2": '"B"'}
    filament = await filament_db.create(db=db, density=1.24, diameter=1.75, extra={"shelf": '"A"'})
    filament = await filament_db.update(db=db, filament_id=filament.id, data={"extra": {"shelf2": '"B"'}})
    assert {f.key: f.value for f in filament.extra} == {"shelf": '"B"', "shelf2": '"B"'}
    await location_db.update_extra(db, "Shelf", {"shelf": '"A"'})
    assert await location_db.get_extra(db, "Shelf") == {"shelf": '"A"', "shelf2": '"A"'}


async def test_deleted_field_leaves_its_link(db: AsyncSession):
    await _link(db)
    await delete_extra_field(db, EntityType.spool, "shelf2")
    await delete_extra_field(db, EntityType.spool, "dried")
    links = json.loads((await setting_api.get(db, "extra_field_links")).value)
    assert links["spool"] == [_pair("last_dried", "filoq_last_dried"), _pair("grade", "grade2")]
    assert links["filament"] == LINKS


@pytest.mark.parametrize(
    "links",
    [
        {"printer": []},
        {"spool": {}},
        {"spool": ["shelf"]},
        {"spool": [["shelf", "shelf2"]]},
        {"spool": [{"a": "shelf"}]},
        {"spool": [_pair("shelf", "shelf2", "sideways")]},
        {"spool": [_pair("shelf", "missing")]},
        {"spool": [_pair("shelf", "shelf")]},
        {"spool": [_pair("shelf", "shelf2"), _pair("shelf2", "shelf")]},
        {"spool": [_pair("shelf", "grams")]},
        {"spool": [_pair("grams", "kilos")]},
    ],
)
async def test_invalid_links_are_refused(db: AsyncSession, links: dict):
    with pytest.raises(ValueError):  # noqa: PT011
        await validate_links_setting(db, "extra_field_links", json.dumps(links))
    response = await setting_api.update(db, "extra_field_links", json.dumps(links))
    assert response.status_code == 400
