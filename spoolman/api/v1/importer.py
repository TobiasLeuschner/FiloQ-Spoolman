"""CSV import: preview, import, journal and undo. See spoolman.importer.

The file travels base64-encoded in a JSON body, so the client sends the same request for the
preview and for the import, and an API client needs no multipart support.
"""

import base64
import binascii
import json
from typing import Annotated, Any, Literal

import sqlalchemy
from fastapi import APIRouter, Depends, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from spoolman import csvutil
from spoolman.api.v1.models import Message, SpoolmanDateTime
from spoolman.auth import audit
from spoolman.auth.dependencies import require_level
from spoolman.auth.levels import Level
from spoolman.auth.principal import Principal
from spoolman.database import models
from spoolman.database.database import get_db_session
from spoolman.exceptions import ItemNotFoundError
from spoolman.importer import parse, run

router = APIRouter(prefix="/import", tags=["import"])

# ruff: noqa: D103

Entity = Literal["vendor", "filament", "spool", "location"]
MAX_BASE64 = parse.MAX_BYTES * 4 // 3 + 8


class ImportRequest(BaseModel):
    entity: Entity = Field(description="What each line is.")
    content: str = Field(description="The CSV file, base64-encoded. At most 10 MB.")
    filename: str | None = Field(None, max_length=256, description="Shown in the import journal.")
    mapping: dict[str, str] | None = Field(
        None,
        description=(
            "Column name to target key (see /import/targets). An empty key ignores the column. "
            "Left out, columns are mapped by their names, in English or German."
        ),
    )
    delimiter: str | None = Field("auto", description="auto, ',', ';', tab or '|'.")
    encoding: str | None = Field("auto", description="auto, utf-8, windows-1252, iso-8859-1 or utf-16.")
    number_format: Literal["auto", "de", "en"] = Field("auto", description="de: 1.234,5; en: 1,234.5.")
    date_format: Literal["auto", "dmy", "mdy", "ymd"] = "auto"
    weight_unit: Literal["g", "kg"] = Field("g", description="For weights written without a unit.")
    time_zone: str = Field("UTC", max_length=64, description="For dates and times written without an offset.")
    on_existing: Literal["skip", "update", "create"] = Field(
        "update",
        description="What to do with a line that matches an existing object (by id, NFC tag or name).",
    )
    create_missing: bool = Field(
        default=True,
        description="Create vendors and filaments that lines refer to by name but that do not exist yet.",
    )
    skip_invalid: bool = Field(
        default=False,
        description="Import the valid lines when some are invalid. Otherwise nothing is imported.",
    )


class ImportRowOut(BaseModel):
    line: int = Field(description="Line in the file; the header is line 1.")
    action: str = Field(description="create, update, unchanged, skip or error.")
    entity_id: int | str | None = None
    label: str | None = None
    changes: dict[str, list[Any]] = Field(default_factory=dict, description="Field to [old, new].")
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ImportResultOut(BaseModel):
    entity: str
    encoding: str
    delimiter: str
    number_format: str
    headers: list[str]
    mapping: dict[str, str]
    ignored_columns: list[str]
    total_rows: int
    summary: dict[str, int] = Field(description="Lines by action.")
    references_created: dict[str, int] = Field(description="Vendors and filaments created for references.")
    rows: list[ImportRowOut] = Field(description="Errors first, then the rest; at most 1000.")
    rows_truncated: bool
    applied: bool = Field(description="Whether anything was written.")
    batch_id: int | None = Field(None, description="The journal entry, to review or revert the import.")


class ImportTargetOut(BaseModel):
    key: str
    label: str
    kind: str = Field(
        description="text, weight, number, money, integer, id, date, boolean, color, colors, enum, tags or extra.",
    )
    options: list[str] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list, description="Column names recognised automatically.")


class ImportItemOut(BaseModel):
    entity: str
    entity_key: str
    action: str
    line: int | None = None
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None


class ImportBatchOut(BaseModel):
    id: int
    created: SpoolmanDateTime
    entity: str
    filename: str | None = None
    actor_name: str | None = None
    status: str = Field(description="applied or reverted.")
    reverted: SpoolmanDateTime | None = None
    summary: dict[str, Any]
    options: dict[str, Any]
    items: list[ImportItemOut] | None = None


def _options(body: ImportRequest) -> run.Options:
    return run.Options(
        entity=body.entity,
        mapping=body.mapping,
        delimiter=body.delimiter,
        encoding=body.encoding,
        number_format=body.number_format,
        date_format=body.date_format,
        weight_unit=body.weight_unit,
        time_zone=body.time_zone,
        on_existing=body.on_existing,
        create_missing=body.create_missing,
        skip_invalid=body.skip_invalid,
        filename=body.filename,
    )


def _content(body: ImportRequest) -> bytes:
    if len(body.content) > MAX_BASE64:
        raise run.ImportFailedError("The file is larger than 10 MB.")
    try:
        return base64.b64decode(body.content, validate=True)
    except (binascii.Error, ValueError):
        raise run.ImportFailedError("content is not valid base64.") from None


def _out(result: run.Result) -> dict[str, Any]:
    return jsonable_encoder(ImportResultOut.model_validate(result, from_attributes=True))


def _batch_out(batch: models.ImportBatch, items: list[models.ImportItem] | None = None) -> ImportBatchOut:
    return ImportBatchOut(
        id=batch.id,
        created=batch.created,
        entity=batch.entity,
        filename=batch.filename,
        actor_name=batch.actor_name,
        status=batch.status,
        reverted=batch.reverted,
        summary=json.loads(batch.summary),
        options=json.loads(batch.options),
        items=None
        if items is None
        else [
            ImportItemOut(
                entity=i.entity,
                entity_key=i.entity_key,
                action=i.action,
                line=i.line,
                before=json.loads(i.before) if i.before else None,
                after=json.loads(i.after) if i.after else None,
            )
            for i in items
        ],
    )


@router.get(
    "/targets",
    name="List import targets",
    description="What a column can be imported into, for an entity, its extra fields included.",
    responses={400: {"model": Message}},
    dependencies=[Depends(require_level(Level.MANAGE))],
)
async def targets(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    entity: Entity,
) -> list[ImportTargetOut]:
    return [
        ImportTargetOut(key=t.key, label=t.label, kind=t.kind, options=list(t.options), aliases=list(t.aliases))
        for t in await run.describe(db, entity)
    ]


@router.get(
    "/template",
    name="Download an import template",
    description="A CSV file with one column per target, ready to fill in.",
    response_class=Response,
    dependencies=[Depends(require_level(Level.MANAGE))],
)
async def template(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    entity: Entity,
    delimiter: Annotated[Literal["comma", "semicolon", "tab"], Query()] = "comma",
    bom: bool = False,  # noqa: FBT001, FBT002
) -> Response:
    keys = [t.key for t in await run.describe(db, entity)]
    return csvutil.response(f"filoq-import-{entity}.csv", keys, [], delimiter=delimiter, bom=bom)


@router.post(
    "/preview",
    name="Preview an import",
    description=(
        "Runs the import without keeping anything and reports, line by line, what it would do. "
        "Send the same body to POST /import to carry it out."
    ),
    response_model=ImportResultOut,
    responses={400: {"model": Message}},
    dependencies=[Depends(require_level(Level.MANAGE))],
)
async def preview(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    body: ImportRequest,
) -> JSONResponse:
    try:
        result = await run.run(db, _content(body), _options(body), apply=False)
    except run.ImportFailedError as exc:
        return JSONResponse(status_code=400, content={"message": str(exc)})
    return JSONResponse(content=_out(result))


@router.post(
    "",
    name="Import a CSV file",
    description=(
        "Imports in one transaction. When a line is invalid and skip_invalid is false, nothing is imported "
        "and the answer is 422 with the same report as the preview. The import is journaled and can be "
        "reverted as long as nothing it wrote has changed since."
    ),
    response_model=ImportResultOut,
    responses={400: {"model": Message}, 422: {"model": ImportResultOut}},
)
async def execute(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_level(Level.MANAGE))],
    body: ImportRequest,
) -> JSONResponse:
    try:
        result = await run.run(db, _content(body), _options(body), apply=True)
    except run.ImportFailedError as exc:
        return JSONResponse(status_code=400, content={"message": str(exc)})
    if result.applied:
        await audit.record(
            request,
            audit.AuditEvent.IMPORT_EXECUTED,
            principal=principal,
            target=f"#{result.batch_id} {body.entity} {body.filename or ''}".strip(),
            detail={"summary": result.summary},
        )
        return JSONResponse(content=_out(result))
    status = 422 if result.summary.get(run.ERROR) and not body.skip_invalid else 200
    return JSONResponse(status_code=status, content=_out(result))


@router.get(
    "/batches",
    name="List imports",
    description="The import journal, newest first. The total is in the x-total-count header.",
    response_model=list[ImportBatchOut],
    dependencies=[Depends(require_level(Level.MANAGE))],
)
async def batches(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> JSONResponse:
    total = await db.scalar(sqlalchemy.select(sqlalchemy.func.count(models.ImportBatch.id)))
    rows = (
        await db.execute(
            sqlalchemy.select(models.ImportBatch).order_by(models.ImportBatch.id.desc()).limit(limit).offset(offset),
        )
    ).scalars()
    return JSONResponse(
        content=jsonable_encoder([_batch_out(b) for b in rows], exclude_none=True),
        headers={"x-total-count": str(total or 0)},
    )


@router.get(
    "/batches/{batch_id}",
    name="Get an import",
    description="One import with what it created and changed (at most 5000 entries).",
    responses={404: {"model": Message}},
    dependencies=[Depends(require_level(Level.MANAGE))],
)
async def batch(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    batch_id: int,
) -> ImportBatchOut:
    found = await db.get(models.ImportBatch, batch_id)
    if found is None:
        raise ItemNotFoundError(f"No import with ID {batch_id} found.")
    items = (
        await db.execute(
            sqlalchemy.select(models.ImportItem)
            .where(models.ImportItem.batch_id == batch_id)
            .order_by(models.ImportItem.id)
            .limit(5000),
        )
    ).scalars()
    return _batch_out(found, list(items))


@router.post(
    "/batches/{batch_id}/revert",
    name="Revert an import",
    description=(
        "Deletes what the import created and restores what it changed, in one transaction. Refused (409, "
        "with the reasons) when anything it wrote has changed since, so no later change is lost."
    ),
    response_model=ImportBatchOut,
    responses={404: {"model": Message}, 409: {"model": Message}},
)
async def revert(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_level(Level.MANAGE))],
    batch_id: int,
) -> JSONResponse:
    try:
        reverted = await run.revert(db, batch_id)
    except run.RevertConflictError as exc:
        await db.rollback()
        return JSONResponse(
            status_code=409,
            content={"message": "The import cannot be reverted.", "conflicts": exc.conflicts},
        )
    await audit.record(
        request,
        audit.AuditEvent.IMPORT_REVERTED,
        principal=principal,
        target=f"#{reverted.id} {reverted.entity} {reverted.filename or ''}".strip(),
    )
    return JSONResponse(content=jsonable_encoder(_batch_out(reverted), exclude_none=True))
