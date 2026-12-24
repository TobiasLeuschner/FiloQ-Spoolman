"""Turning events into runs, and running them: the one place workflows are executed.

The dispatcher runs inside the server, every few seconds and right after a change was
committed. It reads the pending outbox events (spoolman.workflows.capture), finds the enabled
workflows whose triggers they fire, and records one run per workflow and event. Then it executes
the runs that are due, one after the other.

Why nothing runs twice:

* A run is identified by a key -- event and workflow, or schedule moment and workflow -- that is
  unique in the database. A second attempt to record it (the same event delivered again, a
  restart in the middle, two devices reporting the same scan) fails on that key and is dropped.
* Only the server runs workflows. Clients only show and edit them, so the number of connected
  devices does not matter.
* A run that was executing when the server stopped is not started again: its steps may already
  have had effects outside. It is marked as cancelled with an explanation.

Why nothing loops: a change made by a workflow carries the chain of workflows that caused it.
A workflow never reacts to a chain it is already part of, chains are at most
:data:`spoolman.workflows.catalog.MAX_CHAIN` long, and by default workflows do not react to
changes made by workflows at all ("react to workflows" in the options). An unchanged value is
never an event in the first place.

Switching a workflow on does not work through the past: events and due dates from before
``enabled_since`` are ignored.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Final

import sqlalchemy
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from spoolman.database import models
from spoolman.workflows import capture, catalog, definition, executor, expressions, triggers, variables
from spoolman.workflows.store import RealStore, SimStore, StepError

logger = logging.getLogger(__name__)

TICK: Final = timedelta(seconds=2)
SAFETY_POLL: Final = timedelta(seconds=30)
EVENT_BATCH: Final = 200
RUN_BATCH: Final = 50
DONE_RETENTION: Final = timedelta(days=1)
DEFAULT_RETENTION_DAYS: Final = 30
BULK_SOURCES: Final = frozenset({"import", "bulk", "restore"})

_lock = asyncio.Lock()
_last_poll: datetime | None = None
_started = False


def _now() -> datetime:
    return datetime.utcnow().replace(microsecond=0)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


async def _session():  # noqa: ANN202
    from spoolman.database.database import get_db_session  # noqa: PLC0415

    return get_db_session()


async def with_session(work, *args: Any) -> Any:  # noqa: ANN001, ANN401
    """Run work(db, *args) in a session of its own."""
    generator = await _session()
    db = await anext(generator)
    try:
        return await work(db, *args)
    finally:
        await generator.aclose()


async def zone(db: AsyncSession) -> Any:  # noqa: ANN401
    """Return the server's time zone (the notification time zone setting)."""
    from spoolman.notifications.engine import time_zone  # noqa: PLC0415

    return await time_zone(db)


# Workflows.


def load_definition(row: models.Workflow) -> dict[str, Any]:
    """Return a stored workflow's definition, normalised."""
    try:
        return definition.normalize(json.loads(row.definition or "{}"))
    except ValueError:
        return definition.empty()


async def validation_context(db: AsyncSession, workflow_id: int | None = None) -> definition.Context:
    """Return what definitions are checked against on this server."""
    from spoolman.workflows import credentials  # noqa: PLC0415

    extra = await variables.extra_definitions(db)
    workflow_ids = set((await db.execute(sqlalchemy.select(models.Workflow.id))).scalars())
    creds = {
        row.id: credentials.hosts(row)
        for row in (await db.execute(sqlalchemy.select(models.WorkflowCredential))).scalars()
    }
    hooks = set((await db.execute(sqlalchemy.select(models.WorkflowWebhook.id))).scalars())
    channels = set((await db.execute(sqlalchemy.select(models.NotificationChannel.id))).scalars())
    return definition.Context(
        extra_fields=extra,
        workflow_ids=workflow_ids,
        credential_ids=creds,
        webhook_ids=hooks,
        channel_ids=channels,
        workflow_id=workflow_id,
    )


async def refresh_active(db: AsyncSession) -> None:
    """Tell the capture whether any enabled workflow listens to events."""
    rows = (
        (await db.execute(sqlalchemy.select(models.Workflow.trigger_types).where(models.Workflow.enabled.is_(True))))
        .scalars()
        .all()
    )
    listening = any(
        t and t not in catalog.SCHEDULE_TRIGGERS and t not in catalog.DIRECT_TRIGGERS
        for row in rows
        for t in (row or "").split(",")
    )
    capture.set_active(active=listening)


async def announce(kind: str, payload: dict[str, Any]) -> None:
    """Tell websocket listeners (web client, app) about a change of a workflow or run."""
    try:
        from spoolman.ws import workflow_websocket_manager  # noqa: PLC0415

        message = {"type": kind, "resource": "workflow", "date": _now().isoformat() + "Z", "payload": payload}
        await workflow_websocket_manager.send((), _Raw(message))  # type: ignore[arg-type]
    except Exception:
        logger.exception("Failed to announce a workflow change.")


class _Raw:
    """A websocket message that is not one of the API's event models."""

    def __init__(self, message: dict[str, Any]) -> None:
        self.message = message

    def json(self, **_: Any) -> str:  # noqa: ANN401
        return json.dumps(self.message, default=str)


# From events to runs.


def _skip_reason(row: models.Workflow, options: dict[str, Any], info: triggers.EventInfo) -> tuple[str | None, bool]:
    """Why a workflow does not react to an event, and whether that is worth a log entry."""
    if row.enabled_since is not None and info.created < row.enabled_since:
        return "before it was switched on", False
    if info.source in BULK_SOURCES and not options.get("include_bulk", True):
        return "bulk change", False
    chain = info.chain
    if chain:
        if not options.get("react_to_workflows"):
            return "change made by a workflow", False
        if row.id in (chain.get("workflows") or []):
            return "Loop prevented: this workflow is already part of the chain that made this change.", True
        if int(chain.get("depth") or 0) >= catalog.MAX_CHAIN:
            return f"Stopped: more than {catalog.MAX_CHAIN} workflows in a row reacted to each other.", True
    return None, False


async def _cooldown(
    db: AsyncSession, row: models.Workflow, seconds: float, entity_type: str | None, entity_id: int | None
) -> bool:
    if seconds <= 0:
        return False
    stmt = sqlalchemy.select(sqlalchemy.func.count(models.WorkflowExecution.id)).where(
        models.WorkflowExecution.workflow_id == row.id,
        models.WorkflowExecution.created >= _now() - timedelta(seconds=seconds),
        models.WorkflowExecution.status != executor.SKIPPED,
    )
    if entity_id is not None:
        stmt = stmt.where(
            models.WorkflowExecution.entity_type == entity_type, models.WorkflowExecution.entity_id == entity_id
        )
    return bool(await db.scalar(stmt))


async def record_run(
    db: AsyncSession,
    row: models.Workflow,
    *,
    dedup_key: str,
    trigger_type: str,
    trigger_id: str | None,
    event_vars: dict[str, Any],
    source: str | None,
    entity_type: str | None,
    entity_id: int | None,
    event_id: int | None = None,
    webhook: dict[str, Any] | None = None,
    chain: dict[str, Any] | None = None,
    resume_at: datetime | None = None,
    status: str = executor.PENDING,
    summary: str | None = None,
) -> models.WorkflowExecution | None:
    """Record a run, or nothing if it was recorded before. Commits."""
    state = {
        "trigger_id": trigger_id,
        "event": expressions.jsonable(event_vars),
        "webhook": webhook,
        "chain": chain,
    }
    execution = models.WorkflowExecution(
        workflow_id=row.id,
        workflow_name=row.name,
        workflow_revision=row.revision,
        dedup_key=dedup_key[:191],
        event_id=event_id,
        trigger_type=trigger_type,
        source=source,
        entity_type=entity_type,
        entity_id=entity_id,
        status=status,
        created=_now(),
        resume_at=resume_at,
        attempts=0,
        state=json.dumps(state, default=str),
        summary=summary,
        steps="[]"
        if status != executor.SKIPPED
        else json.dumps([{"status": "skipped", "message": summary or "", "depth": 0}]),
        finished=_now() if status == executor.SKIPPED else None,
    )
    known = await db.scalar(
        sqlalchemy.select(models.WorkflowExecution.id).where(models.WorkflowExecution.dedup_key == execution.dedup_key)
    )
    if known is not None:
        return None
    db.add(execution)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return None
    return execution


async def _enabled(db: AsyncSession) -> list[tuple[models.Workflow, dict[str, Any]]]:
    rows = (
        (
            await db.execute(
                sqlalchemy.select(models.Workflow).where(models.Workflow.enabled.is_(True)).order_by(models.Workflow.id)
            )
        )
        .scalars()
        .all()
    )
    # Detached, so a rollback while recording a run (a duplicate) does not expire them.
    for row in rows:
        db.expunge(row)
    return [(row, load_definition(row)) for row in rows]


async def process_events(db: AsyncSession) -> int:
    """Turn pending events into runs. Returns how many events were processed."""
    event_ids = (
        (
            await db.execute(
                sqlalchemy.select(models.WorkflowEvent.id)
                .where(models.WorkflowEvent.status == capture.PENDING)
                .order_by(models.WorkflowEvent.id)
                .limit(EVENT_BATCH),
            )
        )
        .scalars()
        .all()
    )
    if not event_ids:
        return 0
    workflows = await _enabled(db)
    types = await variables.extra_types(db) if workflows else {}
    tz = await zone(db)
    processed = 0
    for event_id in event_ids:
        try:
            event = await db.get(models.WorkflowEvent, event_id)
            if workflows and event is not None:
                await _dispatch_event(db, event, workflows, types, tz)
        except Exception:
            logger.exception("Failed to dispatch workflow event %s.", event_id)
            await db.rollback()
        row = await db.get(models.WorkflowEvent, event_id)
        if row is not None:
            row.status, row.processed = capture.DONE, _now()
            await db.commit()
        processed += 1
    return processed


async def _dispatch_event(  # noqa: C901, PLR0912
    db: AsyncSession,
    event: models.WorkflowEvent,
    workflows: list[tuple[models.Workflow, dict[str, Any]]],
    types: dict[str, dict[str, str]],
    tz: Any,  # noqa: ANN401
) -> None:
    info = await triggers.describe(db, event, types)
    event_id, event_created = event.id, event.created
    for row, defn in workflows:
        candidates = [
            t
            for t in defn["triggers"]
            if t["type"] not in catalog.SCHEDULE_TRIGGERS and t["type"] not in catalog.DIRECT_TRIGGERS
        ]
        if not candidates:
            continue
        webhook = None
        if info.kind == capture.WEBHOOK_RECEIVED:
            webhook = info.data.get("payload")
        scope = _scope_for(info, webhook, tz)
        matched = None
        with expressions.Environment(zone=tz):
            for trigger in candidates:
                try:
                    if triggers.matches(trigger, info, scope):
                        matched = trigger
                        break
                except expressions.ExpressionError:
                    continue
        if matched is None:
            continue
        reason, worth_logging = _skip_reason(row, defn["options"], info)
        key = f"e:{event_id}:w:{row.id}"
        entity_type, entity_id = info.entity_type, info.entity_id
        if matched["type"] == "webhook.received" and matched["config"].get("spool_id"):
            try:
                found = expressions.to_number(
                    expressions.evaluate(str(matched["config"]["spool_id"]), {"webhook": webhook or {}})
                )
            except expressions.ExpressionError:
                found = None
            if found is not None:
                entity_type, entity_id = "spool", int(found)
        if reason is not None:
            if worth_logging:
                await record_run(
                    db,
                    row,
                    dedup_key=key,
                    trigger_type=matched["type"],
                    trigger_id=matched["id"],
                    event_vars={},
                    source=info.source,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    event_id=event_id,
                    status=executor.SKIPPED,
                    summary=reason,
                )
            continue
        if await _cooldown(db, row, float(defn["options"].get("cooldown_seconds") or 0), entity_type, entity_id):
            continue
        delay = matched["config"].get("delay")
        resume_at = None
        status = executor.PENDING
        if delay and expressions.to_number(delay.get("amount")):
            resume_at = (_aware(event_created) + executor._duration(delay)).replace(tzinfo=None)  # noqa: SLF001
            status = executor.SCHEDULED
        await record_run(
            db,
            row,
            dedup_key=key,
            trigger_type=matched["type"],
            trigger_id=matched["id"],
            event_vars=info.variables(matched["type"]),
            source=info.source,
            entity_type=entity_type,
            entity_id=entity_id,
            event_id=event_id,
            webhook=webhook,
            chain=info.chain,
            resume_at=resume_at,
            status=status,
        )


def _scope_for(info: triggers.EventInfo, webhook: dict[str, Any] | None, tz: Any) -> dict[str, Any]:  # noqa: ANN401, ARG001
    scope: dict[str, Any] = {}
    if info.entity is not None and info.entity_type:
        scope.update(variables.entity_context(**{info.entity_type: info.entity}))
    if webhook is not None:
        scope["webhook"] = webhook
    return scope


# Running.


async def _notifier(db: AsyncSession) -> Any:  # noqa: ANN401
    async def notify(title: str, message: str, severity: str, channel_ids: list[int], run: executor.Run) -> None:
        from spoolman.notifications import engine, events  # noqa: PLC0415

        if events.WORKFLOW not in await engine.enabled_events(db):
            return
        now = _now()
        notification = models.Notification(
            created=now,
            event_type=events.WORKFLOW,
            severity=severity,
            title=title[:256],
            message=message,
            dedup_key=f"workflow:{run.execution_id}:{uuid.uuid4().hex[:8]}",
            active=False,
            entity_type=run.entity_type if run.entity_type in ("spool", "filament") else None,
            entity_id=run.entity_id if run.entity_type in ("spool", "filament") else None,
            data=json.dumps(
                {
                    "title": title[:256],
                    "message": message,
                    "workflow": run.workflow.get("name"),
                    "workflow_id": run.workflow.get("id"),
                }
            ),
        )
        db.add(notification)
        await db.flush()
        for channel in (await db.execute(sqlalchemy.select(models.NotificationChannel))).scalars():
            wanted = (
                channel.enabled and channel.id in channel_ids
                if channel_ids
                else engine.channel_wants(channel, events.WORKFLOW, severity)
            )
            if wanted:
                db.add(
                    models.NotificationDelivery(
                        notification_id=notification.id,
                        channel_id=channel.id,
                        status=engine.PENDING if channel.mode != engine.DIGEST_MODE else engine.DIGEST,
                        attempts=0,
                        next_attempt=now if channel.mode != engine.DIGEST_MODE else None,
                        created=now,
                    ),
                )
        await db.commit()
        await engine.announce(notification)

    return notify


async def _context(
    db: AsyncSession,
) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, dict[str, Any]]], dict[int, Any]]:
    types = await variables.extra_types(db)
    defs = await variables.extra_definitions(db)
    creds = {row.id: row for row in (await db.execute(sqlalchemy.select(models.WorkflowCredential))).scalars()}
    return types, defs, creds


def _runner(db: AsyncSession) -> Any:  # noqa: ANN401, C901
    async def run_child(target_id: Any, parent: executor.Run, step: dict[str, Any], depth: int) -> str:  # noqa: ANN401
        chain_ids = list((parent.chain or {}).get("workflows") or [])
        if parent.workflow.get("id") is not None:
            chain_ids.append(parent.workflow["id"])
        if target_id in chain_ids:
            raise StepError("Loop prevented: this workflow is already running in this chain.")
        if len(chain_ids) >= catalog.MAX_CHAIN:
            raise StepError(f"At most {catalog.MAX_CHAIN} workflows can call each other in a row.")
        row = await db.get(models.Workflow, target_id) if isinstance(target_id, int) else None
        if row is None:
            raise StepError("The workflow does not exist.")
        child_def = load_definition(row)
        if not any(t["type"] in catalog.DIRECT_TRIGGERS for t in child_def["triggers"]):
            raise StepError(f"{row.name!r} has no trigger “Called by another workflow” or “Run by hand”.")
        if not row.enabled and not parent.simulate:
            raise StepError(f"{row.name!r} is switched off.")
        chain = {"workflows": chain_ids, "depth": len(chain_ids), "origin": (parent.chain or {}).get("origin")}
        child = executor.Run(
            workflow={"id": row.id, "name": row.name, "revision": row.revision, "definition": child_def},
            store=parent.store
            if parent.simulate
            else RealStore(
                db, parent.store.types, parent.store.extra_defs, workflow_id=row.id, workflow_name=row.name, chain=chain
            ),
            now=parent.now,
            zone=parent.zone,
            event={**parent.event, "type": "workflow.called", "caller": parent.workflow.get("name")},
            webhook=parent.webhook,
            entity_type=parent.entity_type,
            entity_id=parent.entity_id,
            entity_vars=dict(parent.entity_vars),
            chain=chain,
            credentials=parent.credentials,
            sample_responses=parent.sample_responses,
            runner=parent.runner,
            notifier=parent.notifier,
        )
        if parent.simulate:
            outcome = await executor.run(child)
            for entry in child.log:
                parent.log.append({**entry, "depth": entry.get("depth", 0) + depth + 1})
            return outcome.status
        record = await record_run(
            db,
            row,
            dedup_key=f"call:{parent.execution_id}:{step['id']}:{uuid.uuid4().hex}",
            trigger_type="workflow.called",
            trigger_id=None,
            event_vars=child.event,
            source="workflow",
            entity_type=parent.entity_type,
            entity_id=parent.entity_id,
            chain=chain,
            status=executor.RUNNING,
        )
        if record is None:
            raise StepError("The workflow could not be started.")
        return await _execute_record(db, record, row, child)

    return run_child


async def _execute_record(
    db: AsyncSession,
    record: models.WorkflowExecution,
    row: models.Workflow,
    run: executor.Run,
    *,
    branch: str | None = None,
    start: int = 0,
) -> str:
    """Run and store the result of one run."""
    run.execution_id = record.id
    record_id, workflow_id = record.id, row.id
    previous_log = json.loads(record.steps or "[]") if start else []
    record.status, record.started = executor.RUNNING, record.started or _now()
    record.attempts = (record.attempts or 0) + 1
    await db.commit()
    started = datetime.now(tz=timezone.utc)
    try:
        outcome = await executor.run(run, branch=branch, start=start)
    except Exception as exc:
        logger.exception("Workflow run %s failed.", record_id)
        outcome = executor.Outcome(executor.FAILED, f"Unexpected error: {type(exc).__name__}")
    await db.rollback()
    record = await db.get(models.WorkflowExecution, record_id)
    row = await db.get(models.Workflow, workflow_id)
    if record is None:
        return outcome.status
    record.steps = json.dumps(previous_log + run.log, default=str)
    record.status = outcome.status
    record.summary = (
        (outcome.message or _summary(run))[:512] if outcome.status != executor.FAILED else _summary(run)[:512]
    )
    record.error = (outcome.message or "")[:1024] if outcome.status == executor.FAILED else None
    elapsed = int((datetime.now(tz=timezone.utc) - started).total_seconds() * 1000)
    record.duration_ms = (record.duration_ms or 0) + elapsed
    if outcome.status == executor.SCHEDULED:
        record.resume_at = (
            outcome.resume_at.astimezone(timezone.utc).replace(tzinfo=None) if outcome.resume_at else None
        )
        state = json.loads(record.state or "{}")
        state.update(outcome.state or {})
        record.state = json.dumps(state, default=str)
    else:
        record.finished = _now()
        record.resume_at = None
    if row is not None:
        row.last_run = _now()
        row.last_status = outcome.status
        row.run_count = (row.run_count or 0) + 1
    await db.commit()
    await announce("execution", {"id": record_id, "workflow_id": workflow_id, "status": outcome.status})
    if (
        outcome.status == executor.FAILED
        and row is not None
        and load_definition(row)["options"].get("notify_on_failure")
    ):
        await _notify_failure(db, row, outcome.message or "")
    return outcome.status


def _summary(run: executor.Run) -> str:
    changes = len(run.store.changes)
    done = sum(1 for e in run.log if e.get("status") in ("ok", "simulated"))
    skipped = sum(1 for e in run.log if e.get("status") == "skipped")
    parts = [f"{done} step(s) done"]
    if skipped:
        parts.append(f"{skipped} skipped")
    if changes:
        parts.append(f"{changes} change(s)")
    if run.failures:
        parts.append(f"{run.failures} failed")
    return ", ".join(parts)


async def _notify_failure(db: AsyncSession, row: models.Workflow, error: str) -> None:
    from spoolman.notifications import engine, events  # noqa: PLC0415

    try:
        notification = await engine.create(
            db,
            events.WORKFLOW_FAILED,
            {"workflow": row.name, "error": error[:500]},
            dedup_key=f"workflow_failed:{row.id}:{_now().isoformat()}",
        )
        await db.commit()
        if notification is not None:
            await engine.announce(notification)
    except Exception:
        logger.exception("Failed to report a failed workflow.")


async def build_run(
    db: AsyncSession,
    row: models.Workflow,
    state: dict[str, Any],
    *,
    entity_type: str | None,
    entity_id: int | None,
    store: Any = None,  # noqa: ANN401
    now: datetime | None = None,
) -> executor.Run:
    """Prepare a run of a stored workflow."""
    types, defs, creds = await _context(db)
    tz = await zone(db)
    chain = state.get("chain")
    if store is None:
        store = RealStore(db, types, defs, workflow_id=row.id, workflow_name=row.name, chain=chain)
    run = executor.Run(
        workflow={"id": row.id, "name": row.name, "revision": row.revision, "definition": load_definition(row)},
        store=store,
        now=now or datetime.now(tz=timezone.utc).replace(microsecond=0),
        zone=tz,
        event=_revive(state.get("event") or {}),
        webhook=state.get("webhook"),
        entity_type=entity_type,
        entity_id=entity_id,
        variables=_revive(state.get("variables") or {}),
        steps=state.get("steps") or {},
        chain=chain,
        credentials=creds,
    )
    run.runner = _runner(db)
    run.notifier = await _notifier(db)
    if entity_type and entity_id is not None:
        loaded = await store.load(entity_type, entity_id)
        if loaded is not None:
            run.entity_vars = variables.entity_context(**{entity_type: loaded})
    return run


def _revive(value: Any) -> Any:  # noqa: ANN401
    """Dates stored as text in a run's state become dates again."""
    if isinstance(value, dict):
        return {k: _revive(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_revive(v) for v in value]
    if isinstance(value, str) and len(value) >= 19 and value[4:5] == "-" and value[10:11] == "T":  # noqa: PLR2004
        parsed = expressions.parse_datetime(value)
        return parsed if parsed is not None else value
    return value


async def execute_due(db: AsyncSession) -> int:
    """Run what is due: new runs and waiting runs whose time has come. Returns how many ran."""
    now = _now()
    rows = (
        (
            await db.execute(
                sqlalchemy.select(models.WorkflowExecution)
                .where(
                    sqlalchemy.or_(
                        models.WorkflowExecution.status == executor.PENDING,
                        sqlalchemy.and_(
                            models.WorkflowExecution.status == executor.SCHEDULED,
                            models.WorkflowExecution.resume_at <= now,
                        ),
                    ),
                )
                .order_by(models.WorkflowExecution.id)
                .limit(RUN_BATCH),
            )
        )
        .scalars()
        .all()
    )
    ids = [record.id for record in rows]
    for execution_id in ids:
        await execute_one(db, execution_id)
    return len(ids)


async def execute_one(db: AsyncSession, execution_id: int) -> str | None:
    """Run one recorded run now. Returns its status."""
    record = await db.get(models.WorkflowExecution, execution_id)
    if record is None or record.status not in (executor.PENDING, executor.SCHEDULED):
        return None
    row = await db.get(models.Workflow, record.workflow_id) if record.workflow_id is not None else None
    if row is None:
        record.status, record.finished, record.error = executor.CANCELLED, _now(), "The workflow was deleted."
        await db.commit()
        return executor.CANCELLED
    manual = record.trigger_type in catalog.DIRECT_TRIGGERS
    if not row.enabled and not manual:
        record.status, record.finished, record.error = executor.CANCELLED, _now(), "The workflow was switched off."
        await db.commit()
        return executor.CANCELLED
    issues = definition.validate(load_definition(row), await validation_context(db, row.id))
    if definition.has_errors(issues):
        errors = "; ".join(i.message for i in issues if i.severity == "error")[:900]
        record.status, record.finished = executor.FAILED, _now()
        record.error = f"The workflow is not configured correctly: {errors}"[:1024]
        record.steps = json.dumps([{"status": "failed", "message": record.error, "depth": 0}])
        row.last_run, row.last_status, row.issues = _now(), executor.FAILED, json.dumps([i.out() for i in issues])
        await db.commit()
        return executor.FAILED
    state = json.loads(record.state or "{}")
    run = await build_run(db, row, state, entity_type=record.entity_type, entity_id=record.entity_id)
    if (
        record.entity_type
        and record.entity_id is not None
        and not run.entity_vars
        and record.trigger_type not in ("spool.deleted", "filament.deleted", "vendor.deleted")
    ):
        record.status, record.finished, record.error = (
            executor.CANCELLED,
            _now(),
            f"The {record.entity_type} #{record.entity_id} no longer exists.",
        )
        await db.commit()
        return executor.CANCELLED
    if not run.entity_vars and record.trigger_type.endswith(".deleted"):
        before = (state.get("event") or {}).get("before") or {}
        run.entity_vars = _revive(before)
    return await _execute_record(db, record, row, run, branch=state.get("branch"), start=int(state.get("next") or 0))


async def interrupted(db: AsyncSession) -> None:
    """Cancel the runs that were executing when the server stopped; they are not repeated."""
    rows = (
        (
            await db.execute(
                sqlalchemy.select(models.WorkflowExecution).where(models.WorkflowExecution.status == executor.RUNNING)
            )
        )
        .scalars()
        .all()
    )
    for record in rows:
        record.status = executor.CANCELLED
        record.finished = _now()
        record.error = (
            "The server stopped while this run was executing. It was not repeated, because its steps may already have "
            "had effects."
        )
    if rows:
        await db.commit()


# Manual runs and simulations.


async def run_manually(
    db: AsyncSession,
    row: models.Workflow,
    *,
    entity_type: str | None,
    entity_ids: list[int],
    actor: str | None,
) -> list[int]:
    """Record and run a workflow by hand, for each of the given records (or once)."""
    targets: list[int | None] = list(entity_ids) if entity_ids else [None]
    ids = []
    for entity_id in targets[: catalog.MAX_LOOP]:
        record = await record_run(
            db,
            row,
            dedup_key=f"manual:{row.id}:{uuid.uuid4().hex}",
            trigger_type="manual",
            trigger_id=None,
            event_vars={
                "type": "manual",
                "timestamp": datetime.now(tz=timezone.utc).replace(microsecond=0),
                "source": actor or "manual",
            },
            source="manual",
            entity_type=entity_type if entity_id is not None else None,
            entity_id=entity_id,
        )
        if record is not None:
            ids.append(record.id)
    async with _lock:
        for execution_id in ids:
            await execute_one(db, execution_id)
    return ids


async def simulate(  # noqa: C901, PLR0912, PLR0915
    db: AsyncSession, defn: dict[str, Any], inputs: dict[str, Any], *, workflow: models.Workflow | None = None
) -> dict[str, Any]:
    """Run a definition against copies: what would happen, step by step. Changes nothing."""
    types, defs, creds = await _context(db)
    tz = await zone(db)
    now = expressions.parse_datetime(inputs.get("now")) or datetime.now(tz=timezone.utc).replace(microsecond=0)
    overrides: dict[str, dict[int, dict[str, Any]]] = {}
    store = SimStore(db, types, defs)
    entity_type, entity_id = None, None
    for entity in ("spool", "filament", "vendor"):
        given = inputs.get(f"{entity}_id")
        if isinstance(given, int):
            entity_type, entity_id = entity, given
            break
    if entity_type is None:
        for trigger in defn["triggers"]:
            block = catalog.TRIGGERS.get(trigger["type"])
            if block and block.entity and inputs.get(block.entity):
                entity_type = block.entity
                break
    record: dict[str, Any] | None = None
    if entity_type and entity_id is not None:
        record = await store.load(entity_type, entity_id)
        if record is None:
            return {
                "status": executor.FAILED,
                "message": f"The {entity_type} #{entity_id} does not exist.",
                "log": [],
                "changes": [],
            }
    elif entity_type and isinstance(inputs.get(entity_type), dict):
        entity_id = int(inputs[entity_type].get("id") or 0)
        record = {"id": entity_id, "extra": {}, "tags": []}
    if record is not None and entity_type:
        changes_in: dict[str, Any] = (inputs.get("event") or {}).get("changes") or {}
        for path, value in (inputs.get(entity_type) or {}).items():
            if path == "extra" and isinstance(value, dict):
                record.setdefault("extra", {}).update(_revive(value))
            elif path != "id":
                record[path] = _revive(value)
        store.copies[(entity_type, entity_id)] = record  # type: ignore[index]
        overrides.setdefault(entity_type, {})[entity_id] = record  # type: ignore[index]
        changes = {
            path: (_revive((v or {}).get("old")), _revive((v or {}).get("new"))) for path, v in changes_in.items()
        }
        for path, (_old, new) in changes.items():
            if path.startswith("extra."):
                if new is None:
                    record.setdefault("extra", {}).pop(path[6:], None)
                else:
                    record.setdefault("extra", {})[path[6:]] = new
            else:
                record[path] = new
        before = variables.apply_changes(record, changes)
    else:
        changes, before = {}, None
    trigger = next(
        (t for t in defn["triggers"] if t["id"] == inputs.get("trigger_id")),
        defn["triggers"][0] if defn["triggers"] else None,
    )
    event = {
        "type": trigger["type"] if trigger else "manual",
        "timestamp": now,
        "source": "simulation",
        "changes": {k: {"old": v[0], "new": v[1]} for k, v in changes.items()},
        "field": next(iter(changes), None),
        "old_value": next(iter(changes.values()), (None, None))[0] if changes else None,
        "new_value": next(iter(changes.values()), (None, None))[1] if changes else None,
        "before": variables.entity_context(**{entity_type: before}) if before is not None and entity_type else {},
        "after": variables.entity_context(**{entity_type: record}) if record is not None and entity_type else {},
    }
    for key in ("uid", "reader", "first_tag"):
        if key in (inputs.get("event") or {}):
            event[key] = inputs["event"][key]
    if trigger and trigger["type"].startswith("spool.tag_") and "uid" not in event and record is not None:
        event["uid"] = record.get("tag")
    run = executor.Run(
        workflow={
            "id": workflow.id if workflow else None,
            "name": workflow.name if workflow else "Simulation",
            "revision": workflow.revision if workflow else 0,
            "definition": defn,
        },
        store=store,
        now=now,
        zone=tz,
        event=event,
        webhook=inputs.get("webhook") if isinstance(inputs.get("webhook"), dict) else None,
        entity_type=entity_type,
        entity_id=entity_id,
        credentials=creds,
        sample_responses={k: v for k, v in (inputs.get("responses") or {}).items() if isinstance(v, dict)},
    )
    run.runner = _runner(db)
    if record is not None and entity_type:
        run.entity_vars = variables.entity_context(**{entity_type: record})
    trigger_note = None
    if (
        trigger is not None
        and trigger["type"] not in catalog.SCHEDULE_TRIGGERS + catalog.DIRECT_TRIGGERS
        and record is not None
    ):
        info = triggers.EventInfo(
            id=None,
            kind="simulation",
            created=now.replace(tzinfo=None),
            source="simulation",
            entity_type=entity_type,
            entity_id=entity_id,
            data={},
            chain=None,
            changes=changes,
            entity=record,
            before=before,
        )
        block = catalog.TRIGGERS.get(trigger["type"])
        trigger_note = f"Trigger: {catalog.tr(block.label, 'en') if block else trigger['type']}"
        if trigger["type"] == "spool.threshold":
            with expressions.Environment(now=now, zone=tz):
                fired = triggers._threshold(trigger["config"], info, run.scope())  # noqa: SLF001
            trigger_note += " (would fire)" if fired else " (would not fire for these values)"
    run.log.append(
        {
            "id": trigger["id"] if trigger else None,
            "type": "trigger",
            "status": "ok",
            "message": trigger_note or f"Trigger: {event['type']}",
            "depth": 0,
        }
    )
    outcome = await executor.run(run)
    return {
        "status": outcome.status,
        "message": outcome.message,
        "log": run.log,
        "changes": expressions.jsonable(store.changes),
        "variables": _trim(expressions.jsonable(run.scope())),
        "resume_at": outcome.resume_at.isoformat() if outcome.resume_at else None,
    }


def _trim(value: Any, depth: int = 0) -> Any:  # noqa: ANN401
    if depth > 6:  # noqa: PLR2004
        return "…"
    if isinstance(value, dict):
        return {k: _trim(v, depth + 1) for k, v in list(value.items())[:200]}
    if isinstance(value, list):
        return [_trim(v, depth + 1) for v in value[:50]]
    return value


# The scheduler hook.


async def tick() -> None:
    """Process events and run what is due. Runs every few seconds; never two at a time."""
    from spoolman import maintenance  # noqa: PLC0415
    from spoolman.workflows import schedule  # noqa: PLC0415

    global _last_poll, _started  # noqa: PLW0603
    if maintenance.active() or _lock.locked():
        return
    now = _now()
    woke = capture.take_wake()
    due_poll = _last_poll is None or now - _last_poll >= SAFETY_POLL
    if not (woke or due_poll):
        return
    async with _lock:
        try:
            if not _started:
                await with_session(interrupted)
                await with_session(refresh_active)
                _started = True
            if due_poll:
                _last_poll = now
                await with_session(schedule.fire_due)
            while await with_session(process_events):
                pass
            await with_session(execute_due)
        except Exception:
            logger.exception("Workflow run failed.")


async def run_now() -> None:
    """Process and run everything that is pending, waiting for it (tests, manual triggers)."""
    from spoolman.workflows import schedule  # noqa: PLC0415

    async with _lock:
        await with_session(schedule.fire_due)
        while await with_session(process_events):
            pass
        await with_session(execute_due)


async def prune(db: AsyncSession) -> int:
    """Delete processed events and runs older than the retention."""
    from spoolman.database import setting as db_setting  # noqa: PLC0415
    from spoolman.workflows import schedule  # noqa: PLC0415

    await schedule.prune(db)
    await db.execute(
        sqlalchemy.delete(models.WorkflowEvent).where(
            models.WorkflowEvent.status == capture.DONE,
            models.WorkflowEvent.processed < _now() - DONE_RETENTION,
        ),
    )
    value = await db_setting.get_value(db, "workflow_execution_retention_days")
    days = value if isinstance(value, (int, float)) and not isinstance(value, bool) else DEFAULT_RETENTION_DAYS
    removed = 0
    if days > 0:
        result = await db.execute(
            sqlalchemy.delete(models.WorkflowExecution).where(
                models.WorkflowExecution.created < _now() - timedelta(days=days),
                models.WorkflowExecution.status.in_(list(executor.FINAL)),
            ),
        )
        removed = result.rowcount or 0
    await db.commit()
    return removed


async def daily() -> None:
    """Apply the retention."""
    try:
        removed = await with_session(prune)
        if removed:
            logger.info("Pruned %d old workflow runs.", removed)
    except Exception:
        logger.exception("Pruning workflow runs failed.")
