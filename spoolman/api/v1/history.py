"""Spool history endpoints. See spoolman.database.spool_event for what is recorded."""

import json
from datetime import datetime
from typing import Annotated, Any, Final

from fastapi import APIRouter, Depends, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from spoolman import csvutil
from spoolman.api.v1.models import (
    Message,
    SpoolHistoryCommentUpdate,
    SpoolHistoryCreate,
    SpoolHistoryEvent,
    SpoolHistorySummary,
    WeightPoint,
)
from spoolman.auth.dependencies import require_level
from spoolman.auth.levels import Level
from spoolman.database import spool as spool_db
from spoolman.database import spool_event
from spoolman.database.database import get_db_session

router = APIRouter(tags=["history"])

# ruff: noqa: D103

MAX_LIMIT: Final = 1000

CSV_COLUMNS: Final = (
    "id",
    "date",
    "date_end",
    "spool_id",
    "spool_label",
    "filament_id",
    "event_type",
    "category",
    "field",
    "old_value",
    "new_value",
    "weight_delta",
    "consumed",
    "cost",
    "currency",
    "remaining_weight",
    "location",
    "source",
    "actor_kind",
    "actor_name",
    "client",
    "printer",
    "job",
    "comment",
    "batch_id",
    "merged_count",
)


def _split(value: str | None) -> list[str] | None:
    if not value:
        return None
    return [part.strip() for part in value.split(",") if part.strip()]


def _naive(value: datetime | None) -> datetime | None:
    """Convert to naive UTC, the way dates are stored."""
    if value is None or value.tzinfo is None:
        return value
    from spoolman.database.spool import utc_timezone_naive  # noqa: PLC0415

    return utc_timezone_naive(value)


class HistoryFilters:
    """Query parameters shared by the listing and the export."""

    def __init__(
        self,
        event_type: Annotated[str | None, Query(description="Comma-separated event types.")] = None,
        category: Annotated[str | None, Query(description="Comma-separated categories.")] = None,
        source: Annotated[str | None, Query(description="Comma-separated sources.")] = None,
        printer: Annotated[str | None, Query(description="Only entries of this printer.")] = None,
        batch_id: Annotated[str | None, Query(description="Only entries of one import or bulk change.")] = None,
        date_from: Annotated[datetime | None, Query(description="From this time on, inclusive.")] = None,
        date_to: Annotated[datetime | None, Query(description="Before this time, exclusive.")] = None,
    ) -> None:
        """Collect the filters."""
        self.values: dict[str, Any] = {
            "event_types": _split(event_type),
            "categories": _split(category),
            "sources": _split(source),
            "printer": printer,
            "batch_id": batch_id,
            "date_from": _naive(date_from),
            "date_to": _naive(date_to),
        }


def _with_label(event: SpoolHistoryEvent, names: dict[int, str]) -> SpoolHistoryEvent:
    """Name the spool of an entry whose spool still exists; a deleted spool's entries carry their name."""
    if event.spool_id is not None and event.spool_id in names:
        event.spool_label = names[event.spool_id]
    return event


async def _listing(
    db: AsyncSession,
    filters: HistoryFilters,
    limit: int,
    offset: int,
    order: str,
    **scope: Any,  # noqa: ANN401
) -> JSONResponse:
    items, total = await spool_event.find(
        db,
        limit=limit,
        offset=offset,
        ascending=order == "asc",
        **filters.values,
        **scope,
    )
    names = await spool_event.labels(db, sorted({i.spool_id for i in items if i.spool_id is not None}))
    return JSONResponse(
        content=jsonable_encoder([_with_label(SpoolHistoryEvent.from_db(i), names) for i in items], exclude_none=True),
        headers={"x-total-count": str(total)},
    )


def _csv_rows(values: dict[str, Any]):  # noqa: ANN202
    """Yield the CSV rows from a session of their own.

    The request's session may be closed before a streamed body is sent, so the stream cannot
    borrow it.
    """

    async def rows():  # noqa: ANN202
        generator = get_db_session()
        db = await anext(generator)
        try:
            names = await spool_event.labels(db, [values["spool_id"]] if values.get("spool_id") else None)
            async for event in spool_event.stream(db, **values):
                data = _with_label(SpoolHistoryEvent.from_db(event), names).model_dump()
                for key in ("old_value", "new_value"):
                    if data[key] is not None and not isinstance(data[key], (str, int, float)):
                        data[key] = json.dumps(data[key], ensure_ascii=False)
                yield [data[column] for column in CSV_COLUMNS]
        finally:
            await generator.aclose()

    return rows()


ORDER_QUERY = Query(pattern="^(asc|desc)$", description="desc: newest first.")
LIMIT_QUERY = Query(ge=1, le=MAX_LIMIT)
DELIMITER_QUERY = Query(pattern="^(comma|semicolon|tab)$")


@router.get(
    "/spool/{spool_id}/history",
    name="Get spool history",
    description=(
        "The history of one spool, newest first. Paginated with limit/offset; the total is in the "
        "x-total-count header. Changes made before the server started recording (see history_since in the "
        "summary) are not included."
    ),
    response_model=list[SpoolHistoryEvent],
    responses={404: {"model": Message}},
    dependencies=[Depends(require_level(Level.READ))],
)
async def spool_history(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    spool_id: int,
    filters: Annotated[HistoryFilters, Depends()],
    limit: Annotated[int, LIMIT_QUERY] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    order: Annotated[str, ORDER_QUERY] = "desc",
) -> JSONResponse:
    await spool_db.get_by_id(db, spool_id)
    return await _listing(db, filters, limit, offset, order, spool_id=spool_id)


@router.get(
    "/spool/{spool_id}/history/summary",
    name="Get spool history summary",
    description="Consumption of one spool by source and printer, net weight change by category and the weight curve.",
    responses={404: {"model": Message}},
    dependencies=[Depends(require_level(Level.READ))],
)
async def spool_history_summary(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    spool_id: int,
) -> SpoolHistorySummary:
    spool = await spool_db.get_by_id(db, spool_id)
    data = await spool_event.summary(db, spool)
    data["weight_series"] = [WeightPoint(date=d, remaining_weight=w) for d, w in data["weight_series"]]
    return SpoolHistorySummary(spool_id=spool_id, **data)


@router.post(
    "/spool/{spool_id}/history",
    name="Add a spool history entry",
    description="Record that a spool was dried, or add a note. Other entries are recorded by the server itself.",
    status_code=201,
    response_model=SpoolHistoryEvent,
    response_model_exclude_none=True,
    responses={400: {"model": Message}, 404: {"model": Message}},
    dependencies=[Depends(require_level(Level.EDIT))],
)
async def add_spool_history(  # noqa: ANN201
    db: Annotated[AsyncSession, Depends(get_db_session)],
    spool_id: int,
    body: SpoolHistoryCreate,
):
    if body.event_type not in spool_event.MANUAL_EVENT_TYPES:
        return JSONResponse(
            status_code=400,
            content={"message": f"event_type must be one of: {', '.join(spool_event.MANUAL_EVENT_TYPES)}."},
        )
    spool = await spool_db.get_by_id(db, spool_id)
    category = spool_event.DRYING if body.event_type == spool_event.DRIED else spool_event.NOTE
    event = spool_event.new_event(
        spool,
        body.event_type,
        category,
        date=_naive(body.date),
        comment=body.comment,
        remaining=spool_event.remaining_of(spool),
    )
    db.add(event)
    await db.commit()
    return SpoolHistoryEvent.from_db(event)


@router.get(
    "/spool/{spool_id}/history/export",
    name="Export spool history as CSV",
    description="The whole history of one spool as CSV, oldest first. Cells that a spreadsheet would run are escaped.",
    responses={404: {"model": Message}},
    dependencies=[Depends(require_level(Level.READ))],
)
async def export_spool_history(  # noqa: ANN201
    db: Annotated[AsyncSession, Depends(get_db_session)],
    spool_id: int,
    filters: Annotated[HistoryFilters, Depends()],
    delimiter: Annotated[str, DELIMITER_QUERY] = "comma",
    bom: bool = False,  # noqa: FBT001, FBT002
):
    await spool_db.get_by_id(db, spool_id)
    values = {**filters.values, "spool_id": spool_id}
    return csvutil.response(
        f"spool-{spool_id}-history.csv",
        CSV_COLUMNS,
        _csv_rows(values),
        delimiter=delimiter,
        bom=bom,
    )


@router.get(
    "/history",
    name="Find history entries",
    description=(
        "History entries of all spools, newest first, including those of deleted spools. Paginated with "
        "limit/offset; the total is in the x-total-count header."
    ),
    response_model=list[SpoolHistoryEvent],
    dependencies=[Depends(require_level(Level.READ))],
)
async def find_history(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    filters: Annotated[HistoryFilters, Depends()],
    spool_id: int | None = None,
    filament_id: int | None = None,
    limit: Annotated[int, LIMIT_QUERY] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    order: Annotated[str, ORDER_QUERY] = "desc",
) -> JSONResponse:
    return await _listing(db, filters, limit, offset, order, spool_id=spool_id, filament_id=filament_id)


@router.get(
    "/history/export",
    name="Export history as CSV",
    description="History entries of all spools as CSV, oldest first. Cells that a spreadsheet would run are escaped.",
    dependencies=[Depends(require_level(Level.READ, allow_anonymous=False))],
)
async def export_history(  # noqa: ANN201
    filters: Annotated[HistoryFilters, Depends()],
    spool_id: int | None = None,
    filament_id: int | None = None,
    delimiter: Annotated[str, DELIMITER_QUERY] = "comma",
    bom: bool = False,  # noqa: FBT001, FBT002
):
    values = {**filters.values, "spool_id": spool_id, "filament_id": filament_id}
    return csvutil.response("history.csv", CSV_COLUMNS, _csv_rows(values), delimiter=delimiter, bom=bom)


@router.patch(
    "/history/{event_id}",
    name="Change the comment of a history entry",
    description="Only the comment can be changed. What happened is not editable.",
    response_model_exclude_none=True,
    responses={404: {"model": Message}},
    dependencies=[Depends(require_level(Level.EDIT))],
)
async def update_history_comment(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    event_id: int,
    body: SpoolHistoryCommentUpdate,
) -> SpoolHistoryEvent:
    event = await spool_event.get(db, event_id)
    event.comment = body.comment or None
    await db.commit()
    return SpoolHistoryEvent.from_db(event)
