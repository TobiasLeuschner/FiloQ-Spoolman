"""Running a workflow: conditions, then the actions or the alternative ones, step by step.

One function, :func:`run`, does a real run and a simulation alike; only the store differs
(spoolman.workflows.store). Every step leaves an entry in the run log -- what it was given, what
it did, the value before and after, why it was skipped -- which the history and the simulation
show.

How steps behave:

* A disabled step is skipped. A step with its own condition is skipped when the condition does
  not hold; that skips only that step, never the rest of the workflow.
* A failing step does what its ``on_error`` says: stop the workflow (the default), log the error
  and continue, or run its own alternative steps and continue.
* ``logic.delay`` stores the run and ends it for now; the dispatcher continues it when the time
  has come, also after a restart. In a simulation it only says how long it would wait.
* ``workflow.run`` runs another workflow right away, as part of the same chain, so the loop
  protection of the dispatcher (spoolman.workflows.dispatcher) applies to it too.

Runs are bounded: by the workflow's maximum duration, by :data:`MAX_EXECUTED_STEPS` including
loop iterations, and by the size of the log.
"""

from __future__ import annotations

import contextlib
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Final
from urllib.parse import urlencode, urlsplit

from spoolman import outbound
from spoolman.workflows import catalog, conditions, credentials, expressions
from spoolman.workflows import http as wf_http
from spoolman.workflows.store import StepError, Store, coerce

logger = logging.getLogger(__name__)

MAX_EXECUTED_STEPS: Final = 2000
MAX_LOG_ENTRIES: Final = 400
MAX_LOG_BYTES: Final = 200_000
MAX_DETAIL: Final = 2000

# Statuses of a run.
PENDING: Final = "pending"
SCHEDULED: Final = "scheduled"
RUNNING: Final = "running"
SUCCESS: Final = "success"
PARTIAL: Final = "partial"
SKIPPED: Final = "skipped"
FAILED: Final = "failed"
CANCELLED: Final = "cancelled"
FINAL: Final = frozenset({SUCCESS, PARTIAL, SKIPPED, FAILED, CANCELLED})


class _Stop(Exception):  # noqa: N818
    """A workflow.stop step, or a failure that ends the run."""

    def __init__(self, *, success: bool, message: str) -> None:
        super().__init__(message)
        self.success = success
        self.message = message


class _Wait(Exception):  # noqa: N818
    """A delay step: store the run and continue later."""

    def __init__(self, resume_at: datetime, next_index: int, branch: str) -> None:
        super().__init__("wait")
        self.resume_at = resume_at
        self.next_index = next_index
        self.branch = branch


@dataclass
class Run:
    """Everything a run carries from step to step."""

    workflow: dict[str, Any]
    """id, name, revision, definition (normalised)."""
    store: Store
    now: datetime
    zone: Any
    execution_id: int | None = None
    event: dict[str, Any] = field(default_factory=dict)
    webhook: dict[str, Any] | None = None
    entity_type: str | None = None
    entity_id: int | None = None
    variables: dict[str, Any] = field(default_factory=dict)
    steps: dict[str, Any] = field(default_factory=dict)
    chain: dict[str, Any] | None = None
    log: list[dict[str, Any]] = field(default_factory=list)
    log_bytes: int = 0
    failures: int = 0
    executed: int = 0
    deadline: float = 0.0
    credentials: dict[int, Any] = field(default_factory=dict)
    channels: dict[int, Any] = field(default_factory=dict)
    sample_responses: dict[str, Any] = field(default_factory=dict)
    """step id -> simulated HTTP answer."""
    runner: Any = None
    """Runs another workflow (workflow.run): async (workflow_id, run) -> status."""
    notifier: Any = None
    """Creates a notification: async (title, message, severity, channels, run) -> None."""
    entity_vars: dict[str, Any] = field(default_factory=dict)
    item: Any = None
    index: int | None = None
    result: str | None = None
    message: str | None = None

    @property
    def simulate(self) -> bool:
        """Whether this is a simulation."""
        return self.store.simulate

    def scope(self) -> dict[str, Any]:
        """Return the variables steps see right now."""
        workflow = {"id": self.workflow.get("id"), "name": self.workflow.get("name"), "execution_id": self.execution_id}
        local = self.now.astimezone(self.zone)
        scope: dict[str, Any] = {
            "now": self.now,
            "date": local.strftime("%Y-%m-%d"),
            "time": local.strftime("%H:%M"),
            "datetime": local.replace(microsecond=0).isoformat(),
            "timestamp": int(self.now.timestamp()),
            "timezone": str(self.zone),
            "workflow": workflow,
            "event": self.event,
            "variables": self.variables,
            "steps": self.steps,
            **self.entity_vars,
        }
        if self.webhook is not None:
            scope["webhook"] = self.webhook
        if self.item is not None:
            scope["item"] = self.item
        if self.index is not None:
            scope["index"] = self.index
        return scope


def _short(value: Any) -> Any:  # noqa: ANN401
    """Return a value made safe and small for the log."""
    value = expressions.jsonable(value)
    text = json.dumps(value, ensure_ascii=False, default=str)
    if len(text) <= MAX_DETAIL:
        return value
    return text[: MAX_DETAIL - 1] + "…"


def _log(run: Run, step: dict[str, Any] | None, status: str, message: str, depth: int, **detail: Any) -> None:  # noqa: ANN401
    if len(run.log) >= MAX_LOG_ENTRIES or run.log_bytes > MAX_LOG_BYTES:
        if not run.log or run.log[-1].get("status") != "truncated":
            run.log.append(
                {
                    "id": None,
                    "type": None,
                    "name": None,
                    "status": "truncated",
                    "message": "The log is too long; later steps are not listed.",
                    "depth": 0,
                }
            )
        return
    entry = {
        "id": step.get("id") if step else None,
        "type": step.get("type") if step else None,
        "name": (step.get("name") or None) if step else None,
        "status": status,
        "message": message[:1000],
        "depth": depth,
        "at": datetime.now(tz=timezone.utc).replace(microsecond=0).isoformat(),
    }
    if detail:
        entry["detail"] = {k: _short(v) for k, v in detail.items() if v is not None}
    run.log_bytes += len(json.dumps(entry, default=str))
    run.log.append(entry)


async def _reload(run: Run) -> None:
    """Read the run's entity again after a change, so later steps see the new values."""
    if run.entity_type is None or run.entity_id is None:
        return
    loaded = await run.store.load(run.entity_type, run.entity_id)
    if loaded is None:
        return
    from spoolman.workflows.variables import entity_context  # noqa: PLC0415

    run.entity_vars = entity_context(**{run.entity_type: loaded})


def _render(run: Run, value: Any, missing: set[str]) -> Any:  # noqa: ANN401
    return expressions.render(value, run.scope(), missing=missing) if isinstance(value, str) else value


def _expr(run: Run, value: Any, missing: set[str]) -> Any:  # noqa: ANN401
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return expressions.evaluate(str(value), run.scope(), missing=missing)


def _duration(spec: Any) -> timedelta:  # noqa: ANN401
    amount = float(expressions.to_number((spec or {}).get("amount")) or 0)
    unit = (spec or {}).get("unit", "days")
    start = datetime(2000, 1, 1, tzinfo=timezone.utc)
    return expressions.add_period(start, amount, unit) - start


def _value(run: Run, spec: dict[str, Any], entity: str, path: str, missing: set[str]) -> Any:  # noqa: ANN401
    """Return what a set_field step writes: see the ``value`` config kind."""
    mode = spec.get("mode", "fixed")
    if mode == "clear":
        return None
    if mode == "now":
        value: Any = run.now
    elif mode == "today":
        local = run.now.astimezone(run.zone)
        value = local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    elif mode == "event_time":
        value = run.event.get("timestamp") or run.now
    elif mode == "copy":
        value = expressions.evaluate(str(spec.get("path") or ""), run.scope(), missing=missing)
    elif mode == "expression":
        value = expressions.evaluate(str(spec.get("expression") or ""), run.scope(), missing=missing)
    else:
        raw = spec.get("value")
        value = _render(run, raw, missing) if isinstance(raw, str) else raw
    offset = spec.get("offset")
    if offset and value is not None:
        moment = expressions.parse_datetime(value)
        if moment is None:
            raise StepError("An offset can only be added to a date.")
        value = expressions.add_period(
            moment, float(expressions.to_number(offset.get("amount")) or 0), offset.get("unit", "days")
        )
    return coerce(entity, path, value, run.store.extra_defs)


def _entity_id(run: Run, entity: str) -> int:
    scope = run.scope()
    record = scope.get(entity)
    if not isinstance(record, dict) or record.get("id") is None:
        raise StepError(f"This run has no {entity} to change.")
    return int(record["id"])


# Actions.


async def _set_field(run: Run, step: dict[str, Any], depth: int) -> dict[str, Any]:
    entity = step["type"].split(".")[0]
    cfg = step["config"]
    path = str(cfg.get("field") or "")
    missing: set[str] = set()
    entity_id = _entity_id(run, entity)
    value = _value(run, cfg.get("value") or {}, entity, path, missing)
    changed, old, new, reason = await run.store.set_field(
        entity, entity_id, path, value, cfg.get("overwrite", "always")
    )
    label = path.removeprefix("extra.")
    if changed:
        await _reload(run)
        verb = "would be set" if run.simulate else "set"
        _log(
            run,
            step,
            "ok",
            f"{label} {verb}: {_show(old)} → {_show(new)}",
            depth,
            field=path,
            old=old,
            new=new,
            missing=sorted(missing) or None,
        )
    else:
        _log(
            run,
            step,
            "skipped",
            f"{label} left unchanged: {reason}",
            depth,
            field=path,
            old=old,
            missing=sorted(missing) or None,
        )
    return {"changed": changed, "old": old, "new": new}


def _show(value: Any) -> str:  # noqa: ANN401
    if value is None:
        return "empty"
    text = expressions.to_text(value)
    return text if len(text) <= 80 else text[:77] + "…"  # noqa: PLR2004


async def _set_location(run: Run, step: dict[str, Any], depth: int) -> dict[str, Any]:
    missing: set[str] = set()
    location = expressions.to_text(_render(run, step["config"].get("location"), missing)).strip() or None
    if location is not None and len(location) > 64:  # noqa: PLR2004
        raise StepError("A location has at most 64 characters.")
    spool_id = _entity_id(run, "spool")
    changed, old, new, reason = await run.store.set_field(
        "spool", spool_id, "location", location, step["config"].get("overwrite", "always")
    )
    if changed:
        await _reload(run)
        _log(
            run,
            step,
            "ok",
            f"Location {'would change' if run.simulate else 'changed'}: {_show(old)} → {_show(new)}",
            depth,
            old=old,
            new=new,
        )
    else:
        _log(run, step, "skipped", f"Location left unchanged: {reason}", depth, old=old)
    return {"changed": changed, "old": old}


async def _note(run: Run, step: dict[str, Any], depth: int) -> dict[str, Any]:
    missing: set[str] = set()
    text = expressions.to_text(_render(run, step["config"].get("text"), missing))
    old, new = await run.store.note(_entity_id(run, "spool"), step["config"].get("mode", "append"), text)
    await _reload(run)
    _log(
        run,
        step,
        "ok",
        "Note added to the history" if step["config"].get("mode") == "history" else "Note changed",
        depth,
        old=old,
        new=new,
        missing=sorted(missing) or None,
    )
    return {"old": old, "new": new}


async def _weight(run: Run, step: dict[str, Any], depth: int) -> dict[str, Any]:
    missing: set[str] = set()
    amount = expressions.to_number(_expr(run, step["config"].get("amount"), missing))
    if amount is None:
        raise StepError(
            f"The amount is not a number{' (missing: ' + ', '.join(sorted(missing)) + ')' if missing else ''}."
        )
    mode = step["config"].get("mode", "use")
    if mode == "use" and amount < 0:
        raise StepError("Consumption cannot be negative.")
    remaining = await run.store.weight(_entity_id(run, "spool"), mode, float(amount))
    await _reload(run)
    what = {
        "use": f"{amount:g} g consumed",
        "measure": f"weighed {amount:g} g",
        "remaining": f"remaining weight set to {amount:g} g",
    }[mode]
    _log(run, step, "ok", f"{what}; {_show(remaining)} g left", depth, remaining_weight=remaining)
    return {"remaining_weight": remaining}


async def _archive(run: Run, step: dict[str, Any], depth: int) -> dict[str, Any]:
    archived = step["config"].get("archived", "archive") == "archive"
    changed = await run.store.archive(_entity_id(run, "spool"), archived=archived)
    await _reload(run)
    if changed:
        _log(run, step, "ok", "Spool archived" if archived else "Spool restored", depth)
    else:
        _log(run, step, "skipped", "Already archived" if archived else "Not archived", depth)
    return {"changed": changed}


def _uid(run: Run, step: dict[str, Any], missing: set[str]) -> str:
    from spoolman.tags import normalize_uid  # noqa: PLC0415

    raw = expressions.to_text(_render(run, step["config"].get("uid"), missing)).strip()
    if not raw:
        raise StepError(f"No tag UID{' (missing: ' + ', '.join(sorted(missing)) + ')' if missing else ''}.")
    try:
        return normalize_uid(raw)
    except ValueError as exc:
        raise StepError(f"{raw!r} is not a tag UID: {exc}") from exc


async def _tag(run: Run, step: dict[str, Any], depth: int) -> dict[str, Any]:
    entity = step["type"].split(".")[0]
    cfg = step["config"]
    mode = cfg.get("mode", "add")
    entity_id = _entity_id(run, entity)
    missing: set[str] = set()
    would = "would be " if run.simulate else ""
    changed = False
    if mode == "remove_all":
        uids = await run.store.tags(entity, entity_id)
        for uid in uids:
            await run.store.unlink_tag(entity, entity_id, uid)
        changed = bool(uids)
        message = f"{len(uids)} tags {would}unlinked" if uids else "No tags to unlink"
    elif mode == "remove":
        uid = _uid(run, step, missing)
        if uid in await run.store.tags(entity, entity_id):
            await run.store.unlink_tag(entity, entity_id, uid)
            changed, message = True, f"Tag {uid} {would}unlinked"
        else:
            message = f"Tag {uid} is not linked to this {entity}"
    else:
        uid = _uid(run, step, missing)
        holder = await run.store.tag_holder(uid)
        if holder == (entity, entity_id):
            message = f"Tag {uid} is already linked"
        elif holder is not None and cfg.get("on_conflict", "fail") == "skip":
            message = f"Tag {uid} left with {holder[0]} #{holder[1]}"
        elif holder is not None and cfg.get("on_conflict", "fail") != "move":
            raise StepError(f"The tag {uid} already belongs to {holder[0]} #{holder[1]}.")
        else:
            if holder is not None:
                await run.store.unlink_tag(holder[0], holder[1], uid)
            await run.store.link_tag(entity, entity_id, uid)
            changed = True
            moved = f" (moved from {holder[0]} #{holder[1]})" if holder is not None else ""
            message = f"Tag {uid} {would}linked{moved}"
    await _reload(run)
    tags = await run.store.tags(entity, entity_id)
    _log(run, step, "ok" if changed else "skipped", message, depth, tags=tags, missing=sorted(missing) or None)
    return {"changed": changed, "tags": tags}


async def _dry(run: Run, step: dict[str, Any], depth: int) -> dict[str, Any]:
    await run.store.dry(_entity_id(run, "spool"))
    await _reload(run)
    _log(run, step, "ok", "Drying would be recorded" if run.simulate else "Drying recorded", depth)
    return {}


def _number(run: Run, value: Any, missing: set[str], label: str) -> float | None:  # noqa: ANN401
    result = _expr(run, value, missing)
    if result is None or (isinstance(result, str) and not result.strip()):
        return None
    number = expressions.to_number(result)
    if number is None:
        raise StepError(f"{label}: {_show(result)} is not a number.")
    return float(number)


def _text(run: Run, value: Any, missing: set[str], limit: int) -> str | None:  # noqa: ANN401
    text = expressions.to_text(_render(run, value, missing)).strip() if value is not None else ""
    return text[:limit] or None


async def _switch_to(run: Run, entity: str, entity_id: int) -> None:
    loaded = await run.store.load(entity, entity_id)
    if loaded is None:
        return
    from spoolman.workflows.variables import entity_context  # noqa: PLC0415

    run.entity_type, run.entity_id = entity, entity_id
    run.entity_vars = entity_context(**{entity: loaded})


async def _create(run: Run, step: dict[str, Any], depth: int) -> dict[str, Any]:
    entity = step["type"].split(".")[0]
    cfg = step["config"]
    missing: set[str] = set()
    if entity == "spool":
        filament_id = _number(run, cfg.get("filament_id"), missing, "Filament ID")
        if filament_id is None:
            raise StepError(f"No filament ID{' (missing: ' + ', '.join(sorted(missing)) + ')' if missing else ''}.")
        data: dict[str, Any] = {
            "filament_id": int(filament_id),
            "remaining_weight": _number(run, cfg.get("remaining_weight"), missing, "Remaining weight"),
            "location": _text(run, cfg.get("location"), missing, 64),
            "lot_nr": _text(run, cfg.get("lot_nr"), missing, 64),
            "comment": _text(run, cfg.get("comment"), missing, 1024),
        }
    elif entity == "filament":
        name = _text(run, cfg.get("name"), missing, 64)
        if name is None:
            raise StepError("The filament needs a name.")
        vendor_id = _number(run, cfg.get("vendor_id"), missing, "Vendor ID")
        density = _number(run, cfg.get("density"), missing, "Density")
        diameter = _number(run, cfg.get("diameter"), missing, "Diameter")
        if density is None or density <= 0 or diameter is None or diameter <= 0:
            raise StepError("The filament needs a density and a diameter above 0.")
        data = {
            "name": name,
            "vendor_id": int(vendor_id) if vendor_id is not None else None,
            "material": _text(run, cfg.get("material"), missing, 64),
            "density": density,
            "diameter": diameter,
            "weight": _number(run, cfg.get("weight"), missing, "Net weight"),
            "spool_weight": _number(run, cfg.get("spool_weight"), missing, "Empty spool weight"),
            "color_hex": (_text(run, cfg.get("color_hex"), missing, 7) or "").lstrip("#") or None,
            "price": _number(run, cfg.get("price"), missing, "Price"),
            "article_number": _text(run, cfg.get("article_number"), missing, 64),
            "comment": _text(run, cfg.get("comment"), missing, 1024),
        }
    else:
        name = _text(run, cfg.get("name"), missing, 64)
        if name is None:
            raise StepError("The vendor needs a name.")
        data = {
            "name": name,
            "empty_spool_weight": _number(run, cfg.get("empty_spool_weight"), missing, "Empty spool weight"),
            "comment": _text(run, cfg.get("comment"), missing, 1024),
        }
    data = {k: v for k, v in data.items() if v is not None}
    new_id = await run.store.create(entity, data)
    if cfg.get("switch"):
        await _switch_to(run, entity, new_id)
    _log(
        run,
        step,
        "ok",
        f"{entity.capitalize()} #{new_id} {'would be ' if run.simulate else ''}created",
        depth,
        id=new_id,
        missing=sorted(missing) or None,
    )
    return {"id": new_id}


async def _duplicate(run: Run, step: dict[str, Any], depth: int) -> dict[str, Any]:
    count = int(min(max(expressions.to_number(step["config"].get("count", 1)) or 1, 1), 50))
    spool_id = _entity_id(run, "spool")
    ids = [await run.store.duplicate_spool(spool_id) for _ in range(count)]
    if step["config"].get("switch"):
        await _switch_to(run, "spool", ids[-1])
    _log(
        run,
        step,
        "ok",
        f"{count} {'copy' if count == 1 else 'copies'} {'would be ' if run.simulate else ''}added: "
        + ", ".join(f"#{i}" for i in ids),
        depth,
        ids=ids,
    )
    return {"id": ids[-1], "ids": ids}


async def _delete(run: Run, step: dict[str, Any], depth: int) -> dict[str, Any]:
    entity = step["type"].split(".")[0]
    entity_id = _entity_id(run, entity)
    await run.store.delete(entity, entity_id)
    # Later steps find no such record any more; "This run has no spool to change" says why.
    run.entity_vars = {k: v for k, v in run.entity_vars.items() if k != entity}
    if run.entity_type == entity and run.entity_id == entity_id:
        run.entity_id = None
    _log(
        run,
        step,
        "ok",
        f"{entity.capitalize()} #{entity_id} {'would be ' if run.simulate else ''}deleted",
        depth,
        id=entity_id,
    )
    return {}


async def _load(run: Run, step: dict[str, Any], depth: int) -> dict[str, Any]:
    missing: set[str] = set()
    value = _expr(run, step["config"].get("value"), missing)
    spool_id: int | None = None
    if step["config"].get("by", "id") == "tag":
        if not expressions.is_empty(value):
            spool_id = await run.store.tag_spool(expressions.to_text(value))
    else:
        number = expressions.to_number(value)
        spool_id = int(number) if number is not None else None
    loaded = await run.store.load("spool", spool_id) if spool_id is not None else None
    if loaded is None:
        _log(run, step, "failed", f"No spool found for {_show(value)}", depth)
        raise StepError(f"No spool found for {_show(value)}.")
    from spoolman.workflows.variables import entity_context  # noqa: PLC0415

    run.entity_type, run.entity_id = "spool", spool_id
    run.entity_vars = entity_context(spool=loaded)
    _log(run, step, "ok", f"Working on spool {loaded.get('label')}", depth)
    return {"found": True, "id": spool_id}


async def _find(run: Run, step: dict[str, Any], depth: int) -> dict[str, Any]:
    from spoolman.workflows.definition import _normalize_condition  # noqa: PLC0415

    cfg = step["config"]
    limit = max(1, min(int(expressions.to_number(cfg.get("limit", 500)) or 500), catalog.MAX_LOOP * 10))
    found = await run.store.find_spools(
        _normalize_condition(cfg.get("filter")),
        include_archived=bool(cfg.get("include_archived")),
        limit=limit,
        now=run.now,
        zone=run.zone,
    )
    _log(run, step, "ok", f"{len(found)} spools found", depth, ids=[s["id"] for s in found[:50]])
    return {"spools": found, "count": len(found)}


async def _notify(run: Run, step: dict[str, Any], depth: int) -> dict[str, Any]:
    missing: set[str] = set()
    cfg = step["config"]
    title = expressions.to_text(_render(run, cfg.get("title"), missing))[:256]
    message = expressions.to_text(_render(run, cfg.get("message"), missing))[:4000]
    severity = cfg.get("severity", "info") if cfg.get("severity") in ("info", "warning", "error") else "info"
    channels = [c for c in cfg.get("channels") or [] if isinstance(c, int)]
    if run.simulate:
        _log(
            run,
            step,
            "simulated",
            f"Notification would be sent: {title}",
            depth,
            title=title,
            message=message,
            channels=channels,
            missing=sorted(missing) or None,
        )
        return {"title": title}
    if run.notifier is None:
        raise StepError("Notifications are not available here.")
    await run.notifier(title, message, severity, channels, run)
    _log(
        run,
        step,
        "ok",
        f"Notification sent: {title}",
        depth,
        title=title,
        message=message,
        channels=channels,
        missing=sorted(missing) or None,
    )
    return {"title": title}


def _pairs(run: Run, items: Any, missing: set[str]) -> list[tuple[str, str]]:  # noqa: ANN401
    pairs = []
    for item in items or []:
        if not isinstance(item, dict) or not str(item.get("key", "")).strip():
            continue
        pairs.append(
            (
                expressions.to_text(_render(run, item["key"], missing)),
                expressions.to_text(_render(run, item.get("value", ""), missing)),
            )
        )
    return pairs


def build_request(run: Run, step: dict[str, Any], missing: set[str]) -> wf_http.Request:  # noqa: C901, PLR0912
    """Fill in an HTTP step: URL, query, headers, credentials and body. Raises StepError."""
    cfg = step["config"]
    method = str(cfg.get("method", "POST")).upper()
    url = expressions.to_text(_render(run, cfg.get("url"), missing)).strip()
    try:
        url = outbound.validate_url(url)
    except outbound.OutboundURLError as exc:
        raise StepError(f"{exc} ({url[:200]})") from exc
    params = _pairs(run, cfg.get("query"), missing)
    headers = dict(_pairs(run, cfg.get("headers"), missing))
    secret_headers: set[str] = set()
    secrets: tuple[str, ...] = ()
    credential_id = cfg.get("credential_id")
    if credential_id is not None:
        row = run.credentials.get(credential_id)
        if row is None:
            raise StepError("The chosen credentials no longer exist.")
        host = (urlsplit(url).hostname or "").lower()
        try:
            extra_headers, extra_params, secrets = credentials.apply(row, host)
        except credentials.CredentialError as exc:
            raise StepError(str(exc)) from exc
        headers.update(extra_headers)
        params.extend(extra_params)
        secret_headers = {k.lower() for k in extra_headers}
    content_type = cfg.get("content_type", "application/json")
    content: bytes | None = None
    if method != "GET" and content_type != "none":
        if content_type == "application/json":
            body = cfg.get("body")
            if isinstance(body, str):
                if body.strip():
                    try:
                        body = json.loads(body)
                    except ValueError as exc:
                        raise StepError(f"The body is not valid JSON: {exc}") from exc
                else:
                    body = None
            if body is not None:
                content = json.dumps(
                    expressions.render_structure(body, run.scope(), missing=missing), ensure_ascii=False
                ).encode()
        elif content_type == "application/x-www-form-urlencoded":
            content = urlencode(_pairs(run, cfg.get("form"), missing)).encode()
        else:
            content = expressions.to_text(_render(run, cfg.get("text") or "", missing)).encode()
        if content is not None:
            headers.setdefault(
                "Content-Type",
                content_type + ("; charset=utf-8" if content_type != "application/x-www-form-urlencoded" else ""),
            )
    if cfg.get("idempotency_key"):
        headers.setdefault(
            "Idempotency-Key",
            f"filoq-{run.execution_id or 'sim'}-{step['id']}-{uuid.uuid5(uuid.NAMESPACE_URL, url).hex[:8]}",
        )
    timeout = float(min(max(expressions.to_number(cfg.get("timeout", 10)) or 10, 1), 60))
    return wf_http.Request(
        method=method,
        url=url,
        headers=headers,
        params=params,
        content=content,
        timeout=timeout,
        follow_redirects=bool(cfg.get("follow_redirects")),
        secret_headers=frozenset(secret_headers),
        secrets=secrets,
    )


def _preview(request: wf_http.Request) -> dict[str, Any]:
    body = request.content.decode("utf-8", errors="replace") if request.content else None
    if body is not None:
        for secret in request.secrets:
            if secret and len(secret) >= 4:  # noqa: PLR2004
                body = body.replace(secret, "***")
    query = [(k, "***" if v in request.secrets else v) for k, v in request.params]
    return {
        "method": request.method,
        "url": request.url,
        "query": query,
        "headers": wf_http.masked_headers(request),
        "body": body,
    }


async def _http(run: Run, step: dict[str, Any], depth: int) -> dict[str, Any]:  # noqa: C901
    cfg = step["config"]
    missing: set[str] = set()
    request = build_request(run, step, missing)
    preview = _preview(request)
    if run.simulate:
        sample = run.sample_responses.get(step["id"]) or cfg.get("sample_response") or {"status": 200, "body": None}
        status = int(expressions.to_number(sample.get("status", 200)) or 200)
        body = sample.get("body")
        if isinstance(body, str):
            with contextlib.suppress(ValueError):
                body = json.loads(body)
        ok = wf_http.status_ok(status, cfg.get("expected_status"))
        _log(
            run,
            step,
            "simulated",
            f"{request.method} {request.url} prepared; simulated answer {status}",
            depth,
            request=preview,
            answer={"status": status, "body": body},
            missing=sorted(missing) or None,
        )
        if not ok:
            raise StepError(f"Status {status} is not one of {cfg.get('expected_status') or '2xx'}.")
        return {"ok": ok, "status": status, "body": body, "headers": {}, "duration_ms": 0}
    retries = int(min(max(expressions.to_number(cfg.get("retries", 0)) or 0, 0), 5))
    if request.method not in wf_http.IDEMPOTENT and not cfg.get("retry_unsafe"):
        retries = 0
    delay = float(min(max(expressions.to_number(cfg.get("retry_delay", 5)) or 5, 1), 60))
    attempt = 0
    last_error = ""
    while True:
        attempt += 1
        try:
            response = await wf_http.send(request)
        except (wf_http.RequestError, outbound.OutboundURLError) as exc:
            last_error = outbound.redact(str(exc), request.secrets)
            response = None
        if response is not None:
            ok = wf_http.status_ok(response.status, cfg.get("expected_status"))
            if ok or attempt > retries or response.status < 500:  # noqa: PLR2004
                answer = {
                    "status": response.status,
                    "headers": response.headers,
                    "body": _clip_body(response, request.secrets),
                    "duration_ms": response.duration_ms,
                    "truncated": response.truncated,
                }
                outputs = {
                    "ok": ok,
                    "status": response.status,
                    "body": response.body,
                    "headers": response.headers,
                    "duration_ms": response.duration_ms,
                }
                if not ok:
                    run.steps[step["id"]] = outputs
                    _log(
                        run,
                        step,
                        "failed",
                        f"{request.method} {request.url}: status {response.status}",
                        depth,
                        request=preview,
                        answer=answer,
                        attempts=attempt,
                    )
                    raise StepError(f"Status {response.status} is not one of {cfg.get('expected_status') or '2xx'}.")
                _log(
                    run,
                    step,
                    "ok",
                    f"{request.method} {request.url}: {response.status} in {response.duration_ms} ms",
                    depth,
                    request=preview,
                    answer=answer,
                    attempts=attempt,
                    missing=sorted(missing) or None,
                )
                return outputs
            last_error = f"status {response.status}"
        if attempt > retries or time.monotonic() + delay > run.deadline:
            _log(
                run,
                step,
                "failed",
                f"{request.method} {request.url}: {last_error}",
                depth,
                request=preview,
                attempts=attempt,
            )
            raise StepError(last_error)
        import asyncio  # noqa: PLC0415

        await asyncio.sleep(delay * (2 ** (attempt - 1)))


def _clip_body(response: wf_http.Response, secrets: tuple[str, ...]) -> str:
    text = response.text[: wf_http.LOGGED_BODY]
    for secret in secrets:
        if secret and len(secret) >= 4:  # noqa: PLR2004
            text = text.replace(secret, "***")
    return text + ("…" if len(response.text) > wf_http.LOGGED_BODY else "")


_TYPES: Final = {"text", "number", "boolean", "datetime", "list", "object", "auto"}


async def _set_variable(run: Run, step: dict[str, Any], depth: int) -> dict[str, Any]:  # noqa: C901
    cfg = step["config"]
    missing: set[str] = set()
    value = _expr(run, cfg.get("value"), missing)
    kind = cfg.get("type", "auto") if cfg.get("type") in _TYPES else "auto"
    if kind == "text":
        value = expressions.to_text(value)
    elif kind == "number" and value is not None:
        number = expressions.to_number(value)
        if number is None:
            raise StepError(f"{_show(value)} is not a number.")
        value = number
    elif kind == "boolean":
        value = expressions.truthy(value)
    elif kind == "datetime" and value is not None:
        moment = expressions.parse_datetime(value)
        if moment is None:
            raise StepError(f"{_show(value)} is not a date.")
        value = moment
    elif kind == "list" and value is not None and not isinstance(value, list):
        value = [value]
    elif kind == "object" and value is not None and not isinstance(value, dict):
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError as exc:
                raise StepError("The value is not a JSON object.") from exc
        if not isinstance(value, dict):
            raise StepError("The value is not a JSON object.")
    run.variables[str(cfg.get("name"))] = value
    _log(
        run,
        step,
        "ok",
        f"variables.{cfg.get('name')} = {_show(value)}",
        depth,
        value=value,
        missing=sorted(missing) or None,
    )
    return {"value": value}


async def _workflow_run(run: Run, step: dict[str, Any], depth: int) -> dict[str, Any]:
    target = step["config"].get("workflow_id")
    if run.runner is None:
        raise StepError("Running other workflows is not available here.")
    status = await run.runner(target, run, step, depth)
    _log(run, step, "ok" if status in (SUCCESS, PARTIAL, SKIPPED) else "failed", f"Workflow #{target}: {status}", depth)
    if status == FAILED:
        raise StepError(f"The workflow #{target} failed.")
    return {"status": status}


async def _stop(run: Run, step: dict[str, Any], depth: int) -> dict[str, Any]:
    missing: set[str] = set()
    message = expressions.to_text(_render(run, step["config"].get("message") or "", missing))
    success = step["config"].get("result", "success") != "error"
    _log(run, step, "ok" if success else "failed", message or ("Ended" if success else "Ended with an error"), depth)
    raise _Stop(success=success, message=message)


async def _log_step(run: Run, step: dict[str, Any], depth: int) -> dict[str, Any]:
    missing: set[str] = set()
    message = expressions.to_text(_render(run, step["config"].get("message") or "", missing))
    _log(run, step, "info", message, depth, missing=sorted(missing) or None)
    return {"message": message}


_ACTIONS: Final = {
    "spool.set_field": _set_field,
    "filament.set_field": _set_field,
    "vendor.set_field": _set_field,
    "spool.set_location": _set_location,
    "spool.note": _note,
    "spool.weight": _weight,
    "spool.archive": _archive,
    "spool.load": _load,
    "spool.tag": _tag,
    "filament.tag": _tag,
    "spool.dry": _dry,
    "spool.create": _create,
    "filament.create": _create,
    "vendor.create": _create,
    "spool.duplicate": _duplicate,
    "spool.delete": _delete,
    "filament.delete": _delete,
    "vendor.delete": _delete,
    "spool.find": _find,
    "notify": _notify,
    "http.request": _http,
    "logic.set_variable": _set_variable,
    "workflow.run": _workflow_run,
    "workflow.stop": _stop,
    "log": _log_step,
}


# Walking the steps.


async def _container(run: Run, step: dict[str, Any], depth: int) -> dict[str, Any]:
    kind, cfg = step["type"], step["config"]
    if kind == "logic.if":
        from spoolman.workflows.definition import _normalize_condition  # noqa: PLC0415

        result = conditions.evaluate(
            _normalize_condition(cfg.get("condition")), run.scope(), now=run.now, zone=run.zone
        )
        branch = "then" if result.ok else "else"
        _log(run, step, "ok", f"{'Yes' if result.ok else 'No'}: {result.explanation}", depth, branch=branch)
        await _steps(run, step.get(branch) or [], depth + 1)
        return {"result": result.ok}
    missing: set[str] = set()
    limit = catalog.MAX_LOOP if kind == "logic.for_each" else 100
    if kind == "logic.for_each":
        items = _expr(run, cfg.get("list"), missing)
        if items is None:
            items = []
        if not isinstance(items, list):
            raise StepError("“For each” needs a list.")
        maximum = int(min(expressions.to_number(cfg.get("max", limit)) or limit, limit))
        if len(items) > maximum:
            _log(run, step, "info", f"{len(items)} items, only the first {maximum} are processed", depth)
            items = items[:maximum]
    else:
        times = expressions.to_number(_expr(run, cfg.get("times"), missing))
        if times is None or times < 0:
            raise StepError("Enter how many times to repeat.")
        items = list(range(int(min(times, limit))))
    _log(run, step, "ok", f"{len(items)} {'items' if kind == 'logic.for_each' else 'repetitions'}", depth)
    saved = (run.item, run.index, run.entity_type, run.entity_id, run.entity_vars)
    try:
        for index, item in enumerate(items):
            run.index = index
            if kind == "logic.for_each":
                run.item = item
                if (
                    cfg.get("as_spool", True)
                    and isinstance(item, dict)
                    and item.get("id") is not None
                    and "remaining_weight" in item
                ):
                    from spoolman.workflows.variables import entity_context  # noqa: PLC0415

                    run.entity_type, run.entity_id = "spool", int(item["id"])
                    run.entity_vars = entity_context(spool=item)
            await _steps(run, step.get("steps") or [], depth + 1)
    finally:
        run.item, run.index, run.entity_type, run.entity_id, run.entity_vars = saved
        await _reload(run)
    return {"count": len(items)}


async def _step(run: Run, step: dict[str, Any], depth: int) -> None:  # noqa: C901, PLR0912
    run.executed += 1
    if run.executed > MAX_EXECUTED_STEPS:
        raise _Stop(success=False, message=f"More than {MAX_EXECUTED_STEPS} steps were run; stopped.")
    if time.monotonic() > run.deadline:
        raise _Stop(success=False, message="The workflow took longer than its maximum duration; stopped.")
    if not step.get("enabled", True):
        _log(run, step, "skipped", "Step is switched off", depth)
        return
    if step.get("condition"):
        try:
            result = conditions.evaluate(step["condition"], run.scope(), now=run.now, zone=run.zone)
        except expressions.ExpressionError as exc:
            result = conditions.Result(ok=False, explanation=f"condition cannot be evaluated: {exc}", missing=set())
        if not result.ok:
            _log(run, step, "skipped", f"Condition not met: {result.explanation}", depth)
            return
    kind = step["type"]
    started = time.monotonic()
    try:
        if kind in ("logic.if", "logic.for_each", "logic.repeat"):
            outputs = await _container(run, step, depth)
        elif kind == "logic.delay":
            duration = _duration(step["config"].get("duration"))
            if run.simulate:
                _log(run, step, "simulated", f"Would wait {_describe(duration)} and then continue", depth)
                outputs = {}
            else:
                raise _Wait(run.now + duration, -1, "")  # noqa: TRY301
        else:
            impl = _ACTIONS.get(kind)
            if impl is None:
                raise StepError(f"Unknown action {kind!r}.")  # noqa: TRY301
            outputs = await impl(run, step, depth)
        run.steps[step["id"]] = outputs
    except (_Stop, _Wait):
        raise
    except (StepError, expressions.ExpressionError) as exc:
        await _failed(run, step, depth, str(exc), started)
    except Exception as exc:
        logger.exception("Workflow step %s failed.", step.get("id"))
        await _failed(run, step, depth, f"Unexpected error: {type(exc).__name__}: {exc}", started)


async def _failed(run: Run, step: dict[str, Any], depth: int, message: str, started: float) -> None:  # noqa: ARG001
    run.failures += 1
    if not run.log or run.log[-1].get("id") != step.get("id") or run.log[-1].get("status") != "failed":
        _log(run, step, "failed", message, depth)
    mode = step.get("on_error", "stop")
    run.steps.setdefault(step["id"], {"ok": False, "error": message})
    if mode == "continue":
        return
    if mode == "else":
        _log(run, step, "info", "Running the alternative steps", depth)
        await _steps(run, step.get("error_steps") or [], depth + 1)
        return
    raise _Stop(success=False, message=message)


def _describe(duration: timedelta) -> str:
    seconds = int(duration.total_seconds())
    if seconds % 86400 == 0:
        return f"{seconds // 86400} days"
    if seconds % 3600 == 0:
        return f"{seconds // 3600} hours"
    return f"{seconds // 60} minutes"


async def _steps(run: Run, steps: list[dict[str, Any]], depth: int) -> None:
    for step in steps:
        await _step(run, step, depth)


@dataclass
class Outcome:
    """How a run ended."""

    status: str
    message: str | None
    resume_at: datetime | None = None
    state: dict[str, Any] | None = None


async def run(run_: Run, *, branch: str | None = None, start: int = 0) -> Outcome:  # noqa: PLR0911
    """Run a workflow from the beginning, or continue a waiting run at ``start`` of ``branch``."""
    definition = run_.workflow["definition"]
    max_seconds = float(definition["options"].get("max_duration_seconds") or 300)
    run_.deadline = time.monotonic() + max(5.0, min(max_seconds, 3600.0))
    with expressions.Environment(now=run_.now, zone=run_.zone):
        try:
            if branch is None:
                cond = definition.get("conditions")
                try:
                    result = conditions.evaluate(cond, run_.scope(), now=run_.now, zone=run_.zone)
                except expressions.ExpressionError as exc:
                    _log(run_, None, "failed", f"The conditions cannot be evaluated: {exc}", 0)
                    return Outcome(FAILED, f"The conditions cannot be evaluated: {exc}")
                if cond is not None:
                    _log(
                        run_,
                        {"id": "conditions", "type": "conditions"},
                        "ok" if result.ok else "skipped",
                        f"Conditions {'met' if result.ok else 'not met'}: {result.explanation}",
                        0,
                    )
                branch = "actions" if result.ok else "else_actions"
                if branch == "else_actions" and not definition.get("else_actions"):
                    return Outcome(SKIPPED, f"Conditions not met: {result.explanation}"[:500])
            steps = definition.get(branch) or []
            for index in range(start, len(steps)):
                try:
                    await _step(run_, steps[index], 1)
                except _Wait as wait:  # noqa: PERF203
                    _log(
                        run_,
                        steps[index],
                        "waiting",
                        f"Continues at {wait.resume_at.astimezone(run_.zone).strftime('%Y-%m-%d %H:%M')}",
                        1,
                    )
                    return Outcome(
                        SCHEDULED,
                        None,
                        resume_at=wait.resume_at,
                        state={
                            "branch": branch,
                            "next": index + 1,
                            "variables": expressions.jsonable(run_.variables),
                            "steps": _steps_state(run_.steps),
                        },
                    )
        except _Stop as stop:
            if stop.success:
                return Outcome(PARTIAL if run_.failures else SUCCESS, stop.message or None)
            return Outcome(FAILED, stop.message)
    if run_.failures:
        return Outcome(PARTIAL, f"{run_.failures} step(s) failed")
    return Outcome(SUCCESS, None)


def _steps_state(steps: dict[str, Any]) -> dict[str, Any]:
    """Step results kept for a waiting run: lists of spools are not, they would be stale."""
    kept: dict[str, Any] = {}
    for key, value in steps.items():
        if isinstance(value, dict):
            kept[key] = {k: v for k, v in expressions.jsonable(value).items() if k != "spools"}
    return kept
