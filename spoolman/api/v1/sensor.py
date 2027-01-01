"""Sensor endpoints. See spoolman.sensors.

Sources hold a Home Assistant token or API-key headers, and a binding decides which URL the
server fetches, so both are managed by administrators only (like notification channels).
Everyone who can read sees the bindings with their latest values and the climate history.
"""

import json
import math
import re
from datetime import datetime, timedelta
from typing import Annotated, Any, Final, Literal

import sqlalchemy
from fastapi import APIRouter, Depends, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from spoolman import outbound, secretbox
from spoolman.api.v1.models import Message
from spoolman.auth import audit
from spoolman.auth.dependencies import require_level, require_sensor_admin
from spoolman.auth.levels import Level
from spoolman.auth.principal import Principal
from spoolman.database import location as db_location
from spoolman.database import models
from spoolman.database.database import get_db_session
from spoolman.exceptions import ItemNotFoundError
from spoolman.sensors import engine
from spoolman.sensors.reader import HOME_ASSISTANT, HTTP, Reader, Ref, SensorError

router = APIRouter(prefix="/sensor", tags=["sensors"])

# ruff: noqa: D103, TRY301

MAX_POINTS: Final = 500
DEFAULT_HOURS: Final = 7 * 24
_HA_ENTITY: Final = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")
_HEADER_NAME: Final = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]{1,64}$")
MAX_HEADERS: Final = 8


# Models.


class SensorRefIn(BaseModel):
    entity: str = Field(
        min_length=1,
        max_length=255,
        description="Home Assistant: the entity id (sensor.box_humidity). HTTP: a path relative to the "
        "source's URL, or a full URL.",
    )
    path: str | None = Field(
        None,
        max_length=255,
        description="HTTP only: where the number is in the JSON answer (payload.humidity, sensors[0].value). "
        "Empty: the answer is the number.",
    )
    fahrenheit: bool = Field(default=False, description="HTTP only: the temperature is in °F.")


class SensorRefOut(BaseModel):
    entity: str
    path: str | None = None
    fahrenheit: bool = False


class SensorSourceIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    kind: Literal["home_assistant", "http"]
    url: str = Field(min_length=1, max_length=outbound.MAX_URL_LENGTH, description="Base URL.")
    token: str | None = Field(None, max_length=1024, description="Home Assistant: a long-lived access token.")
    headers: dict[str, str] | None = Field(None, description="HTTP only: request headers, e.g. an API key.")


class SensorSourceUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=64)
    url: str | None = Field(None, min_length=1, max_length=outbound.MAX_URL_LENGTH)
    token: str | None = Field(None, max_length=1024, description="Empty string removes the token.")
    headers: dict[str, str] | None = Field(
        None,
        description="Replaces the headers. A header whose value is empty keeps its stored value.",
    )


class SensorSourceOut(BaseModel):
    id: int
    name: str
    kind: str
    url: str
    header_names: list[str] = Field(description="The names of the stored headers; their values are never returned.")
    token_set: bool
    secrets_readable: bool = Field(description="False when the stored credentials must be entered again.")
    created: datetime
    last_success: datetime | None
    last_error: str | None
    last_error_at: datetime | None


class SensorTestResult(BaseModel):
    ok: bool
    error: str | None = None
    kind: str | None = Field(None, description="Why it failed: unreachable, unauthorized, not_found, ...")


class HaEntityOut(BaseModel):
    entity_id: str
    name: str
    state: str
    unit: str | None
    metric: Literal["humidity", "temperature"]


class SensorBindingIn(BaseModel):
    source_id: int
    location_id: int | None = Field(None, description="The location, by its id.")
    location: str | None = Field(None, max_length=64, description="The location, by name (an id is handed out).")
    spool_id: int | None = None
    humidity: SensorRefIn | None = None
    temperature: SensorRefIn | None = None
    max_humidity: float | None = Field(None, ge=0, le=100, description="Percent. Null: the general limit.")


class SensorBindingUpdate(BaseModel):
    source_id: int | None = None
    humidity: SensorRefIn | None = None
    temperature: SensorRefIn | None = None
    max_humidity: float | None = Field(None, ge=0, le=100)


class SensorBindingOut(BaseModel):
    id: int
    source_id: int
    source_name: str | None
    location_id: int | None
    location: str | None = Field(description="The location's current name.")
    spool_id: int | None
    humidity: SensorRefOut | None
    temperature: SensorRefOut | None
    max_humidity: float | None
    limit: float = Field(description="The humidity limit that applies: the binding's, else the general one.")
    last_humidity: float | None
    last_temperature: float | None
    last_read: datetime | None
    too_humid: bool
    last_error: str | None
    last_error_at: datetime | None


class SensorReadResult(BaseModel):
    bindings: list[SensorBindingOut]
    spools_written: int
    locations_written: int


class ClimatePoint(BaseModel):
    at: datetime
    humidity: float | None
    temperature: float | None


class ClimateHistory(BaseModel):
    binding_id: int | None = Field(description="The binding the points come from. Null: no sensor is assigned.")
    limit: float
    since: datetime
    points: list[ClimatePoint] = Field(description=f"At most {MAX_POINTS}, averaged where there are more.")


class SensorImportSource(BaseModel):
    key: str = Field(min_length=1, max_length=64, description="The source's id in the import, for its bindings.")
    name: str = Field(min_length=1, max_length=64)
    kind: Literal["home_assistant", "http"]
    url: str = Field(min_length=1, max_length=outbound.MAX_URL_LENGTH)
    token: str | None = Field(None, max_length=1024)
    headers: dict[str, str] | None = None


class SensorImportBinding(BaseModel):
    source: str = Field(description="The key of its source in this import.")
    location: str | None = Field(None, max_length=64)
    spool_id: int | None = None
    humidity: SensorRefIn | None = None
    temperature: SensorRefIn | None = None
    max_humidity: float | None = Field(None, ge=0, le=100)


class SensorImportIn(BaseModel):
    sources: list[SensorImportSource] = Field(max_length=50)
    bindings: list[SensorImportBinding] = Field(max_length=500)
    humidity_limit: float | None = Field(None, ge=0, le=100, description="Sets the general limit, if given.")


class SensorImportResult(BaseModel):
    sources_created: int
    sources_reused: int
    bindings_created: int
    bindings_updated: int
    skipped: list[str] = Field(description="Bindings that were not taken over, and why.")


# Helpers.


def _bad(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse(status_code=status, content={"message": message})


def _check_headers(headers: dict[str, str] | None, kind: str) -> dict[str, str]:
    if not headers:
        return {}
    if kind != HTTP:
        raise ValueError("Headers are only for HTTP sources.")
    if len(headers) > MAX_HEADERS:
        raise ValueError(f"At most {MAX_HEADERS} headers.")
    out = {}
    for name, value in headers.items():
        if not _HEADER_NAME.fullmatch(name):
            raise ValueError(f"Invalid header name: {name[:64]}")
        if "\n" in value or "\r" in value or len(value) > 1024:  # noqa: PLR2004
            raise ValueError(f"Invalid value for header {name}.")
        out[name] = value
    return out


def _check_url(url: str) -> str:
    return outbound.validate_url(url.strip())


def _check_ref(ref: SensorRefIn | None, kind: str) -> str | None:
    if ref is None:
        return None
    entity = ref.entity.strip()
    if kind == HOME_ASSISTANT:
        if not _HA_ENTITY.fullmatch(entity):
            raise ValueError(f"Not a Home Assistant entity id: {entity[:64]} (e.g. sensor.box_humidity).")
        return json.dumps(Ref(entity=entity).as_json())
    if entity.startswith(("http://", "https://")):
        _check_url(entity)
    elif any(c in entity for c in "\r\n "):
        raise ValueError("The path must not contain spaces.")
    return json.dumps(Ref(entity=entity, path=(ref.path or "").strip() or None, fahrenheit=ref.fahrenheit).as_json())


def _source_out(source: models.SensorSource) -> SensorSourceOut:
    try:
        secrets = secretbox.decrypt_json(engine.SECRET_PURPOSE, source.secret)
        readable = True
    except secretbox.SecretUnavailableError:
        secrets, readable = {}, False
    config = engine.source_config(source)
    headers = secrets.get("headers") if isinstance(secrets.get("headers"), dict) else {}
    names = sorted(set(config.get("header_names") or []) | set(headers))
    return SensorSourceOut(
        id=source.id,
        name=source.name,
        kind=source.kind,
        url=str(config.get("url", "")),
        header_names=names,
        token_set=bool(secrets.get("token")),
        secrets_readable=readable,
        created=source.created,
        last_success=source.last_success,
        last_error=source.last_error,
        last_error_at=source.last_error_at,
    )


def _ref_out(stored: str | None) -> SensorRefOut | None:
    ref = Ref.parse(stored)
    return SensorRefOut(entity=ref.entity, path=ref.path, fahrenheit=ref.fahrenheit) if ref else None


async def _bindings_out(db: AsyncSession, bindings: list[models.SensorBinding]) -> list[SensorBindingOut]:
    sources = {s.id: s.name for s in (await db.execute(sqlalchemy.select(models.SensorSource))).scalars()}
    names = dict(await db_location.all_ids(db))
    general = await engine.humidity_limit(db)
    out = []
    for b in bindings:
        limit = b.max_humidity if b.max_humidity is not None else general
        out.append(
            SensorBindingOut(
                id=b.id,
                source_id=b.source_id,
                source_name=sources.get(b.source_id),
                location_id=b.location_id,
                location=names.get(b.location_id) if b.location_id is not None else None,
                spool_id=b.spool_id,
                humidity=_ref_out(b.humidity),
                temperature=_ref_out(b.temperature),
                max_humidity=b.max_humidity,
                limit=limit,
                last_humidity=b.last_humidity,
                last_temperature=b.last_temperature,
                last_read=b.last_read,
                too_humid=b.last_humidity is not None and b.last_humidity > limit,
                last_error=b.last_error,
                last_error_at=b.last_error_at,
            ),
        )
    return out


async def _all_bindings(db: AsyncSession) -> list[models.SensorBinding]:
    return list((await db.execute(sqlalchemy.select(models.SensorBinding).order_by(models.SensorBinding.id))).scalars())


async def _source(db: AsyncSession, source_id: int) -> models.SensorSource:
    source = await db.get(models.SensorSource, source_id)
    if source is None:
        raise ItemNotFoundError(f"No sensor source with ID {source_id} found.")
    return source


async def _binding(db: AsyncSession, binding_id: int) -> models.SensorBinding:
    binding = await db.get(models.SensorBinding, binding_id)
    if binding is None:
        raise ItemNotFoundError(f"No sensor assignment with ID {binding_id} found.")
    return binding


def _now() -> datetime:
    return datetime.utcnow().replace(microsecond=0)


def _new_source(name: str, kind: str, url: str, token: str | None, headers: dict[str, str]) -> models.SensorSource:
    secrets: dict[str, Any] = {}
    if kind == HOME_ASSISTANT and token:
        secrets["token"] = token
    if headers:
        secrets["headers"] = headers
    return models.SensorSource(
        name=name,
        kind=kind,
        config=json.dumps({"url": url, "header_names": sorted(headers)}),
        secret=secretbox.encrypt_json(engine.SECRET_PURPOSE, secrets) if secrets else None,
        created=_now(),
    )


async def _target(
    db: AsyncSession,
    *,
    location_id: int | None,
    location: str | None,
    spool_id: int | None,
) -> tuple[int | None, int | None]:
    """Resolve what a binding is for. Exactly one of location and spool."""
    given = [location_id is not None, bool(location and location.strip()), spool_id is not None]
    if sum(given) != 1:
        raise ValueError("Assign the sensor to exactly one location or one spool.")
    if spool_id is not None:
        if await db.get(models.Spool, spool_id) is None:
            raise ValueError(f"No spool with ID {spool_id} found.")
        return None, spool_id
    if location_id is not None:
        if await db_location.get_name(db, location_id) is None:
            raise ValueError(f"No location has the id {location_id}.")
        return location_id, None
    name = (location or "").strip()
    return (await db_location.ensure_ids(db, [name]))[name], None


async def _taken(
    db: AsyncSession, location_id: int | None, spool_id: int | None, *, besides: int | None = None
) -> bool:
    column = models.SensorBinding.location_id if location_id is not None else models.SensorBinding.spool_id
    stmt = sqlalchemy.select(models.SensorBinding.id).where(
        column == (location_id if location_id is not None else spool_id)
    )
    if besides is not None:
        stmt = stmt.where(models.SensorBinding.id != besides)
    return (await db.execute(stmt)).first() is not None


def _test_failure(exc: SensorError) -> SensorTestResult:
    return SensorTestResult(ok=False, error=exc.describe(), kind=str(exc.kind))


# Sources.


@router.get("/sources", name="List sensor sources", dependencies=[Depends(require_sensor_admin())])
async def list_sources(db: Annotated[AsyncSession, Depends(get_db_session)]) -> list[SensorSourceOut]:
    rows = await db.execute(sqlalchemy.select(models.SensorSource).order_by(models.SensorSource.id))
    return [_source_out(s) for s in rows.scalars()]


@router.post(
    "/sources",
    name="Add a sensor source",
    status_code=201,
    response_model=SensorSourceOut,
    responses={400: {"model": Message}},
)
async def create_source(  # noqa: ANN201
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_sensor_admin())],
    body: SensorSourceIn,
):
    try:
        url = _check_url(body.url)
        headers = _check_headers(body.headers, body.kind)
        if body.kind == HOME_ASSISTANT and not body.token:
            raise ValueError("A Home Assistant source needs a long-lived access token.")
    except ValueError as exc:
        return _bad(str(exc))
    source = _new_source(body.name, body.kind, url, body.token, headers)
    db.add(source)
    await db.commit()
    await audit.record(request, audit.AuditEvent.SENSOR_SOURCE_CREATED, principal=principal, target=source.name)
    return JSONResponse(status_code=201, content=jsonable_encoder(_source_out(source)))


@router.post(
    "/sources/test",
    name="Test an unsaved sensor source",
    description="Checks a connection before it is saved: Home Assistant's /api/ (the token), else the URL.",
    dependencies=[Depends(require_sensor_admin())],
    responses={400: {"model": Message}},
)
async def test_unsaved_source(body: SensorSourceIn) -> SensorTestResult:
    try:
        url = _check_url(body.url)
        headers = _check_headers(body.headers, body.kind)
    except ValueError as exc:
        return SensorTestResult(ok=False, error=str(exc), kind="not_allowed")
    try:
        await Reader().test(engine.Source(kind=body.kind, url=url, token=body.token, headers=headers))
    except SensorError as exc:
        return _test_failure(exc)
    return SensorTestResult(ok=True)


@router.get(
    "/sources/{source_id}",
    name="Get a sensor source",
    responses={404: {"model": Message}},
    dependencies=[Depends(require_sensor_admin())],
)
async def get_source(db: Annotated[AsyncSession, Depends(get_db_session)], source_id: int) -> SensorSourceOut:
    return _source_out(await _source(db, source_id))


@router.patch(
    "/sources/{source_id}",
    name="Change a sensor source",
    description="Credentials not given keep their stored value.",
    response_model=SensorSourceOut,
    responses={400: {"model": Message}, 404: {"model": Message}},
)
async def update_source(  # noqa: ANN201, C901
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_sensor_admin())],
    source_id: int,
    body: SensorSourceUpdate,
):
    source = await _source(db, source_id)
    patch = body.model_dump(exclude_unset=True)
    config = engine.source_config(source)
    try:
        current = secretbox.decrypt_json(engine.SECRET_PURPOSE, source.secret)
    except secretbox.SecretUnavailableError:
        current = {}
    try:
        if patch.get("url") is not None:
            config["url"] = _check_url(patch["url"])
        if "token" in patch:
            if source.kind != HOME_ASSISTANT:
                raise ValueError("Only Home Assistant sources have a token.")
            if patch["token"]:
                current["token"] = patch["token"]
            else:
                current.pop("token", None)
        if "headers" in patch:
            stored = current.get("headers") if isinstance(current.get("headers"), dict) else {}
            given = patch["headers"] or {}
            # An empty value keeps the stored one: the client cannot read it back to resend it.
            merged = {k: (v if v else stored.get(k, "")) for k, v in given.items()}
            headers = _check_headers({k: v for k, v in merged.items() if v}, source.kind)
            if headers:
                current["headers"] = headers
            else:
                current.pop("headers", None)
            config["header_names"] = sorted(headers)
        if source.kind == HOME_ASSISTANT and not current.get("token"):
            raise ValueError("A Home Assistant source needs a long-lived access token.")
    except ValueError as exc:
        return _bad(str(exc))
    if patch.get("name"):
        source.name = patch["name"]
    source.config = json.dumps(config)
    source.secret = secretbox.encrypt_json(engine.SECRET_PURPOSE, current) if current else None
    await db.commit()
    engine.request_run()
    await audit.record(
        request,
        audit.AuditEvent.SENSOR_SOURCE_UPDATED,
        principal=principal,
        target=source.name,
        detail={"changed": sorted(patch)},
    )
    return _source_out(source)


@router.delete(
    "/sources/{source_id}",
    name="Delete a sensor source",
    description="Deletes its assignments and their climate history too. Values already written stay.",
    status_code=204,
    responses={404: {"model": Message}},
)
async def delete_source(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_sensor_admin())],
    source_id: int,
) -> Response:
    source = await _source(db, source_id)
    name = source.name
    bindings = (
        await db.execute(sqlalchemy.select(models.SensorBinding).where(models.SensorBinding.source_id == source_id))
    ).scalars()
    for binding in list(bindings):
        await engine.delete_binding(db, binding)
    await db.delete(source)
    await db.commit()
    await audit.record(request, audit.AuditEvent.SENSOR_SOURCE_DELETED, principal=principal, target=name)
    return Response(status_code=204)


@router.post(
    "/sources/{source_id}/test",
    name="Test a sensor source",
    responses={404: {"model": Message}},
    dependencies=[Depends(require_sensor_admin())],
)
async def test_source(db: Annotated[AsyncSession, Depends(get_db_session)], source_id: int) -> SensorTestResult:
    source = await _source(db, source_id)
    now = _now()
    try:
        await Reader().test(engine.reader_source(source))
    except SensorError as exc:
        source.last_error, source.last_error_at = exc.describe(), now
        await db.commit()
        return _test_failure(exc)
    source.last_success = now
    await db.commit()
    return SensorTestResult(ok=True)


@router.get(
    "/sources/{source_id}/entities",
    name="List the sensors of a Home Assistant source",
    description="The humidity and temperature entities (sensor.*), to pick from when assigning.",
    responses={400: {"model": Message}, 404: {"model": Message}, 502: {"model": Message}},
    dependencies=[Depends(require_sensor_admin())],
)
async def list_entities(  # noqa: ANN201
    db: Annotated[AsyncSession, Depends(get_db_session)],
    source_id: int,
):
    source = await _source(db, source_id)
    if source.kind != HOME_ASSISTANT:
        return _bad("Only Home Assistant sources list their sensors.")
    try:
        entities = await Reader().ha_entities(engine.reader_source(source))
    except SensorError as exc:
        return _bad(exc.describe(), status=502)
    return [
        HaEntityOut(entity_id=e.entity_id, name=e.name, state=e.state, unit=e.unit, metric=e.metric)  # type: ignore[arg-type]
        for e in entities
    ]


# Bindings.


@router.get("/bindings", name="List sensor assignments", dependencies=[Depends(require_level(Level.READ))])
async def list_bindings(db: Annotated[AsyncSession, Depends(get_db_session)]) -> list[SensorBindingOut]:
    return await _bindings_out(db, await _all_bindings(db))


@router.post(
    "/bindings",
    name="Assign sensors",
    description="To a location or to a single spool; one assignment each. A spool's wins over its location's.",
    status_code=201,
    response_model=SensorBindingOut,
    responses={400: {"model": Message}, 409: {"model": Message}},
    dependencies=[Depends(require_sensor_admin())],
)
async def create_binding(  # noqa: ANN201
    db: Annotated[AsyncSession, Depends(get_db_session)],
    body: SensorBindingIn,
):
    source = await db.get(models.SensorSource, body.source_id)
    if source is None:
        return _bad(f"No sensor source with ID {body.source_id} found.")
    try:
        humidity = _check_ref(body.humidity, source.kind)
        temperature = _check_ref(body.temperature, source.kind)
        if humidity is None and temperature is None:
            raise ValueError("Assign a humidity or a temperature sensor.")
        location_id, spool_id = await _target(
            db,
            location_id=body.location_id,
            location=body.location,
            spool_id=body.spool_id,
        )
    except ValueError as exc:
        return _bad(str(exc))
    if await _taken(db, location_id, spool_id):
        return _bad("This location or spool has sensors assigned already; change that assignment.", status=409)
    binding = models.SensorBinding(
        source_id=source.id,
        location_id=location_id,
        spool_id=spool_id,
        humidity=humidity,
        temperature=temperature,
        max_humidity=body.max_humidity,
        created=_now(),
    )
    db.add(binding)
    await db.commit()
    engine.request_run()
    return JSONResponse(status_code=201, content=jsonable_encoder((await _bindings_out(db, [binding]))[0]))


@router.patch(
    "/bindings/{binding_id}",
    name="Change a sensor assignment",
    response_model=SensorBindingOut,
    responses={400: {"model": Message}, 404: {"model": Message}},
    dependencies=[Depends(require_sensor_admin())],
)
async def update_binding(  # noqa: ANN201
    db: Annotated[AsyncSession, Depends(get_db_session)],
    binding_id: int,
    body: SensorBindingUpdate,
):
    binding = await _binding(db, binding_id)
    patch = body.model_dump(exclude_unset=True)
    source_id = patch.get("source_id") or binding.source_id
    source = await db.get(models.SensorSource, source_id)
    if source is None:
        return _bad(f"No sensor source with ID {source_id} found.")
    try:
        humidity = _check_ref(body.humidity, source.kind) if "humidity" in patch else binding.humidity
        temperature = _check_ref(body.temperature, source.kind) if "temperature" in patch else binding.temperature
        if source_id != binding.source_id:
            # The stored references must suit the new source's kind.
            humidity = _check_ref(_as_ref_in(humidity), source.kind)
            temperature = _check_ref(_as_ref_in(temperature), source.kind)
        if humidity is None and temperature is None:
            raise ValueError("Assign a humidity or a temperature sensor.")
    except ValueError as exc:
        return _bad(str(exc))
    binding.source_id = source_id
    binding.humidity, binding.temperature = humidity, temperature
    if "max_humidity" in patch:
        binding.max_humidity = patch["max_humidity"]
    await db.commit()
    engine.request_run()
    return (await _bindings_out(db, [binding]))[0]


def _as_ref_in(stored: str | None) -> SensorRefIn | None:
    ref = Ref.parse(stored)
    return SensorRefIn(entity=ref.entity, path=ref.path, fahrenheit=ref.fahrenheit) if ref else None


@router.delete(
    "/bindings/{binding_id}",
    name="Remove a sensor assignment",
    description="Deletes its climate history. The values already written to spools and the location stay.",
    status_code=204,
    responses={404: {"model": Message}},
    dependencies=[Depends(require_sensor_admin())],
)
async def delete_binding(db: Annotated[AsyncSession, Depends(get_db_session)], binding_id: int) -> Response:
    await engine.delete_binding(db, await _binding(db, binding_id))
    await db.commit()
    return Response(status_code=204)


@router.post(
    "/read",
    name="Read the sensors now",
    description="Reads every assigned sensor and writes the values, instead of waiting for the interval.",
    dependencies=[Depends(require_level(Level.MANAGE))],
)
async def read_now(db: Annotated[AsyncSession, Depends(get_db_session)]) -> SensorReadResult:
    result = await engine.run(db)
    return SensorReadResult(
        bindings=await _bindings_out(db, await _all_bindings(db)),
        spools_written=len(result.spools_written),
        locations_written=len(result.locations_written),
    )


# History.


def _downsample(
    rows: list[tuple[datetime, float | None, float | None]], since: datetime, until: datetime
) -> list[ClimatePoint]:
    if len(rows) <= MAX_POINTS:
        return [ClimatePoint(at=at, humidity=h, temperature=t) for at, h, t in rows]
    span = max((until - since).total_seconds(), 1.0)
    width = span / MAX_POINTS
    buckets: dict[int, list[tuple[datetime, float | None, float | None]]] = {}
    for row in rows:
        index = min(int((row[0] - since).total_seconds() / width), MAX_POINTS - 1)
        buckets.setdefault(index, []).append(row)

    def mean(values: list[float | None]) -> float | None:
        present = [v for v in values if v is not None]
        return round(sum(present) / len(present), 1) if present else None

    out = []
    for index in sorted(buckets):
        bucket = buckets[index]
        middle = since + timedelta(seconds=(index + 0.5) * width)
        out.append(
            ClimatePoint(
                at=middle.replace(microsecond=0),
                humidity=mean([r[1] for r in bucket]),
                temperature=mean([r[2] for r in bucket]),
            ),
        )
    return out


@router.get(
    "/history",
    name="Climate history",
    description=(
        "The history of one assignment, of the assignment of a location, or of what applies to a spool "
        "(its own assignment, else its location's)."
    ),
    responses={400: {"model": Message}, 404: {"model": Message}},
    dependencies=[Depends(require_level(Level.READ))],
)
async def history(  # noqa: ANN201
    db: Annotated[AsyncSession, Depends(get_db_session)],
    binding_id: Annotated[int | None, Query()] = None,
    location_id: Annotated[int | None, Query()] = None,
    spool_id: Annotated[int | None, Query()] = None,
    hours: Annotated[int, Query(ge=1, le=engine.MAX_HISTORY_DAYS * 24)] = DEFAULT_HOURS,
):
    if sum(v is not None for v in (binding_id, location_id, spool_id)) != 1:
        return _bad("Give exactly one of binding_id, location_id and spool_id.")
    binding: models.SensorBinding | None = None
    if binding_id is not None:
        binding = await _binding(db, binding_id)
    elif location_id is not None:
        binding = await _binding_for_location(db, location_id)
    else:
        spool = await db.get(models.Spool, spool_id)
        if spool is None:
            raise ItemNotFoundError(f"No spool with ID {spool_id} found.")
        binding = (
            await db.execute(sqlalchemy.select(models.SensorBinding).where(models.SensorBinding.spool_id == spool_id))
        ).scalar_one_or_none()
        if binding is None and spool.location:
            ids = [id_ for id_, name in await db_location.all_ids(db) if name == spool.location]
            if ids:
                binding = await _binding_for_location(db, ids[0])
    general = await engine.humidity_limit(db)
    until = _now()
    since = until - timedelta(hours=hours)
    if binding is None:
        return ClimateHistory(binding_id=None, limit=general, since=since, points=[])
    rows = (
        await db.execute(
            sqlalchemy.select(models.SensorReading.at, models.SensorReading.humidity, models.SensorReading.temperature)
            .where(models.SensorReading.binding_id == binding.id, models.SensorReading.at >= since)
            .order_by(models.SensorReading.at),
        )
    ).tuples()
    return ClimateHistory(
        binding_id=binding.id,
        limit=binding.max_humidity if binding.max_humidity is not None else general,
        since=since,
        points=_downsample(list(rows.all()), since, until),
    )


async def _binding_for_location(db: AsyncSession, location_id: int) -> models.SensorBinding | None:
    """Return the binding of a location. A location merged by a rename has several ids; any counts."""
    name = await db_location.get_name(db, location_id)
    if name is None:
        raise ItemNotFoundError(f"No location has the id {location_id}.")
    ids = [id_ for id_, n in await db_location.all_ids(db) if n == name]
    return (
        (
            await db.execute(
                sqlalchemy.select(models.SensorBinding)
                .where(models.SensorBinding.location_id.in_(ids))
                .order_by(models.SensorBinding.id),
            )
        )
        .scalars()
        .first()
    )


# Moving a setup from the FiloQ app.


@router.post(
    "/import",
    name="Take over sensors from the FiloQ app",
    description=(
        "Creates the sources and assignments of the app's sensor setup in one request. A source with the "
        "same kind and URL is reused. A location or spool that has an assignment already is updated."
    ),
    responses={400: {"model": Message}},
)
async def import_setup(  # noqa: ANN201, C901, PLR0915
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_sensor_admin())],
    body: SensorImportIn,
):
    existing = {
        (s.kind, engine.source_config(s).get("url")): s
        for s in (await db.execute(sqlalchemy.select(models.SensorSource))).scalars()
    }
    by_key: dict[str, models.SensorSource] = {}
    created = reused = 0
    try:
        for item in body.sources:
            url = _check_url(item.url)
            headers = _check_headers(item.headers, item.kind)
            source = existing.get((item.kind, url))
            if source is None:
                if item.kind == HOME_ASSISTANT and not item.token:
                    raise ValueError(f"{item.name}: a Home Assistant source needs its token.")
                source = _new_source(item.name, item.kind, url, item.token, headers)
                db.add(source)
                await db.flush()
                existing[(item.kind, url)] = source
                created += 1
            else:
                reused += 1
            by_key[item.key] = source
    except ValueError as exc:
        await db.rollback()
        return _bad(str(exc))

    bindings_created = bindings_updated = 0
    skipped: list[str] = []
    for item in body.bindings:
        label = item.location or (f"#{item.spool_id}" if item.spool_id is not None else "?")
        source = by_key.get(item.source)
        if source is None:
            skipped.append(f"{label}: unknown source")
            continue
        try:
            humidity = _check_ref(item.humidity, source.kind)
            temperature = _check_ref(item.temperature, source.kind)
            if humidity is None and temperature is None:
                raise ValueError("no sensor")
            location_id, spool_id = await _target(db, location_id=None, location=item.location, spool_id=item.spool_id)
        except ValueError as exc:
            skipped.append(f"{label}: {exc}")
            continue
        column = models.SensorBinding.location_id if location_id is not None else models.SensorBinding.spool_id
        binding = (
            await db.execute(
                sqlalchemy.select(models.SensorBinding).where(
                    column == (location_id if location_id is not None else spool_id),
                ),
            )
        ).scalar_one_or_none()
        if binding is None:
            db.add(
                models.SensorBinding(
                    source_id=source.id,
                    location_id=location_id,
                    spool_id=spool_id,
                    humidity=humidity,
                    temperature=temperature,
                    max_humidity=item.max_humidity,
                    created=_now(),
                ),
            )
            bindings_created += 1
        else:
            binding.source_id = source.id
            binding.humidity, binding.temperature = humidity, temperature
            binding.max_humidity = item.max_humidity
            bindings_updated += 1
    if body.humidity_limit is not None and not math.isnan(body.humidity_limit):
        from spoolman.database import setting as db_setting  # noqa: PLC0415
        from spoolman.settings import parse_setting  # noqa: PLC0415

        await db_setting.update(
            db=db,
            definition=parse_setting("sensor_humidity_limit"),
            value=json.dumps(body.humidity_limit),
        )
    await db.commit()
    engine.request_run()
    await audit.record(
        request,
        audit.AuditEvent.SENSOR_IMPORTED,
        principal=principal,
        detail={"sources": created, "bindings": bindings_created + bindings_updated},
    )
    return SensorImportResult(
        sources_created=created,
        sources_reused=reused,
        bindings_created=bindings_created,
        bindings_updated=bindings_updated,
        skipped=skipped,
    )
