"""Capturing what happens, for the workflow dispatcher: the transactional outbox.

Every change a workflow could react to is turned into a :class:`~spoolman.database.models.WorkflowEvent`
row in the same transaction as the change itself. That makes the events exactly as durable as
the data: a committed change always has its event, a rolled-back one never does, and a server
that stops right after a commit finds the event still pending when it starts again.

Nothing in the routes or the database functions has to know about this. SQLAlchemy session
hooks watch what is written:

* Spools: the spool history (``SpoolEvent`` rows, see spoolman.database.spool_event) already
  describes every change in domain terms -- tag linked, archived, consumption, a field changed
  from one value to another -- and is written by every path that changes a spool. The hooks
  collect the history rows of a transaction and turn them into one event per spool, so a save
  that changes five fields runs a workflow once, not five times.
* Filaments and vendors have no history; their column changes are read from SQLAlchemy's
  attribute history before the flush, and their extra fields from the field rows written.

Events are collected per session from ``before_flush`` and written in ``before_commit``, after a
final flush, so changes split over several flushes of one transaction still make one event.

A change made by a workflow carries the chain it belongs to (see :func:`chain_scope`), which the
dispatcher uses to stop loops.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Final

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session
from sqlalchemy.orm.util import identity_key

from spoolman import context
from spoolman.database import models

logger = logging.getLogger(__name__)

PENDING: Final = "pending"
DONE: Final = "done"

SPOOL_CHANGED: Final = "spool.changed"
FILAMENT_CHANGED: Final = "filament.changed"
VENDOR_CHANGED: Final = "vendor.changed"
TAG_SCANNED: Final = "tag.scanned"
TAG_WRITTEN: Final = "tag.written"
WEBHOOK_RECEIVED: Final = "webhook.received"

CHAIN_KEY: Final = "workflow_chain"
_BUCKET: Final = "workflow_capture"
_SKIP: Final = "workflow_capture_off"

# Filament and vendor columns whose changes are events. Timestamps and ids are not.
_FILAMENT_COLUMNS: Final = (
    "name",
    "vendor_id",
    "material",
    "price",
    "density",
    "diameter",
    "weight",
    "spool_weight",
    "article_number",
    "comment",
    "settings_extruder_temp",
    "settings_bed_temp",
    "color_hex",
    "multi_color_hexes",
    "multi_color_direction",
    "external_id",
)
_VENDOR_COLUMNS: Final = ("name", "empty_spool_weight", "comment", "external_id")

# Whether to capture at all. None means "not known yet": capture, which is always correct;
# the dispatcher sets it once it knows whether any enabled workflow listens to events.
_active: bool | None = None
_wake = False


def set_active(*, active: bool) -> None:
    """Switch capturing on or off, depending on whether any enabled workflow needs events."""
    global _active  # noqa: PLW0603
    _active = active


def is_active() -> bool:
    """Whether changes are being captured."""
    return _active is not False


def take_wake() -> bool:
    """Return whether events were committed since the last call, and clear the flag."""
    global _wake
    woke, _wake = _wake, False
    return woke


def _bucket(session: Session) -> dict[str, Any]:
    bucket = session.info.get(_BUCKET)
    if bucket is None:
        bucket = {"spool_events": [], "merges": [], "deleted_spools": {}, "entities": {}, "tags": {}}
        session.info[_BUCKET] = bucket
    return bucket


def _decode(value: str | None) -> Any:  # noqa: ANN401
    if value is None:
        return None
    try:
        return json.loads(value)
    except ValueError:
        return value


def _plain(value: Any) -> Any:  # noqa: ANN401
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _entity(bucket: dict[str, Any], kind: str, obj: object) -> dict[str, Any]:
    """Return the collected changes of one filament or vendor, keyed by the object itself."""
    key = (kind, id(obj))
    entry = bucket["entities"].get(key)
    if entry is None:
        entry = {
            "kind": kind,
            "obj": obj,
            "id": getattr(obj, "id", None),
            "created": False,
            "deleted": False,
            "changes": {},
            "extra": {},
            "snapshot": None,
        }
        bucket["entities"][key] = entry
    return entry


def _history(obj: object, attr: str) -> tuple[bool, Any, Any]:
    """Whether a column changed in this flush, with the value before and after."""
    hist = inspect(obj).attrs[attr].history
    if not hist.has_changes():
        return False, None, None
    old = hist.deleted[0] if hist.deleted else None
    new = hist.added[0] if hist.added else None
    return old != new, old, new


def _snapshot(obj: object, columns: tuple[str, ...]) -> dict[str, Any]:
    """Return the loaded column values of an object, without loading anything."""
    state = inspect(obj)
    values = {"id": getattr(obj, "id", None)}
    for name in columns:
        if name in state.dict:
            values[name] = _plain(state.dict[name])
    return values


def _note_field(bucket: dict[str, Any], kind: str, field: object, *, deleted: bool, created: bool) -> None:
    parent_attr = "filament" if kind == "filament" else "vendor"
    parent = inspect(field).dict.get(parent_attr)
    parent_id = getattr(field, f"{parent_attr}_id", None)
    if parent is None and parent_id is None:
        return
    entry = _entity(bucket, kind, parent) if parent is not None else _entity_by_id(bucket, kind, parent_id)
    key = getattr(field, "key", None)
    if key is None:
        return
    slot = entry["extra"].setdefault(key, {"old": None, "new": None, "old_seen": False})
    if deleted:
        if not slot["old_seen"]:
            slot["old"], slot["old_seen"] = getattr(field, "value", None), True
    elif created:
        slot["new"] = getattr(field, "value", None)
    else:
        changed, old, new = _history(field, "value")
        if changed:
            if not slot["old_seen"]:
                slot["old"], slot["old_seen"] = old, True
            slot["new"] = new


def _entity_by_id(bucket: dict[str, Any], kind: str, entity_id: int) -> dict[str, Any]:
    for entry in bucket["entities"].values():
        if entry["kind"] == kind and entry["id"] == entity_id:
            return entry
    key = (kind, f"id:{entity_id}")
    entry = {
        "kind": kind,
        "obj": None,
        "id": entity_id,
        "created": False,
        "deleted": False,
        "changes": {},
        "extra": {},
        "snapshot": None,
    }
    bucket["entities"][key] = entry
    return entry


def _before_flush(session: Session, _flush_context: object, _instances: object) -> None:  # noqa: C901, PLR0912
    if not is_active() or session.info.get(_SKIP):
        return
    try:
        bucket = _bucket(session)
        for obj in session.new:
            if isinstance(obj, models.SpoolEvent):
                bucket["spool_events"].append(obj)
                if obj.event_type in ("tag_linked", "tag_unlinked") and obj.spool_id is not None:
                    _note_tags(session, bucket, obj.spool_id)
            elif isinstance(obj, models.Filament):
                _entity(bucket, "filament", obj)["created"] = True
            elif isinstance(obj, models.Vendor):
                _entity(bucket, "vendor", obj)["created"] = True
            elif isinstance(obj, models.FilamentField):
                _note_field(bucket, "filament", obj, deleted=False, created=True)
            elif isinstance(obj, models.VendorField):
                _note_field(bucket, "vendor", obj, deleted=False, created=True)
        for obj in session.dirty:
            if isinstance(obj, models.SpoolEvent):
                # A consumption report merged into an earlier history row (Moonraker reports
                # every few seconds): no new row, but the weight changed again.
                changed, old, new = _history(obj, "remaining_weight")
                if changed:
                    bucket["merges"].append({"obj": obj, "old": old, "new": new})
            elif isinstance(obj, (models.Filament, models.Vendor)):
                kind = "filament" if isinstance(obj, models.Filament) else "vendor"
                columns = _FILAMENT_COLUMNS if kind == "filament" else _VENDOR_COLUMNS
                entry = _entity(bucket, kind, obj)
                for name in columns:
                    changed, old, new = _history(obj, name)
                    if changed:
                        slot = entry["changes"].get(name)
                        entry["changes"][name] = [slot[0] if slot else _plain(old), _plain(new)]
            elif isinstance(obj, models.FilamentField):
                _note_field(bucket, "filament", obj, deleted=False, created=False)
            elif isinstance(obj, models.VendorField):
                _note_field(bucket, "vendor", obj, deleted=False, created=False)
        for obj in session.deleted:
            if isinstance(obj, models.Spool):
                bucket["deleted_spools"][obj.id] = _spool_snapshot(obj)
            elif isinstance(obj, models.Filament):
                entry = _entity(bucket, "filament", obj)
                entry["deleted"], entry["snapshot"] = True, _snapshot(obj, _FILAMENT_COLUMNS)
            elif isinstance(obj, models.Vendor):
                entry = _entity(bucket, "vendor", obj)
                entry["deleted"], entry["snapshot"] = True, _snapshot(obj, _VENDOR_COLUMNS)
            elif isinstance(obj, models.FilamentField):
                _note_field(bucket, "filament", obj, deleted=True, created=False)
            elif isinstance(obj, models.VendorField):
                _note_field(bucket, "vendor", obj, deleted=True, created=False)
    except Exception:
        # Capturing must never break the change itself.
        logger.exception("Failed to capture a change for the workflows.")


def _note_tags(session: Session, bucket: dict[str, Any], spool_id: int) -> None:
    """Return the spool's tags as the change leaves them, so "first tag" does not depend on later links."""
    spool = session.identity_map.get(identity_key(models.Spool, spool_id))
    tags = inspect(spool).dict.get("tags") if spool is not None else None
    if isinstance(tags, list):
        bucket["tags"][spool_id] = [t.uid for t in tags if t.uid]


def _spool_snapshot(spool: models.Spool) -> dict[str, Any]:
    """Return what is still known of a spool that is being deleted, without loading anything."""
    state = inspect(spool)
    values = {
        k: _plain(v)
        for k, v in state.dict.items()
        if not k.startswith("_") and not isinstance(v, (list, dict)) and k not in ("filament",)
    }
    extra = state.dict.get("extra")
    if isinstance(extra, list):
        values["extra"] = {f.key: _decode(f.value) for f in extra}
    tags = state.dict.get("tags")
    if isinstance(tags, list):
        values["tags"] = [t.uid for t in tags]
    filament = state.dict.get("filament")
    if filament is not None:
        values["filament"] = _snapshot(filament, _FILAMENT_COLUMNS)
    return values


def _chain() -> str | None:
    return context.current().extra.get(CHAIN_KEY)


def _source() -> str:
    return context.current().effective_source()


def _now() -> datetime:
    return datetime.utcnow().replace(microsecond=0)


def _change_of(event_row: models.SpoolEvent) -> dict[str, Any]:
    return {
        "type": event_row.event_type,
        "category": event_row.category,
        "field": event_row.field,
        "old": _decode(event_row.old_value),
        "new": _decode(event_row.new_value),
        "weight_delta": event_row.weight_delta,
        "consumed": event_row.consumed,
        "remaining": event_row.remaining_weight,
        "history_id": event_row.id,
        "source": event_row.source,
    }


def build_events(bucket: dict[str, Any]) -> list[models.WorkflowEvent]:  # noqa: C901
    """Turn what a transaction wrote into outbox rows: one per spool, filament and vendor."""
    now, source, chain = _now(), _source(), _chain()
    spools: dict[int | str, dict[str, Any]] = {}
    for row in bucket["spool_events"]:
        spool_id = row.spool_id if row.spool_id is not None else getattr(row, "deleted_spool_id", None)
        key: int | str = spool_id if spool_id is not None else f"label:{row.spool_label}"
        entry = spools.setdefault(key, {"spool_id": spool_id, "changes": [], "source": row.source})
        entry["changes"].append(_change_of(row))
    for merge in bucket["merges"]:
        row = merge["obj"]
        if row.spool_id is None:
            continue
        entry = spools.setdefault(row.spool_id, {"spool_id": row.spool_id, "changes": [], "source": row.source})
        if any(c["history_id"] == row.id for c in entry["changes"]):
            continue
        old, new = merge["old"], merge["new"]
        delta = (new - old) if isinstance(old, (int, float)) and isinstance(new, (int, float)) else None
        entry["changes"].append(
            {
                "type": "consumed",
                "category": "consumption",
                "field": "remaining_weight",
                "old": old,
                "new": new,
                "weight_delta": delta,
                "consumed": -delta if delta is not None else None,
                "remaining": new,
                "history_id": row.id,
                "source": row.source,
                "merged": True,
            },
        )
    rows: list[models.WorkflowEvent] = []
    for entry in spools.values():
        spool_id = entry["spool_id"]
        data: dict[str, Any] = {"changes": entry["changes"]}
        if isinstance(spool_id, int) and spool_id in bucket["deleted_spools"]:
            data["deleted_snapshot"] = bucket["deleted_spools"][spool_id]
        if isinstance(spool_id, int) and spool_id in bucket["tags"]:
            data["tags"] = bucket["tags"][spool_id]
        rows.append(
            models.WorkflowEvent(
                created=now,
                kind=SPOOL_CHANGED,
                entity_type="spool",
                entity_id=spool_id if isinstance(spool_id, int) else None,
                data=json.dumps(data, default=str),
                source=entry["source"] or source,
                chain=chain,
                status=PENDING,
            ),
        )
    for entry in bucket["entities"].values():
        obj = entry["obj"]
        entity_id = getattr(obj, "id", None) if obj is not None else entry["id"]
        if entity_id is None:
            continue
        extra = {
            key: [_decode(slot["old"]), _decode(slot["new"])]
            for key, slot in entry["extra"].items()
            if slot["old"] != slot["new"]
        }
        if not (entry["created"] or entry["deleted"] or entry["changes"] or extra):
            continue
        if entry["created"] and entry["deleted"]:
            continue
        data = {"created": entry["created"], "deleted": entry["deleted"], "changes": entry["changes"], "extra": extra}
        if entry["deleted"]:
            data["deleted_snapshot"] = entry["snapshot"]
        rows.append(
            models.WorkflowEvent(
                created=now,
                kind=FILAMENT_CHANGED if entry["kind"] == "filament" else VENDOR_CHANGED,
                entity_type=entry["kind"],
                entity_id=entity_id,
                data=json.dumps(data, default=str),
                source=source,
                chain=chain,
                status=PENDING,
            ),
        )
    return rows


def _before_commit(session: Session) -> None:
    bucket = session.info.get(_BUCKET)
    if bucket is None or session.info.get(_SKIP):
        return
    try:
        # Flush what is still pending, so its changes are in the bucket too.
        session.flush()
        bucket = session.info.pop(_BUCKET, None)
        if bucket is None:
            return
        rows = build_events(bucket)
        if rows:
            session.add_all(rows)
            session.info["workflow_events_written"] = True
    except Exception:
        session.info.pop(_BUCKET, None)
        logger.exception("Failed to record workflow events.")


def _after_commit(session: Session) -> None:
    global _wake  # noqa: PLW0603
    if session.info.pop("workflow_events_written", False):
        _wake = True


def _after_rollback(session: Session) -> None:
    session.info.pop(_BUCKET, None)
    session.info.pop("workflow_events_written", None)


def install() -> None:
    """Register the session hooks. Idempotent."""
    if event.contains(Session, "before_flush", _before_flush):
        return
    event.listen(Session, "before_flush", _before_flush)
    event.listen(Session, "before_commit", _before_commit)
    event.listen(Session, "after_commit", _after_commit)
    event.listen(Session, "after_soft_rollback", lambda session, _tx: _after_rollback(session))


def emit(
    session: Any,  # noqa: ANN401
    kind: str,
    data: dict[str, Any],
    *,
    entity_type: str | None = None,
    entity_id: int | None = None,
) -> None:
    """Add an event that is not a data change (a tag scan, a webhook call). Does not commit."""
    session.add(
        models.WorkflowEvent(
            created=_now(),
            kind=kind,
            entity_type=entity_type,
            entity_id=entity_id,
            data=json.dumps(data, default=str),
            source=_source(),
            chain=_chain(),
            status=PENDING,
        ),
    )
    sync = getattr(session, "sync_session", session)
    sync.info["workflow_events_written"] = True


def chain_extra(workflow_id: int, chain: dict[str, Any] | None) -> str:
    """Return the chain a workflow's own changes carry: who caused them, and how deep it goes."""
    ids = list((chain or {}).get("workflows", []))
    ids.append(workflow_id)
    return json.dumps({"workflows": ids, "depth": len(ids), "origin": (chain or {}).get("origin")})


def parse_chain(raw: str | None) -> dict[str, Any] | None:
    """Read the chain of an event."""
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None
