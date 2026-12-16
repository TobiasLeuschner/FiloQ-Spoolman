"""Helper functions for stocktakes.

A stocktake checks that the spools the database lists are where it says they are, and
optionally that they weigh what it says they do. The flow is:

1. ``create`` takes a snapshot of every non-archived spool in the chosen locations (or in
   all of them) as items with status ``pending``.
2. ``count`` marks a spool as found, at the location it was found in, optionally with a
   gross weight off the scale, a condition and a note. A spool the snapshot did not expect
   (listed somewhere else, or archived) gets an item of its own with ``expected`` false.
3. ``finish`` marks every item still pending as ``missing`` and applies the corrections:
   each item's own choice where one was made, otherwise the defaults passed in.

Nothing here changes a spool before ``finish``. Corrections go through the same functions
the spool API uses (``spool.update``, ``spool.measure``), so websocket clients see them.
"""

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

import sqlalchemy
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from spoolman.context import SOURCE_STOCKTAKE, change_scope
from spoolman.database import models
from spoolman.database import setting as setting_db
from spoolman.database import spool as spool_db
from spoolman.exceptions import ItemCreateError, ItemNotFoundError, SpoolMeasureError

logger = logging.getLogger(__name__)

STATUS_OPEN = "open"
STATUS_FINISHED = "finished"
STATUS_CANCELLED = "cancelled"

ITEM_PENDING = "pending"
ITEM_FOUND = "found"
ITEM_MISSING = "missing"

# Location corrections. For a missing spool: keep it as it is, archive it, or clear its
# location. For a spool found somewhere other than the database says: move it there in the
# database, or keep the database as it is.
ACTION_KEEP = "keep"
ACTION_ARCHIVE = "archive"
ACTION_CLEAR_LOCATION = "clear_location"
ACTION_MOVE = "move"
MISSING_ACTIONS = (ACTION_KEEP, ACTION_ARCHIVE, ACTION_CLEAR_LOCATION)
FOUND_ACTIONS = (ACTION_KEEP, ACTION_MOVE)
ACTIONS = (*MISSING_ACTIONS, ACTION_MOVE)

# A spool still sealed: full, so there is nothing to weigh. Counting it as new records
# its full weight as what was found, and applying that resets it to unused.
CONDITION_NEW = "new"

LABEL_MAX = 256
USER_MAX = 64


def _now() -> datetime:
    return datetime.utcnow().replace(microsecond=0)


def _loc(value: str | None) -> str:
    """Normalize a location: no location is the empty string, the same as in the scope."""
    return value or ""


def _user(username: str | None) -> str | None:
    return username[:USER_MAX] if username else None


async def default_weight_tolerance(db: AsyncSession) -> float:
    """Read the weight tolerance new stocktakes start with, in grams."""
    value = await setting_db.get_value(db, "stocktake_weight_tolerance")
    return float(value) if isinstance(value, (int, float)) and value >= 0 else 20.0


def parse_locations(stocktake: models.Stocktake) -> list[str] | None:
    """Read the locations a stocktake covers, or None for all of them."""
    if stocktake.locations is None:
        return None
    try:
        value = json.loads(stocktake.locations)
    except ValueError:
        return None
    return [str(v) for v in value] if isinstance(value, list) else None


def covers(stocktake: models.Stocktake, location: str) -> bool:
    """Whether a stocktake covers a location."""
    locations = parse_locations(stocktake)
    return locations is None or _loc(location) in locations


# --- spool snapshots ---------------------------------------------------------------------


def spool_label(spool: models.Spool) -> str:
    """Name a spool in a way that still reads after the spool is gone: id, vendor, name, material."""
    filament = spool.filament
    parts = [f"#{spool.id}"]
    if filament.vendor is not None and filament.vendor.name:
        parts.append(filament.vendor.name)
    if filament.name:
        parts.append(filament.name)
    if filament.material:
        parts.append(filament.material)
    return " ".join(parts)[:LABEL_MAX]


def remaining_weight(spool: models.Spool) -> float | None:
    """Remaining filament weight, the same way the spool API derives it."""
    initial = spool.initial_weight if spool.initial_weight is not None else spool.filament.weight
    if initial is None:
        return None
    return max(initial - spool.used_weight, 0)


def remaining_value(spool: models.Spool) -> float | None:
    """Value of the remaining filament: the spool's price, or its filament's, pro rata."""
    price = spool.price if spool.price is not None else spool.filament.price
    initial = spool.initial_weight if spool.initial_weight is not None else spool.filament.weight
    remaining = remaining_weight(spool)
    if price is None or not initial or remaining is None:
        return None
    return round(price * remaining / initial, 2)


def tare_weight(spool: models.Spool) -> float:
    """Resolve what the empty spool weighs: the spool's own, its filament's, its vendor's, or zero.

    The same chain `spool.measure` resolves, so the weight a stocktake reports is the one
    applying it would store.
    """
    if spool.spool_weight is not None:
        return spool.spool_weight
    if spool.filament.spool_weight is not None:
        return spool.filament.spool_weight
    vendor = spool.filament.vendor
    if vendor is not None and vendor.empty_spool_weight is not None:
        return vendor.empty_spool_weight
    return 0


def _snapshot(item: models.StocktakeItem, spool: models.Spool) -> None:
    item.spool_label = spool_label(spool)
    item.expected_location = _loc(spool.location)
    item.expected_weight = remaining_weight(spool)
    item.expected_value = remaining_value(spool)


async def _load_spool(db: AsyncSession, spool_id: int) -> models.Spool:
    stmt = (
        select(models.Spool)
        .options(joinedload(models.Spool.filament).joinedload(models.Filament.vendor))
        .where(models.Spool.id == spool_id)
    )
    spool = (await db.execute(stmt)).unique().scalar_one_or_none()
    if spool is None:
        raise ItemNotFoundError(f"No spool with ID {spool_id} found.")
    return spool


# --- reading -----------------------------------------------------------------------------


async def get_by_id(db: AsyncSession, stocktake_id: int) -> models.Stocktake:
    """Get a stocktake with its items."""
    stocktake = await db.get(models.Stocktake, stocktake_id)
    if stocktake is None:
        raise ItemNotFoundError(f"No stocktake with ID {stocktake_id} found.")
    return stocktake


async def find(db: AsyncSession, status: str | None = None) -> list[models.Stocktake]:
    """List stocktakes, newest first."""
    stmt = select(models.Stocktake).order_by(models.Stocktake.created.desc(), models.Stocktake.id.desc())
    if status is not None:
        stmt = stmt.where(models.Stocktake.status == status)
    rows = await db.execute(stmt)
    return list(rows.scalars().all())


async def spools_by_id(db: AsyncSession, ids: Sequence[int]) -> dict[int, models.Spool]:
    """Load the spools items point at, with filament and vendor, in one query."""
    if not ids:
        return {}
    stmt = (
        select(models.Spool)
        .options(joinedload(models.Spool.filament).joinedload(models.Filament.vendor))
        .where(models.Spool.id.in_(list(set(ids))))
    )
    rows = await db.execute(stmt)
    return {spool.id: spool for spool in rows.unique().scalars().all()}


def _open(stocktake: models.Stocktake) -> None:
    if stocktake.status != STATUS_OPEN:
        raise ItemCreateError(f"Stocktake {stocktake.id} is {stocktake.status}, not open.")


def _item(stocktake: models.Stocktake, item_id: int) -> models.StocktakeItem:
    for item in stocktake.items:
        if item.id == item_id:
            return item
    raise ItemNotFoundError(f"No item with ID {item_id} in stocktake {stocktake.id}.")


# --- writing -----------------------------------------------------------------------------


async def create(
    *,
    db: AsyncSession,
    locations: list[str] | None,
    comment: str | None,
    weight_tolerance: float | None,
    username: str | None,
) -> models.Stocktake:
    """Start a stocktake over some locations, or over all of them when `locations` is None.

    Every non-archived spool in scope gets a pending item with a snapshot of where the
    database puts it and how much filament it says is left.
    """
    if locations is not None:
        # De-duplicated and kept in the order given; the empty string is "no location".
        locations = list(dict.fromkeys(_loc(name) for name in locations))
        if not locations:
            raise ItemCreateError("A stocktake needs at least one location, or none for all of them.")

    stmt = (
        select(models.Spool)
        .options(joinedload(models.Spool.filament).joinedload(models.Filament.vendor))
        .where(sqlalchemy.or_(models.Spool.archived.is_(None), models.Spool.archived.is_(False)))
        .order_by(models.Spool.location, models.Spool.id)
    )
    if locations is not None:
        named = [name for name in locations if name]
        conditions = [models.Spool.location.in_(named)] if named else []
        if "" in locations:
            conditions.append(models.Spool.location.is_(None))
            conditions.append(models.Spool.location == "")
        stmt = stmt.where(sqlalchemy.or_(*conditions))
    spools = (await db.execute(stmt)).unique().scalars().all()

    stocktake = models.Stocktake(
        created=_now(),
        status=STATUS_OPEN,
        locations=json.dumps(locations) if locations is not None else None,
        comment=comment or None,
        weight_tolerance=weight_tolerance if weight_tolerance is not None else await default_weight_tolerance(db),
        created_by=_user(username),
    )
    items = []
    for spool in spools:
        item = models.StocktakeItem(spool_id=spool.id, expected=True, status=ITEM_PENDING)
        _snapshot(item, spool)
        items.append(item)
    stocktake.items = items
    db.add(stocktake)
    await db.commit()
    return stocktake


async def count(
    *,
    db: AsyncSession,
    stocktake: models.Stocktake,
    spool_id: int,
    location: str | None,
    gross_weight: float | None,
    condition: str | None,
    note: str | None,
    username: str | None,
) -> models.StocktakeItem:
    """Mark a spool as found.

    Counting a spool twice updates its item rather than adding another, so a second scan
    with a weight just adds the weight. `location` is where it was found; without one the
    spool is taken to be where the database expects it. A spool the snapshot did not expect
    gets an item of its own.
    """
    _open(stocktake)
    spool = await _load_spool(db, spool_id)

    item = next((i for i in stocktake.items if i.spool_id == spool_id), None)
    if item is None:
        item = models.StocktakeItem(spool_id=spool_id, expected=False, status=ITEM_PENDING)
        _snapshot(item, spool)
        stocktake.items.append(item)

    item.status = ITEM_FOUND
    item.counted = _now()
    item.counted_by = _user(username)
    if location is not None:
        item.found_location = _loc(location)
    elif item.found_location is None:
        item.found_location = item.expected_location
    if gross_weight is not None:
        _measure(item, spool, gross_weight)
    if condition is not None:
        item.condition = condition or None
    if note is not None:
        item.note = note or None
    _sync_new(item, spool)
    await db.commit()
    return item


def _measure(item: models.StocktakeItem, spool: models.Spool, gross_weight: float) -> None:
    item.measured_gross_weight = gross_weight
    item.measured_weight = max(gross_weight - tare_weight(spool), 0)


def full_weight(spool: models.Spool) -> float | None:
    """Return what a spool holds when full: its initial weight, or its filament's."""
    return spool.initial_weight if spool.initial_weight is not None else spool.filament.weight


def is_new(item: models.StocktakeItem) -> bool:
    """Whether a spool was counted as new and not weighed, so it is taken to be full."""
    return item.condition == CONDITION_NEW and item.measured_gross_weight is None


def _sync_new(item: models.StocktakeItem, spool: models.Spool) -> None:
    """Keep the found weight of an unweighed spool in step with whether it is marked new.

    A weighing always wins: the scale is better evidence than the label.
    """
    if item.measured_gross_weight is not None:
        return
    item.measured_weight = full_weight(spool) if item.condition == CONDITION_NEW else None


async def update_item(
    *,
    db: AsyncSession,
    stocktake: models.Stocktake,
    item_id: int,
    data: dict,
) -> models.StocktakeItem:
    """Change what was recorded for an item, or the correction chosen for it.

    Only the keys present are touched; null clears a value.
    """
    _open(stocktake)
    item = _item(stocktake, item_id)
    spool = await _load_spool(db, item.spool_id) if item.spool_id is not None else None
    for key, value in data.items():
        if key == "gross_weight":
            if value is None:
                item.measured_gross_weight = None
                item.measured_weight = None
            elif spool is not None:
                _measure(item, spool, value)
        elif key == "found_location":
            item.found_location = _loc(value) if value is not None else None
        elif key in ("condition", "note", "action"):
            setattr(item, key, value or None)
        elif key == "apply_weight":
            item.apply_weight = value
    if spool is not None:
        _sync_new(item, spool)
    await db.commit()
    return item


async def uncount(*, db: AsyncSession, stocktake: models.Stocktake, item_id: int) -> None:
    """Take back a count. An unexpected spool's item goes away; an expected one is pending again."""
    _open(stocktake)
    item = _item(stocktake, item_id)
    if not item.expected:
        stocktake.items.remove(item)
    else:
        item.status = ITEM_PENDING
        item.counted = None
        item.counted_by = None
        item.found_location = None
        item.measured_gross_weight = None
        item.measured_weight = None
    await db.commit()


def is_misplaced(item: models.StocktakeItem) -> bool:
    """Whether a found spool was somewhere other than the database said."""
    return item.status == ITEM_FOUND and (
        not item.expected or _loc(item.found_location) != _loc(item.expected_location)
    )


def weight_deviation(item: models.StocktakeItem) -> float | None:
    """How far the weighed filament is off from the snapshot, in grams, if it was weighed."""
    if item.measured_weight is None or item.expected_weight is None:
        return None
    return round(item.measured_weight - item.expected_weight, 1)


def deviates(item: models.StocktakeItem, tolerance: float) -> bool:
    """Whether the weighed filament is off by more than the tolerance."""
    deviation = weight_deviation(item)
    return deviation is not None and abs(deviation) > tolerance


@dataclass
class FinishDefaults:
    """What to do with items no choice was made for."""

    missing_action: str = ACTION_KEEP
    move_misplaced: bool = True
    apply_weights: bool = True


async def finish(
    *,
    db: AsyncSession,
    stocktake: models.Stocktake,
    defaults: FinishDefaults,
    username: str | None,
) -> models.Stocktake:
    """Close a stocktake: what was not found is missing, and the corrections are applied.

    Each item records in `applied` what was changed, so the report says what the stocktake
    did and not only what it found. A correction that fails (a weight on a spool with no
    initial weight, say) is recorded as such and does not stop the others.
    """
    _open(stocktake)
    spools = await spools_by_id(db, [i.spool_id for i in stocktake.items if i.spool_id is not None])

    # The corrections are recorded in each spool's history as stocktake differences, not as
    # consumption: a spool that weighs less than expected was not necessarily printed with.
    with change_scope(source=SOURCE_STOCKTAKE, category="stocktake", comment=f"Stocktake #{stocktake.id}"):
        await _apply_all(db, stocktake, spools, defaults)

    stocktake.status = STATUS_FINISHED
    stocktake.finished = _now()
    stocktake.finished_by = _user(username)
    await db.commit()
    return stocktake


async def _apply_all(
    db: AsyncSession,
    stocktake: models.Stocktake,
    spools: dict[int, models.Spool],
    defaults: FinishDefaults,
) -> None:
    for item in stocktake.items:
        spool = spools.get(item.spool_id) if item.spool_id is not None else None
        if item.status == ITEM_PENDING:
            item.status = ITEM_MISSING
        if spool is None:
            continue
        applied = []
        if item.status == ITEM_MISSING:
            applied += await _apply_missing(db, item, spool, item.action or defaults.missing_action)
        else:
            if is_misplaced(item) or spool.archived:
                default = ACTION_MOVE if defaults.move_misplaced else ACTION_KEEP
                applied += await _apply_found(db, item, spool, item.action or default)
            apply_weight = item.apply_weight
            if apply_weight is None:
                apply_weight = defaults.apply_weights and deviates(item, stocktake.weight_tolerance)
            if apply_weight:
                applied += await _apply_weight(db, stocktake, item, spool)
        item.applied = ",".join(applied) or None


async def _apply_weight(
    db: AsyncSession,
    stocktake: models.Stocktake,
    item: models.StocktakeItem,
    spool: models.Spool,
) -> list[str]:
    """Store what was found: full for a spool counted as new, otherwise the weighing."""
    if is_new(item):
        if not spool.used_weight:
            return []
        await spool_db.update(db=db, spool_id=spool.id, data={"used_weight": 0})
        return ["weight"]
    if item.measured_gross_weight is None:
        return []
    # measure() updates used_weight with a bulk UPDATE, which leaves the copy already in
    # this session expired, and the change event it sends would then try to lazy-load it
    # outside of a greenlet. Let it load the spool afresh.
    was_archived = bool(spool.archived)
    db.expunge(spool)
    try:
        measured = await spool_db.measure(db, spool.id, item.measured_gross_weight)
    except SpoolMeasureError:
        logger.warning("Stocktake %d: could not apply the weight of spool %d.", stocktake.id, spool.id)
        return ["weight_failed"]
    # Weighed as empty, with auto_archive_empty_spools on.
    if measured.archived and not was_archived:
        return ["weight", "archived"]
    return ["weight"]


async def _apply_missing(
    db: AsyncSession,
    item: models.StocktakeItem,
    spool: models.Spool,
    action: str,
) -> list[str]:
    if action == ACTION_ARCHIVE and not spool.archived:
        await spool_db.update(db=db, spool_id=spool.id, data={"archived": True})
        return ["archived"]
    if action == ACTION_CLEAR_LOCATION and spool.location:
        await spool_db.update(db=db, spool_id=spool.id, data={"location": None})
        return ["location_cleared"]
    del item  # the choice is all that matters here
    return []


async def _apply_found(
    db: AsyncSession,
    item: models.StocktakeItem,
    spool: models.Spool,
    action: str,
) -> list[str]:
    if action != ACTION_MOVE:
        return []
    data: dict[str, object] = {}
    applied = []
    target = _loc(item.found_location)
    if _loc(spool.location) != target:
        data["location"] = target or None
        applied.append("moved")
    if spool.archived:
        # Found on the shelf, so it is not used up.
        data["archived"] = False
        applied.append("unarchived")
    if data:
        await spool_db.update(db=db, spool_id=spool.id, data=data)
    return applied


async def cancel(*, db: AsyncSession, stocktake: models.Stocktake, username: str | None) -> models.Stocktake:
    """Abandon an open stocktake without changing any spool. It stays in the history."""
    _open(stocktake)
    stocktake.status = STATUS_CANCELLED
    stocktake.finished = _now()
    stocktake.finished_by = _user(username)
    await db.commit()
    return stocktake


async def delete(*, db: AsyncSession, stocktake: models.Stocktake) -> None:
    """Delete a stocktake and its items. Spools are not touched."""
    await db.delete(stocktake)
    await db.commit()


async def detach_spool(db: AsyncSession, spool_id: int) -> None:
    """Let go of a spool that is being deleted. Does not commit.

    The foreign key says SET NULL, but SQLite only honours that with foreign keys switched
    on, so it is done here for every database alike. The item keeps its snapshot.
    """
    await db.execute(
        sqlalchemy.update(models.StocktakeItem).where(models.StocktakeItem.spool_id == spool_id).values(spool_id=None),
    )


# --- due reminders -----------------------------------------------------------------------


@dataclass
class LocationDue:
    """When a location was last counted, and whether it is due again."""

    location: str
    spool_count: int
    last_stocktake: datetime | None
    last_stocktake_id: int | None
    interval_days: int
    next_due: datetime | None
    due: bool
    open_stocktake_id: int | None


async def due(db: AsyncSession, now: datetime | None = None) -> list[LocationDue]:
    """Every known location with its last finished stocktake and whether the next one is due.

    Known locations are those of non-archived spools and those in the `locations` setting,
    which also holds empty ones. Spools without a location are listed under the empty name.
    """
    now = now or _now()
    rows = await db.execute(
        select(models.Spool.location, sqlalchemy.func.count(models.Spool.id))
        .where(sqlalchemy.or_(models.Spool.archived.is_(None), models.Spool.archived.is_(False)))
        .group_by(models.Spool.location),
    )
    counts: dict[str, int] = {}
    for location, number in rows.tuples().all():
        counts[_loc(location)] = counts.get(_loc(location), 0) + number
    configured = await setting_db.get_value(db, "locations")
    if isinstance(configured, list):
        for name in configured:
            if isinstance(name, str):
                counts.setdefault(name, 0)

    default_interval = await setting_db.get_value(db, "stocktake_interval_days")
    default_interval = int(default_interval) if isinstance(default_interval, (int, float)) else 0
    overrides = await setting_db.get_value(db, "stocktake_location_intervals")
    overrides = overrides if isinstance(overrides, dict) else {}

    finished = await find(db, STATUS_FINISHED)  # newest first
    open_ones = await find(db, STATUS_OPEN)

    result = []
    for location in sorted(counts, key=lambda name: (name == "", name.lower())):
        last = next((s for s in finished if covers(s, location)), None)
        current = next((s for s in open_ones if covers(s, location)), None)
        interval = overrides.get(location, default_interval)
        interval = max(int(interval), 0) if isinstance(interval, (int, float)) else default_interval
        last_date = last.finished if last is not None else None
        next_due = last_date + timedelta(days=interval) if interval and last_date is not None else None
        is_due = bool(interval) and (next_due is None or next_due <= now) and counts[location] > 0
        result.append(
            LocationDue(
                location=location,
                spool_count=counts[location],
                last_stocktake=last_date,
                last_stocktake_id=last.id if last is not None else None,
                interval_days=interval,
                next_due=next_due,
                due=is_due,
                open_stocktake_id=current.id if current is not None else None,
            ),
        )
    return result
