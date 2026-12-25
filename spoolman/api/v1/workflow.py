"""Workflow endpoints. See spoolman.workflows.

Anyone who can read sees the workflows and their run history; running one by hand needs edit
rights. Creating and changing workflows, credentials and webhooks is for administrators only:
a workflow changes data on its own and can send it to other systems.

The incoming webhook (``POST /workflow/hook/{slug}``) is the one route without a sign-in: the
calling system proves itself with the webhook's own token instead.
"""

import asyncio
import hashlib
import hmac
import json
import secrets
import time
from collections import deque
from datetime import datetime, timezone
from typing import Annotated, Any, Final

import sqlalchemy
from fastapi import APIRouter, Depends, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from spoolman import outbound, secretbox
from spoolman.api.v1.models import Message
from spoolman.auth import audit
from spoolman.auth.dependencies import require_admin, require_level, require_workflow_admin, ws_authenticated
from spoolman.auth.levels import Level
from spoolman.auth.principal import Principal
from spoolman.database import models
from spoolman.database.database import get_db_session
from spoolman.exceptions import ItemNotFoundError
from spoolman.workflows import (
    capture,
    catalog,
    credentials,
    definition,
    dispatcher,
    executor,
    expressions,
    messages,
    schedule,
    templates,
)
from spoolman.workflows import http as wf_http
from spoolman.workflows.store import SimStore, StepError
from spoolman.ws import workflow_websocket_manager

# ruff: noqa: D103

router = APIRouter(prefix="/workflow", tags=["workflows"], dependencies=[Depends(messages.from_request)])

# The hooks must be in place before any change is made, also in tests that never start the
# scheduler.
capture.install()

MAX_LIMIT: Final = 500
MAX_HOOK_BODY: Final = 64 * 1024
SAMPLE_SIZE: Final = 16 * 1024
EXPORT_FORMAT: Final = "filoq-workflows"
EXPORT_VERSION: Final = 1
HOOK_HEADERS_DROPPED: Final = frozenset(
    {"authorization", "cookie", "x-webhook-token", "x-api-key", "proxy-authorization"}
)


# Models.


class WorkflowIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(None, max_length=1024)
    icon: str | None = Field(None, max_length=32)
    color: str | None = Field(None, max_length=16)
    enabled: bool = False
    definition: dict[str, Any] = Field(default_factory=dict)


class WorkflowUpdate(BaseModel):
    revision: int = Field(
        description="The revision the change is based on; a newer one on the server is a conflict (409)."
    )
    name: str | None = Field(None, min_length=1, max_length=128)
    description: str | None = Field(None, max_length=1024)
    icon: str | None = Field(None, max_length=32)
    color: str | None = Field(None, max_length=16)
    enabled: bool | None = None
    definition: dict[str, Any] | None = None


class WorkflowEnabled(BaseModel):
    enabled: bool


class WorkflowOut(BaseModel):
    id: int
    name: str
    description: str | None
    icon: str | None
    color: str | None
    enabled: bool
    enabled_since: datetime | None
    definition: dict[str, Any]
    format_version: int
    revision: int
    trigger_types: list[str]
    issues: list[dict[str, Any]]
    created: datetime
    updated: datetime
    created_by: str | None
    updated_by: str | None
    last_run: datetime | None
    last_status: str | None
    run_count: int


class ValidateIn(BaseModel):
    definition: dict[str, Any]
    workflow_id: int | None = None


class ValidateOut(BaseModel):
    definition: dict[str, Any]
    issues: list[dict[str, Any]]
    valid: bool


class SimulateIn(BaseModel):
    definition: dict[str, Any]
    workflow_id: int | None = None
    inputs: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "spool_id / filament_id / vendor_id: a record to simulate on; spool / filament / vendor: values to "
            "use instead of the stored ones; event: {changes: {path: {old, new}}, uid, reader}; webhook: a payload; "
            "responses: {step_id: {status, body}} answers for HTTP steps; trigger_id; now."
        ),
    )


class RunIn(BaseModel):
    entity_type: str | None = Field(None, pattern="^(spool|filament|vendor)$")
    entity_ids: list[int] = Field(default_factory=list, max_length=catalog.MAX_LOOP)


class ExecutionOut(BaseModel):
    id: int
    workflow_id: int | None
    workflow_name: str
    workflow_revision: int
    trigger_type: str
    source: str | None
    entity_type: str | None
    entity_id: int | None
    status: str
    created: datetime
    started: datetime | None
    finished: datetime | None
    duration_ms: int | None
    resume_at: datetime | None
    attempts: int
    summary: str | None
    error: str | None


class ExecutionDetail(ExecutionOut):
    steps: list[dict[str, Any]]
    event: dict[str, Any] | None


class CredentialIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    kind: str
    config: dict[str, Any] = Field(default_factory=dict)
    secrets: dict[str, Any] = Field(default_factory=dict)
    allowed_hosts: list[str] = Field(default_factory=list)


class CredentialUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=64)
    config: dict[str, Any] | None = None
    secrets: dict[str, Any] | None = Field(None, description="Secrets not given keep their stored value.")
    allowed_hosts: list[str] | None = None


class CredentialOut(BaseModel):
    id: int
    name: str
    kind: str
    config: dict[str, Any]
    allowed_hosts: list[str]
    secrets_set: list[str]
    used_by: list[int]
    created: datetime
    updated: datetime


class WebhookIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    enabled: bool = True
    rate_limit: int = Field(60, ge=1, le=600, description="Calls per minute.")


class WebhookUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=64)
    enabled: bool | None = None
    rate_limit: int | None = Field(None, ge=1, le=600)


class WebhookOut(BaseModel):
    id: int
    slug: str
    name: str
    enabled: bool
    rate_limit: int
    path: str
    sample: dict[str, Any] | None
    created: datetime
    last_call: datetime | None
    last_status: str | None
    call_count: int
    used_by: list[int]
    token: str | None = Field(None, description="Only when created or rotated: shown once, stored as a hash.")


class TemplateOut(BaseModel):
    id: str
    builtin: bool
    category: str | None
    icon: str | None
    color: str | None
    name: str
    description: str | None
    parameters: list[dict[str, Any]]
    definition: dict[str, Any]


class TemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(None, max_length=1024)
    category: str = Field("custom", max_length=32)
    icon: str | None = Field(None, max_length=32)
    color: str | None = Field(None, max_length=16)
    definition: dict[str, Any]


class TemplateUse(BaseModel):
    params: dict[str, Any] = Field(default_factory=dict)
    lang: str = "en"


class HttpTestIn(BaseModel):
    config: dict[str, Any] = Field(description="The configuration of an HTTP request step.")
    inputs: dict[str, Any] = Field(default_factory=dict, description="As for the simulation: spool_id, webhook, ...")
    send: bool = Field(default=False, description="Really send the request; otherwise only show what would be sent.")


class DeviceEventIn(BaseModel):
    kind: str = Field(pattern="^tag\\.written$")
    uid: str = Field(min_length=1, max_length=64)
    spool_id: int | None = None
    device: str | None = Field(None, max_length=64)


class ImportIn(BaseModel):
    document: dict[str, Any]


# Helpers.


def _now() -> datetime:
    return datetime.utcnow().replace(microsecond=0)


def _decode(value: str | None, default: Any) -> Any:  # noqa: ANN401
    if not value:
        return default
    try:
        return json.loads(value)
    except ValueError:
        return default


def _out(row: models.Workflow) -> WorkflowOut:
    return WorkflowOut(
        id=row.id,
        name=row.name,
        description=row.description,
        icon=row.icon,
        color=row.color,
        enabled=row.enabled,
        enabled_since=row.enabled_since,
        definition=dispatcher.load_definition(row),
        format_version=row.format_version,
        revision=row.revision,
        trigger_types=[t for t in (row.trigger_types or "").split(",") if t],
        issues=messages.localize(_decode(row.issues, [])),
        created=row.created,
        updated=row.updated,
        created_by=row.created_by,
        updated_by=row.updated_by,
        last_run=row.last_run,
        last_status=row.last_status,
        run_count=row.run_count or 0,
    )


def _execution_out(row: models.WorkflowExecution) -> ExecutionOut:
    return ExecutionOut(
        id=row.id,
        workflow_id=row.workflow_id,
        workflow_name=row.workflow_name,
        workflow_revision=row.workflow_revision,
        trigger_type=row.trigger_type,
        source=row.source,
        entity_type=row.entity_type,
        entity_id=row.entity_id,
        status=row.status,
        created=row.created,
        started=row.started,
        finished=row.finished,
        duration_ms=row.duration_ms,
        resume_at=row.resume_at,
        attempts=row.attempts or 0,
        summary=row.summary,
        error=row.error,
    )


def _who(principal: Principal) -> str | None:
    who = principal.username or principal.api_key_name
    return who[:64] if who else None


async def _workflow(db: AsyncSession, workflow_id: int) -> models.Workflow:
    row = await db.get(models.Workflow, workflow_id)
    if row is None:
        raise ItemNotFoundError(f"No workflow with ID {workflow_id} found.")
    return row


def _bad(message: str, **extra: Any) -> JSONResponse:  # noqa: ANN401
    return JSONResponse(status_code=400, content=jsonable_encoder({"message": messages.text(message), **extra}))


async def _check(
    db: AsyncSession, raw: dict[str, Any], workflow_id: int | None
) -> tuple[dict[str, Any], list[definition.Issue]]:
    normalized = definition.normalize(raw)
    issues = definition.validate(normalized, await dispatcher.validation_context(db, workflow_id))
    return normalized, issues


def _apply_definition(row: models.Workflow, normalized: dict[str, Any], issues: list[definition.Issue]) -> None:
    row.definition = json.dumps(normalized)
    row.format_version = normalized["format"]
    row.trigger_types = ",".join(definition.trigger_types(normalized))
    row.issues = json.dumps([i.out() for i in issues])


async def _changed(db: AsyncSession, kind: str, row_id: int) -> None:
    await dispatcher.refresh_active(db)
    await dispatcher.announce(kind, {"id": row_id})


async def _references(db: AsyncSession, key: str) -> dict[int, list[int]]:
    """Which workflows reference which credential or webhook: id -> workflow ids."""
    used: dict[int, list[int]] = {}
    for row in (await db.execute(sqlalchemy.select(models.Workflow))).scalars():
        refs = definition.references(dispatcher.load_definition(row))
        for ref in refs.get(key, set()):
            used.setdefault(ref, []).append(row.id)
    return used


# Listing and reading.


@router.get(
    "",
    name="List workflows",
    description="All workflows, by name. A websocket on the same path announces changes to workflows and runs.",
    dependencies=[Depends(require_level(Level.READ))],
)
async def find(db: Annotated[AsyncSession, Depends(get_db_session)]) -> list[WorkflowOut]:
    rows = await db.execute(sqlalchemy.select(models.Workflow).order_by(models.Workflow.name, models.Workflow.id))
    return [_out(r) for r in rows.scalars()]


@router.websocket("", name="Listen to workflow changes")
@ws_authenticated(Level.READ)
async def listen(websocket: WebSocket) -> None:
    workflow_websocket_manager.connect((), websocket)
    try:
        while True:
            await asyncio.sleep(0.5)
            if await websocket.receive_text():
                await websocket.send_json({"status": "healthy"})
    except WebSocketDisconnect:
        workflow_websocket_manager.disconnect((), websocket)


@router.get(
    "/catalog",
    name="Get the building blocks",
    description=(
        "Triggers, actions, operators, functions, fields (this server's own fields included) and variables, in a "
        "language, plus the workflows, credentials, webhooks and channels a definition can refer to. Editors build "
        "their block pickers from it."
    ),
    dependencies=[Depends(require_level(Level.READ))],
)
async def get_catalog(db: Annotated[AsyncSession, Depends(get_db_session)], lang: str = "en") -> dict[str, Any]:
    from spoolman.workflows import variables  # noqa: PLC0415

    extras = await variables.extra_definitions(db)
    result = catalog.catalog(lang, {entity: list(defs.values()) for entity, defs in extras.items()})
    workflows = (await db.execute(sqlalchemy.select(models.Workflow).order_by(models.Workflow.name))).scalars().all()
    creds = (
        (await db.execute(sqlalchemy.select(models.WorkflowCredential).order_by(models.WorkflowCredential.name)))
        .scalars()
        .all()
    )
    hooks = (
        (await db.execute(sqlalchemy.select(models.WorkflowWebhook).order_by(models.WorkflowWebhook.name)))
        .scalars()
        .all()
    )
    channels = (
        (await db.execute(sqlalchemy.select(models.NotificationChannel).order_by(models.NotificationChannel.name)))
        .scalars()
        .all()
    )
    result["references"] = {
        "workflows": [
            {
                "id": w.id,
                "name": w.name,
                "enabled": w.enabled,
                "callable": any(t in catalog.DIRECT_TRIGGERS for t in (w.trigger_types or "").split(",")),
            }
            for w in workflows
        ],
        "credentials": [
            {"id": c.id, "name": c.name, "kind": c.kind, "allowed_hosts": credentials.hosts(c)} for c in creds
        ],
        "webhooks": [
            {"id": h.id, "name": h.name, "path": f"/api/v1/workflow/hook/{h.slug}", "sample": _decode(h.sample, None)}
            for h in hooks
        ],
        "channels": [{"id": c.id, "name": c.name, "provider": c.provider, "enabled": c.enabled} for c in channels],
    }
    result["time_zone"] = str(await dispatcher.zone(db))
    return result


@router.get(
    "/manual",
    name="Workflows to run by hand",
    description=(
        "Enabled workflows with a “Run by hand” trigger for an entity, for the menus of spools, filaments and vendors."
    ),
    dependencies=[Depends(require_level(Level.READ))],
)
async def manual_workflows(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    entity_type: Annotated[str | None, Query(pattern="^(spool|filament|vendor|none)$")] = None,
) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            sqlalchemy.select(models.Workflow).where(models.Workflow.enabled.is_(True)).order_by(models.Workflow.name)
        )
    ).scalars()
    result = []
    for row in rows:
        for trigger in dispatcher.load_definition(row)["triggers"]:
            if trigger["type"] == "manual" and (
                entity_type is None or trigger["config"].get("entity", "none") == entity_type
            ):
                result.append(
                    {
                        "id": row.id,
                        "name": row.name,
                        "icon": row.icon,
                        "color": row.color,
                        "entity": trigger["config"].get("entity", "none"),
                    }
                )
                break
    return result


# Runs.


@router.get(
    "/executions",
    name="Find runs",
    description="Runs, newest first. The total is in the x-total-count header.",
    dependencies=[Depends(require_level(Level.READ))],
)
async def find_executions(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    workflow_id: int | None = None,
    status: str | None = None,
    entity_type: str | None = None,
    entity_id: int | None = None,
    trigger_type: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Response:
    conditions: list[Any] = []
    if workflow_id is not None:
        conditions.append(models.WorkflowExecution.workflow_id == workflow_id)
    if status:
        conditions.append(models.WorkflowExecution.status.in_([s.strip() for s in status.split(",")]))
    if entity_type:
        conditions.append(models.WorkflowExecution.entity_type == entity_type)
    if entity_id is not None:
        conditions.append(models.WorkflowExecution.entity_id == entity_id)
    if trigger_type:
        conditions.append(models.WorkflowExecution.trigger_type == trigger_type)
    total = await db.scalar(sqlalchemy.select(sqlalchemy.func.count(models.WorkflowExecution.id)).where(*conditions))
    rows = await db.execute(
        sqlalchemy.select(models.WorkflowExecution)
        .where(*conditions)
        .order_by(models.WorkflowExecution.id.desc())
        .limit(limit)
        .offset(offset),
    )
    items = [_execution_out(r) for r in rows.scalars()]
    return JSONResponse(content=jsonable_encoder(items), headers={"x-total-count": str(total or 0)})


@router.get(
    "/executions/{execution_id}",
    name="Get a run",
    description="A run with its step log and the event it ran for.",
    responses={404: {"model": Message}},
    dependencies=[Depends(require_level(Level.READ))],
)
async def get_execution(db: Annotated[AsyncSession, Depends(get_db_session)], execution_id: int) -> ExecutionDetail:
    row = await db.get(models.WorkflowExecution, execution_id)
    if row is None:
        raise ItemNotFoundError(f"No run with ID {execution_id} found.")
    state = _decode(row.state, {})
    return ExecutionDetail(**_execution_out(row).model_dump(), steps=_decode(row.steps, []), event=state.get("event"))


@router.post(
    "/executions/{execution_id}/cancel",
    name="Cancel a waiting run",
    responses={404: {"model": Message}, 409: {"model": Message}},
    dependencies=[Depends(require_workflow_admin())],
)
async def cancel_execution(db: Annotated[AsyncSession, Depends(get_db_session)], execution_id: int) -> ExecutionOut:
    row = await db.get(models.WorkflowExecution, execution_id)
    if row is None:
        raise ItemNotFoundError(f"No run with ID {execution_id} found.")
    if row.status not in (executor.PENDING, executor.SCHEDULED):
        return JSONResponse(status_code=409, content={"message": "Only waiting runs can be cancelled."})  # type: ignore[return-value]
    row.status, row.finished, row.error = executor.CANCELLED, _now(), "Cancelled by hand."
    await db.commit()
    await dispatcher.announce("execution", {"id": row.id, "workflow_id": row.workflow_id, "status": row.status})
    return _execution_out(row)


@router.delete(
    "/executions/{execution_id}",
    name="Delete a run",
    status_code=204,
    responses={404: {"model": Message}},
    dependencies=[Depends(require_workflow_admin())],
)
async def delete_execution(db: Annotated[AsyncSession, Depends(get_db_session)], execution_id: int) -> Response:
    row = await db.get(models.WorkflowExecution, execution_id)
    if row is None:
        raise ItemNotFoundError(f"No run with ID {execution_id} found.")
    await db.delete(row)
    await db.commit()
    return Response(status_code=204)


@router.delete(
    "/executions",
    name="Delete finished runs",
    description="Deletes the finished runs, of one workflow or of all. Waiting runs stay.",
    dependencies=[Depends(require_workflow_admin())],
)
async def purge_executions(
    db: Annotated[AsyncSession, Depends(get_db_session)], workflow_id: int | None = None
) -> dict[str, int]:
    stmt = sqlalchemy.delete(models.WorkflowExecution).where(models.WorkflowExecution.status.in_(list(executor.FINAL)))
    if workflow_id is not None:
        stmt = stmt.where(models.WorkflowExecution.workflow_id == workflow_id)
    result = await db.execute(stmt)
    await db.commit()
    return {"deleted": result.rowcount or 0}


# Checking and trying out.


@router.post(
    "/validate",
    name="Check a definition",
    description="The definition normalised, with what would not work. Saves nothing.",
    dependencies=[Depends(require_workflow_admin())],
)
async def validate(db: Annotated[AsyncSession, Depends(get_db_session)], body: ValidateIn) -> ValidateOut:
    normalized, issues = await _check(db, body.definition, body.workflow_id)
    return ValidateOut(
        definition=normalized,
        issues=messages.localize([i.out() for i in issues]),
        valid=not definition.has_errors(issues),
    )


@router.post(
    "/simulate",
    name="Simulate a definition",
    description=(
        "Runs a definition against copies of the data: what each step would do, with the values before and after. "
        "Changes nothing and sends nothing; HTTP steps answer with the given or the sample responses."
    ),
    dependencies=[Depends(require_workflow_admin())],
)
async def simulate(db: Annotated[AsyncSession, Depends(get_db_session)], body: SimulateIn) -> dict[str, Any]:
    normalized, issues = await _check(db, body.definition, body.workflow_id)
    workflow = await db.get(models.Workflow, body.workflow_id) if body.workflow_id is not None else None
    if definition.has_errors(issues):
        return {"status": "invalid", "issues": messages.localize([i.out() for i in issues]), "log": [], "changes": []}
    result = await dispatcher.simulate(db, normalized, body.inputs, workflow=workflow)
    await db.rollback()
    return {**result, "issues": messages.localize([i.out() for i in issues])}


@router.post(
    "/http-test",
    name="Try an HTTP request",
    description="Fills in an HTTP request step and shows what would be sent; with send, sends it and shows the answer.",
    dependencies=[Depends(require_workflow_admin())],
)
async def http_test(db: Annotated[AsyncSession, Depends(get_db_session)], body: HttpTestIn) -> dict[str, Any]:
    step = {"id": "test", "type": "http.request", "config": body.config}
    run = await _sim_run(db, body.inputs)
    missing: set[str] = set()
    try:
        with expressions.Environment(now=run.now, zone=run.zone):
            request = executor.build_request(run, step, missing)
    except (StepError, expressions.ExpressionError) as exc:
        return {"ok": False, "error": str(exc)}
    preview = executor._preview(request)  # noqa: SLF001
    if not body.send:
        return {"ok": True, "request": preview, "missing": sorted(missing)}
    try:
        response = await wf_http.send(request)
    except (wf_http.RequestError, outbound.OutboundURLError) as exc:
        return {"ok": False, "request": preview, "error": outbound.redact(str(exc), request.secrets)}
    return {
        "ok": wf_http.status_ok(response.status, body.config.get("expected_status")),
        "request": preview,
        "response": {
            "status": response.status,
            "headers": response.headers,
            "body": response.body,
            "duration_ms": response.duration_ms,
            "truncated": response.truncated,
        },
        "missing": sorted(missing),
    }


async def _sim_run(db: AsyncSession, inputs: dict[str, Any]) -> executor.Run:
    from spoolman.workflows import variables  # noqa: PLC0415

    types, defs, creds = await dispatcher._context(db)  # noqa: SLF001
    store = SimStore(db, types, defs)
    run = executor.Run(
        workflow={"id": None, "name": "Test", "revision": 0, "definition": definition.empty()},
        store=store,
        now=datetime.now(tz=timezone.utc).replace(microsecond=0),
        zone=await dispatcher.zone(db),
        webhook=inputs.get("webhook") if isinstance(inputs.get("webhook"), dict) else None,
        credentials=creds,
    )
    for entity in ("spool", "filament", "vendor"):
        if isinstance(inputs.get(f"{entity}_id"), int):
            loaded = await store.load(entity, inputs[f"{entity}_id"])
            if loaded is not None:
                run.entity_type, run.entity_id = entity, inputs[f"{entity}_id"]
                run.entity_vars = variables.entity_context(**{entity: loaded})
            break
    return run


@router.post(
    "/schedule-preview",
    name="Next times of a schedule",
    description="When a “At a time” trigger would fire next, in the server's time zone.",
    dependencies=[Depends(require_level(Level.READ))],
)
async def schedule_preview(
    db: Annotated[AsyncSession, Depends(get_db_session)], config: dict[str, Any]
) -> dict[str, Any]:
    zone = await dispatcher.zone(db)
    now = datetime.now(tz=timezone.utc)
    moments = schedule.next_moments(config, now, zone, now)
    return {"time_zone": str(zone), "next": [m.astimezone(zone).isoformat() for m in moments]}


# Devices.


@router.post(
    "/device-event",
    name="Report a device event",
    description="For events only a device sees, such as the FiloQ app having written an NFC tag (tag.written).",
    status_code=202,
    dependencies=[Depends(require_level(Level.EDIT))],
)
async def device_event(db: Annotated[AsyncSession, Depends(get_db_session)], body: DeviceEventIn) -> dict[str, bool]:
    from spoolman.tags import normalize_uid  # noqa: PLC0415

    try:
        uid = normalize_uid(body.uid)
    except ValueError as exc:
        return _bad(str(exc))  # type: ignore[return-value]
    if body.spool_id is not None and await db.get(models.Spool, body.spool_id) is None:
        raise ItemNotFoundError(f"No spool with ID {body.spool_id} found.")
    if capture.is_active():
        capture.emit(
            db,
            capture.TAG_WRITTEN,
            {"uid": uid, "spool_id": body.spool_id, "device": body.device},
            entity_type="spool" if body.spool_id is not None else None,
            entity_id=body.spool_id,
        )
        await db.commit()
    return {"accepted": True}


# Templates.


def _saved_template(row: models.WorkflowTemplate) -> TemplateOut:
    return TemplateOut(
        id=str(row.id),
        builtin=False,
        category=row.category,
        icon=row.icon,
        color=row.color,
        name=row.name,
        description=row.description,
        parameters=[],
        definition=definition.normalize(_decode(row.definition, {})),
    )


@router.get(
    "/templates",
    name="List templates",
    description="The built-in templates, then the saved ones.",
    dependencies=[Depends(require_level(Level.READ))],
)
async def list_templates(db: Annotated[AsyncSession, Depends(get_db_session)], lang: str = "en") -> list[TemplateOut]:
    builtin = [TemplateOut(**t) for t in templates.listing(lang)]
    rows = await db.execute(sqlalchemy.select(models.WorkflowTemplate).order_by(models.WorkflowTemplate.name))
    return builtin + [_saved_template(r) for r in rows.scalars()]


@router.post(
    "/templates",
    name="Save a template",
    status_code=201,
    dependencies=[Depends(require_workflow_admin())],
)
async def create_template(db: Annotated[AsyncSession, Depends(get_db_session)], body: TemplateIn) -> TemplateOut:
    row = models.WorkflowTemplate(
        name=body.name,
        description=body.description,
        category=body.category,
        icon=body.icon,
        color=body.color,
        definition=json.dumps(definition.normalize(body.definition)),
        created=_now(),
    )
    db.add(row)
    await db.commit()
    return _saved_template(row)


@router.delete(
    "/templates/{template_id}",
    name="Delete a saved template",
    status_code=204,
    responses={404: {"model": Message}},
    dependencies=[Depends(require_workflow_admin())],
)
async def delete_template(db: Annotated[AsyncSession, Depends(get_db_session)], template_id: int) -> Response:
    row = await db.get(models.WorkflowTemplate, template_id)
    if row is None:
        raise ItemNotFoundError(f"No template with ID {template_id} found.")
    await db.delete(row)
    await db.commit()
    return Response(status_code=204)


@router.post(
    "/templates/{template_id}/use",
    name="Fill in a template",
    description="The template's definition with its parameters filled in, checked. Creates nothing.",
    responses={400: {"model": Message}, 404: {"model": Message}},
    dependencies=[Depends(require_workflow_admin())],
)
async def use_template(
    db: Annotated[AsyncSession, Depends(get_db_session)], template_id: str, body: TemplateUse
) -> ValidateOut:
    template = templates.find(template_id)
    if template is not None:
        try:
            raw = templates.instantiate(template, body.params, body.lang)
        except templates.TemplateError as exc:
            return _bad(str(exc))  # type: ignore[return-value]
    else:
        row = await db.get(models.WorkflowTemplate, int(template_id)) if template_id.isdigit() else None
        if row is None:
            raise ItemNotFoundError(f"No template {template_id!r} found.")
        raw = _decode(row.definition, {})
    normalized, issues = await _check(db, raw, None)
    return ValidateOut(
        definition=normalized,
        issues=messages.localize([i.out() for i in issues]),
        valid=not definition.has_errors(issues),
    )


# Export and import.


@router.get(
    "/export",
    name="Export workflows",
    description=(
        "Workflows as a document to import elsewhere. Credentials are never exported: their names are, so an "
        "import can connect to credentials of the same name."
    ),
    dependencies=[Depends(require_workflow_admin())],
)
async def export(db: Annotated[AsyncSession, Depends(get_db_session)], ids: str | None = None) -> dict[str, Any]:
    stmt = sqlalchemy.select(models.Workflow).order_by(models.Workflow.id)
    if ids:
        try:
            wanted = [int(i) for i in ids.split(",") if i.strip()]
        except ValueError:
            return _bad("ids must be a comma-separated list of numbers.")  # type: ignore[return-value]
        stmt = stmt.where(models.Workflow.id.in_(wanted))
    rows = (await db.execute(stmt)).scalars().all()
    creds = {c.id: c.name for c in (await db.execute(sqlalchemy.select(models.WorkflowCredential))).scalars()}
    hooks = {h.id: h.name for h in (await db.execute(sqlalchemy.select(models.WorkflowWebhook))).scalars()}
    items = []
    for row in rows:
        defn = dispatcher.load_definition(row)
        refs = definition.references(defn)
        items.append(
            {
                "id": row.id,
                "name": row.name,
                "description": row.description,
                "icon": row.icon,
                "color": row.color,
                "definition": defn,
                "references": {
                    "credentials": {str(i): creds.get(i) for i in refs.get("credentials", set())},
                    "webhooks": {str(i): hooks.get(i) for i in refs.get("webhooks", set())},
                },
            },
        )
    return {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "exported": _now().isoformat() + "Z",
        "workflows": items,
    }


def _remap(node: Any, mapping: dict[str, dict[int, int | None]]) -> Any:  # noqa: ANN401
    if isinstance(node, dict):
        out = {}
        for key, value in node.items():
            if key == "credential_id" and isinstance(value, int):
                out[key] = mapping["credentials"].get(value, value)
            elif key == "webhook_id" and isinstance(value, int):
                out[key] = mapping["webhooks"].get(value, value)
            elif key == "workflow_id" and isinstance(value, int):
                out[key] = mapping["workflows"].get(value, value)
            else:
                out[key] = _remap(value, mapping)
        return out
    if isinstance(node, list):
        return [_remap(v, mapping) for v in node]
    return node


@router.post(
    "/import",
    name="Import workflows",
    description=(
        "Creates the workflows of an export, switched off. References to credentials and webhooks are connected "
        "to ones of the same name here; workflows calling each other are connected among the imported ones."
    ),
    status_code=201,
    responses={400: {"model": Message}},
)
async def import_workflows(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_workflow_admin())],
    body: ImportIn,
) -> Response:
    document = body.document
    if document.get("format") != EXPORT_FORMAT or not isinstance(document.get("workflows"), list):
        return _bad("This is not a workflow export.")
    if int(document.get("version") or 0) > EXPORT_VERSION:
        return _bad("This export was made by a newer server; update this one first.")
    items = [w for w in document["workflows"] if isinstance(w, dict) and isinstance(w.get("definition"), dict)][:200]
    creds = {c.name: c.id for c in (await db.execute(sqlalchemy.select(models.WorkflowCredential))).scalars()}
    hooks = {h.name: h.id for h in (await db.execute(sqlalchemy.select(models.WorkflowWebhook))).scalars()}
    mapping: dict[str, dict[int, int | None]] = {"credentials": {}, "webhooks": {}, "workflows": {}}
    created: list[tuple[models.Workflow, dict[str, Any]]] = []
    now = _now()
    for item in items:
        refs = item.get("references") or {}
        for old, name in (refs.get("credentials") or {}).items():
            if str(old).isdigit():
                mapping["credentials"][int(old)] = creds.get(name)
        for old, name in (refs.get("webhooks") or {}).items():
            if str(old).isdigit():
                mapping["webhooks"][int(old)] = hooks.get(name)
        row = models.Workflow(
            name=str(item.get("name") or "Imported workflow")[:128],
            description=(str(item["description"])[:1024] if item.get("description") else None),
            icon=item["icon"][:32] if isinstance(item.get("icon"), str) else None,
            color=item["color"][:16] if isinstance(item.get("color"), str) else None,
            enabled=False,
            definition="{}",
            format_version=catalog.FORMAT_VERSION,
            revision=1,
            trigger_types="",
            issues="[]",
            created=now,
            updated=now,
            created_by=_who(principal),
            updated_by=_who(principal),
            run_count=0,
        )
        db.add(row)
        await db.flush()
        if isinstance(item.get("id"), int):
            mapping["workflows"][item["id"]] = row.id
        created.append((row, item["definition"]))
    for row, raw in created:
        normalized, issues = await _check(db, _remap(raw, mapping), row.id)
        _apply_definition(row, normalized, issues)
    await db.commit()
    await audit.record(
        request, audit.AuditEvent.WORKFLOW_IMPORTED, principal=principal, target=f"{len(created)} workflows"
    )
    await _changed(db, "imported", 0)
    return JSONResponse(status_code=201, content=jsonable_encoder([_out(r) for r, _ in created]))


# Credentials.


async def _credential(db: AsyncSession, credential_id: int) -> models.WorkflowCredential:
    row = await db.get(models.WorkflowCredential, credential_id)
    if row is None:
        raise ItemNotFoundError(f"No credentials with ID {credential_id} found.")
    return row


def _credential_out(row: models.WorkflowCredential, used: dict[int, list[int]]) -> CredentialOut:
    stored = credentials.decrypt(row)
    return CredentialOut(
        id=row.id,
        name=row.name,
        kind=row.kind,
        config=_decode(row.config, {}),
        allowed_hosts=credentials.hosts(row),
        secrets_set=sorted(k for k, v in stored.items() if v not in (None, "", {})),
        used_by=used.get(row.id, []),
        created=row.created,
        updated=row.updated,
    )


@router.get("/credentials", name="List credentials", dependencies=[Depends(require_admin())])
async def list_credentials(db: Annotated[AsyncSession, Depends(get_db_session)]) -> list[CredentialOut]:
    used = await _references(db, "credentials")
    rows = await db.execute(sqlalchemy.select(models.WorkflowCredential).order_by(models.WorkflowCredential.name))
    return [_credential_out(r, used) for r in rows.scalars()]


@router.post("/credentials", name="Add credentials", status_code=201, responses={400: {"model": Message}})
async def create_credential(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_admin())],
    body: CredentialIn,
) -> Response:
    try:
        allowed = set(credentials.SECRET_KEYS.get(body.kind, ()))
        secret_values = {k: v for k, v in body.secrets.items() if k in allowed and v not in (None, "")}
        config = credentials.validate(body.kind, body.config, secret_values)
        hosts = credentials.normalize_hosts(body.allowed_hosts)
    except ValueError as exc:
        return _bad(str(exc))
    now = _now()
    row = models.WorkflowCredential(
        name=body.name,
        kind=body.kind,
        config=json.dumps(config),
        secret=secretbox.encrypt_json(credentials.SECRET_PURPOSE, secret_values) if secret_values else None,
        allowed_hosts=json.dumps(hosts),
        created=now,
        updated=now,
    )
    db.add(row)
    await db.commit()
    await audit.record(
        request, audit.AuditEvent.WORKFLOW_CREDENTIAL_CREATED, principal=principal, target=f"{row.name} ({row.kind})"
    )
    return JSONResponse(status_code=201, content=jsonable_encoder(_credential_out(row, {})))


@router.patch(
    "/credentials/{credential_id}",
    name="Change credentials",
    responses={400: {"model": Message}, 404: {"model": Message}},
)
async def update_credential(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_admin())],
    credential_id: int,
    body: CredentialUpdate,
) -> Response:
    row = await _credential(db, credential_id)
    patch = body.model_dump(exclude_unset=True)
    try:
        allowed = set(credentials.SECRET_KEYS.get(row.kind, ()))
        secret_patch = {k: v for k, v in (patch.get("secrets") or {}).items() if k in allowed}
        merged = secretbox.merge_secrets(credentials.SECRET_PURPOSE, row.secret, secret_patch)
        secret_values = secretbox.decrypt_json(credentials.SECRET_PURPOSE, merged) if merged else {}
        config = credentials.validate(
            row.kind, patch.get("config") if patch.get("config") is not None else _decode(row.config, {}), secret_values
        )
        hosts = (
            credentials.normalize_hosts(patch["allowed_hosts"])
            if patch.get("allowed_hosts") is not None
            else credentials.hosts(row)
        )
    except ValueError as exc:
        return _bad(str(exc))
    if patch.get("name"):
        row.name = patch["name"]
    row.config, row.secret, row.allowed_hosts, row.updated = json.dumps(config), merged, json.dumps(hosts), _now()
    await db.commit()
    await audit.record(
        request,
        audit.AuditEvent.WORKFLOW_CREDENTIAL_UPDATED,
        principal=principal,
        target=row.name,
        detail={"changed": sorted(k for k in patch if k != "secrets") + (["secrets"] if secret_patch else [])},
    )
    return JSONResponse(content=jsonable_encoder(_credential_out(row, await _references(db, "credentials"))))


@router.delete(
    "/credentials/{credential_id}",
    name="Delete credentials",
    status_code=204,
    responses={404: {"model": Message}, 409: {"model": Message}},
)
async def delete_credential(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_admin())],
    credential_id: int,
) -> Response:
    row = await _credential(db, credential_id)
    used = (await _references(db, "credentials")).get(credential_id, [])
    if used:
        return JSONResponse(
            status_code=409, content={"message": "These credentials are used by workflows.", "used_by": used}
        )
    name = row.name
    await db.delete(row)
    await db.commit()
    await audit.record(request, audit.AuditEvent.WORKFLOW_CREDENTIAL_DELETED, principal=principal, target=name)
    return Response(status_code=204)


# Webhooks.


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _webhook_out(row: models.WorkflowWebhook, used: dict[int, list[int]], token: str | None = None) -> WebhookOut:
    return WebhookOut(
        id=row.id,
        slug=row.slug,
        name=row.name,
        enabled=row.enabled,
        rate_limit=row.rate_limit,
        path=f"/api/v1/workflow/hook/{row.slug}",
        sample=_decode(row.sample, None),
        created=row.created,
        last_call=row.last_call,
        last_status=row.last_status,
        call_count=row.call_count or 0,
        used_by=used.get(row.id, []),
        token=token,
    )


async def _webhook(db: AsyncSession, webhook_id: int) -> models.WorkflowWebhook:
    row = await db.get(models.WorkflowWebhook, webhook_id)
    if row is None:
        raise ItemNotFoundError(f"No webhook with ID {webhook_id} found.")
    return row


@router.get("/webhooks", name="List webhooks", dependencies=[Depends(require_admin())])
async def list_webhooks(db: Annotated[AsyncSession, Depends(get_db_session)]) -> list[WebhookOut]:
    used = await _references(db, "webhooks")
    rows = await db.execute(sqlalchemy.select(models.WorkflowWebhook).order_by(models.WorkflowWebhook.name))
    return [_webhook_out(r, used) for r in rows.scalars()]


@router.post(
    "/webhooks",
    name="Add a webhook",
    description="Returns the token once; only its hash is stored. Send it as X-Webhook-Token or as a bearer token.",
    status_code=201,
)
async def create_webhook(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_admin())],
    body: WebhookIn,
) -> Response:
    token = secrets.token_urlsafe(32)
    row = models.WorkflowWebhook(
        slug=secrets.token_hex(12),
        name=body.name,
        enabled=body.enabled,
        token_hash=_hash(token),
        rate_limit=body.rate_limit,
        created=_now(),
        call_count=0,
    )
    db.add(row)
    await db.commit()
    await audit.record(request, audit.AuditEvent.WORKFLOW_WEBHOOK_CREATED, principal=principal, target=row.name)
    return JSONResponse(status_code=201, content=jsonable_encoder(_webhook_out(row, {}, token)))


@router.patch("/webhooks/{webhook_id}", name="Change a webhook", responses={404: {"model": Message}})
async def update_webhook(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_admin())],
    webhook_id: int,
    body: WebhookUpdate,
) -> WebhookOut:
    row = await _webhook(db, webhook_id)
    patch = body.model_dump(exclude_unset=True)
    for key in ("name", "enabled", "rate_limit"):
        if patch.get(key) is not None:
            setattr(row, key, patch[key])
    await db.commit()
    await audit.record(
        request,
        audit.AuditEvent.WORKFLOW_WEBHOOK_UPDATED,
        principal=principal,
        target=row.name,
        detail={"changed": sorted(patch)},
    )
    return _webhook_out(row, await _references(db, "webhooks"))


@router.post(
    "/webhooks/{webhook_id}/rotate",
    name="New webhook token",
    description="The old token stops working.",
    responses={404: {"model": Message}},
)
async def rotate_webhook(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_admin())],
    webhook_id: int,
) -> WebhookOut:
    row = await _webhook(db, webhook_id)
    token = secrets.token_urlsafe(32)
    row.token_hash = _hash(token)
    await db.commit()
    await audit.record(
        request,
        audit.AuditEvent.WORKFLOW_WEBHOOK_UPDATED,
        principal=principal,
        target=row.name,
        detail={"changed": ["token"]},
    )
    return _webhook_out(row, await _references(db, "webhooks"), token)


@router.delete("/webhooks/{webhook_id}", name="Delete a webhook", status_code=204, responses={404: {"model": Message}})
async def delete_webhook(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_admin())],
    webhook_id: int,
) -> Response:
    row = await _webhook(db, webhook_id)
    name = row.name
    await db.delete(row)
    await db.commit()
    await audit.record(request, audit.AuditEvent.WORKFLOW_WEBHOOK_DELETED, principal=principal, target=name)
    return Response(status_code=204)


_calls: dict[int, deque[float]] = {}


def _rate_limited(webhook_id: int, limit: int) -> bool:
    now = time.monotonic()
    calls = _calls.setdefault(webhook_id, deque())
    while calls and now - calls[0] > 60:  # noqa: PLR2004
        calls.popleft()
    if len(calls) >= limit:
        return True
    calls.append(now)
    return False


def _token_of(request: Request) -> str | None:
    header = request.headers.get("x-webhook-token")
    if header:
        return header.strip()
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.query_params.get("token")


@router.post(
    "/hook/{slug}",
    name="Call a webhook",
    description=(
        "For other systems: starts the workflows with a “Webhook received” trigger for this webhook. No sign-in; "
        "the webhook's token goes in X-Webhook-Token, as a bearer token or as ?token=. The body (JSON, form or "
        "text), the query and the headers are available to the workflow as webhook.body, webhook.query and "
        "webhook.headers."
    ),
    status_code=202,
    responses={401: {"model": Message}, 404: {"model": Message}, 413: {"model": Message}, 429: {"model": Message}},
)
async def call_webhook(request: Request, db: Annotated[AsyncSession, Depends(get_db_session)], slug: str) -> Response:
    row = (
        await db.execute(sqlalchemy.select(models.WorkflowWebhook).where(models.WorkflowWebhook.slug == slug))
    ).scalar_one_or_none()
    if row is None or not row.enabled:
        return JSONResponse(status_code=404, content={"message": "Unknown webhook."})
    token = _token_of(request)
    if not token or not hmac.compare_digest(_hash(token), row.token_hash):
        row.last_call, row.last_status = _now(), "401"
        await db.commit()
        return JSONResponse(status_code=401, content={"message": "Wrong or missing token."})
    if _rate_limited(row.id, row.rate_limit):
        return JSONResponse(status_code=429, content={"message": "Too many calls; try again in a minute."})
    raw = await request.body()
    if len(raw) > MAX_HOOK_BODY:
        return JSONResponse(
            status_code=413, content={"message": f"The body is larger than {MAX_HOOK_BODY // 1024} KB."}
        )
    content_type = request.headers.get("content-type", "")
    text = raw.decode("utf-8", errors="replace")
    body: Any = text
    if "json" in content_type or text[:1] in ("{", "["):
        try:
            body = json.loads(text) if text else None
        except ValueError:
            body = text
    elif "x-www-form-urlencoded" in content_type:
        from urllib.parse import parse_qsl  # noqa: PLC0415

        body = dict(parse_qsl(text))
    payload = {
        "body": body,
        "query": {k: v for k, v in request.query_params.items() if k != "token"},
        "headers": {k: v for k, v in request.headers.items() if k.lower() not in HOOK_HEADERS_DROPPED},
        "method": request.method,
        "received_at": _now().isoformat() + "Z",
        "id": row.id,
        "name": row.name,
    }
    sample = json.dumps(payload, default=str)
    row.sample = (
        sample if len(sample) <= SAMPLE_SIZE else json.dumps({**payload, "body": "(too large to keep as a sample)"})
    )
    row.last_call, row.last_status, row.call_count = _now(), "202", (row.call_count or 0) + 1
    capture.emit(db, capture.WEBHOOK_RECEIVED, {"webhook_id": row.id, "payload": payload})
    await db.commit()
    return JSONResponse(status_code=202, content={"accepted": True})


# One workflow.


@router.post("", name="Add a workflow", status_code=201, responses={400: {"model": Message}})
async def create(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_workflow_admin())],
    body: WorkflowIn,
) -> Response:
    normalized, issues = await _check(db, body.definition, None)
    if body.enabled and definition.has_errors(issues):
        return _bad(
            "Fix the errors before switching the workflow on.", issues=messages.localize([i.out() for i in issues])
        )
    now = _now()
    row = models.Workflow(
        name=body.name,
        description=body.description,
        icon=body.icon,
        color=body.color,
        enabled=body.enabled,
        enabled_since=now if body.enabled else None,
        revision=1,
        created=now,
        updated=now,
        created_by=_who(principal),
        updated_by=_who(principal),
        run_count=0,
    )
    _apply_definition(row, normalized, issues)
    db.add(row)
    await db.commit()
    await audit.record(request, audit.AuditEvent.WORKFLOW_CREATED, principal=principal, target=row.name)
    await _changed(db, "added", row.id)
    return JSONResponse(status_code=201, content=jsonable_encoder(_out(row)))


@router.get(
    "/{workflow_id}",
    name="Get a workflow",
    responses={404: {"model": Message}},
    dependencies=[Depends(require_level(Level.READ))],
)
async def get(db: Annotated[AsyncSession, Depends(get_db_session)], workflow_id: int) -> WorkflowOut:
    return _out(await _workflow(db, workflow_id))


@router.put(
    "/{workflow_id}",
    name="Change a workflow",
    description=(
        "Send the revision the change is based on. If someone saved in the meantime, the answer is 409 with the "
        "current workflow."
    ),
    responses={400: {"model": Message}, 404: {"model": Message}, 409: {"model": Message}},
)
async def update(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_workflow_admin())],
    workflow_id: int,
    body: WorkflowUpdate,
) -> Response:
    row = await _workflow(db, workflow_id)
    if body.revision != row.revision:
        return JSONResponse(
            status_code=409,
            content=jsonable_encoder({"message": "The workflow was changed in the meantime.", "current": _out(row)}),
        )
    patch = body.model_dump(exclude_unset=True)
    raw = body.definition if body.definition is not None else dispatcher.load_definition(row)
    normalized, issues = await _check(db, raw, row.id)
    enabled = body.enabled if body.enabled is not None else row.enabled
    if enabled and definition.has_errors(issues):
        return _bad(
            "Fix the errors before switching the workflow on.", issues=messages.localize([i.out() for i in issues])
        )
    for key in ("name", "description", "icon", "color"):
        if key in patch and (patch[key] is not None or key != "name"):
            setattr(row, key, patch[key])
    if enabled and not row.enabled:
        row.enabled_since = _now()
    row.enabled = enabled
    _apply_definition(row, normalized, issues)
    row.revision += 1
    row.updated, row.updated_by = _now(), _who(principal)
    await db.commit()
    await audit.record(
        request,
        audit.AuditEvent.WORKFLOW_UPDATED,
        principal=principal,
        target=row.name,
        detail={"changed": sorted(k for k in patch if k != "revision")},
    )
    await _changed(db, "updated", row.id)
    return JSONResponse(content=jsonable_encoder(_out(row)))


@router.post(
    "/{workflow_id}/enabled",
    name="Switch a workflow on or off",
    description="Switching on only reacts to what happens from now on; nothing from before is made up.",
    responses={400: {"model": Message}, 404: {"model": Message}},
)
async def set_enabled(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_workflow_admin())],
    workflow_id: int,
    body: WorkflowEnabled,
) -> Response:
    row = await _workflow(db, workflow_id)
    if body.enabled and not row.enabled:
        _normalized, issues = await _check(db, dispatcher.load_definition(row), row.id)
        if definition.has_errors(issues):
            row.issues = json.dumps([i.out() for i in issues])
            await db.commit()
            return _bad(
                "Fix the errors before switching the workflow on.", issues=messages.localize([i.out() for i in issues])
            )
        row.enabled_since = _now()
    if body.enabled != row.enabled:
        row.enabled = body.enabled
        row.revision += 1
        row.updated, row.updated_by = _now(), _who(principal)
        await db.commit()
        await audit.record(
            request,
            audit.AuditEvent.WORKFLOW_UPDATED,
            principal=principal,
            target=row.name,
            detail={"enabled": body.enabled},
        )
        await _changed(db, "updated", row.id)
    return JSONResponse(content=jsonable_encoder(_out(row)))


@router.post(
    "/{workflow_id}/duplicate", name="Duplicate a workflow", status_code=201, responses={404: {"model": Message}}
)
async def duplicate(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_workflow_admin())],
    workflow_id: int,
) -> Response:
    source = await _workflow(db, workflow_id)
    now = _now()
    row = models.Workflow(
        name=f"{source.name} (copy)"[:128],
        description=source.description,
        icon=source.icon,
        color=source.color,
        enabled=False,
        definition=source.definition,
        format_version=source.format_version,
        revision=1,
        trigger_types=source.trigger_types,
        issues=source.issues,
        created=now,
        updated=now,
        created_by=_who(principal),
        updated_by=_who(principal),
        run_count=0,
    )
    db.add(row)
    await db.commit()
    await audit.record(
        request, audit.AuditEvent.WORKFLOW_CREATED, principal=principal, target=row.name, detail={"copy_of": source.id}
    )
    await _changed(db, "added", row.id)
    return JSONResponse(status_code=201, content=jsonable_encoder(_out(row)))


@router.delete("/{workflow_id}", name="Delete a workflow", status_code=204, responses={404: {"model": Message}})
async def delete(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_workflow_admin())],
    workflow_id: int,
) -> Response:
    row = await _workflow(db, workflow_id)
    name = row.name
    # Waiting runs would never run now; the finished ones stay in the history with the name.
    await db.execute(
        sqlalchemy.update(models.WorkflowExecution)
        .where(
            models.WorkflowExecution.workflow_id == workflow_id,
            models.WorkflowExecution.status.in_([executor.PENDING, executor.SCHEDULED]),
        )
        .values(status=executor.CANCELLED, finished=_now(), error="The workflow was deleted."),
    )
    await db.execute(sqlalchemy.delete(models.WorkflowFire).where(models.WorkflowFire.workflow_id == workflow_id))
    await db.delete(row)
    await db.commit()
    await audit.record(request, audit.AuditEvent.WORKFLOW_DELETED, principal=principal, target=name)
    await _changed(db, "deleted", workflow_id)
    return Response(status_code=204)


@router.post(
    "/{workflow_id}/run",
    name="Run a workflow",
    description=(
        "Runs a workflow with a “Run by hand” trigger now: once, or once for each of the given records. Returns the "
        "runs, finished, or waiting if a step waits."
    ),
    responses={400: {"model": Message}, 404: {"model": Message}},
)
async def run(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_level(Level.EDIT))],
    workflow_id: int,
    body: RunIn,
) -> list[ExecutionOut]:
    row = await _workflow(db, workflow_id)
    manual = next((t for t in dispatcher.load_definition(row)["triggers"] if t["type"] == "manual"), None)
    if manual is None:
        return _bad("This workflow has no “Run by hand” trigger.")  # type: ignore[return-value]
    wanted = manual["config"].get("entity", "none")
    if wanted != "none" and (body.entity_type != wanted or not body.entity_ids):
        return _bad(f"Choose the {wanted}s to run this workflow for.")  # type: ignore[return-value]
    loader = {"spool": models.Spool, "filament": models.Filament, "vendor": models.Vendor}
    if wanted != "none":
        for entity_id in body.entity_ids:
            if await db.get(loader[wanted], entity_id) is None:
                raise ItemNotFoundError(f"No {wanted} with ID {entity_id} found.")
    ids = await dispatcher.run_manually(
        db,
        row,
        entity_type=wanted if wanted != "none" else None,
        entity_ids=body.entity_ids if wanted != "none" else [],
        actor=_who(principal),
    )
    rows = await db.execute(
        sqlalchemy.select(models.WorkflowExecution)
        .where(models.WorkflowExecution.id.in_(ids))
        .order_by(models.WorkflowExecution.id)
    )
    return [_execution_out(r) for r in rows.scalars()]
