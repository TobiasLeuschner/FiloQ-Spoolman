"""Backups and restore. Administrators only, except the status. See spoolman.backup.

The older POST /backup (a copy of a SQLite file, kept for compatibility) is unrelated.
"""

import asyncio
import contextlib
import json
import os
import re
import secrets
import tempfile
from pathlib import Path
from typing import Annotated, Any

import sqlalchemy
from fastapi import APIRouter, Depends, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from spoolman import maintenance
from spoolman.api.v1.models import Message, SpoolmanDateTime
from spoolman.auth import audit
from spoolman.auth.dependencies import require_admin, require_level
from spoolman.auth.levels import Level
from spoolman.auth.principal import Principal
from spoolman.backup import archive, service, targets
from spoolman.database import models
from spoolman.database.database import get_db_session
from spoolman.exceptions import ItemNotFoundError

router = APIRouter(prefix="/backups", tags=["backups"])

# ruff: noqa: D103

UPLOAD_LIMIT_MB = int(os.getenv("SPOOLMAN_BACKUP_UPLOAD_LIMIT_MB", "1024") or "1024")


class BackupOut(BaseModel):
    id: int
    created: SpoolmanDateTime
    kind: str = Field(description="manual, scheduled, pre_restore or uploaded.")
    status: str = Field(description="running, success or failed.")
    filename: str | None = None
    size: int | None = Field(None, description="Bytes.")
    sha256: str | None = None
    encrypted: bool
    app_version: str | None = None
    schema_revision: str | None = None
    counts: dict[str, int] | None = Field(None, description="Rows per table.")
    targets: dict[str, str] | None = Field(None, description="Target to 'ok' or the error.")
    error: str | None = None
    note: str | None = None
    local: bool = Field(description="Whether the file is on this server and can be downloaded or restored.")


class BackupConfigOut(BaseModel):
    config: dict[str, Any] = Field(description="Schedule, retention, encryption and targets, without credentials.")
    secrets_set: dict[str, Any] = Field(description="Which credentials are stored. Their values are never returned.")
    local_folder: str


class BackupConfigIn(BaseModel):
    config: dict[str, Any] = Field(default_factory=dict, description="Keys to change; others are kept.")
    secrets: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "passphrase, and {s3: {access_key, secret_key}}, {webdav: {password}}, {ftp: {password}}. "
            "Left out: kept; empty: removed."
        ),
    )


class TestIn(BaseModel):
    config: dict[str, Any] | None = Field(
        None,
        description="The target's settings to test instead of the saved ones, e.g. from a form not saved yet.",
    )
    secrets: dict[str, Any] = Field(
        default_factory=dict,
        description="The target's credentials to test with. Left out or empty: the stored ones are used.",
    )


class CreateIn(BaseModel):
    note: str | None = Field(None, max_length=256)


class PassphraseIn(BaseModel):
    passphrase: str | None = Field(None, max_length=1024, description="For encrypted backups.")


class RestoreIn(PassphraseIn):
    confirm: bool = Field(description="Must be true: the restore replaces all data.")


class FetchIn(BaseModel):
    name: str = Field(max_length=128)


class RemoteFileOut(BaseModel):
    name: str
    size: int | None = Field(None, description="Bytes.")
    modified: SpoolmanDateTime | None = Field(None, description="Last change at the target. UTC Timezone.")


class StatusOut(BaseModel):
    maintenance: str | None = Field(None, description="Why the server is in maintenance mode, if it is.")
    backup_running: bool


def _out(record: models.BackupRecord) -> BackupOut:
    return BackupOut(
        id=record.id,
        created=record.created,
        kind=record.kind,
        status=record.status,
        filename=record.filename,
        size=record.size,
        sha256=record.sha256,
        encrypted=record.encrypted,
        app_version=record.app_version,
        schema_revision=record.schema_revision,
        counts=json.loads(record.counts) if record.counts else None,
        targets=json.loads(record.targets) if record.targets else None,
        error=record.error,
        note=record.note,
        local=record.local,
    )


def _config_out(config: service.Config) -> BackupConfigOut:
    secrets = config.secrets
    return BackupConfigOut(
        config=config.values,
        secrets_set={
            "passphrase": bool(secrets.get("passphrase")),
            "s3": sorted(k for k, v in (secrets.get("s3") or {}).items() if v),
            "webdav": sorted(k for k, v in (secrets.get("webdav") or {}).items() if v),
            "ftp": sorted(k for k, v in (secrets.get("ftp") or {}).items() if v),
        },
        local_folder=str(targets.local_dir()),
    )


async def _record(db: AsyncSession, backup_id: int) -> models.BackupRecord:
    record = await db.get(models.BackupRecord, backup_id)
    if record is None:
        raise ItemNotFoundError(f"No backup with ID {backup_id} found.")
    return record


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"message": message})


@router.get(
    "/status",
    name="Get backup status",
    description="Whether a restore holds the server in maintenance mode, and whether a backup is running.",
    dependencies=[Depends(require_level(Level.READ))],
)
async def status() -> StatusOut:
    return StatusOut(maintenance=maintenance.active(), backup_running=service._lock.locked())  # noqa: SLF001


@router.get(
    "/config",
    name="Get the backup configuration",
    dependencies=[Depends(require_admin())],
)
async def get_config(db: Annotated[AsyncSession, Depends(get_db_session)]) -> BackupConfigOut:
    return _config_out(await service.load_config(db))


@router.put(
    "/config",
    name="Change the backup configuration",
    response_model=BackupConfigOut,
    responses={400: {"model": Message}},
)
async def put_config(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_admin())],
    body: BackupConfigIn,
) -> JSONResponse:
    try:
        config = await service.save_config(db, body.config, body.secrets)
    except (ValueError, targets.TargetError) as exc:
        return _error(400, str(exc))
    await audit.record(
        request,
        audit.AuditEvent.BACKUP_SETTINGS_CHANGED,
        principal=principal,
        detail={"changed": sorted(body.config) + (["secrets"] if body.secrets else [])},
    )
    return JSONResponse(content=jsonable_encoder(_config_out(config)))


@router.post(
    "/targets/{name}/test",
    name="Test a backup target",
    description=(
        "Lists the target's backups, which needs working credentials. With a body, tests the given settings "
        "(not saved) and falls back to the stored credentials for any left empty."
    ),
    responses={404: {"model": Message}},
    dependencies=[Depends(require_admin())],
)
async def check_target(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    name: str,
    body: TestIn | None = None,
) -> dict[str, Any]:
    if name not in targets.TARGETS:
        raise ItemNotFoundError(f"No target {name}.")
    config = await service.load_config(db)
    try:
        if body is not None and body.config is not None:
            target = service.unsaved_target(config, name, body.config, body.secrets)
        else:
            target = service.target(config, name)
        files = await target.list()
    except (ValueError, targets.TargetError, service.BackupError) as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "files": len(files)}


@router.get(
    "",
    name="List backups",
    description="Newest first. The total is in the x-total-count header.",
    response_model=list[BackupOut],
    dependencies=[Depends(require_admin())],
)
async def find(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> JSONResponse:
    total = await db.scalar(sqlalchemy.select(sqlalchemy.func.count(models.BackupRecord.id)))
    rows = (
        await db.execute(
            sqlalchemy.select(models.BackupRecord)
            .order_by(models.BackupRecord.created.desc(), models.BackupRecord.id.desc())
            .limit(limit)
            .offset(offset),
        )
    ).scalars()
    return JSONResponse(
        content=jsonable_encoder([_out(r) for r in rows], exclude_none=True),
        headers={"x-total-count": str(total or 0)},
    )


@router.post(
    "",
    name="Make a backup now",
    status_code=201,
    response_model=BackupOut,
    responses={500: {"model": Message}},
)
async def create(
    request: Request,
    principal: Annotated[Principal, Depends(require_admin())],
    body: CreateIn | None = None,
) -> JSONResponse:
    try:
        record = await service.create("manual", note=body.note if body else None)
    except service.BackupError as exc:
        return _error(500, str(exc))
    await audit.record(request, audit.AuditEvent.BACKUP_CREATED, principal=principal, target=record.filename)
    return JSONResponse(status_code=201, content=jsonable_encoder(_out(record), exclude_none=True))


@router.get(
    "/{backup_id}/download",
    name="Download a backup",
    response_class=FileResponse,
    responses={404: {"model": Message}},
)
async def download(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_admin())],
    backup_id: int,
) -> Response:
    record = await _record(db, backup_id)
    if not record.local or not record.filename:
        raise ItemNotFoundError("This backup is not on this server.")
    path = targets.local_path(record.filename)
    if not path.exists():
        raise ItemNotFoundError("The backup file is missing.")
    await audit.record(request, audit.AuditEvent.BACKUP_DOWNLOADED, principal=principal, target=record.filename)
    return FileResponse(path, media_type="application/octet-stream", filename=record.filename)


@router.delete(
    "/{backup_id}",
    name="Delete a backup",
    description="Deletes the local file and, with remote=true, the copies on the targets too.",
    status_code=204,
    responses={404: {"model": Message}},
)
async def delete(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_admin())],
    backup_id: int,
    remote: bool = False,  # noqa: FBT001, FBT002
) -> Response:
    record = await _record(db, backup_id)
    if record.filename:
        targets.local_path(record.filename).unlink(missing_ok=True)
        if remote:
            config = await service.load_config(db)
            for name in json.loads(record.targets or "{}"):
                if name == "local":
                    continue
                with contextlib.suppress(targets.TargetError, service.BackupError):
                    await service.target(config, name).delete(record.filename)
    filename = record.filename
    await db.delete(record)
    await db.commit()
    await audit.record(request, audit.AuditEvent.BACKUP_DELETED, principal=principal, target=filename)
    return Response(status_code=204)


@router.post(
    "/upload",
    name="Upload a backup",
    description=(
        "Send the .fqbak file as the raw request body (Content-Type: application/octet-stream). It is stored "
        "on this server and can then be inspected and restored."
    ),
    status_code=201,
    response_model=BackupOut,
    responses={400: {"model": Message}, 413: {"model": Message}},
    dependencies=[Depends(require_admin())],
)
async def upload(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    filename: Annotated[str, Query(max_length=128)] = "backup.fqbak",
) -> JSONResponse:
    limit = UPLOAD_LIMIT_MB * 1024 * 1024
    now = service._now()  # noqa: SLF001
    stem = re.sub(r"[^A-Za-z0-9._-]", "_", Path(filename).stem)[:40] or "backup"
    name = f"filoq-spoolman-{now.strftime('%Y%m%d-%H%M%S')}-{stem}-{secrets.token_hex(3)}-uploaded{archive.EXTENSION}"
    final = targets.local_path(name)
    size = 0
    with tempfile.NamedTemporaryFile(dir=targets.local_dir(), delete=False) as handle:
        temp = Path(handle.name)
        try:
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    raise ValueError(f"The file is larger than {UPLOAD_LIMIT_MB} MB.")  # noqa: TRY301
                handle.write(chunk)
        except ValueError as exc:
            handle.close()
            temp.unlink(missing_ok=True)
            return _error(413, str(exc))
    try:
        encrypted = archive.is_encrypted(temp)
        if not encrypted:
            opened = await asyncio.to_thread(archive.open_zip, temp)
            opened.zip.close()
    except archive.ArchiveError as exc:
        temp.unlink(missing_ok=True)
        return _error(400, str(exc))
    temp.replace(final)
    record = models.BackupRecord(
        created=now,
        kind="uploaded",
        status="success",
        filename=name,
        size=size,
        sha256=await asyncio.to_thread(archive.file_sha256, final),
        encrypted=encrypted,
        local=True,
        note=filename[:256],
    )
    db.add(record)
    await db.commit()
    return JSONResponse(status_code=201, content=jsonable_encoder(_out(record), exclude_none=True))


@router.get(
    "/remote/{name}",
    name="List backups at a target",
    response_model=list[RemoteFileOut],
    responses={400: {"model": Message}, 404: {"model": Message}},
    dependencies=[Depends(require_admin())],
)
async def remote_list(db: Annotated[AsyncSession, Depends(get_db_session)], name: str) -> JSONResponse:
    if name not in targets.TARGETS or name == "local":
        raise ItemNotFoundError(f"No remote target {name}.")
    try:
        files = await service.target(await service.load_config(db), name).list()
    except (targets.TargetError, service.BackupError) as exc:
        return _error(400, str(exc))
    return JSONResponse(content=jsonable_encoder([RemoteFileOut(**f.__dict__) for f in files]))


@router.post(
    "/remote/{name}/fetch",
    name="Fetch a backup from a target",
    description="Downloads a backup from S3, WebDAV or FTP to this server, to inspect and restore it.",
    status_code=201,
    response_model=BackupOut,
    responses={400: {"model": Message}, 404: {"model": Message}},
    dependencies=[Depends(require_admin())],
)
async def remote_fetch(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    name: str,
    body: FetchIn,
) -> JSONResponse:
    if name not in targets.TARGETS or name == "local":
        raise ItemNotFoundError(f"No remote target {name}.")
    try:
        targets.check_name(body.name)
        local_name = body.name if body.name.endswith("-uploaded.fqbak") else body.name[:-6] + "-uploaded.fqbak"
        final = targets.local_path(targets.check_name(local_name))
        await service.target(await service.load_config(db), name).get(body.name, final)
    except (targets.TargetError, service.BackupError) as exc:
        return _error(400, str(exc))
    record = models.BackupRecord(
        created=service._now(),  # noqa: SLF001
        kind="uploaded",
        status="success",
        filename=final.name,
        size=final.stat().st_size,
        sha256=await asyncio.to_thread(archive.file_sha256, final),
        encrypted=archive.is_encrypted(final),
        local=True,
        note=f"{name}: {body.name}",
    )
    db.add(record)
    await db.commit()
    return JSONResponse(status_code=201, content=jsonable_encoder(_out(record), exclude_none=True))


@router.post(
    "/{backup_id}/inspect",
    name="Inspect a backup",
    description=(
        "Decrypts (with the passphrase) and checks every checksum, then compares the backup with this server: "
        "versions, compatibility, whether this server made it, and rows per table now and in the backup."
    ),
    responses={400: {"model": Message}, 404: {"model": Message}},
    dependencies=[Depends(require_admin())],
)
async def inspect(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    backup_id: int,
    body: PassphraseIn | None = None,
) -> JSONResponse:
    record = await _record(db, backup_id)
    if not record.local or not record.filename:
        raise ItemNotFoundError("This backup is not on this server.")
    try:
        prepared = await asyncio.to_thread(
            service.prepare,
            targets.local_path(record.filename),
            body.passphrase if body else None,
        )
    except archive.ArchiveError as exc:
        status_code = 401 if isinstance(exc, archive.PassphraseError) else 400
        return _error(status_code, str(exc))
    try:
        result = await service.inspect(db, prepared)
    finally:
        await asyncio.to_thread(prepared.close)
    return JSONResponse(content=jsonable_encoder(result.__dict__))


@router.post(
    "/{backup_id}/restore",
    name="Restore a backup",
    description=(
        "Replaces ALL data with the backup's, keeping ids. A safety backup of the current data is made first. "
        "The server answers 503 to everything else meanwhile. All or nothing: on any error nothing changes. "
        "Everyone is signed out afterwards."
    ),
    responses={400: {"model": Message}, 401: {"model": Message}, 404: {"model": Message}, 409: {"model": Message}},
)
async def restore(
    request: Request,
    principal: Annotated[Principal, Depends(require_admin())],
    backup_id: int,
    body: RestoreIn,
) -> JSONResponse:
    if not body.confirm:
        return _error(400, "Set confirm to true: the restore replaces all data.")
    if maintenance.active():
        return _error(409, "Another restore is running.")
    try:
        result = await service.restore(backup_id, body.passphrase)
    except archive.PassphraseError as exc:
        return _error(401, str(exc))
    except service.BackupError as exc:
        return _error(409, str(exc))
    # The restored data may not have the restoring account; then the entry names nobody.
    generator = get_db_session()
    db = await anext(generator)
    try:
        still_there = principal.user_id is not None and await db.get(models.AuthUser, principal.user_id) is not None
    finally:
        await generator.aclose()
    await audit.record(
        request,
        audit.AuditEvent.BACKUP_RESTORED,
        principal=principal if still_there else None,
        target=f"#{backup_id}",
        detail={"safety_backup": result["safety_backup"]},
    )
    return JSONResponse(content=jsonable_encoder(result))
