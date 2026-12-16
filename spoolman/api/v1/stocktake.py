"""Stocktake endpoints.

See `spoolman.database.stocktake` for the flow. Reading needs the read level; counting and
finishing change what the database will say about spools, so they need edit, the same as
updating a spool does. Deleting a stocktake from the history needs manage.
"""

# ruff: noqa: D103

import csv
import io
import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import Response

from spoolman.api.v1.models import Message, SpoolmanDateTime
from spoolman.auth.dependencies import require_level
from spoolman.auth.levels import Level
from spoolman.auth.principal import Principal
from spoolman.database import models
from spoolman.database import stocktake as stocktake_db
from spoolman.database import tag as tag_db
from spoolman.database.database import get_db_session
from spoolman.exceptions import ItemCreateError, ItemNotFoundError
from spoolman.export import escape_csv_value

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/stocktake",
    tags=["stocktake"],
)

LOCATION_MAX = 64
CONDITION_MAX = 32
NOTE_MAX = 1024

StocktakeStatus = Literal["open", "finished", "cancelled"]
ItemStatus = Literal["pending", "found", "missing"]
ItemAction = Literal["keep", "archive", "clear_location", "move"]
MissingAction = Literal["keep", "archive", "clear_location"]


# --- response models ---------------------------------------------------------------------


class StocktakeItem(BaseModel):
    id: int = Field(description="Unique internal ID of this item.")
    spool_id: int | None = Field(None, description="The spool. Null once the spool has been deleted.")
    spool_label: str | None = Field(
        None,
        description="The spool as it was named when counted, e.g. '#12 Prusament PLA'.",
    )
    expected: bool = Field(
        description="Whether the spool was expected in this stocktake. False for a spool counted here that the "
        "database lists in another location, or that was archived.",
    )
    expected_location: str | None = Field(
        None,
        description="Where the database put the spool when the stocktake started. Empty for no location.",
    )
    expected_weight: float | None = Field(None, description="Remaining filament the database expected, in grams.")
    expected_value: float | None = Field(None, description="Value of that remaining filament, from the spool's price.")
    expected_gross_weight: float | None = Field(
        None,
        description="What the spool should weigh on a scale: the expected filament plus the empty spool's current "
        "weight. For comparing with the reading before entering it. Null once the spool has been deleted.",
    )
    status: ItemStatus = Field(description="pending until counted; pending items become missing when finished.")
    counted: SpoolmanDateTime | None = Field(None, description="When the spool was counted. UTC Timezone.")
    counted_by: str | None = Field(None, description="Who counted it.")
    found_location: str | None = Field(None, description="Where the spool was found. Empty for no location.")
    measured_gross_weight: float | None = Field(None, description="The spool's weight off the scale, in grams.")
    measured_weight: float | None = Field(
        None,
        description="Remaining filament derived from the gross weight, minus the empty spool weight.",
    )
    weight_deviation: float | None = Field(
        None,
        description="measured_weight minus expected_weight, in grams. Null unless weighed.",
    )
    weight_deviates: bool = Field(description="Whether the deviation is larger than the stocktake's tolerance.")
    misplaced: bool = Field(description="Whether the spool was found somewhere other than the database says.")
    condition: str | None = Field(None, description="Condition, e.g. new, ok, damp, damaged, needs_drying.")
    note: str | None = Field(None, description="Free text note.")
    action: ItemAction | None = Field(
        None,
        description="The location correction chosen for this item, if any. Otherwise the defaults given when "
        "finishing apply.",
    )
    apply_weight: bool | None = Field(
        None,
        description="Whether to store the measured weight when finishing. Null leaves it to the defaults.",
    )
    applied: list[str] = Field(
        default_factory=list,
        description="What finishing changed: archived, location_cleared, moved, unarchived, weight, weight_failed.",
    )

    @staticmethod
    def from_db(
        item: models.StocktakeItem,
        tolerance: float,
        tares: dict[int, float] | None = None,
    ) -> "StocktakeItem":
        """Create an item from its database row, given the empty spool weights of the spools."""
        tare = tares.get(item.spool_id) if tares is not None and item.spool_id is not None else None
        return StocktakeItem(
            id=item.id,
            spool_id=item.spool_id,
            spool_label=item.spool_label,
            expected=item.expected,
            expected_location=item.expected_location,
            expected_weight=item.expected_weight,
            expected_value=item.expected_value,
            expected_gross_weight=(
                round(item.expected_weight + tare, 1) if tare is not None and item.expected_weight is not None else None
            ),
            status=item.status,  # type: ignore[arg-type]
            counted=item.counted,
            counted_by=item.counted_by,
            found_location=item.found_location,
            measured_gross_weight=item.measured_gross_weight,
            measured_weight=item.measured_weight,
            weight_deviation=stocktake_db.weight_deviation(item),
            weight_deviates=stocktake_db.deviates(item, tolerance),
            misplaced=stocktake_db.is_misplaced(item),
            condition=item.condition,
            note=item.note,
            action=item.action,  # type: ignore[arg-type]
            apply_weight=item.apply_weight,
            applied=item.applied.split(",") if item.applied else [],
        )


class StocktakeSummary(BaseModel):
    expected: int = Field(description="Spools expected.")
    found: int = Field(description="Expected spools counted. Unexpected ones are in `unexpected`.")
    pending: int = Field(description="Expected spools not counted yet.")
    missing: int = Field(description="Expected spools not found. Only set once finished.")
    misplaced: int = Field(description="Spools found somewhere other than the database says.")
    unexpected: int = Field(description="Spools counted that were not expected.")
    weighed: int = Field(description="Spools weighed.")
    weight_deviations: int = Field(description="Spools weighing more or less than the tolerance allows.")
    expected_weight: float = Field(description="Remaining filament expected, in grams.")
    found_weight: float = Field(
        description="Remaining filament of the expected spools found: measured where weighed, expected otherwise.",
    )
    expected_value: float = Field(description="Value of the remaining filament expected.")
    found_value: float = Field(description="Value of the remaining filament of the expected spools found.")


class Stocktake(BaseModel):
    id: int = Field(description="Unique internal ID of this stocktake.")
    created: SpoolmanDateTime = Field(description="When it was started. UTC Timezone.")
    finished: SpoolmanDateTime | None = Field(None, description="When it was finished or cancelled. UTC Timezone.")
    status: StocktakeStatus = Field(description="open, finished or cancelled.")
    locations: list[str] | None = Field(
        None,
        description="The locations covered. Null for all of them. The empty string stands for spools "
        "without a location.",
    )
    comment: str | None = Field(None, description="Free text comment.")
    weight_tolerance: float = Field(description="Allowed weight deviation, in grams.")
    created_by: str | None = Field(None, description="Who started it.")
    finished_by: str | None = Field(None, description="Who finished or cancelled it.")
    summary: StocktakeSummary = Field(description="Counts and totals.")
    items: list[StocktakeItem] | None = Field(None, description="The items. Left out of lists.")

    @staticmethod
    def from_db(
        stocktake: models.Stocktake,
        *,
        with_items: bool = True,
        tares: dict[int, float] | None = None,
    ) -> "Stocktake":
        """Create a stocktake from its database row, with its summary."""
        items = [StocktakeItem.from_db(i, stocktake.weight_tolerance, tares) for i in stocktake.items]
        # Only expected spools, so found and expected compare like for like; a spool that
        # turned up from elsewhere is counted under `unexpected` instead.
        found = [i for i in items if i.status == "found" and i.expected]
        summary = StocktakeSummary(
            expected=sum(1 for i in items if i.expected),
            found=len(found),
            pending=sum(1 for i in items if i.status == "pending"),
            missing=sum(1 for i in items if i.status == "missing"),
            misplaced=sum(1 for i in items if i.misplaced),
            unexpected=sum(1 for i in items if not i.expected),
            weighed=sum(1 for i in items if i.measured_weight is not None),
            weight_deviations=sum(1 for i in items if i.weight_deviates),
            expected_weight=round(sum(i.expected_weight or 0 for i in items if i.expected), 1),
            found_weight=round(
                sum(i.measured_weight if i.measured_weight is not None else (i.expected_weight or 0) for i in found),
                1,
            ),
            expected_value=round(sum(i.expected_value or 0 for i in items if i.expected), 2),
            found_value=round(sum(_found_value(i) for i in found), 2),
        )
        return Stocktake(
            id=stocktake.id,
            created=stocktake.created,
            finished=stocktake.finished,
            status=stocktake.status,  # type: ignore[arg-type]
            locations=stocktake_db.parse_locations(stocktake),
            comment=stocktake.comment,
            weight_tolerance=stocktake.weight_tolerance,
            created_by=stocktake.created_by,
            finished_by=stocktake.finished_by,
            summary=summary,
            items=items if with_items else None,
        )


async def _tares(db: AsyncSession, spool_ids: list[int | None]) -> dict[int, float]:
    """Look up the empty spool weights of the spools items point at, in one query."""
    spools = await stocktake_db.spools_by_id(db, [i for i in spool_ids if i is not None])
    return {spool_id: stocktake_db.tare_weight(spool) for spool_id, spool in spools.items()}


async def _full(db: AsyncSession, stocktake: models.Stocktake) -> "Stocktake":
    """Render a stocktake with its items."""
    return Stocktake.from_db(stocktake, tares=await _tares(db, [i.spool_id for i in stocktake.items]))


async def _one(db: AsyncSession, stocktake: models.Stocktake, item: models.StocktakeItem) -> StocktakeItem:
    """Render one item."""
    return StocktakeItem.from_db(item, stocktake.weight_tolerance, await _tares(db, [item.spool_id]))


def _found_value(item: StocktakeItem) -> float:
    """Value a found spool, scaled to its weighed filament where it was weighed."""
    if item.expected_value is None:
        return 0
    if item.measured_weight is not None and item.expected_weight:
        return item.expected_value * item.measured_weight / item.expected_weight
    return item.expected_value


class LocationDue(BaseModel):
    location: str = Field(description="The location. Empty for spools without a location.")
    spool_count: int = Field(description="Non-archived spools in the location.")
    last_stocktake: SpoolmanDateTime | None = Field(None, description="When it was last counted. UTC Timezone.")
    last_stocktake_id: int | None = Field(None, description="The stocktake that last counted it.")
    interval_days: int = Field(description="Days between stocktakes. 0 when no reminder is set.")
    next_due: SpoolmanDateTime | None = Field(None, description="When the next stocktake is due. UTC Timezone.")
    due: bool = Field(description="Whether a stocktake is due now.")
    open_stocktake_id: int | None = Field(None, description="An open stocktake covering it, if there is one.")


# --- request models ----------------------------------------------------------------------


class StocktakeParameters(BaseModel):
    locations: list[Annotated[str, Field(max_length=LOCATION_MAX)]] | None = Field(
        None,
        description="The locations to count. Leave out or null for every location. Use the empty string for "
        "spools without a location.",
        examples=[["Shelf A", "Dry box"]],
    )
    comment: str | None = Field(None, max_length=1024, description="Free text comment.")
    weight_tolerance: float | None = Field(
        None,
        ge=0,
        description="Allowed weight deviation, in grams. Defaults to the stocktake_weight_tolerance setting.",
    )


class CountParameters(BaseModel):
    spool_id: int | None = Field(None, description="The spool counted. Give this or tag_uid.")
    tag_uid: str | None = Field(
        None,
        min_length=1,
        max_length=128,
        description="The UID of an NFC tag linked to the spool counted, in any spelling. Give this or spool_id.",
        examples=["04:A2:B3:C4:D5:E6:F7"],
    )
    location: str | None = Field(
        None,
        max_length=LOCATION_MAX,
        description="Where the spool was found. Leave out to take it as being where the database expects it. "
        "Empty string for no location.",
    )
    gross_weight: float | None = Field(
        None,
        ge=0,
        description="The spool's weight off the scale, empty spool included, in grams.",
    )
    condition: str | None = Field(
        None,
        max_length=CONDITION_MAX,
        description="Condition, e.g. ok, damp, damaged. `new` marks a sealed spool: unless it is weighed it is "
        "taken to be full, and finishing can reset it to unused.",
    )
    note: str | None = Field(None, max_length=NOTE_MAX, description="Free text note.")

    @model_validator(mode="after")
    def one_target(self) -> "CountParameters":
        """Check that the spool is named one way, not both or neither."""
        if (self.spool_id is None) == (self.tag_uid is None):
            raise ValueError("Give exactly one of spool_id and tag_uid.")
        return self


class ItemUpdateParameters(BaseModel):
    found_location: str | None = Field(None, max_length=LOCATION_MAX, description="Where the spool was found.")
    gross_weight: float | None = Field(None, ge=0, description="The spool's weight off the scale. Null clears it.")
    condition: str | None = Field(None, max_length=CONDITION_MAX, description="Condition. Null clears it.")
    note: str | None = Field(None, max_length=NOTE_MAX, description="Note. Null clears it.")
    action: ItemAction | None = Field(
        None,
        description="Location correction: for a missing spool keep, archive or clear_location; for a spool "
        "found elsewhere keep or move. Null leaves it to the defaults given when finishing.",
    )
    apply_weight: bool | None = Field(None, description="Whether to store the measured weight. Null for the default.")


class FinishParameters(BaseModel):
    missing_action: MissingAction = Field(
        "keep",
        description="What to do with missing spools no choice was made for: keep them as they are, archive them, "
        "or clear their location.",
    )
    move_misplaced: bool = Field(
        default=True,
        description="Move spools found elsewhere to where they were found, and unarchive archived spools that "
        "were found, unless a choice was made for them.",
    )
    apply_weights: bool = Field(
        default=True,
        description="Store the measured weight of spools deviating more than the tolerance, unless a choice was "
        "made for them.",
    )


# --- helpers -----------------------------------------------------------------------------


def _bad_request(message: str) -> JSONResponse:
    return JSONResponse(status_code=400, content={"message": message})


def _not_open(stocktake: models.Stocktake) -> JSONResponse | None:
    if stocktake.status != stocktake_db.STATUS_OPEN:
        return JSONResponse(
            status_code=409,
            content={"message": f"Stocktake {stocktake.id} is {stocktake.status}, not open."},
        )
    return None


# --- routes ------------------------------------------------------------------------------


@router.get(
    "",
    name="Find stocktakes",
    description="List stocktakes, newest first, without their items.",
    response_model_exclude_none=True,
    dependencies=[Depends(require_level(Level.READ))],
)
async def find(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    status: Annotated[StocktakeStatus | None, Query(description="Only list stocktakes with this status.")] = None,
) -> list[Stocktake]:
    return [Stocktake.from_db(s, with_items=False) for s in await stocktake_db.find(db, status)]


@router.get(
    "/due",
    name="Stocktake due dates",
    description=(
        "Every known location, when it was last counted, and whether a stocktake is due. The interval comes "
        "from the stocktake_interval_days setting, overridden per location by stocktake_location_intervals."
    ),
    dependencies=[Depends(require_level(Level.READ))],
)
async def due(db: Annotated[AsyncSession, Depends(get_db_session)]) -> list[LocationDue]:
    return [LocationDue(**vars(d)) for d in await stocktake_db.due(db)]


@router.post(
    "",
    name="Start a stocktake",
    description=(
        "Start a stocktake over some locations or all of them. Every non-archived spool in them is listed as "
        "pending, with where the database puts it and how much filament it says is left."
    ),
    response_model=Stocktake,
    response_model_exclude_none=True,
    responses={400: {"model": Message}},
)
async def create(  # noqa: ANN201
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_level(Level.EDIT))],
    body: StocktakeParameters,
):
    try:
        stocktake = await stocktake_db.create(
            db=db,
            locations=body.locations,
            comment=body.comment,
            weight_tolerance=body.weight_tolerance,
            username=principal.username,
        )
    except ItemCreateError as e:
        return _bad_request(str(e))
    return await _full(db, stocktake)


@router.get(
    "/{stocktake_id}",
    name="Get stocktake",
    description="Get a stocktake with its items.",
    response_model_exclude_none=True,
    responses={404: {"model": Message}},
    dependencies=[Depends(require_level(Level.READ))],
)
async def get(db: Annotated[AsyncSession, Depends(get_db_session)], stocktake_id: int) -> Stocktake:
    return await _full(db, await stocktake_db.get_by_id(db, stocktake_id))


@router.get(
    "/{stocktake_id}/export.csv",
    name="Export stocktake",
    description="The stocktake's items as CSV, one row per spool, for a report or a spreadsheet.",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}}, 404: {"model": Message}},
    dependencies=[Depends(require_level(Level.READ))],
)
async def export_csv(db: Annotated[AsyncSession, Depends(get_db_session)], stocktake_id: int) -> Response:
    stocktake = Stocktake.from_db(await stocktake_db.get_by_id(db, stocktake_id))
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(
        [
            "item_id",
            "spool_id",
            "spool",
            "status",
            "expected",
            "expected_location",
            "found_location",
            "misplaced",
            "expected_weight",
            "measured_gross_weight",
            "measured_weight",
            "weight_deviation",
            "weight_deviates",
            "expected_value",
            "condition",
            "note",
            "counted",
            "counted_by",
            "applied",
        ],
    )
    for item in stocktake.items or []:
        # Notes, locations and names are typed by users: neutralise what a spreadsheet would run.
        writer.writerow(
            escape_csv_value(value)
            for value in [
                item.id,
                item.spool_id,
                item.spool_label,
                item.status,
                item.expected,
                item.expected_location,
                item.found_location,
                item.misplaced,
                item.expected_weight,
                item.measured_gross_weight,
                item.measured_weight,
                item.weight_deviation,
                item.weight_deviates,
                item.expected_value,
                item.condition,
                item.note,
                item.counted.isoformat() if item.counted else None,
                item.counted_by,
                " ".join(item.applied),
            ]
        )
    filename = f"stocktake-{stocktake.id}-{stocktake.created:%Y-%m-%d}.csv"
    return Response(
        content=out.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post(
    "/{stocktake_id}/count",
    name="Count a spool",
    description=(
        "Mark a spool as found, by its id or by the UID of a tag linked to it. Counting a spool again updates "
        "what was recorded. A spool that was not expected is added. Optionally records where it was found, "
        "its gross weight, its condition and a note."
    ),
    response_model=StocktakeItem,
    response_model_exclude_none=True,
    responses={400: {"model": Message}, 404: {"model": Message}, 409: {"model": Message}},
)
async def count(  # noqa: ANN201
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_level(Level.EDIT))],
    stocktake_id: int,
    body: CountParameters,
):
    stocktake = await stocktake_db.get_by_id(db, stocktake_id)
    if (refusal := _not_open(stocktake)) is not None:
        return refusal
    spool_id = body.spool_id
    if body.tag_uid is not None:
        try:
            spool = await tag_db.find_spool_by_uid(db, body.tag_uid)
        except ValueError as e:
            return _bad_request(str(e))
        if spool is None:
            raise ItemNotFoundError(f"No spool is linked to tag {body.tag_uid}.")
        spool_id = spool.id
    assert spool_id is not None  # noqa: S101 -- the validator guarantees one of the two
    item = await stocktake_db.count(
        db=db,
        stocktake=stocktake,
        spool_id=spool_id,
        location=body.location,
        gross_weight=body.gross_weight,
        condition=body.condition,
        note=body.note,
        username=principal.username,
    )
    return await _one(db, stocktake, item)


@router.patch(
    "/{stocktake_id}/item/{item_id}",
    name="Update a stocktake item",
    description="Change what was recorded for an item, or choose its correction. Only the fields given change.",
    response_model=StocktakeItem,
    response_model_exclude_none=True,
    responses={404: {"model": Message}, 409: {"model": Message}},
    dependencies=[Depends(require_level(Level.EDIT))],
)
async def update_item(  # noqa: ANN201
    db: Annotated[AsyncSession, Depends(get_db_session)],
    stocktake_id: int,
    item_id: int,
    body: ItemUpdateParameters,
):
    stocktake = await stocktake_db.get_by_id(db, stocktake_id)
    if (refusal := _not_open(stocktake)) is not None:
        return refusal
    item = await stocktake_db.update_item(
        db=db,
        stocktake=stocktake,
        item_id=item_id,
        data=body.model_dump(exclude_unset=True),
    )
    return await _one(db, stocktake, item)


@router.delete(
    "/{stocktake_id}/item/{item_id}/count",
    name="Take back a count",
    description="Undo counting a spool. An expected spool is pending again; an unexpected one is removed.",
    response_model=Message,
    responses={404: {"model": Message}, 409: {"model": Message}},
    dependencies=[Depends(require_level(Level.EDIT))],
)
async def uncount(  # noqa: ANN201
    db: Annotated[AsyncSession, Depends(get_db_session)],
    stocktake_id: int,
    item_id: int,
):
    stocktake = await stocktake_db.get_by_id(db, stocktake_id)
    if (refusal := _not_open(stocktake)) is not None:
        return refusal
    await stocktake_db.uncount(db=db, stocktake=stocktake, item_id=item_id)
    return Message(message="Success!")


@router.post(
    "/{stocktake_id}/finish",
    name="Finish a stocktake",
    description=(
        "Close the stocktake. Expected spools not counted become missing, and the corrections are applied to "
        "the spools: each item's own choice where one was made, the defaults given here otherwise. Each item's "
        "`applied` says what was changed."
    ),
    response_model=Stocktake,
    response_model_exclude_none=True,
    responses={404: {"model": Message}, 409: {"model": Message}},
)
async def finish(  # noqa: ANN201
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_level(Level.EDIT))],
    stocktake_id: int,
    body: FinishParameters,
):
    stocktake = await stocktake_db.get_by_id(db, stocktake_id)
    if (refusal := _not_open(stocktake)) is not None:
        return refusal
    defaults = stocktake_db.FinishDefaults(
        missing_action=body.missing_action,
        move_misplaced=body.move_misplaced,
        apply_weights=body.apply_weights,
    )
    stocktake = await stocktake_db.finish(db=db, stocktake=stocktake, defaults=defaults, username=principal.username)
    return await _full(db, stocktake)


@router.post(
    "/{stocktake_id}/cancel",
    name="Cancel a stocktake",
    description="Abandon an open stocktake. No spool is changed; it stays in the history as cancelled.",
    response_model=Stocktake,
    response_model_exclude_none=True,
    responses={404: {"model": Message}, 409: {"model": Message}},
)
async def cancel(  # noqa: ANN201
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_level(Level.EDIT))],
    stocktake_id: int,
):
    stocktake = await stocktake_db.get_by_id(db, stocktake_id)
    if (refusal := _not_open(stocktake)) is not None:
        return refusal
    stocktake = await stocktake_db.cancel(db=db, stocktake=stocktake, username=principal.username)
    return await _full(db, stocktake)


@router.delete(
    "/{stocktake_id}",
    name="Delete a stocktake",
    description="Delete a stocktake from the history. No spool is changed.",
    responses={404: {"model": Message}},
    dependencies=[Depends(require_level(Level.MANAGE))],
)
async def delete(db: Annotated[AsyncSession, Depends(get_db_session)], stocktake_id: int) -> Message:
    await stocktake_db.delete(db=db, stocktake=await stocktake_db.get_by_id(db, stocktake_id))
    return Message(message="Success!")
