"""Migrate the data of another Spoolman instance into this one."""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from spoolman import migration
from spoolman.auth.dependencies import require_admin
from spoolman.database.database import get_db_session

router = APIRouter(
    prefix="/migration",
    tags=["migration"],
)

BAD_GATEWAY = 502
CONFLICT = 409
BAD_REQUEST = 400

# Which status each failure gets. Problems reaching or reading the source are the
# source's, hence 502; an instance that already holds data is a conflict.
_STATUS = {
    "invalid_url": BAD_REQUEST,
    "target_not_empty": CONFLICT,
    "import_failed": 500,
}


class MigrationSource(BaseModel):
    url: str = Field(description="Address of the Spoolman instance to migrate from.", examples=["http://pi:7912"])
    api_key: str | None = Field(
        default=None,
        description="API key for the source, if it requires sign-in (a FiloQ Spoolman instance).",
    )


class MigrationCountsModel(BaseModel):
    vendors: int
    filaments: int
    spools: int
    archived_spools: int
    tags: int
    locations: int
    settings: int
    extra_fields: int


class MigrationPreview(BaseModel):
    source_url: str = Field(description="The normalized address of the source.")
    source_version: str = Field(description="The source's Spoolman version.")
    counts: MigrationCountsModel = Field(description="What a migration would bring over.")
    target_empty: bool = Field(description="Whether this instance is empty, which a migration requires.")
    target_counts: dict[str, int] = Field(description="Vendors, filaments and spools this instance already has.")


class MigrationResult(BaseModel):
    source_version: str
    counts: MigrationCountsModel = Field(description="What was imported.")


class MigrationProblem(BaseModel):
    code: str = Field(description="Machine-readable reason.", examples=["target_not_empty"])
    message: str


def _problem(error: migration.MigrationError) -> JSONResponse:
    return JSONResponse(
        status_code=_STATUS.get(error.code, BAD_GATEWAY),
        content={"code": error.code, "message": error.message},
    )


async def _fetch(body: MigrationSource) -> tuple[str, migration.SourceData]:
    async with migration.SourceClient(body.url, body.api_key) as client:
        return client.base, await client.fetch()


@router.post(
    "/preview",
    name="Preview a migration",
    description="Read another Spoolman instance and report what migrating it here would bring over. Changes nothing.",
    response_model=MigrationPreview,
    responses={400: {"model": MigrationProblem}, 502: {"model": MigrationProblem}},
)
async def preview(
    body: MigrationSource,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    _: Annotated[object, Depends(require_admin())],
) -> MigrationPreview | JSONResponse:
    """Report what a migration would bring over."""
    try:
        base, source = await _fetch(body)
    except migration.MigrationError as e:
        return _problem(e)
    existing = await migration.target_counts(db)
    return MigrationPreview(
        source_url=base,
        source_version=source.version,
        counts=MigrationCountsModel(**migration.count(source).as_dict()),
        target_empty=not any(existing.values()),
        target_counts=existing,
    )


@router.post(
    "/run",
    name="Run a migration",
    description=(
        "Copy vendors, filaments, spools, tags, extra fields and settings from another Spoolman instance "
        "into this one, keeping their IDs. Requires this instance to be empty. All or nothing."
    ),
    response_model=MigrationResult,
    responses={
        400: {"model": MigrationProblem},
        409: {"model": MigrationProblem},
        502: {"model": MigrationProblem},
    },
)
async def run(
    body: MigrationSource,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    _: Annotated[object, Depends(require_admin())],
) -> MigrationResult | JSONResponse:
    """Copy the source's data into this instance."""
    try:
        _, source = await _fetch(body)
        counts = await migration.run(db, source)
    except migration.MigrationError as e:
        return _problem(e)
    return MigrationResult(source_version=source.version, counts=MigrationCountsModel(**counts.as_dict()))
