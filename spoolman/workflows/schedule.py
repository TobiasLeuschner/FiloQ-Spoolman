"""Time triggers: at a time of day, on weekdays, monthly, once, in an interval, or relative to a date field.

Times are in the server's time zone (the notification time zone setting), so "08:00" is eight
in the morning where the printers are, summer time included.

Each pass looks at the most recent moment a trigger was due. If that moment has not fired yet
and lies after the workflow was switched on, it fires now: a moment missed while the server was
down is made up once, but never more than once, and switching a workflow on never works
through the past. What has fired is recorded (WorkflowFire), and every run carries a key that
is unique in the database, so a moment never fires twice.

A date-field trigger is due per record: for each spool (or filament) whose date field is set,
at the date plus or minus the offset. The record and the date are part of the key, so changing
the date arms the trigger again for the new date.
"""

from __future__ import annotations

import calendar
import logging
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Final

import sqlalchemy
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from spoolman.database import models
from spoolman.workflows import catalog, conditions, definition, executor, expressions, variables
from spoolman.workflows.store import Store

logger = logging.getLogger(__name__)

DATE_SCAN_EVERY: Final = timedelta(minutes=5)
TIME_FIRE_RETENTION: Final = timedelta(days=90)
MAX_TARGETS: Final = catalog.MAX_LOOP

_last_date_scan: datetime | None = None


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _at(day: date, clock: time, zone: Any) -> datetime:  # noqa: ANN401
    return datetime.combine(day, clock).replace(tzinfo=zone).astimezone(timezone.utc)


def _clock(value: Any) -> time:  # noqa: ANN401
    try:
        hours, minutes = str(value or "08:00").split(":")[:2]
        return time(int(hours), int(minutes))
    except ValueError:
        return time(8, 0)


def last_moment(cfg: dict[str, Any], now: datetime, zone: Any, anchor: datetime) -> datetime | None:  # noqa: ANN401, C901, PLR0911
    """Return the most recent moment at or before ``now`` a time trigger was due, in UTC; None if never.

    Weekdays count from 0 = Monday. Day of the month 0 is the last day; a day the month does not
    have (the 31st in April) is its last day.
    """
    now = _utc(now)
    local = now.astimezone(zone)
    repeat = cfg.get("repeat", "daily")
    clock = _clock(cfg.get("time"))
    if repeat == "interval":
        step = executor._duration(cfg.get("interval"))  # noqa: SLF001
        if step < timedelta(minutes=5):
            return None
        anchor = _utc(anchor)
        count = int((now - anchor) / step)
        return anchor + count * step if count >= 1 else None
    if repeat == "once":
        try:
            day = date.fromisoformat(str(cfg.get("date") or "")[:10])
        except ValueError:
            return None
        moment = _at(day, clock, zone)
        return moment if moment <= now else None
    if repeat == "monthly":
        wanted = int(expressions.to_number(cfg.get("day_of_month", 1)) or 0)
        year, month = local.year, local.month
        for _ in range(2):
            last = calendar.monthrange(year, month)[1]
            day = date(year, month, last if wanted <= 0 or wanted > last else wanted)
            moment = _at(day, clock, zone)
            if moment <= now:
                return moment
            year, month = (year, month - 1) if month > 1 else (year - 1, 12)
        return None
    weekdays = set(cfg.get("weekdays") or []) if repeat == "weekly" else set(range(7))
    if not weekdays:
        return None
    for back in range(8):
        day = local.date() - timedelta(days=back)
        if day.weekday() in weekdays:
            moment = _at(day, clock, zone)
            if moment <= now:
                return moment
    return None


def _field_value(record: dict[str, Any], path: str) -> datetime | None:
    if path.startswith("extra."):
        value = (record.get("extra") or {}).get(path[len("extra.") :])
    else:
        value = record.get(path)
    return expressions.parse_datetime(value) if value not in (None, "") else None


def due_for_date(cfg: dict[str, Any], value: datetime, now: datetime) -> tuple[datetime, int] | None:
    """When a date-field trigger is due for a date: the latest due moment and its repetition."""
    offset = executor._duration(cfg.get("offset")) if cfg.get("when", "after") != "on" else timedelta()  # noqa: SLF001
    target = _utc(value) + offset if cfg.get("when", "after") == "after" else _utc(value) - offset
    now = _utc(now)
    if target > now:
        return None
    if cfg.get("repeat_every"):
        step = executor._duration(cfg.get("repeat_every"))  # noqa: SLF001
        if step >= timedelta(hours=1):
            count = int((now - target) / step)
            return target + count * step, count
    return target, 0


async def _records(
    db: AsyncSession,
    store: Store,
    entity: str,
    cond: dict[str, Any] | None,
    *,
    include_archived: bool,
    now: datetime,
    zone: Any,  # noqa: ANN401
) -> list[dict[str, Any]]:
    if entity == "spool":
        return await store.find_spools(cond, include_archived=include_archived, limit=10_000, now=now, zone=zone)
    rows = (
        (
            await db.execute(
                sqlalchemy.select(models.Filament)
                .options(joinedload(models.Filament.vendor))
                .order_by(models.Filament.id)
                .limit(10_000)
            )
        )
        .unique()
        .scalars()
        .all()
    )
    found = []
    for filament in rows:
        item = variables.filament_vars(filament, store.types.get("filament"), store.types.get("vendor"))
        if item is None:
            continue
        if cond is not None:
            try:
                if not conditions.evaluate(cond, variables.entity_context(filament=item), now=now, zone=zone).ok:
                    continue
            except expressions.ExpressionError:
                continue
        found.append(item)
    return found


async def _fired(db: AsyncSession, workflow_id: int, trigger_id: str) -> set[str]:
    rows = await db.execute(
        sqlalchemy.select(models.WorkflowFire.fire_key).where(
            models.WorkflowFire.workflow_id == workflow_id, models.WorkflowFire.trigger_id == trigger_id
        ),
    )
    return set(rows.scalars())


async def _mark(db: AsyncSession, workflow_id: int, trigger_id: str, key: str) -> bool:
    db.add(
        models.WorkflowFire(
            workflow_id=workflow_id,
            trigger_id=trigger_id,
            fire_key=key[:128],
            fired=datetime.utcnow().replace(microsecond=0),
        )
    )
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return False
    return True


async def fire_due(db: AsyncSession) -> int:
    """Record the runs of every time trigger that is due. Returns how many runs were recorded."""
    from spoolman.workflows import dispatcher  # noqa: PLC0415

    global _last_date_scan  # noqa: PLW0603
    rows = (
        (
            await db.execute(
                sqlalchemy.select(models.Workflow).where(models.Workflow.enabled.is_(True)).order_by(models.Workflow.id)
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        db.expunge(row)
    planned = [(row, dispatcher.load_definition(row)) for row in rows]
    planned = [(row, d) for row, d in planned if any(t["type"] in catalog.SCHEDULE_TRIGGERS for t in d["triggers"])]
    if not planned:
        return 0
    now = datetime.now(tz=timezone.utc).replace(microsecond=0)
    zone = await dispatcher.zone(db)
    scan_dates = _last_date_scan is None or now - _last_date_scan >= DATE_SCAN_EVERY
    if scan_dates:
        _last_date_scan = now
    store = Store(db, await variables.extra_types(db), {})
    recorded = 0
    for row, defn in planned:
        since = _utc(row.enabled_since or row.created)
        for trigger in defn["triggers"]:
            try:
                if trigger["type"] == "schedule.time":
                    recorded += await _fire_time(db, store, row, trigger, now, zone, since)
                elif trigger["type"] == "schedule.date_field" and scan_dates:
                    recorded += await _fire_dates(db, store, row, trigger, now, zone, since)
            except Exception:  # noqa: PERF203
                logger.exception("Time trigger %s of workflow %s failed.", trigger.get("id"), row.id)
                await db.rollback()
    return recorded


async def _fire_time(
    db: AsyncSession,
    store: Store,
    row: models.Workflow,
    trigger: dict[str, Any],
    now: datetime,
    zone: Any,  # noqa: ANN401
    since: datetime,
) -> int:
    from spoolman.workflows import dispatcher  # noqa: PLC0415

    cfg = trigger["config"]
    moment = last_moment(cfg, now, zone, since)
    if moment is None or moment < since:
        return 0
    key = "t:" + moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    if key in await _fired(db, row.id, trigger["id"]):
        return 0
    targets: list[tuple[str | None, int | None, dict[str, Any] | None]] = [(None, None, None)]
    entity = cfg.get("for_each", "once")
    if entity in ("spool", "filament"):
        found = await _records(
            db,
            store,
            entity,
            definition._normalize_condition(cfg.get("filter")),  # noqa: SLF001
            include_archived=bool(cfg.get("include_archived")),
            now=now,
            zone=zone,
        )
        targets = [(entity, int(r["id"]), r) for r in found[:MAX_TARGETS]]
    recorded = 0
    event = {"type": "schedule.time", "timestamp": moment, "scheduled_for": moment, "source": "schedule"}
    for entity_type, entity_id, _record in targets:
        done = await dispatcher.record_run(
            db,
            row,
            dedup_key=f"s:{row.id}:{trigger['id']}:{key}:{entity_id or 0}",
            trigger_type="schedule.time",
            trigger_id=trigger["id"],
            event_vars=event,
            source="schedule",
            entity_type=entity_type,
            entity_id=entity_id,
        )
        recorded += done is not None
    await _mark(db, row.id, trigger["id"], key)
    return recorded


async def _fire_dates(
    db: AsyncSession,
    store: Store,
    row: models.Workflow,
    trigger: dict[str, Any],
    now: datetime,
    zone: Any,  # noqa: ANN401
    since: datetime,
) -> int:
    from spoolman.workflows import dispatcher  # noqa: PLC0415

    cfg = trigger["config"]
    entity = cfg.get("entity", "spool") if cfg.get("entity") in ("spool", "filament") else "spool"
    path = str(cfg.get("field") or "")
    if not path:
        return 0
    found = await _records(
        db,
        store,
        entity,
        definition._normalize_condition(cfg.get("filter")),  # noqa: SLF001
        include_archived=bool(cfg.get("include_archived")),
        now=now,
        zone=zone,
    )
    fired = await _fired(db, row.id, trigger["id"])
    recorded = 0
    for record in found:
        value = _field_value(record, path)
        if value is None:
            continue
        due = due_for_date(cfg, value, now)
        if due is None:
            continue
        moment, count = due
        if moment < since:
            continue
        key = f"d:{entity}:{record['id']}:{_utc(value).strftime('%Y%m%dT%H%M%S')}:{count}"
        if key in fired:
            continue
        event = {
            "type": "schedule.date_field",
            "timestamp": moment,
            "scheduled_for": moment,
            "source": "schedule",
            "field": path,
            "date": _utc(value),
            "repetition": count,
        }
        done = await dispatcher.record_run(
            db,
            row,
            dedup_key=f"s:{row.id}:{trigger['id']}:{key}",
            trigger_type="schedule.date_field",
            trigger_id=trigger["id"],
            event_vars=event,
            source="schedule",
            entity_type=entity,
            entity_id=int(record["id"]),
        )
        recorded += done is not None
        await _mark(db, row.id, trigger["id"], key)
        if recorded >= MAX_TARGETS:
            break
    return recorded


def next_moments(cfg: dict[str, Any], now: datetime, zone: Any, anchor: datetime, count: int = 3) -> list[datetime]:  # noqa: ANN401
    """Return the next moments a time trigger is due, for the editor's preview."""
    moments: list[datetime] = []
    probe = _utc(now)
    horizon = probe + timedelta(days=400)
    step = timedelta(minutes=1)
    last = last_moment(cfg, probe, zone, anchor)
    # Walk forward: jump by days for daily-type schedules, by the interval for intervals.
    if cfg.get("repeat") == "interval":
        interval = executor._duration(cfg.get("interval"))  # noqa: SLF001
        if interval < timedelta(minutes=5):
            return []
        base = last or _utc(anchor)
        while len(moments) < count:
            base = base + interval
            if base > probe:
                moments.append(base)
        return moments
    probe = probe.replace(second=0) + step
    day_probe = probe
    while len(moments) < count and day_probe < horizon:
        candidate = last_moment(cfg, day_probe + timedelta(days=1), zone, anchor)
        if candidate is not None and candidate > _utc(now) and candidate != last and candidate not in moments:
            moments.append(candidate)
            last = candidate
        day_probe += timedelta(days=1)
        if cfg.get("repeat") == "once" and moments:
            break
    return sorted(moments)[:count]


async def prune(db: AsyncSession) -> None:
    """Forget fired schedule moments long past; date-field keys stay as long as the workflow."""
    await db.execute(
        sqlalchemy.delete(models.WorkflowFire).where(
            models.WorkflowFire.fire_key.like("t:%"),
            models.WorkflowFire.fired < datetime.utcnow() - TIME_FIRE_RETENTION,
        ),
    )
