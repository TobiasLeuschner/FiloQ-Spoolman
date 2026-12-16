"""Functions for exporting data."""

import io
from collections.abc import Iterable
from enum import Enum
from typing import Annotated

import sqlalchemy
from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from spoolman import csvutil
from spoolman.auth.dependencies import require_level
from spoolman.auth.levels import Level
from spoolman.database import filament, location, models, spool, vendor
from spoolman.database.database import get_db_session
from spoolman.database.models import Base
from spoolman.export import dump_as_csv, dump_as_json

# ruff: noqa: D103
router = APIRouter(
    prefix="/export",
    tags=["export"],
)


class ExportFormat(Enum):
    CSV = "csv"
    JSON = "json"


class Delimiter(Enum):
    COMMA = "comma"
    SEMICOLON = "semicolon"
    TAB = "tab"


MAX_IDS = 5000

IdsQuery = Annotated[
    str | None,
    Query(
        description="Comma-separated ids: export only these (the current selection). Left out, all are exported.",
        pattern=r"^\d+(,\d+)*$",
        max_length=40000,
    ),
]
DelimiterQuery = Annotated[
    Delimiter,
    Query(description="CSV only. semicolon suits spreadsheets that use the comma as decimal separator."),
]
BomQuery = Annotated[bool, Query(description="CSV only. Start with a byte order mark, so Excel reads UTF-8.")]


def _ids(text: str | None) -> list[int] | None:
    if text is None:
        return None
    ids = list(dict.fromkeys(int(i) for i in text.split(",")))
    return ids[:MAX_IDS]


@router.get(
    "/spools",
    name="Export spools",
    description="Export the list of spools in various formats. Filament and vendor data is included.",
    dependencies=[Depends(require_level(Level.MANAGE))],
)
async def export_spools(
    *,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    fmt: ExportFormat,
    allow_archived: Annotated[
        bool,
        Query(description="Whether to include archived spools in the export."),
    ] = False,
    ids: IdsQuery = None,
    location: Annotated[str | None, Query(description="Only spools in this location.")] = None,
    filament_id: Annotated[int | None, Query(description="Only spools of this filament.")] = None,
    vendor_id: Annotated[int | None, Query(description="Only spools of this vendor.")] = None,
    delimiter: DelimiterQuery = Delimiter.COMMA,
    bom: BomQuery = False,
) -> Response:
    selected = _ids(ids)
    if selected is not None:
        rows = await db.execute(
            sqlalchemy.select(models.Spool).where(models.Spool.id.in_(selected)).order_by(models.Spool.id),
        )
        all_spools = list(rows.scalars())
    else:
        all_spools, _ = await spool.find(
            db=db,
            allow_archived=allow_archived,
            location=location,
            filament_id=filament_id,
            vendor_id=vendor_id,
        )
    return await _export(all_spools, fmt, "spools", delimiter, bom=bom)


@router.get(
    "/filaments",
    name="Export filaments",
    description="Export the list of filaments in various formats. Vendor data is included.",
    dependencies=[Depends(require_level(Level.MANAGE))],
)
async def export_filaments(
    *,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    fmt: ExportFormat,
    ids: IdsQuery = None,
    delimiter: DelimiterQuery = Delimiter.COMMA,
    bom: BomQuery = False,
) -> Response:
    selected = _ids(ids)
    if selected is not None:
        rows = await db.execute(
            sqlalchemy.select(models.Filament).where(models.Filament.id.in_(selected)).order_by(models.Filament.id),
        )
        all_filaments = list(rows.scalars())
    else:
        all_filaments, _ = await filament.find(db=db)
    return await _export(all_filaments, fmt, "filaments", delimiter, bom=bom)


@router.get(
    "/vendors",
    name="Export vendors",
    description="Export the list of vendors in various formats.",
    dependencies=[Depends(require_level(Level.MANAGE))],
)
async def export_vendors(
    *,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    fmt: ExportFormat,
    delimiter: DelimiterQuery = Delimiter.COMMA,
    bom: BomQuery = False,
) -> Response:
    all_vendors, _ = await vendor.find(db=db)
    return await _export(all_vendors, fmt, "vendors", delimiter, bom=bom)


@router.get(
    "/locations",
    name="Export locations",
    description="Export every location with its id and extra field values, as CSV.",
    dependencies=[Depends(require_level(Level.MANAGE))],
)
async def export_locations(
    *,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    delimiter: DelimiterQuery = Delimiter.COMMA,
    bom: BomQuery = False,
) -> Response:
    names = sorted(await location.find_names(db), key=str.casefold)
    ids = await location.ensure_ids(db, names) if names else {}
    values = {name: await location.get_extra(db, name) for name in names}
    keys = sorted({k for extra in values.values() for k in extra})
    rows = [[ids.get(name), name, *[values[name].get(k) for k in keys]] for name in names]
    return csvutil.response(
        "locations.csv",
        ["id", "name", *[f"extra.{k}" for k in keys]],
        rows,
        delimiter=delimiter.value,
        bom=bom,
    )


async def _export(
    objects: Iterable[Base],
    fmt: ExportFormat,
    name: str,
    delimiter: Delimiter = Delimiter.COMMA,
    *,
    bom: bool = False,
) -> Response:
    """Export the objects in various formats."""
    buffer = io.StringIO()
    media_type = ""

    if fmt == ExportFormat.CSV:
        media_type = "text/csv"
        if bom:
            buffer.write(csvutil.BOM)
        await dump_as_csv(objects, buffer, csvutil.DELIMITERS[delimiter.value])
    elif fmt == ExportFormat.JSON:
        media_type = "application/json"
        await dump_as_json(objects, buffer)
    else:
        raise ValueError(f"Unknown export format: {fmt}")

    return Response(
        content=buffer.getvalue(),
        media_type=media_type,
        # Offer it as a download with a sensible name rather than letting the browser render it.
        # `name` is a fixed literal per endpoint, never user input.
        headers={"Content-Disposition": f'attachment; filename="{name}.{fmt.value}"'},
    )
