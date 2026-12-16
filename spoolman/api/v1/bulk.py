"""Bulk changes to spools and filaments. See spoolman.bulk."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from spoolman import bulk
from spoolman.api.v1.models import Message
from spoolman.auth.dependencies import require_level
from spoolman.auth.levels import Level
from spoolman.auth.principal import Principal
from spoolman.database.database import get_db_session
from spoolman.exceptions import PermissionDeniedError

router = APIRouter(prefix="/bulk", tags=["bulk"])

# ruff: noqa: D103


class SpoolBulkData(BaseModel):
    """The fields to set on every spool. A field left out is not touched; null clears it."""

    model_config = ConfigDict(extra="forbid")

    filament_id: int | None = None
    location: str | None = Field(None, max_length=64)
    price: float | None = Field(None, ge=0)
    initial_weight: float | None = Field(None, ge=0)
    spool_weight: float | None = Field(None, ge=0)
    lot_nr: str | None = Field(None, max_length=64)
    comment: str | None = Field(None, max_length=1024)
    extra: dict[str, str | None] | None = Field(None, description="Merged per key; null removes a value.")


class FilamentBulkData(BaseModel):
    """The fields to set on every filament. A field left out is not touched; null clears it."""

    model_config = ConfigDict(extra="forbid")

    vendor_id: int | None = None
    material: str | None = Field(None, max_length=64)
    price: float | None = Field(None, ge=0)
    density: float | None = Field(None, gt=0)
    diameter: float | None = Field(None, gt=0)
    weight: float | None = Field(None, ge=0)
    spool_weight: float | None = Field(None, ge=0)
    settings_extruder_temp: int | None = Field(None, ge=0)
    settings_bed_temp: int | None = Field(None, ge=0)
    comment: str | None = Field(None, max_length=1024)
    extra: dict[str, str | None] | None = Field(None, description="Merged per key; null removes a value.")


class SpoolBulkRequest(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=bulk.MAX_IDS)
    action: Literal["update", "archive", "unarchive", "delete"]
    data: SpoolBulkData | None = None
    dry_run: bool = Field(default=False, description="Report what would change without changing anything.")


class FilamentBulkRequest(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=bulk.MAX_IDS)
    action: Literal["update", "delete"]
    data: FilamentBulkData | None = None
    dry_run: bool = False


class BulkItemOut(BaseModel):
    id: int
    label: str | None = None
    changes: dict[str, list[Any]] = Field(default_factory=dict, description="Field to [old, new].")
    error: str | None = None


class BulkResultOut(BaseModel):
    entity: str
    action: str
    dry_run: bool
    applied: bool = Field(description="Whether anything was written.")
    matched: int
    changed: int
    unchanged: int
    missing: list[int] = Field(description="Ids that do not exist. Nothing is written when there are any.")
    failed: list[BulkItemOut] = Field(description="Objects that cannot be changed. Nothing is written then.")
    items: list[BulkItemOut]
    batch_id: str | None = Field(None, description="Groups the spool history entries of this change.")


def _answer(result: bulk.BulkResult) -> JSONResponse:
    body = jsonable_encoder(BulkResultOut.model_validate(result, from_attributes=True))
    refused = not result.dry_run and (result.failed or result.missing)
    return JSONResponse(status_code=409 if refused else 200, content=body)


@router.post(
    "/spool",
    name="Change many spools",
    description=(
        "Update, archive, unarchive or delete spools in one transaction: all or nothing. With dry_run the "
        "answer shows every change without making it. Deleting needs the manage level."
    ),
    response_model=BulkResultOut,
    responses={400: {"model": Message}, 409: {"model": BulkResultOut}},
)
async def spools(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_level(Level.EDIT))],
    body: SpoolBulkRequest,
) -> JSONResponse:
    if body.action == "delete" and not principal.covers(Level.MANAGE):
        raise PermissionDeniedError("Deleting spools requires the manage level.")
    data = body.data.model_dump(exclude_unset=True) if body.data else None
    try:
        result = await bulk.spools(db, body.ids, body.action, data, dry_run=body.dry_run)
    except bulk.BulkError as exc:
        return JSONResponse(status_code=400, content={"message": str(exc)})
    return _answer(result)


@router.post(
    "/filament",
    name="Change many filaments",
    description=(
        "Update or delete filaments in one transaction: all or nothing. A filament that still has spools "
        "is not deleted. Deleting needs the manage level."
    ),
    response_model=BulkResultOut,
    responses={400: {"model": Message}, 409: {"model": BulkResultOut}},
)
async def filaments(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_level(Level.EDIT))],
    body: FilamentBulkRequest,
) -> JSONResponse:
    if body.action == "delete" and not principal.covers(Level.MANAGE):
        raise PermissionDeniedError("Deleting filaments requires the manage level.")
    data = body.data.model_dump(exclude_unset=True) if body.data else None
    try:
        result = await bulk.filaments(db, body.ids, body.action, data, dry_run=body.dry_run)
    except bulk.BulkError as exc:
        return JSONResponse(status_code=400, content={"message": str(exc)})
    return _answer(result)
