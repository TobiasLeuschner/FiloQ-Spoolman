"""The spool history: what happened to a spool, when, by whom and from where.

Every change to a spool that goes through spoolman.database.spool (and the stocktake and tag
modules, which use it) is recorded here, in the same transaction as the change itself, so a
change and its history entry are committed or rolled back together. Third parties need no
change: consumption booked by Moonraker or OctoPrint through ``PUT /spool/{id}/use`` and
weighings through ``PUT /spool/{id}/measure`` are recorded like everything else.

Categories keep apart what must not be mixed up in statistics:

``consumption``
    Filament that was actually used: ``PUT /use``, and a scale reading lower than before.
``correction``
    A weight typed in or patched. Not consumption, even when the weight goes down: the
    difference may be a mistake being fixed, not filament that was printed.
``stocktake``
    Weight and location corrections applied when a stocktake is finished.
``refill``
    The spool got more filament (a refill wound on, or a scale reading above full).
``movement``
    The spool moved to another location.
``master_data``
    Filament, price, lot number, comment, extra fields and other attributes.
``lifecycle``
    Created, archived, restored, deleted.
``tag``
    NFC/RFID tags linked or unlinked.
``drying``
    The spool was dried (the FiloQ app's ``filoq_last_dried`` field, or a recorded event).
``note``
    A note added by hand.

A client can set the category of a weight change with the ``X-Spoolman-Reason`` header (one
of consumption, correction, refill, stocktake), and add a comment with ``X-Spoolman-Comment``.

Nothing is reconstructed for the time before the history existed. The migration that created
the table records the start in the ``spool_history_since`` setting.
"""

import json
import math
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any, Final

import sqlalchemy
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from spoolman import context
from spoolman.database import models
from spoolman.database import setting as db_setting

CONSUMPTION: Final = "consumption"
CORRECTION: Final = "correction"
STOCKTAKE: Final = "stocktake"
REFILL: Final = "refill"
MOVEMENT: Final = "movement"
MASTER_DATA: Final = "master_data"
LIFECYCLE: Final = "lifecycle"
TAG: Final = "tag"
DRYING: Final = "drying"
NOTE: Final = "note"

CATEGORIES: Final = (
    CONSUMPTION,
    CORRECTION,
    STOCKTAKE,
    REFILL,
    MOVEMENT,
    MASTER_DATA,
    LIFECYCLE,
    TAG,
    DRYING,
    NOTE,
)
# Categories a client may choose for a weight change.
WEIGHT_CATEGORIES: Final = (CONSUMPTION, CORRECTION, REFILL, STOCKTAKE)

CREATED: Final = "created"
CONSUMED: Final = "consumed"
MEASURED: Final = "measured"
WEIGHT_CORRECTED: Final = "weight_corrected"
REFILLED: Final = "refilled"
LOCATION_CHANGED: Final = "location_changed"
FILAMENT_CHANGED: Final = "filament_changed"
PRICE_CHANGED: Final = "price_changed"
FIELD_CHANGED: Final = "field_changed"
EXTRA_CHANGED: Final = "extra_changed"
ARCHIVED: Final = "archived"
UNARCHIVED: Final = "unarchived"
DELETED: Final = "deleted"
TAG_LINKED: Final = "tag_linked"
TAG_UNLINKED: Final = "tag_unlinked"
DRIED: Final = "dried"
NOTED: Final = "note"
WRITTEN_OFF: Final = "written_off"

EVENT_TYPES: Final = (
    CREATED,
    CONSUMED,
    MEASURED,
    WEIGHT_CORRECTED,
    REFILLED,
    LOCATION_CHANGED,
    FILAMENT_CHANGED,
    PRICE_CHANGED,
    FIELD_CHANGED,
    EXTRA_CHANGED,
    ARCHIVED,
    UNARCHIVED,
    DELETED,
    TAG_LINKED,
    TAG_UNLINKED,
    DRIED,
    NOTED,
    WRITTEN_OFF,
)
# Event types a client may record by hand (POST /spool/{id}/history).
MANUAL_EVENT_TYPES: Final = (DRIED, NOTED)

# Consumption reports of one spool from one source closer together than this are one row.
MERGE_WINDOW: Final = timedelta(minutes=15)

# The FiloQ app's spool field for the last time a spool was dried.
DRYING_FIELD: Final = "filoq_last_dried"

# Weight differences below this are float noise, not changes.
EPSILON: Final = 1e-6

# Attributes compared by record_changes, other than weights, filament, location, archived and
# extra fields, which have their own event types.
_PLAIN_FIELDS: Final = ("lot_nr", "comment", "spool_weight", "initial_weight", "first_used", "last_used", "registered")

LABEL_MAX: Final = 256


def _now() -> datetime:
    return datetime.utcnow().replace(microsecond=0)


def _encode(value: Any) -> str | None:  # noqa: ANN401
    if value is None:
        return None
    if isinstance(value, datetime):
        return json.dumps(value.isoformat() + "Z")
    return json.dumps(value, ensure_ascii=False, default=str)


def decode(value: str | None) -> Any:  # noqa: ANN401
    """Decode a stored old or new value."""
    if value is None:
        return None
    try:
        return json.loads(value)
    except ValueError:
        return value


def full_weight(spool: models.Spool) -> float | None:
    """Return the filament weight of the full spool: the spool's own, or its filament's."""
    if spool.initial_weight is not None:
        return spool.initial_weight
    return spool.filament.weight if spool.filament is not None else None


def remaining_of(spool: models.Spool) -> float | None:
    """Return the remaining filament weight, the way the spool API derives it."""
    full = full_weight(spool)
    return None if full is None else full - spool.used_weight


def price_per_gram(spool: models.Spool) -> float | None:
    """Return the value of one gram of the spool's filament, or None if unknown.

    The spool's price is for the whole spool; without one, the filament's price for its weight.
    """
    full = full_weight(spool)
    price = spool.price if spool.price is not None else (spool.filament.price if spool.filament else None)
    if price is None or not full or full <= 0:
        return None
    return price / full


def spool_label(spool: models.Spool) -> str:
    """Name a spool so that it still reads after the spool is gone: id, vendor, name, material."""
    parts = [f"#{spool.id}"]
    filament = spool.filament
    if filament is not None:
        if filament.vendor is not None and filament.vendor.name:
            parts.append(filament.vendor.name)
        if filament.name:
            parts.append(filament.name)
        if filament.material:
            parts.append(filament.material)
    return " ".join(parts)[:LABEL_MAX]


def _filament_ref(spool: models.Spool) -> dict[str, Any] | None:
    filament = spool.filament
    if filament is None:
        return None
    name = " ".join(p for p in (filament.vendor.name if filament.vendor else None, filament.name) if p)
    return {"id": filament.id, "name": name or None}


def snapshot(spool: models.Spool) -> dict[str, Any]:
    """Capture what record_changes compares, before a change is applied."""
    return {
        "filament_id": spool.filament_id if spool.filament is None else spool.filament.id,
        "filament": _filament_ref(spool),
        "price": spool.price,
        "used_weight": spool.used_weight,
        "remaining": remaining_of(spool),
        "location": spool.location,
        "archived": bool(spool.archived),
        "extra": {f.key: f.value for f in spool.extra},
        **{name: getattr(spool, name) for name in _PLAIN_FIELDS},
    }


def _weight_category(default: str) -> str:
    override = context.current().category
    return override if override in WEIGHT_CATEGORIES else default


async def _currency(db: AsyncSession) -> str | None:
    value = await db_setting.get_value(db, "currency")
    return str(value)[:8] if value else None


def _attributed(event: models.SpoolEvent) -> models.SpoolEvent:
    ctx = context.current()
    event.source = ctx.effective_source()
    event.actor_kind = ctx.actor_kind()
    event.actor_user_id = ctx.principal.user_id if ctx.principal is not None else None
    event.actor_name = ctx.actor_name()
    event.client = ctx.user_agent
    event.printer = ctx.printer
    if event.printer is None and event.category == CONSUMPTION and ctx.principal is not None:
        # A printer's API key is the best name for the printer when it does not send one.
        event.printer = ctx.principal.api_key_name
    event.job = ctx.job
    event.request_id = ctx.request_id
    event.batch_id = ctx.batch_id
    if event.comment is None:
        event.comment = ctx.comment
    return event


def new_event(
    spool: models.Spool | None,
    event_type: str,
    category: str,
    *,
    date: datetime | None = None,
    field: str | None = None,
    old: Any = None,  # noqa: ANN401
    new: Any = None,  # noqa: ANN401
    weight_delta: float | None = None,
    consumed: float | None = None,
    cost: float | None = None,
    currency: str | None = None,
    remaining: float | None = None,
    comment: str | None = None,
) -> models.SpoolEvent:
    """Build an attributed history entry. Does not add it to a session."""
    return _attributed(
        models.SpoolEvent(
            date=date or _now(),
            spool_id=spool.id if spool is not None else None,
            filament_id=(spool.filament.id if spool.filament is not None else spool.filament_id)
            if spool is not None
            else None,
            event_type=event_type,
            category=category,
            field=field,
            old_value=_encode(old),
            new_value=_encode(new),
            weight_delta=weight_delta,
            consumed=consumed,
            cost=cost,
            currency=currency if cost is not None else None,
            remaining_weight=remaining,
            location=spool.location if spool is not None else None,
            comment=comment,
            merged_count=1,
        ),
    )


async def record(db: AsyncSession, spool: models.Spool, event_type: str, category: str, **kwargs: Any) -> None:  # noqa: ANN401
    """Add one history entry for a spool to the session. Does not commit."""
    db.add(new_event(spool, event_type, category, remaining=kwargs.pop("remaining", remaining_of(spool)), **kwargs))


async def record_created(db: AsyncSession, spool: models.Spool) -> None:
    """Record that a spool was created, with the filament it started with."""
    remaining = remaining_of(spool)
    await record(db, spool, CREATED, LIFECYCLE, new=remaining, weight_delta=remaining, remaining=remaining)


async def _weight_event(
    db: AsyncSession,
    spool: models.Spool,
    *,
    event_type: str,
    category: str,
    before: float | None,
    after: float | None,
    field: str | None = None,
    new: Any = None,  # noqa: ANN401
    merge: bool = False,
) -> None:
    """Record a change of the remaining weight, merging quick consumption reports."""
    if before is None or after is None:
        delta = None
    else:
        delta = after - before
        if abs(delta) < EPSILON:
            return
    consumed = -delta if category == CONSUMPTION and delta is not None and delta < 0 else None
    ppg = price_per_gram(spool) if consumed else None
    cost = consumed * ppg if consumed is not None and ppg is not None else None
    currency = await _currency(db) if cost is not None else None

    if merge and consumed is not None and await _merge(db, spool, event_type, category, delta, consumed, cost, after):
        return
    db.add(
        new_event(
            spool,
            event_type,
            category,
            field=field,
            old=_round(before),
            new=new if new is not None else _round(after),
            weight_delta=delta,
            consumed=consumed,
            cost=cost,
            currency=currency,
            remaining=after,
        ),
    )


def _round(value: float | None) -> float | None:
    return None if value is None or not math.isfinite(value) else round(value, 3)


async def _merge(
    db: AsyncSession,
    spool: models.Spool,
    event_type: str,
    category: str,
    delta: float | None,
    consumed: float,
    cost: float | None,
    after: float | None,
) -> bool:
    """Extend the spool's latest entry with more consumption, if it is the same ongoing print.

    Same spool, type, source, actor, printer and job, no comment or batch, and the previous
    report less than MERGE_WINDOW ago. The update is a single statement adding to the stored
    sums, so two reports arriving at once cannot lose one another's grams.
    """
    probe = new_event(spool, event_type, category)
    latest = (
        await db.execute(
            sqlalchemy.select(models.SpoolEvent)
            .where(models.SpoolEvent.spool_id == spool.id)
            .order_by(models.SpoolEvent.id.desc())
            .limit(1),
        )
    ).scalar_one_or_none()
    now = _now()
    if (
        latest is None
        or latest.event_type != event_type
        or latest.category != category
        or latest.source != probe.source
        or latest.actor_name != probe.actor_name
        or latest.printer != probe.printer
        or latest.job != probe.job
        or latest.comment is not None
        or probe.comment is not None
        or latest.batch_id is not None
        or now - (latest.date_end or latest.date) > MERGE_WINDOW
        or (latest.cost is None) != (cost is None)
    ):
        return False
    values: dict[str, Any] = {
        "date_end": now,
        "merged_count": models.SpoolEvent.merged_count + 1,
        "consumed": models.SpoolEvent.consumed + consumed,
        "remaining_weight": after,
        "new_value": _encode(_round(after)),
    }
    if delta is not None:
        values["weight_delta"] = models.SpoolEvent.weight_delta + delta
    if cost is not None:
        values["cost"] = models.SpoolEvent.cost + cost
    await db.execute(sqlalchemy.update(models.SpoolEvent).where(models.SpoolEvent.id == latest.id).values(**values))
    # The ORM copy loaded above is now stale; let the next read reload it.
    db.expire(latest)
    return True


async def record_consumption(
    db: AsyncSession,
    spool: models.Spool,
    *,
    before: float | None,
    after: float | None,
    measured_gross: float | None = None,
) -> None:
    """Record filament used through PUT /use, or a weighing through PUT /measure.

    A weighing that shows less than before is consumption; one that shows more is a
    correction (the scale knows better than the database). Negative consumption, which a
    client may send to give filament back, is a correction too.
    """
    if measured_gross is not None:
        decreasing = before is not None and after is not None and after < before
        await _weight_event(
            db,
            spool,
            event_type=MEASURED,
            category=_weight_category(CONSUMPTION if decreasing else CORRECTION),
            before=before,
            after=after,
            field="gross_weight",
            new={"remaining": _round(after), "gross_weight": _round(measured_gross)},
            merge=decreasing,
        )
        return
    decreasing = before is None or after is None or after <= before
    await _weight_event(
        db,
        spool,
        event_type=CONSUMED,
        category=_weight_category(CONSUMPTION if decreasing else CORRECTION),
        before=before,
        after=after,
        merge=True,
    )


async def record_refill(db: AsyncSession, spool: models.Spool, *, before: float | None, after: float | None) -> None:
    """Record that the spool got more filament than it held when full."""
    await _weight_event(
        db,
        spool,
        event_type=REFILLED,
        category=_weight_category(REFILL),
        before=before,
        after=after,
        field="initial_weight",
    )


async def record_write_off(db: AsyncSession, spool: models.Spool, *, before: float) -> None:
    """Record that the rest of a spool that fell below the archive limit was written off.

    A correction, not consumption: no printer used it, so it adds nothing to the consumption
    statistics or their costs.
    """
    await _weight_event(
        db,
        spool,
        event_type=WRITTEN_OFF,
        category=CORRECTION,
        before=before,
        after=remaining_of(spool),
        field="remaining_weight",
    )


async def record_changes(db: AsyncSession, spool: models.Spool, before: dict[str, Any]) -> None:
    """Record the differences between a snapshot and the spool as it is now. Does not commit."""
    after = snapshot(spool)

    if after["remaining"] != before["remaining"]:
        await _weight_event(
            db,
            spool,
            event_type=WEIGHT_CORRECTED,
            category=_weight_category(CORRECTION),
            before=before["remaining"],
            after=after["remaining"],
            field="remaining_weight",
        )

    if after["filament_id"] != before["filament_id"]:
        await record(
            db, spool, FILAMENT_CHANGED, MASTER_DATA, field="filament", old=before["filament"], new=after["filament"]
        )
    if after["price"] != before["price"]:
        await record(db, spool, PRICE_CHANGED, MASTER_DATA, field="price", old=before["price"], new=after["price"])
    if after["location"] != before["location"]:
        await record(
            db,
            spool,
            LOCATION_CHANGED,
            MOVEMENT,
            field="location",
            old=before["location"],
            new=after["location"],
        )
    for name in _PLAIN_FIELDS:
        if after[name] != before[name]:
            await record(db, spool, FIELD_CHANGED, MASTER_DATA, field=name, old=before[name], new=after[name])

    await _record_extra_changes(db, spool, before["extra"], after["extra"])

    if after["archived"] != before["archived"]:
        await record(db, spool, ARCHIVED if after["archived"] else UNARCHIVED, LIFECYCLE)


async def _record_extra_changes(
    db: AsyncSession,
    spool: models.Spool,
    old_extra: dict[str, str],
    new_extra: dict[str, str],
) -> None:
    """Record changed extra field values; the FiloQ drying field as a drying event."""
    for key in sorted(set(old_extra) | set(new_extra)):
        old_value, new_value = old_extra.get(key), new_extra.get(key)
        if old_value == new_value:
            continue
        if key == DRYING_FIELD and new_value is not None:
            await record(db, spool, DRIED, DRYING, field=key, old=decode(old_value), new=decode(new_value))
        else:
            await record(db, spool, EXTRA_CHANGED, MASTER_DATA, field=key, old=decode(old_value), new=decode(new_value))


async def detach_spool(db: AsyncSession, spool: models.Spool) -> None:
    """Record a spool's deletion and keep its history readable without it. Does not commit."""
    remaining = remaining_of(spool)
    label = spool_label(spool)
    await db.execute(
        sqlalchemy.update(models.SpoolEvent)
        .where(models.SpoolEvent.spool_id == spool.id)
        .values(spool_id=None, spool_label=label),
    )
    event = new_event(
        spool,
        DELETED,
        LIFECYCLE,
        old=_round(remaining),
        weight_delta=-remaining if remaining else None,
        remaining=0 if remaining is not None else None,
    )
    event.spool_id = None
    event.spool_label = label
    # Not a column: tells the workflow event capture (spoolman.workflows.capture) which spool
    # this was, now that the row no longer points at it.
    event.deleted_spool_id = spool.id  # type: ignore[attr-defined]
    db.add(event)


async def record_bulk_field_change(
    db: AsyncSession,
    spool_ids: Sequence[int],
    *,
    event_type: str,
    category: str,
    field: str,
    old: Any,  # noqa: ANN401
    new: Any,  # noqa: ANN401
) -> None:
    """Record the same change for many spools, without loading them. Does not commit.

    For renames that change one value on every spool holding it (a location, an extra field).
    """
    if not spool_ids:
        return
    rows = await db.execute(
        sqlalchemy.select(models.Spool.id, models.Spool.filament_id, models.Spool.location).where(
            models.Spool.id.in_(list(spool_ids)),
        ),
    )
    date = _now()
    for spool_id, filament_id, location in rows.all():
        event = _attributed(
            models.SpoolEvent(
                date=date,
                spool_id=spool_id,
                filament_id=filament_id,
                event_type=event_type,
                category=category,
                field=field,
                old_value=_encode(old),
                new_value=_encode(new),
                location=location,
                merged_count=1,
            ),
        )
        db.add(event)


async def latest_event_id(db: AsyncSession, spool_id: int) -> int:
    """Return the id of the spool's latest history entry, 0 if it has none. Used as its ETag."""
    value = await db.scalar(
        sqlalchemy.select(sqlalchemy.func.max(models.SpoolEvent.id)).where(models.SpoolEvent.spool_id == spool_id),
    )
    return int(value or 0)


async def history_since(db: AsyncSession) -> datetime | None:
    """Return when the history started recording, if known."""
    value = await db_setting.get_value(db, "spool_history_since")
    if not value or not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.removesuffix("Z"))
    except ValueError:
        return None


# Reading the history.

MAX_SERIES_POINTS: Final = 1000


def _filters(
    *,
    spool_id: int | None = None,
    filament_id: int | None = None,
    event_types: Sequence[str] | None = None,
    categories: Sequence[str] | None = None,
    sources: Sequence[str] | None = None,
    printer: str | None = None,
    batch_id: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> list[sqlalchemy.ColumnElement[bool]]:
    conditions: list[sqlalchemy.ColumnElement[bool]] = []
    if spool_id is not None:
        conditions.append(models.SpoolEvent.spool_id == spool_id)
    if filament_id is not None:
        conditions.append(models.SpoolEvent.filament_id == filament_id)
    if event_types:
        conditions.append(models.SpoolEvent.event_type.in_(list(event_types)))
    if categories:
        conditions.append(models.SpoolEvent.category.in_(list(categories)))
    if sources:
        conditions.append(models.SpoolEvent.source.in_(list(sources)))
    if printer is not None:
        conditions.append(models.SpoolEvent.printer == printer)
    if batch_id is not None:
        conditions.append(models.SpoolEvent.batch_id == batch_id)
    if date_from is not None:
        conditions.append(models.SpoolEvent.date >= date_from)
    if date_to is not None:
        conditions.append(models.SpoolEvent.date < date_to)
    return conditions


async def find(
    db: AsyncSession,
    *,
    limit: int | None = None,
    offset: int = 0,
    ascending: bool = False,
    **filters: Any,  # noqa: ANN401
) -> tuple[list[models.SpoolEvent], int]:
    """List history entries, newest first unless ascending, with the total count."""
    conditions = _filters(**filters)
    total = await db.scalar(sqlalchemy.select(sqlalchemy.func.count(models.SpoolEvent.id)).where(*conditions))
    order = models.SpoolEvent.id.asc() if ascending else models.SpoolEvent.id.desc()
    stmt = sqlalchemy.select(models.SpoolEvent).where(*conditions).order_by(order).offset(offset)
    if limit is not None:
        stmt = stmt.limit(limit)
    rows = (await db.execute(stmt)).scalars().all()
    return list(rows), int(total or 0)


async def labels(db: AsyncSession, spool_ids: Sequence[int] | None = None) -> dict[int, str]:
    """Name existing spools the way a deleted spool's entries are named. All spools when no ids are given."""
    stmt = sqlalchemy.select(models.Spool).options(
        joinedload(models.Spool.filament).joinedload(models.Filament.vendor),
    )
    if spool_ids is not None:
        if not spool_ids:
            return {}
        stmt = stmt.where(models.Spool.id.in_(list(spool_ids)))
    rows = (await db.execute(stmt)).unique().scalars().all()
    return {spool.id: spool_label(spool) for spool in rows}


async def stream(db: AsyncSession, **filters: Any):  # noqa: ANN201, ANN401
    """Yield every matching entry, oldest first, without holding them all in memory."""
    stmt = (
        sqlalchemy.select(models.SpoolEvent)
        .where(*_filters(**filters))
        .order_by(models.SpoolEvent.id.asc())
        .execution_options(yield_per=500)
    )
    result = await db.stream(stmt)
    async for row in result.scalars():
        yield row


async def get(db: AsyncSession, event_id: int) -> models.SpoolEvent:
    """Get one history entry."""
    from spoolman.exceptions import ItemNotFoundError  # noqa: PLC0415

    event = await db.get(models.SpoolEvent, event_id)
    if event is None:
        raise ItemNotFoundError(f"No history entry with ID {event_id} found.")
    return event


def _downsample(points: list[tuple[datetime, float]]) -> list[tuple[datetime, float]]:
    """Keep at most MAX_SERIES_POINTS points, always including the first and the last."""
    if len(points) <= MAX_SERIES_POINTS:
        return points
    step = len(points) / (MAX_SERIES_POINTS - 1)
    picked = [points[int(i * step)] for i in range(MAX_SERIES_POINTS - 1)]
    picked.append(points[-1])
    return picked


async def summary(db: AsyncSession, spool: models.Spool) -> dict[str, Any]:
    """Summarise a spool's history: consumption by source and printer, corrections, weight curve."""
    rows = (
        await db.execute(
            sqlalchemy.select(
                models.SpoolEvent.date,
                models.SpoolEvent.date_end,
                models.SpoolEvent.category,
                models.SpoolEvent.weight_delta,
                models.SpoolEvent.consumed,
                models.SpoolEvent.cost,
                models.SpoolEvent.currency,
                models.SpoolEvent.remaining_weight,
                models.SpoolEvent.source,
                models.SpoolEvent.printer,
            )
            .where(models.SpoolEvent.spool_id == spool.id)
            .order_by(models.SpoolEvent.id.asc()),
        )
    ).all()

    by_category: dict[str, float] = {}
    by_source: dict[str, float] = {}
    by_printer: dict[str, float] = {}
    cost: dict[str, float] = {}
    consumed_total = 0.0
    points: list[tuple[datetime, float]] = []
    for row in rows:
        if row.weight_delta is not None:
            by_category[row.category] = by_category.get(row.category, 0.0) + row.weight_delta
        if row.consumed:
            consumed_total += row.consumed
            by_source[row.source] = by_source.get(row.source, 0.0) + row.consumed
            if row.printer:
                by_printer[row.printer] = by_printer.get(row.printer, 0.0) + row.consumed
        if row.cost is not None and row.currency:
            cost[row.currency] = cost.get(row.currency, 0.0) + row.cost
        if row.remaining_weight is not None:
            points.append((row.date_end or row.date, row.remaining_weight))

    since = await history_since(db)
    first_date = rows[0].date if rows else None
    days = None
    if first_date is not None and consumed_total > 0:
        span = (_now() - first_date).total_seconds() / 86400
        days = max(span, 1.0)
    return {
        "history_since": since,
        "complete": since is not None and spool.registered >= since,
        "event_count": len(rows),
        "first_event": first_date,
        "last_event": (rows[-1].date_end or rows[-1].date) if rows else None,
        "consumed": consumed_total,
        "consumed_per_day": consumed_total / days if days else None,
        "weight_change_by_category": by_category,
        "consumed_by_source": by_source,
        "consumed_by_printer": by_printer,
        "consumed_cost": cost,
        "weight_series": _downsample(points),
    }
