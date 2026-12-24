"""Which triggers a captured event fires, and what the run learns about the event.

An event (spoolman.workflows.capture) says what changed on one spool, filament or vendor in one
transaction. :func:`describe` turns it into the ``event`` variables -- the changes as
field -> (old, new), the state before and after -- and :func:`matches` decides for one trigger
whether it fires. A workflow with several triggers that all fire for one event runs once.

Tag events, precisely:

* added: a tag was linked to the spool; ``event.first_tag`` says whether it had none before.
* removed: a tag was unlinked.
* replaced: a tag was added and, within :data:`REPLACE_WINDOW`, another one was removed from the
  same spool -- the "take the old sticker off, put a new one on" sequence, which clients do as
  two requests.
* moved: the tag added was linked to another spool within :data:`REPLACE_WINDOW`.
* An identical link (the tag is already this spool's) changes nothing and is no event, and a
  scan never links anything: scans are their own trigger.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Final

import sqlalchemy
from sqlalchemy.ext.asyncio import AsyncSession

from spoolman.database import models
from spoolman.workflows import capture, expressions, variables

REPLACE_WINDOW: Final = timedelta(minutes=5)
EMPTY: Final = 0.05

_WEIGHT_TYPES: Final = frozenset({"consumed", "measured", "weight_corrected", "refilled", "written_off"})
_SPOOL_FIELD_EVENTS: Final = {
    "field_changed",
    "extra_changed",
    "location_changed",
    "price_changed",
    "filament_changed",
    "dried",
}


@dataclass
class EventInfo:
    """An event as the engine sees it."""

    id: int | None
    kind: str
    created: datetime
    source: str | None
    entity_type: str | None
    entity_id: int | None
    data: dict[str, Any]
    chain: dict[str, Any] | None
    changes: dict[str, tuple[Any, Any]] = field(default_factory=dict)
    """field path -> (old, new): location, extra.opened_at, remaining_weight, archived, tags ..."""
    types: set[str] = field(default_factory=set)
    """The history event types the spool changes were made of."""
    entity: dict[str, Any] | None = None
    """The entity as it is now, as variables (None once deleted)."""
    before: dict[str, Any] | None = None
    tag_added: list[str] = field(default_factory=list)
    tag_removed: list[str] = field(default_factory=list)
    tag_replaced: bool = False
    tag_moved_from: int | None = None

    def variables(self, trigger_type: str) -> dict[str, Any]:
        """Return the ``event`` variables of a run."""
        first = next(iter(self.changes.items()), None)
        entity_key = self.entity_type or "spool"
        before_entity = (
            variables.entity_context(**{entity_key: self.before})
            if self.before is not None and self.entity_type
            else {}
        )
        after_entity = (
            variables.entity_context(**{entity_key: self.entity})
            if self.entity is not None and self.entity_type
            else {}
        )
        result = {
            "id": self.id,
            "type": trigger_type,
            "kind": self.kind,
            "timestamp": self.created.replace(tzinfo=timezone.utc),
            "source": self.source,
            "field": first[0] if first else None,
            "old_value": first[1][0] if first else None,
            "new_value": first[1][1] if first else None,
            "changes": {k: {"old": v[0], "new": v[1]} for k, v in self.changes.items()},
            "before": before_entity,
            "after": after_entity,
        }
        if self.tag_added or self.tag_removed:
            result.update(
                {
                    "uid": (self.tag_added or self.tag_removed)[0],
                    "added": self.tag_added,
                    "removed": self.tag_removed,
                    "first_tag": bool(self.tag_added) and not (self.before or {}).get("tags"),
                    "moved_from_spool_id": self.tag_moved_from,
                },
            )
        for key in ("uid", "reader", "reader_name", "format", "matched", "spool_id", "filament_id", "webhook"):
            if key in self.data and key not in result:
                result[key] = self.data[key]
        return result


def _id_of(ref: Any) -> Any:  # noqa: ANN401
    return ref.get("id") if isinstance(ref, dict) else ref


async def describe(db: AsyncSession, row: models.WorkflowEvent, types: dict[str, dict[str, str]]) -> EventInfo:  # noqa: C901, PLR0912, PLR0915
    """Read an outbox row: its changes, and the entity before and after."""
    data = json.loads(row.data or "{}")
    info = EventInfo(
        id=row.id,
        kind=row.kind,
        created=row.created,
        source=row.source,
        entity_type=row.entity_type,
        entity_id=row.entity_id,
        data=data,
        chain=capture.parse_chain(row.chain),
    )
    if row.kind == capture.SPOOL_CHANGED:
        weight_before: float | None = None
        weight_after: float | None = None
        for change in data.get("changes", []):
            kind = change.get("type")
            info.types.add(kind)
            fld = change.get("field")
            if kind in _WEIGHT_TYPES:
                if weight_before is None:
                    weight_before = change.get("old")
                weight_after = change.get("remaining")
            elif kind == "tag_linked":
                info.tag_added.append(change.get("new"))
            elif kind == "tag_unlinked":
                info.tag_removed.append(change.get("old"))
            elif kind in ("archived", "unarchived"):
                info.changes["archived"] = (kind == "unarchived", kind == "archived")
            elif kind == "filament_changed":
                info.changes["filament_id"] = (_id_of(change.get("old")), _id_of(change.get("new")))
            elif kind in _SPOOL_FIELD_EVENTS and fld:
                path = f"extra.{fld}" if kind in ("extra_changed", "dried") else fld
                old = info.changes.get(path, (change.get("old"), None))[0]
                info.changes[path] = (old, change.get("new"))
        if weight_before is not None or weight_after is not None:
            info.changes["remaining_weight"] = (weight_before, weight_after)
            info.types.add("weight")
        if row.entity_id is not None and "deleted" not in info.types:
            info.entity = await variables.load_spool(db, row.entity_id, types)
        elif data.get("deleted_snapshot"):
            info.entity = _deleted_spool(data["deleted_snapshot"])
        if info.entity is not None:
            # The tags as this change left them (recorded at the time), not as they are now.
            tags_now = list(data["tags"] if isinstance(data.get("tags"), list) else info.entity.get("tags") or [])
            tags_before = sorted((set(tags_now) - set(info.tag_added)) | set(info.tag_removed))
            if info.tag_added or info.tag_removed:
                info.changes["tags"] = (tags_before, tags_now)
            info.before = variables.apply_changes(info.entity, info.changes)
            if info.before is not None and "remaining_weight" in info.changes:
                before_weight = info.changes["remaining_weight"][0]
                initial = info.entity.get("initial_weight")
                info.before["remaining_percent"] = (
                    round(max(before_weight, 0) / initial * 100, 2) if before_weight is not None and initial else None
                )
        if info.tag_added and row.entity_id is not None:
            await _tag_history(db, info, row)
    elif row.kind in (capture.FILAMENT_CHANGED, capture.VENDOR_CHANGED):
        for name, (old, new) in (data.get("changes") or {}).items():
            info.changes[name] = (old, new)
        for key, (old, new) in (data.get("extra") or {}).items():
            info.changes[f"extra.{key}"] = (old, new)
        if data.get("created"):
            info.types.add("created")
        if data.get("deleted"):
            info.types.add("deleted")
            snapshot = data.get("deleted_snapshot") or {}
            info.entity = {**snapshot, "extra": {}}
        elif row.entity_id is not None:
            loader = variables.load_filament if row.kind == capture.FILAMENT_CHANGED else variables.load_vendor
            info.entity = await loader(db, row.entity_id, types)
        if info.entity is not None:
            info.before = variables.apply_changes(info.entity, info.changes)
    elif row.kind in (capture.TAG_SCANNED, capture.TAG_WRITTEN) and data.get("spool_id"):
        info.entity_type, info.entity_id = "spool", data["spool_id"]
        info.entity = await variables.load_spool(db, data["spool_id"], types)
    return info


def _deleted_spool(snapshot: dict[str, Any]) -> dict[str, Any]:
    spool = dict(snapshot)
    for name in ("first_used", "last_used", "registered"):
        if isinstance(spool.get(name), str):
            spool[name] = expressions.parse_datetime(spool[name])
    spool.setdefault("extra", {})
    spool.setdefault("tags", [])
    spool["tag"] = (spool["tags"] or [None])[0]
    filament = spool.pop("filament", None)
    if filament is not None:
        spool["filament"] = {**filament, "extra": {}, "vendor": None}
    return spool


async def _tag_history(db: AsyncSession, info: EventInfo, row: models.WorkflowEvent) -> None:
    """Tell a replaced or moved tag from a new one, by what happened in the last minutes."""
    since = row.created - REPLACE_WINDOW
    rows = (
        (
            await db.execute(
                sqlalchemy.select(models.SpoolEvent)
                .where(
                    models.SpoolEvent.event_type == "tag_unlinked",
                    models.SpoolEvent.date >= since,
                    models.SpoolEvent.date <= row.created + timedelta(seconds=1),
                )
                .order_by(models.SpoolEvent.id.desc())
                .limit(50),
            )
        )
        .scalars()
        .all()
    )
    for event in rows:
        uid = variables._decode(event.old_value)  # noqa: SLF001
        if event.spool_id == info.entity_id and uid not in info.tag_added:
            info.tag_replaced = True
        if uid in info.tag_added and event.spool_id is not None and event.spool_id != info.entity_id:
            info.tag_moved_from = event.spool_id
    if info.tag_removed:
        info.tag_replaced = True


def _matches_change(spec: dict[str, Any], old: Any, new: Any, variables_now: dict[str, Any]) -> bool:  # noqa: ANN401, PLR0911
    kind = spec.get("change", "any")
    if kind == "any":
        return not expressions.equals(old, new)
    if kind == "set":
        return not expressions.is_empty(new) and not expressions.equals(old, new)
    if kind == "first_set":
        return expressions.is_empty(old) and not expressions.is_empty(new)
    if kind == "cleared":
        return not expressions.is_empty(old) and expressions.is_empty(new)
    if kind == "to_value":
        target = expressions.render(str(spec.get("to", "")), variables_now)
        return expressions.equals(new, target) and not expressions.equals(old, new)
    if kind == "from_to":
        start = expressions.render(str(spec.get("from", "")), variables_now)
        target = expressions.render(str(spec.get("to", "")), variables_now)
        return expressions.equals(old, start) and expressions.equals(new, target)
    return False


def matches(trigger: dict[str, Any], info: EventInfo, context_vars: dict[str, Any]) -> bool:  # noqa: C901, PLR0911, PLR0912, PLR0915
    """Whether a trigger fires for an event."""
    kind, cfg = trigger.get("type"), trigger.get("config") or {}
    sources = cfg.get("sources") or []
    if sources and (info.source or "") not in sources:
        return False
    t = info.types
    if info.kind == capture.SPOOL_CHANGED:
        if kind == "spool.created":
            return "created" in t
        if kind == "spool.deleted":
            return "deleted" in t
        if "deleted" in t:
            return False
        if kind == "spool.updated":
            if "created" in t:
                return False
            if cfg.get("include_weight"):
                return bool(t - {"created"})
            # A note added to the history is not an edit of the spool.
            return bool(t - _WEIGHT_TYPES - {"weight", "created", "note"})
        if kind == "spool.archived":
            return "archived" in t
        if kind == "spool.unarchived":
            return "unarchived" in t
        if kind == "spool.first_used":
            old, new = info.changes.get("first_used", (None, None))
            return "first_used" in info.changes and old is None and new is not None
        if kind == "spool.used_up":
            if "written_off" in t:
                return True
            if "remaining_weight" not in info.changes:
                return False
            before, after = info.changes["remaining_weight"]
            return before is not None and after is not None and before >= EMPTY > after
        if kind == "spool.weight_changed":
            return "weight" in t
        if kind == "spool.consumed":
            return "consumed" in t
        if kind == "spool.location_changed":
            if "location" not in info.changes:
                return False
            old, new = info.changes["location"]
            if cfg.get("from") and not expressions.equals(old, expressions.render(str(cfg["from"]), context_vars)):
                return False
            return not (cfg.get("to") and not expressions.equals(new, expressions.render(str(cfg["to"]), context_vars)))
        if kind == "spool.note_changed":
            return "comment" in info.changes
        if kind == "spool.dried":
            return "dried" in t
        if kind == "spool.field_changed":
            path = cfg.get("field")
            if path == "remaining_weight":
                path_change = info.changes.get("remaining_weight")
            elif path == "tags":
                path_change = info.changes.get("tags")
            else:
                path_change = info.changes.get(path)
            return path_change is not None and _matches_change(cfg, path_change[0], path_change[1], context_vars)
        if kind == "spool.threshold":
            return _threshold(cfg, info, context_vars)
        if kind == "spool.tag_added":
            return bool(info.tag_added) and not (cfg.get("first_only") and (info.before or {}).get("tags"))
        if kind == "spool.tag_removed":
            return bool(info.tag_removed)
        if kind == "spool.tag_replaced":
            return bool(info.tag_added) and info.tag_replaced
        if kind == "spool.tag_moved":
            return bool(info.tag_added) and info.tag_moved_from is not None
        if kind == "spool.tag_changed":
            return bool(info.tag_added or info.tag_removed)
        return False
    if info.kind in (capture.FILAMENT_CHANGED, capture.VENDOR_CHANGED):
        entity = "filament" if info.kind == capture.FILAMENT_CHANGED else "vendor"
        if kind == f"{entity}.created":
            return "created" in t
        if kind == f"{entity}.deleted":
            return "deleted" in t
        if "created" in t or "deleted" in t:
            return False
        if kind == f"{entity}.updated":
            return bool(info.changes)
        if kind == f"{entity}.field_changed":
            change = info.changes.get(cfg.get("field"))
            return change is not None and _matches_change(cfg, change[0], change[1], context_vars)
        return False
    if info.kind == capture.TAG_SCANNED:
        if kind == "tag.scanned":
            readers = [r.strip() for r in str(cfg.get("readers") or "").split(",") if r.strip()]
            return bool(info.data.get("matched")) and (not readers or info.data.get("reader") in readers)
        if kind == "tag.unknown":
            return not info.data.get("matched")
        return False
    if info.kind == capture.TAG_WRITTEN:
        return kind == "tag.written"
    if info.kind == capture.WEBHOOK_RECEIVED:
        return kind == "webhook.received" and cfg.get("webhook_id") == info.data.get("webhook_id")
    return False


def _quantity(path: str, entity: dict[str, Any] | None) -> Any:  # noqa: ANN401
    if entity is None:
        return None
    if path.startswith("extra."):
        return (entity.get("extra") or {}).get(path[len("extra.") :])
    return entity.get(path)


def _threshold(cfg: dict[str, Any], info: EventInfo, context_vars: dict[str, Any]) -> bool:
    path = str(cfg.get("quantity") or "remaining_weight")
    relevant = (
        "remaining_weight" in info.changes
        if path in ("remaining_weight", "remaining_percent", "used_weight")
        else path in info.changes
    )
    if not relevant or info.entity is None or info.before is None:
        return False
    try:
        threshold = expressions.to_number(expressions.evaluate(str(cfg.get("threshold", "0")), context_vars))
    except expressions.ExpressionError:
        return False
    before = expressions.to_number(_quantity(path, info.before))
    after = expressions.to_number(_quantity(path, info.entity))
    if threshold is None or before is None or after is None:
        return False
    if cfg.get("direction", "below") == "above":
        return before <= threshold < after
    return before >= threshold > after
