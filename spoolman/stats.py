"""Inventory, consumption and cost statistics.

Computed here, once, for the web client and the FiloQ app alike, so both show the same
numbers. Two sources:

* the spool table, for the inventory as it is now (counts, weights, value), and
* the spool history (spoolman.database.spool_event), for everything over time.

Rules that keep the numbers honest:

* Only history entries in the ``consumption`` category count as consumption. Weight
  corrections, stocktake differences and refills never do.
* Amounts are kept per currency. Spoolman has one currency setting, but it can be changed, and
  history entries keep the currency they were valued in; amounts in different currencies are
  never added up.
* Anything before ``spool_history_since`` is unknown. A period that starts earlier is flagged as
  partial, and averages are taken over the covered days only.
* Missing data is counted and reported (spools without price or weight, consumption that could
  not be valued) rather than silently treated as zero.

The queries select plain columns rather than ORM objects, and the aggregation runs in Python:
grouping by local calendar periods needs time zone arithmetic that differs across SQLite,
PostgreSQL, MySQL and CockroachDB. Consumption entries are merged per print
(spoolman.database.spool_event.MERGE_WINDOW), which keeps the row counts small even for
installations with thousands of spools.
"""

import math
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import sqlalchemy
from sqlalchemy.ext.asyncio import AsyncSession

from spoolman.database import models, spool_event
from spoolman.database import setting as db_setting
from spoolman.notifications import thresholds as spool_thresholds

GRANULARITIES: Final = ("day", "week", "month", "year")
GROUPS: Final = ("material", "vendor", "color", "printer", "location", "filament", "source")
# Most periods a series may have, so a day-by-day series over decades cannot be requested.
MAX_PERIODS: Final = 1500
TOP: Final = 10
UNKNOWN: Final = ""

# A spool with less than this left is used up (spoolman.database.spool.EMPTY_WEIGHT).
EMPTY_WEIGHT: Final = 0.05
DEFAULT_LOW_THRESHOLD: Final = 100.0


class StatsError(ValueError):
    """A statistics request that cannot be answered as asked."""


def parse_zone(name: str | None) -> ZoneInfo | timezone:
    """Resolve an IANA time zone name; UTC when none is given."""
    if not name or name.upper() == "UTC":
        return timezone.utc
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise StatsError(f"Unknown time zone '{name}'.") from exc


@dataclass
class Filters:
    """Narrow statistics down. Empty fields do not filter."""

    vendor_ids: set[int] = field(default_factory=set)
    materials: set[str] = field(default_factory=set)
    colors: set[str] = field(default_factory=set)
    locations: set[str] = field(default_factory=set)
    printers: set[str] = field(default_factory=set)
    filament_ids: set[int] = field(default_factory=set)

    def matches_filament(self, info: "FilamentInfo | None") -> bool:
        """Check the filament-level filters."""
        if self.filament_ids and (info is None or info.id not in self.filament_ids):
            return False
        if self.vendor_ids and (info is None or info.vendor_id not in self.vendor_ids):
            return False
        if self.materials and (info is None or (info.material or "").lower() not in self.materials):
            return False
        return not (self.colors and (info is None or (info.color or "").lower() not in self.colors))


@dataclass
class FilamentInfo:
    """What grouping and filtering need of a filament."""

    id: int
    name: str
    material: str | None
    vendor_id: int | None
    vendor: str | None
    color: str | None
    price: float | None
    weight: float | None

    @property
    def label(self) -> str:
        """Name the filament: vendor, name and material."""
        return " ".join(p for p in (self.vendor, self.name, self.material) if p) or f"#{self.id}"

    @property
    def price_per_gram(self) -> float | None:
        """Return the value of one gram, from the filament's price and weight."""
        if self.price is None or not self.weight or self.weight <= 0:
            return None
        return self.price / self.weight


async def _filaments(db: AsyncSession) -> dict[int, FilamentInfo]:
    rows = await db.execute(
        sqlalchemy.select(
            models.Filament.id,
            models.Filament.name,
            models.Filament.material,
            models.Filament.vendor_id,
            models.Vendor.name,
            models.Filament.color_hex,
            models.Filament.multi_color_hexes,
            models.Filament.price,
            models.Filament.weight,
        ).outerjoin(models.Vendor, models.Vendor.id == models.Filament.vendor_id),
    )
    result = {}
    for fid, name, material, vendor_id, vendor, color, multi, price, weight in rows.all():
        first_color = color or (multi.split(",")[0] if multi else None)
        result[fid] = FilamentInfo(
            id=fid,
            name=name or "",
            material=material,
            vendor_id=vendor_id,
            vendor=vendor,
            color=first_color.lower() if first_color else None,
            price=price,
            weight=weight,
        )
    return result


async def currency(db: AsyncSession) -> str:
    """Return the configured currency."""
    value = await db_setting.get_value(db, "currency")
    return str(value) if value else "EUR"


async def low_threshold(db: AsyncSession) -> float:
    """Return the global "nearly empty" threshold, grams."""
    value = await db_setting.get_value(db, "low_spool_threshold")
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return DEFAULT_LOW_THRESHOLD
    return number if math.isfinite(number) and number >= 0 else DEFAULT_LOW_THRESHOLD


# Inventory.


@dataclass
class SpoolRow:
    """A spool, reduced to what the inventory needs."""

    id: int
    filament: FilamentInfo | None
    archived: bool
    location: str | None
    used_weight: float
    full_weight: float | None
    price: float | None
    first_used: datetime | None
    registered: datetime

    @property
    def remaining(self) -> float | None:
        """Return the remaining filament, never below zero."""
        return None if self.full_weight is None else max(self.full_weight - self.used_weight, 0.0)

    @property
    def price_per_gram(self) -> float | None:
        """Return the value of one gram: the spool's price for its weight, else the filament's."""
        if self.price is not None and self.full_weight and self.full_weight > 0:
            return self.price / self.full_weight
        return self.filament.price_per_gram if self.filament is not None else None

    @property
    def purchase_price(self) -> float | None:
        """Return what the spool cost: its own price, else the filament's price for its weight."""
        if self.price is not None:
            return self.price
        ppg = self.filament.price_per_gram if self.filament is not None else None
        return ppg * self.full_weight if ppg is not None and self.full_weight else None


async def spool_rows(db: AsyncSession, filaments: dict[int, FilamentInfo] | None = None) -> list[SpoolRow]:
    """Load every spool as a SpoolRow."""
    filaments = filaments if filaments is not None else await _filaments(db)
    rows = await db.execute(
        sqlalchemy.select(
            models.Spool.id,
            models.Spool.filament_id,
            models.Spool.archived,
            models.Spool.location,
            models.Spool.used_weight,
            models.Spool.initial_weight,
            models.Spool.price,
            models.Spool.first_used,
            models.Spool.registered,
        ),
    )
    result = []
    for sid, fid, archived, location, used, initial, price, first_used, registered in rows.all():
        info = filaments.get(fid)
        full = initial if initial is not None else (info.weight if info is not None else None)
        result.append(
            SpoolRow(
                id=sid,
                filament=info,
                archived=bool(archived),
                location=location,
                used_weight=used or 0.0,
                full_weight=full,
                price=price,
                first_used=first_used,
                registered=registered,
            ),
        )
    return result


def _add(target: dict[str, float], key: str, value: float | None) -> None:
    if value is not None and math.isfinite(value):
        target[key] = target.get(key, 0.0) + value


async def inventory(db: AsyncSession, filters: Filters, *, include_archived: bool = False) -> dict[str, Any]:
    """Compute the inventory key figures."""
    cur = await currency(db)
    threshold = await low_threshold(db)
    limits = await spool_thresholds.load(db)
    spools = [
        s
        for s in await spool_rows(db)
        if filters.matches_filament(s.filament) and (not filters.locations or (s.location or "") in filters.locations)
    ]
    active = [s for s in spools if not s.archived]
    scope = spools if include_archived else active

    remaining = sum(s.remaining or 0.0 for s in scope)
    full = sum(s.full_weight or 0.0 for s in scope)
    stock_value: dict[str, float] = {}
    purchase: dict[str, float] = {}
    priced_weight = 0.0
    priced_amount = 0.0
    for s in scope:
        ppg = s.price_per_gram
        if ppg is not None and s.remaining is not None:
            _add(stock_value, cur, ppg * s.remaining)
    for s in spools:
        price = s.purchase_price
        if price is not None:
            _add(purchase, cur, price)
            if s.full_weight:
                priced_weight += s.full_weight
                priced_amount += price

    return {
        "currency": cur,
        "active_spools": len(active),
        "archived_spools": len(spools) - len(active),
        "remaining_weight": remaining,
        "initial_weight": full,
        "used_weight": sum(s.used_weight for s in scope),
        "stock_value": stock_value,
        "purchase_cost": purchase,
        "average_price_per_kg": {cur: priced_amount / priced_weight * 1000} if priced_weight else {},
        "nearly_empty_spools": sum(
            1
            for s in active
            if s.remaining is not None
            and EMPTY_WEIGHT
            <= s.remaining
            < limits.for_spool(s.id, s.filament.id if s.filament else None, s.filament.material if s.filament else None)
        ),
        "empty_spools": sum(1 for s in spools if s.remaining is not None and s.remaining < EMPTY_WEIGHT),
        "unused_spools": sum(1 for s in active if s.used_weight <= 0 and s.first_used is None),
        "low_threshold": threshold,
        "data_quality": {
            "spools_without_price": sum(1 for s in scope if s.price_per_gram is None),
            "spools_without_weight": sum(1 for s in scope if s.full_weight is None),
            "history_since": await spool_event.history_since(db),
        },
    }


async def spool_values(db: AsyncSession, filters: Filters) -> list[dict[str, Any]]:
    """List the value of each active spool's remaining filament."""
    cur = await currency(db)
    result = []
    for s in await spool_rows(db):
        if s.archived or not filters.matches_filament(s.filament):
            continue
        if filters.locations and (s.location or "") not in filters.locations:
            continue
        ppg = s.price_per_gram
        result.append(
            {
                "spool_id": s.id,
                "filament": s.filament.label if s.filament is not None else None,
                "location": s.location,
                "remaining_weight": s.remaining,
                "value": ppg * s.remaining if ppg is not None and s.remaining is not None else None,
                "currency": cur,
            },
        )
    return result


# Periods.


def period_key(moment: datetime, granularity: str) -> str:
    """Name the local calendar period a moment falls into."""
    if granularity == "day":
        return moment.strftime("%Y-%m-%d")
    if granularity == "week":
        year, week, _ = moment.isocalendar()
        return f"{year}-W{week:02d}"
    if granularity == "month":
        return moment.strftime("%Y-%m")
    return moment.strftime("%Y")


def _step(day: date, granularity: str) -> date:
    if granularity == "day":
        return day + timedelta(days=1)
    if granularity == "week":
        return day + timedelta(days=7)
    if granularity == "month":
        return date(day.year + (day.month == 12), day.month % 12 + 1, 1)  # noqa: PLR2004
    return date(day.year + 1, 1, 1)


def _period_start(day: date, granularity: str) -> date:
    if granularity == "week":
        return day - timedelta(days=day.weekday())
    if granularity == "month":
        return day.replace(day=1)
    if granularity == "year":
        return day.replace(month=1, day=1)
    return day


def periods(start: datetime, end: datetime, granularity: str, zone: ZoneInfo | timezone) -> list[tuple[str, date]]:
    """List every period between two UTC moments, in local time: key and first day."""
    first = start.replace(tzinfo=timezone.utc).astimezone(zone).date()
    last = (end - timedelta(microseconds=1)).replace(tzinfo=timezone.utc).astimezone(zone).date()
    day = _period_start(first, granularity)
    result = []
    while day <= last:
        result.append((period_key(datetime.combine(day, datetime.min.time()), granularity), day))
        if len(result) > MAX_PERIODS:
            raise StatsError("Too many periods; choose a coarser granularity or a shorter range.")
        day = _step(day, granularity)
    return result


def local(moment: datetime, zone: ZoneInfo | timezone) -> datetime:
    """Convert a stored naive UTC moment to local time."""
    return moment.replace(tzinfo=timezone.utc).astimezone(zone)


# Consumption and costs.


@dataclass
class Bucket:
    """Consumption summed over something."""

    consumed: float = 0.0
    cost: dict[str, float] = field(default_factory=dict)
    events: int = 0
    unvalued: float = 0.0

    def add(self, consumed: float, cost: float | None, cur: str | None) -> None:
        """Add one consumption entry."""
        self.consumed += consumed
        self.events += 1
        if cost is not None and cur:
            _add(self.cost, cur, cost)
        else:
            self.unvalued += consumed

    def as_dict(self) -> dict[str, Any]:
        """Serialise."""
        return {"consumed": self.consumed, "cost": self.cost, "events": self.events, "unvalued": self.unvalued}


@dataclass
class ConsumptionRow:
    """A consumption entry, reduced to what the statistics need."""

    date: datetime
    consumed: float
    cost: float | None
    currency: str | None
    filament: FilamentInfo | None
    printer: str | None
    location: str | None
    source: str


async def consumption_rows(
    db: AsyncSession,
    start: datetime,
    end: datetime,
    filters: Filters,
    filaments: dict[int, FilamentInfo],
) -> list[ConsumptionRow]:
    """Load the consumption entries in [start, end) that match the filters."""
    rows = await db.execute(
        sqlalchemy.select(
            models.SpoolEvent.date,
            models.SpoolEvent.consumed,
            models.SpoolEvent.cost,
            models.SpoolEvent.currency,
            models.SpoolEvent.filament_id,
            models.SpoolEvent.printer,
            models.SpoolEvent.location,
            models.SpoolEvent.source,
        ).where(
            models.SpoolEvent.category == spool_event.CONSUMPTION,
            models.SpoolEvent.consumed.is_not(None),
            models.SpoolEvent.date >= start,
            models.SpoolEvent.date < end,
        ),
    )
    result = []
    for moment, consumed, cost, cur, fid, printer, location, source in rows.all():
        info = filaments.get(fid) if fid is not None else None
        if not filters.matches_filament(info):
            continue
        if filters.locations and (location or "") not in filters.locations:
            continue
        if filters.printers and (printer or "") not in filters.printers:
            continue
        result.append(ConsumptionRow(moment, consumed or 0.0, cost, cur, info, printer, location, source))
    return result


def group_key(row: ConsumptionRow, group_by: str) -> tuple[str, str]:  # noqa: PLR0911
    """Return the group a consumption entry belongs to: key and label."""
    info = row.filament
    if group_by == "material":
        value = (info.material if info else None) or UNKNOWN
        return value.lower(), value
    if group_by == "vendor":
        if info is None or info.vendor_id is None:
            return UNKNOWN, UNKNOWN
        return str(info.vendor_id), info.vendor or UNKNOWN
    if group_by == "color":
        value = (info.color if info else None) or UNKNOWN
        return value, value
    if group_by == "printer":
        return row.printer or UNKNOWN, row.printer or UNKNOWN
    if group_by == "location":
        return row.location or UNKNOWN, row.location or UNKNOWN
    if group_by == "source":
        return row.source, row.source
    if info is None:
        return UNKNOWN, UNKNOWN
    return str(info.id), info.label


def _total(rows: Iterable[ConsumptionRow]) -> Bucket:
    bucket = Bucket()
    for row in rows:
        bucket.add(row.consumed, row.cost, row.currency)
    return bucket


async def consumption(
    db: AsyncSession,
    *,
    start: datetime,
    end: datetime,
    granularity: str,
    zone: ZoneInfo | timezone,
    filters: Filters,
    group_by: str | None,
    compare: bool,
) -> dict[str, Any]:
    """Compute consumption and its value over a range, by period and optionally by group."""
    if granularity not in GRANULARITIES:
        raise StatsError(f"granularity must be one of: {', '.join(GRANULARITIES)}.")
    if group_by is not None and group_by not in GROUPS:
        raise StatsError(f"group_by must be one of: {', '.join(GROUPS)}.")
    if end <= start:
        raise StatsError("date_to must be after date_from.")

    filaments = await _filaments(db)
    rows = await consumption_rows(db, start, end, filters, filaments)
    period_list = periods(start, end, granularity, zone)

    series: dict[str, Bucket] = {key: Bucket() for key, _ in period_list}
    series_groups: dict[str, dict[str, float]] = {key: {} for key, _ in period_list}
    groups: dict[str, Bucket] = defaultdict(Bucket)
    labels: dict[str, str] = {}
    by_filament: dict[int, Bucket] = defaultdict(Bucket)
    for row in rows:
        key = period_key(local(row.date, zone), granularity)
        bucket = series.setdefault(key, Bucket())
        bucket.add(row.consumed, row.cost, row.currency)
        if group_by is not None:
            gkey, glabel = group_key(row, group_by)
            groups[gkey].add(row.consumed, row.cost, row.currency)
            labels[gkey] = glabel
            series_groups.setdefault(key, {})[gkey] = series_groups.get(key, {}).get(gkey, 0.0) + row.consumed
        if row.filament is not None:
            by_filament[row.filament.id].add(row.consumed, row.cost, row.currency)

    total = _total(rows)
    since = await spool_event.history_since(db)
    # Consumption from before the history started (imported or dated back) is real data too:
    # the covered range starts at the earliest event if that is earlier.
    covered_since = min(since, *(row.date for row in rows)) if since is not None and rows else since
    covered_start = max(start, covered_since) if covered_since is not None else start
    covered_days = max((end - covered_start).total_seconds() / 86400, 0.0)

    previous = None
    if compare:
        length = end - start
        previous_rows = await consumption_rows(db, start - length, start, filters, filaments)
        previous = {
            "date_from": start - length,
            "date_to": start,
            **_total(previous_rows).as_dict(),
            "partial": since is not None and start - length < since,
        }

    group_list = []
    if group_by is not None:
        for gkey, bucket in sorted(groups.items(), key=lambda item: -item[1].consumed):
            group_list.append(
                {
                    "key": gkey,
                    "label": labels[gkey],
                    "share": bucket.consumed / total.consumed if total.consumed else 0.0,
                    **bucket.as_dict(),
                },
            )

    ranked = sorted(by_filament.items(), key=lambda item: -item[1].consumed)
    top = [
        {"filament_id": fid, "label": filaments[fid].label, **bucket.as_dict()}
        for fid, bucket in ranked[:TOP]
        if fid in filaments
    ]
    # Least used: filaments that are in stock, including those not used at all in the range.
    # One already listed as most used is left out, so no filament shows up in both lists.
    in_top = {entry["filament_id"] for entry in top}
    in_stock = {s.filament.id for s in await spool_rows(db, filaments) if not s.archived and s.filament is not None}
    least = sorted(
        (
            {"filament_id": fid, "label": filaments[fid].label, **by_filament.get(fid, Bucket()).as_dict()}
            for fid in in_stock - in_top
            if filters.matches_filament(filaments[fid])
        ),
        key=lambda item: (item["consumed"], item["label"]),
    )[:TOP]

    return {
        "date_from": start,
        "date_to": end,
        "granularity": granularity,
        "time_zone": str(zone),
        "group_by": group_by,
        **total.as_dict(),
        "average_per_day": total.consumed / covered_days if covered_days else None,
        "average_per_month": total.consumed / covered_days * 30.4375 if covered_days else None,
        "series": [
            {"period": key, "start": first_day, **series[key].as_dict(), "groups": series_groups.get(key, {})}
            for key, first_day in period_list
        ],
        "groups": group_list,
        "top_filaments": top,
        "least_used_filaments": least,
        "previous": previous,
        "data_quality": {
            "history_since": since,
            "partial": since is None or start < since,
            "unvalued_consumption": total.unvalued,
            "consumption_without_printer": sum(r.consumed for r in rows if not r.printer),
        },
    }


# Stock development.


async def stock_history(
    db: AsyncSession,
    *,
    start: datetime,
    end: datetime,
    granularity: str,
    zone: ZoneInfo | timezone,
    filters: Filters,
) -> dict[str, Any]:
    """Compute the remaining stock (weight and value) at the end of each period.

    Worked backwards from the spools as they are now, undoing the recorded weight changes that
    happened later. Before ``spool_history_since`` that is not possible: those periods are
    returned with null values instead of guesses. Location and printer filters do not apply,
    since a spool's stock is not tied to where it was at the time.
    """
    if granularity not in GRANULARITIES:
        raise StatsError(f"granularity must be one of: {', '.join(GRANULARITIES)}.")
    if end <= start:
        raise StatsError("date_to must be after date_from.")
    cur = await currency(db)
    filaments = await _filaments(db)
    spools = [s for s in await spool_rows(db, filaments) if filters.matches_filament(s.filament)]
    ppg_by_spool = {s.id: s.price_per_gram for s in spools}
    weight_now = sum(s.remaining or 0.0 for s in spools)
    value_now = sum((s.remaining or 0.0) * (s.price_per_gram or 0.0) for s in spools)

    rows = await db.execute(
        sqlalchemy.select(
            models.SpoolEvent.date,
            models.SpoolEvent.date_end,
            models.SpoolEvent.weight_delta,
            models.SpoolEvent.spool_id,
            models.SpoolEvent.filament_id,
        ).where(models.SpoolEvent.weight_delta.is_not(None), models.SpoolEvent.date >= start),
    )
    changes: list[tuple[datetime, float, float]] = []
    for moment, moment_end, delta, spool_id, fid in rows.all():
        info = filaments.get(fid) if fid is not None else None
        if not filters.matches_filament(info):
            continue
        ppg = ppg_by_spool.get(spool_id) if spool_id is not None else None
        if ppg is None and info is not None:
            ppg = info.price_per_gram
        changes.append((moment_end or moment, delta, delta * (ppg or 0.0)))
    changes.sort(key=lambda item: item[0], reverse=True)

    since = await spool_event.history_since(db)
    points = []
    now = datetime.utcnow()
    weight, value = weight_now, value_now
    index = 0
    for key, first_day in reversed(periods(start, end, granularity, zone)):
        period_end_local = datetime.combine(_step(first_day, granularity), datetime.min.time())
        if isinstance(zone, ZoneInfo):
            period_end_local = period_end_local.replace(tzinfo=zone)
        else:
            period_end_local = period_end_local.replace(tzinfo=timezone.utc)
        boundary = min(period_end_local.astimezone(timezone.utc).replace(tzinfo=None), now)
        while index < len(changes) and changes[index][0] >= boundary:
            weight -= changes[index][1]
            value -= changes[index][2]
            index += 1
        known = since is None or boundary >= since
        points.append(
            {
                "period": key,
                "start": first_day,
                "remaining_weight": weight if known else None,
                "value": {cur: value} if known else None,
            },
        )
    points.reverse()
    return {
        "date_from": start,
        "date_to": end,
        "granularity": granularity,
        "time_zone": str(zone),
        "currency": cur,
        "series": points,
        "data_quality": {"history_since": since, "partial": since is None or start < since},
    }
