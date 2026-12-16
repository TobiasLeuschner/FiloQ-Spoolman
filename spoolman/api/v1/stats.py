"""Statistics endpoints. The numbers are computed in spoolman.stats."""

from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Any, Final

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from spoolman import csvutil, stats
from spoolman.api.v1.models import Message, SpoolmanDateTime
from spoolman.auth.dependencies import require_level
from spoolman.auth.levels import Level
from spoolman.database.database import get_db_session

router = APIRouter(prefix="/stats", tags=["statistics"])

# ruff: noqa: D103

DEFAULT_RANGE_DAYS: Final = 30
DELIMITER_QUERY = Query(pattern="^(comma|semicolon|tab)$")


class DataQuality(BaseModel):
    history_since: SpoolmanDateTime | None = Field(
        None,
        description="When the server started recording history. Earlier consumption is unknown.",
    )
    partial: bool | None = Field(None, description="True when the range starts before history_since.")
    spools_without_price: int | None = Field(None, description="Spools whose value cannot be computed.")
    spools_without_weight: int | None = Field(None, description="Spools without a known full weight.")
    unvalued_consumption: float | None = Field(None, description="Consumption, grams, whose value is unknown.")
    consumption_without_printer: float | None = Field(None, description="Consumption, grams, without a printer.")


class InventoryStats(BaseModel):
    currency: str = Field(description="The configured currency, in which the amounts below are given.")
    active_spools: int
    archived_spools: int
    remaining_weight: float = Field(description="Filament left on the spools, grams.")
    initial_weight: float = Field(description="Filament the spools held when full, grams.")
    used_weight: float = Field(description="Used weight as stored on the spools, grams. Includes use before history.")
    stock_value: dict[str, float] = Field(description="Value of the remaining filament, per currency.")
    purchase_cost: dict[str, float] = Field(description="What all spools, archived ones too, cost, per currency.")
    average_price_per_kg: dict[str, float] = Field(description="Average price per kilogram, per currency.")
    nearly_empty_spools: int = Field(description="Active spools with less than low_threshold grams left.")
    empty_spools: int = Field(description="Spools, archived ones too, with nothing left.")
    unused_spools: int = Field(description="Active spools that were never used.")
    low_threshold: float
    data_quality: DataQuality


class ConsumptionBucket(BaseModel):
    consumed: float = Field(description="Grams.")
    cost: dict[str, float] = Field(description="Value of the consumption, per currency.")
    events: int
    unvalued: float = Field(description="Grams whose value is unknown.")


class SeriesPoint(ConsumptionBucket):
    period: str = Field(examples=["2026-12", "2026-W51", "2026-12-16", "2026"])
    start: date = Field(description="First local day of the period.")
    groups: dict[str, float] = Field(description="Consumption per group key, when group_by is set.")


class GroupEntry(ConsumptionBucket):
    key: str = Field(description="Group key. Empty for unknown.")
    label: str
    share: float = Field(description="Share of the total consumption, 0 to 1.")


class FilamentEntry(ConsumptionBucket):
    filament_id: int
    label: str


class PreviousPeriod(ConsumptionBucket):
    date_from: SpoolmanDateTime
    date_to: SpoolmanDateTime
    partial: bool


class ConsumptionStats(ConsumptionBucket):
    date_from: SpoolmanDateTime
    date_to: SpoolmanDateTime
    granularity: str
    time_zone: str
    group_by: str | None = None
    average_per_day: float | None = Field(None, description="Over the days the history covers.")
    average_per_month: float | None = None
    series: list[SeriesPoint]
    groups: list[GroupEntry]
    top_filaments: list[FilamentEntry]
    least_used_filaments: list[FilamentEntry] = Field(
        description="Filaments in stock, least used first, without those already in top_filaments.",
    )
    previous: PreviousPeriod | None = Field(None, description="The period of the same length before, if compare.")
    data_quality: DataQuality


class StockPoint(BaseModel):
    period: str
    start: date
    remaining_weight: float | None = Field(None, description="Null before the history started.")
    value: dict[str, float] | None = None


class StockStats(BaseModel):
    date_from: SpoolmanDateTime
    date_to: SpoolmanDateTime
    granularity: str
    time_zone: str
    currency: str
    series: list[StockPoint]
    data_quality: DataQuality


class SpoolValue(BaseModel):
    spool_id: int
    filament: str | None = None
    location: str | None = None
    remaining_weight: float | None = None
    value: float | None = None
    currency: str


def _split(value: str | None) -> list[str]:
    return [part.strip() for part in (value or "").split(",") if part.strip()]


def _ints(value: str | None) -> set[int]:
    try:
        return {int(part) for part in _split(value)}
    except ValueError as exc:
        raise stats.StatsError("Expected a comma-separated list of ids.") from exc


class FilterParams:
    """The filters every statistic understands."""

    def __init__(
        self,
        vendor_id: Annotated[str | None, Query(description="Comma-separated vendor ids.")] = None,
        material: Annotated[str | None, Query(description="Comma-separated materials, case ignored.")] = None,
        color: Annotated[str | None, Query(description="Comma-separated color hex codes.")] = None,
        location: Annotated[str | None, Query(description="Comma-separated locations.")] = None,
        printer: Annotated[str | None, Query(description="Comma-separated printers (consumption only).")] = None,
        filament_id: Annotated[str | None, Query(description="Comma-separated filament ids.")] = None,
    ) -> None:
        """Collect the raw filter values."""
        self.raw = (vendor_id, material, color, location, printer, filament_id)

    def build(self) -> stats.Filters:
        """Parse the filters."""
        vendor_id, material, color, location, printer, filament_id = self.raw
        return stats.Filters(
            vendor_ids=_ints(vendor_id),
            materials={m.lower() for m in _split(material)},
            colors={c.lower().lstrip("#") for c in _split(color)},
            locations=set(_split(location)),
            printers=set(_split(printer)),
            filament_ids=_ints(filament_id),
        )


class RangeParams:
    """Time range, granularity and time zone."""

    def __init__(
        self,
        date_from: Annotated[datetime | None, Query(description="Start, inclusive. Default: 30 days ago.")] = None,
        date_to: Annotated[datetime | None, Query(description="End, exclusive. Default: now.")] = None,
        granularity: Annotated[str, Query(pattern="^(day|week|month|year)$")] = "day",
        tz: Annotated[str | None, Query(description="IANA time zone for the periods, e.g. Europe/Berlin.")] = None,
    ) -> None:
        """Collect the range."""
        self.date_from, self.date_to, self.granularity, self.tz = date_from, date_to, granularity, tz

    def resolve(self) -> tuple[datetime, datetime, str, Any]:
        """Return the range as naive UTC, the granularity and the zone."""

        def naive(value: datetime) -> datetime:
            if value.tzinfo is not None:
                value = value.astimezone(timezone.utc).replace(tzinfo=None)
            return value

        # Without an end, up to and including the current second: the end is exclusive, and
        # consumption booked a moment ago belongs in "the last 30 days".
        end = naive(self.date_to) if self.date_to else datetime.utcnow().replace(microsecond=0) + timedelta(seconds=1)
        start = naive(self.date_from) if self.date_from else end - timedelta(days=DEFAULT_RANGE_DAYS)
        return start, end, self.granularity, stats.parse_zone(self.tz)


def _bad_request(exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=400, content={"message": str(exc)})


@router.get(
    "/inventory",
    name="Get inventory statistics",
    description="Counts, weights and value of the spools as they are now.",
    response_model=InventoryStats,
    responses={400: {"model": Message}},
    dependencies=[Depends(require_level(Level.READ))],
)
async def get_inventory(  # noqa: ANN201
    db: Annotated[AsyncSession, Depends(get_db_session)],
    filters: Annotated[FilterParams, Depends()],
    include_archived: bool = False,  # noqa: FBT001, FBT002
):
    try:
        return await stats.inventory(db, filters.build(), include_archived=include_archived)
    except stats.StatsError as exc:
        return _bad_request(exc)


@router.get(
    "/consumption",
    name="Get consumption and cost statistics",
    description=(
        "Consumption recorded in the spool history and its value, per period and optionally per group "
        "(material, vendor, color, printer, location, filament, source), with the most and least used "
        "filaments and, with compare=true, the period of the same length before. Only the consumption "
        "category counts; corrections, stocktake differences and refills do not."
    ),
    response_model=ConsumptionStats,
    responses={400: {"model": Message}},
    dependencies=[Depends(require_level(Level.READ))],
)
async def get_consumption(  # noqa: ANN201
    db: Annotated[AsyncSession, Depends(get_db_session)],
    filters: Annotated[FilterParams, Depends()],
    time_range: Annotated[RangeParams, Depends()],
    group_by: Annotated[str | None, Query(pattern=f"^({'|'.join(stats.GROUPS)})$")] = None,
    compare: bool = False,  # noqa: FBT001, FBT002
):
    try:
        start, end, granularity, zone = time_range.resolve()
        return await stats.consumption(
            db,
            start=start,
            end=end,
            granularity=granularity,
            zone=zone,
            filters=filters.build(),
            group_by=group_by,
            compare=compare,
        )
    except stats.StatsError as exc:
        return _bad_request(exc)


@router.get(
    "/stock",
    name="Get stock development",
    description=(
        "Remaining filament and its value at the end of each period, worked back from the current stock with "
        "the recorded history. Periods before the history started have null values."
    ),
    response_model=StockStats,
    responses={400: {"model": Message}},
    dependencies=[Depends(require_level(Level.READ))],
)
async def get_stock(  # noqa: ANN201
    db: Annotated[AsyncSession, Depends(get_db_session)],
    filters: Annotated[FilterParams, Depends()],
    time_range: Annotated[RangeParams, Depends()],
):
    try:
        start, end, granularity, zone = time_range.resolve()
        return await stats.stock_history(
            db,
            start=start,
            end=end,
            granularity=granularity,
            zone=zone,
            filters=filters.build(),
        )
    except stats.StatsError as exc:
        return _bad_request(exc)


@router.get(
    "/spool-values",
    name="Get the value of each spool",
    description="The remaining weight and its value for every active spool.",
    response_model=list[SpoolValue],
    responses={400: {"model": Message}},
    dependencies=[Depends(require_level(Level.READ))],
)
async def get_spool_values(  # noqa: ANN201
    db: Annotated[AsyncSession, Depends(get_db_session)],
    filters: Annotated[FilterParams, Depends()],
):
    try:
        return await stats.spool_values(db, filters.build())
    except stats.StatsError as exc:
        return _bad_request(exc)


def _money(amounts: dict[str, float] | None) -> str:
    return "; ".join(f"{value:.2f} {cur}" for cur, value in sorted((amounts or {}).items()))


@router.get(
    "/export",
    name="Export statistics as CSV",
    description=(
        "One statistic as CSV: report=consumption (per period), groups (per group_by), stock (per period), "
        "spool-values or inventory. Takes the same parameters as the statistic."
    ),
    responses={400: {"model": Message}},
    dependencies=[Depends(require_level(Level.READ, allow_anonymous=False))],
)
async def export_stats(  # noqa: ANN201
    db: Annotated[AsyncSession, Depends(get_db_session)],
    filters: Annotated[FilterParams, Depends()],
    time_range: Annotated[RangeParams, Depends()],
    report: Annotated[str, Query(pattern="^(consumption|groups|stock|spool-values|inventory)$")] = "consumption",
    group_by: Annotated[str | None, Query(pattern=f"^({'|'.join(stats.GROUPS)})$")] = None,
    delimiter: Annotated[str, DELIMITER_QUERY] = "comma",
    bom: bool = False,  # noqa: FBT001, FBT002
):
    try:
        parsed = filters.build()
        start, end, granularity, zone = time_range.resolve()
        if report == "inventory":
            data = await stats.inventory(db, parsed)
            rows = [[key, _money(value) if isinstance(value, dict) else value] for key, value in data.items()]
            rows = [r for r in rows if r[0] != "data_quality"]
            return csvutil.response("inventory.csv", ["metric", "value"], rows, delimiter=delimiter, bom=bom)
        if report == "spool-values":
            values = await stats.spool_values(db, parsed)
            header = ["spool_id", "filament", "location", "remaining_weight", "value", "currency"]
            rows = [[v[h] for h in header] for v in values]
            return csvutil.response("spool-values.csv", header, rows, delimiter=delimiter, bom=bom)
        if report == "stock":
            data = await stats.stock_history(
                db, start=start, end=end, granularity=granularity, zone=zone, filters=parsed
            )
            rows = [
                [p["period"], p["start"].isoformat(), p["remaining_weight"], _money(p["value"])] for p in data["series"]
            ]
            return csvutil.response(
                "stock.csv",
                ["period", "start", "remaining_weight", "value"],
                rows,
                delimiter=delimiter,
                bom=bom,
            )
        data = await stats.consumption(
            db,
            start=start,
            end=end,
            granularity=granularity,
            zone=zone,
            filters=parsed,
            group_by=group_by if report == "groups" else None,
            compare=False,
        )
        if report == "groups":
            if group_by is None:
                raise stats.StatsError("report=groups needs group_by.")  # noqa: TRY301
            rows = [
                [g["key"], g["label"], g["consumed"], g["share"], _money(g["cost"]), g["unvalued"]]
                for g in data["groups"]
            ]
            return csvutil.response(
                f"consumption-by-{group_by}.csv",
                [group_by, "label", "consumed", "share", "cost", "unvalued"],
                rows,
                delimiter=delimiter,
                bom=bom,
            )
        rows = [
            [p["period"], p["start"].isoformat(), p["consumed"], _money(p["cost"]), p["events"], p["unvalued"]]
            for p in data["series"]
        ]
        return csvutil.response(
            "consumption.csv",
            ["period", "start", "consumed", "cost", "events", "unvalued"],
            rows,
            delimiter=delimiter,
            bom=bom,
        )
    except stats.StatsError as exc:
        return _bad_request(exc)
