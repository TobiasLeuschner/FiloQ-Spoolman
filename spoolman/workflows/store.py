"""Where workflow steps read and write: the database, or a copy for a simulation.

Both stores offer the same operations, so a simulation runs exactly the logic a real run does
and only the last step -- writing -- differs:

* :class:`RealStore` changes data through the same functions the API uses
  (spoolman.database.spool.update, .use_weight, .measure, ...), so the spool history, the
  weights, auto-archiving and the websocket updates all behave as if a person had made the
  change. The history names the workflow as the source. Every change is committed on its own: a
  failing later step does not undo an earlier one, and never undoes the change that started the
  run.
* :class:`SimStore` applies the changes to copies in memory, so later steps of the simulation
  see them, and touches nothing.

Overwrite protection ("only if empty") is checked by the store right before writing, on the
record as it is in the database at that moment.
"""

from __future__ import annotations

import contextlib
import copy
import json
import logging
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any, Final

import sqlalchemy
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from spoolman import context
from spoolman.database import models
from spoolman.workflows import capture, catalog, conditions, expressions, variables

logger = logging.getLogger(__name__)

SCAN_LIMIT: Final = 10_000


class StepError(Exception):
    """A step cannot do what it is configured to do."""


def _current(entity: dict[str, Any] | None, path: str) -> Any:  # noqa: ANN401
    if entity is None:
        return None
    if path.startswith("extra."):
        return (entity.get("extra") or {}).get(path[len("extra.") :])
    return entity.get(path)


def guard_allows(mode: str, current: Any, new: Any) -> tuple[bool, str]:  # noqa: ANN401
    """Whether the overwrite protection lets a value be written, and why not."""
    if mode == "if_empty" and not expressions.is_empty(current):
        return False, f"it already has a value ({expressions.to_text(current)[:60]})"
    if mode == "if_set" and expressions.is_empty(current):
        return False, "it has no value"
    if mode == "if_different" and expressions.equals(current, new):
        return False, "it already has this value"
    if mode != "if_different" and expressions.equals(current, new) and not (current is None and new is None):
        return False, "it already has this value"
    return True, ""


def coerce(entity: str, path: str, value: Any, extra_defs: dict[str, dict[str, dict[str, Any]]]) -> Any:  # noqa: ANN401, C901, PLR0911, PLR0912
    """Bring a value into the type of the field it is written to. Raises StepError."""
    if value is None:
        return None
    if path.startswith("extra."):
        key = path[len("extra.") :]
        definition = extra_defs.get(entity, {}).get(key)
        if definition is None:
            raise StepError(f"The field {key!r} no longer exists.")
        ftype = definition["field_type"]
    else:
        f = catalog.entity_field(entity, path)
        if f is None:
            raise StepError(f"Unknown field {path!r}.")
        ftype = {
            catalog.NUMBER: "float",
            catalog.INTEGER: "integer",
            catalog.DATETIME: "datetime",
            catalog.BOOLEAN: "boolean",
        }.get(f.type, "text")
    if ftype == "text":
        return expressions.to_text(value)
    if ftype in ("float", "integer"):
        number = expressions.to_number(value)
        if number is None:
            raise StepError(f"{expressions.to_text(value)!r} is not a number.")
        return round(number) if ftype == "integer" else float(number)
    if ftype == "datetime":
        moment = expressions.parse_datetime(value)
        if moment is None:
            raise StepError(f"{expressions.to_text(value)!r} is not a date.")
        return moment
    if ftype == "boolean":
        if isinstance(value, bool):
            return value
        text = expressions.to_text(value).strip().lower()
        if text in ("true", "1", "yes", "ja", "on"):
            return True
        if text in ("false", "0", "no", "nein", "off"):
            return False
        raise StepError(f"{expressions.to_text(value)!r} is not true or false.")
    if ftype == "choice":
        definition = extra_defs.get(entity, {}).get(path[len("extra.") :], {})
        choices = definition.get("choices") or []
        if definition.get("multi_choice"):
            items = (
                value
                if isinstance(value, list)
                else [s.strip() for s in expressions.to_text(value).split(",") if s.strip()]
            )
            bad = [i for i in items if i not in choices]
            if bad:
                raise StepError(f"Not a choice of this field: {', '.join(map(str, bad))}.")
            return items
        text = expressions.to_text(value)
        if choices and text not in choices:
            raise StepError(f"{text!r} is not a choice of this field.")
        return text
    if ftype in ("integer_range", "float_range"):
        if isinstance(value, list) and len(value) == 2:  # noqa: PLR2004
            return [expressions.to_number(v) for v in value]
        raise StepError("A range needs two numbers.")
    return value


def encode_extra(value: Any) -> str | None:  # noqa: ANN401
    """Return the stored form of an extra field value: JSON, dates as ISO strings."""
    if value is None:
        return None
    return json.dumps(expressions.jsonable(value))


def _db_value(value: Any) -> Any:  # noqa: ANN401
    """Return the form a standard field is written in: dates in UTC; the database layer stores them naive."""
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).replace(microsecond=0)
    return value


class Store:
    """The operations steps use. See the module docstring."""

    simulate = False

    def __init__(
        self, db: AsyncSession, types: dict[str, dict[str, str]], extra_defs: dict[str, dict[str, dict[str, Any]]]
    ) -> None:
        """Work on a session, knowing this server's extra fields."""
        self.db = db
        self.types = types
        self.extra_defs = extra_defs
        self.changes: list[dict[str, Any]] = []
        self.outbox: list[dict[str, Any]] = []

    async def load(self, entity: str, entity_id: int) -> dict[str, Any] | None:
        """Return an entity as variables, as it is now."""
        if entity == "spool":
            return await variables.load_spool(self.db, entity_id, self.types)
        if entity == "filament":
            return await variables.load_filament(self.db, entity_id, self.types)
        return await variables.load_vendor(self.db, entity_id, self.types)

    async def find_spools(
        self,
        cond: dict[str, Any] | None,
        *,
        include_archived: bool,
        limit: int,
        now: Any,  # noqa: ANN401
        zone: Any,  # noqa: ANN401
    ) -> list[dict[str, Any]]:
        """Spools matching a condition, as variables with their filament and vendor."""
        stmt = (
            sqlalchemy.select(models.Spool)
            .options(joinedload(models.Spool.filament).joinedload(models.Filament.vendor))
            .order_by(models.Spool.id)
            .limit(SCAN_LIMIT)
        )
        if not include_archived:
            stmt = stmt.where(sqlalchemy.or_(models.Spool.archived.is_(False), models.Spool.archived.is_(None)))
        rows = (await self.db.execute(stmt)).unique().scalars().all()
        found: list[dict[str, Any]] = []
        for spool in rows:
            item = variables.spool_vars(spool, self.types)
            item["filament"] = variables.filament_vars(
                spool.filament, self.types.get("filament"), self.types.get("vendor")
            )
            scope = variables.entity_context(spool=item)
            if cond is not None:
                try:
                    if not conditions.evaluate(cond, scope, now=now, zone=zone).ok:
                        continue
                except expressions.ExpressionError:
                    continue
            found.append(self.overlay(item))
            if len(found) >= limit:
                break
        return found

    def overlay(self, item: dict[str, Any]) -> dict[str, Any]:
        """For the simulation: a found spool with the simulated changes applied."""
        return item

    async def set_field(
        self,
        entity: str,
        entity_id: int,
        path: str,
        value: Any,  # noqa: ANN401
        overwrite: str,
    ) -> tuple[bool, Any, Any, str]:
        """Write one field. Returns whether it changed, the old and the new value, and why not."""
        raise NotImplementedError

    async def note(self, spool_id: int, mode: str, text: str) -> tuple[Any, Any]:
        """Change a spool's note. Returns the old and the new note."""
        raise NotImplementedError

    async def weight(self, spool_id: int, mode: str, amount: float) -> float | None:
        """Book consumption, a weighing or a remaining weight. Returns the new remaining weight."""
        raise NotImplementedError

    async def archive(self, spool_id: int, *, archived: bool) -> bool:
        """Archive or restore. Returns whether it changed."""
        raise NotImplementedError

    async def tags(self, entity: str, entity_id: int) -> list[str]:
        """Return the tags linked to a spool or filament, sorted."""
        model = models.Spool if entity == "spool" else models.Filament
        row = await self.db.get(model, entity_id, populate_existing=True)
        if row is None:
            raise StepError(f"The {entity} #{entity_id} does not exist.")
        return sorted(t.uid for t in row.tags)

    async def tag_holder(self, uid: str) -> tuple[str, int] | None:
        """Return what a tag is linked to: ("spool" or "filament", id), or None."""
        from spoolman.database import tag as db_tag  # noqa: PLC0415

        target = await db_tag.find_by_uid(self.db, uid)
        if target is None:
            return None
        return ("spool" if isinstance(target, models.Spool) else "filament"), target.id

    async def link_tag(self, entity: str, entity_id: int, uid: str) -> None:
        """Link a tag, which belongs to nothing else."""
        raise NotImplementedError

    async def unlink_tag(self, entity: str, entity_id: int, uid: str) -> None:
        """Unlink a tag the record holds."""
        raise NotImplementedError

    async def dry(self, spool_id: int) -> None:
        """Record that a spool was dried now."""
        raise NotImplementedError

    async def create(self, entity: str, data: dict[str, Any]) -> int:
        """Add a spool, filament or vendor. Returns its id."""
        raise NotImplementedError

    async def duplicate_spool(self, spool_id: int) -> int:
        """Add a full copy of a spool, without its tags. Returns its id."""
        raise NotImplementedError

    async def delete(self, entity: str, entity_id: int) -> None:
        """Delete a spool, filament or vendor."""
        raise NotImplementedError

    async def tag_spool(self, uid: str) -> int | None:
        """Return the spool a tag belongs to."""
        from spoolman.database import tag as db_tag  # noqa: PLC0415
        from spoolman.tags import normalize_uid  # noqa: PLC0415

        try:
            spool = await db_tag.find_spool_by_uid(self.db, normalize_uid(uid))
        except ValueError:
            return None
        return spool.id if spool is not None else None


class RealStore(Store):
    """Changes the database, attributed to the workflow."""

    def __init__(
        self,
        db: AsyncSession,
        types: dict[str, dict[str, str]],
        extra_defs: dict[str, dict[str, dict[str, Any]]],
        *,
        workflow_id: int,
        workflow_name: str,
        chain: dict[str, Any] | None,
    ) -> None:
        """Work for one workflow run."""
        super().__init__(db, types, extra_defs)
        self.workflow_name = workflow_name
        self.chain_json = capture.chain_extra(workflow_id, chain)

    @contextlib.contextmanager
    def scope(self) -> Iterator[None]:
        """Return the change context of this run's writes: source "workflow", the chain, the name."""
        with context.change_scope(source="workflow", comment=f"Workflow: {self.workflow_name}"[:1024]) as ctx:
            ctx.extra[capture.CHAIN_KEY] = self.chain_json
            yield

    async def _fresh(self, entity: str, entity_id: int) -> Any:  # noqa: ANN401
        if entity == "spool":
            row = await variables.fetch_spool(self.db, entity_id)
        elif entity == "filament":
            row = await variables.fetch_filament(self.db, entity_id)
        else:
            row = await variables.fetch_vendor(self.db, entity_id)
        if row is None:
            raise StepError(f"The {entity} #{entity_id} no longer exists.")
        return row

    async def set_field(
        self,
        entity: str,
        entity_id: int,
        path: str,
        value: Any,  # noqa: ANN401
        overwrite: str,
    ) -> tuple[bool, Any, Any, str]:
        """See Store.set_field."""
        from spoolman.database import filament as db_filament  # noqa: PLC0415
        from spoolman.database import spool as db_spool  # noqa: PLC0415
        from spoolman.database import vendor as db_vendor  # noqa: PLC0415
        from spoolman.extra_field_registry import (  # noqa: PLC0415
            ExtraFieldParameters,
            ExtraFieldType,
            validate_extra_field_value,
        )

        await self._fresh(entity, entity_id)
        current_vars = await self.load(entity, entity_id)
        old = _current(current_vars, path)
        allowed, reason = guard_allows(overwrite, old, value)
        if not allowed:
            return False, old, old, reason
        if path.startswith("extra."):
            key = path[len("extra.") :]
            encoded = encode_extra(value)
            if encoded is not None:
                definition = self.extra_defs[entity][key]
                try:
                    validate_extra_field_value(
                        ExtraFieldParameters(
                            name=definition["name"],
                            field_type=ExtraFieldType(definition["field_type"]),
                            choices=definition.get("choices"),
                            multi_choice=definition.get("multi_choice"),
                        ),
                        encoded,
                    )
                except ValueError as exc:
                    raise StepError(str(exc)) from exc
            data: dict[str, Any] = {"extra": {key: encoded}}
        else:
            if (
                value is None
                and catalog.entity_field(entity, path) is not None
                and not catalog.entity_field(entity, path).nullable
            ):  # type: ignore[union-attr]
                raise StepError(f"The field {path!r} cannot be empty.")
            data = {path: _db_value(value)}
        with self.scope():
            try:
                if entity == "spool":
                    await db_spool.update(db=self.db, spool_id=entity_id, data=data)
                elif entity == "filament":
                    await db_filament.update(db=self.db, filament_id=entity_id, data=data)
                else:
                    await db_vendor.update(db=self.db, vendor_id=entity_id, data=data)
            except Exception as exc:
                await self.db.rollback()
                raise StepError(str(exc) or type(exc).__name__) from exc
        new_vars = await self.load(entity, entity_id)
        new = _current(new_vars, path)
        self.changes.append({"entity": entity, "id": entity_id, "field": path, "old": old, "new": new})
        return True, old, new, ""

    async def note(self, spool_id: int, mode: str, text: str) -> tuple[Any, Any]:
        """See Store.note."""
        from spoolman.database import spool as db_spool  # noqa: PLC0415
        from spoolman.database import spool_event  # noqa: PLC0415

        spool = await self._fresh("spool", spool_id)
        old = spool.comment
        with self.scope():
            if mode == "history":
                await spool_event.record(self.db, spool, spool_event.NOTED, spool_event.NOTE, comment=text[:1024])
                await self.db.commit()
                return None, text
            new = _combine(old, text, mode)
            await db_spool.update(db=self.db, spool_id=spool_id, data={"comment": new})
        self.changes.append({"entity": "spool", "id": spool_id, "field": "comment", "old": old, "new": new})
        return old, new

    async def weight(self, spool_id: int, mode: str, amount: float) -> float | None:
        """See Store.weight."""
        from spoolman.database import spool as db_spool  # noqa: PLC0415

        await self._fresh("spool", spool_id)
        with self.scope():
            try:
                if mode == "use":
                    await db_spool.use_weight(self.db, spool_id, amount)
                elif mode == "measure":
                    await db_spool.measure(self.db, spool_id, amount)
                else:
                    await db_spool.update(db=self.db, spool_id=spool_id, data={"remaining_weight": amount})
            except Exception as exc:
                await self.db.rollback()
                raise StepError(str(exc) or type(exc).__name__) from exc
        after = await self.load("spool", spool_id)
        remaining = (after or {}).get("remaining_weight")
        self.changes.append({"entity": "spool", "id": spool_id, "field": "remaining_weight", "new": remaining})
        return remaining

    async def archive(self, spool_id: int, *, archived: bool) -> bool:
        """See Store.archive."""
        from spoolman.database import spool as db_spool  # noqa: PLC0415

        spool = await self._fresh("spool", spool_id)
        if bool(spool.archived) == archived:
            return False
        with self.scope():
            await db_spool.update(db=self.db, spool_id=spool_id, data={"archived": archived})
        self.changes.append(
            {"entity": "spool", "id": spool_id, "field": "archived", "old": not archived, "new": archived}
        )
        return True

    async def link_tag(self, entity: str, entity_id: int, uid: str) -> None:
        """See Store.link_tag."""
        from spoolman.database import tag as db_tag  # noqa: PLC0415

        await self._fresh(entity, entity_id)
        with self.scope():
            try:
                if entity == "spool":
                    await db_tag.link_spool(db=self.db, spool_id=entity_id, uid=uid)
                else:
                    await db_tag.link_filament(db=self.db, filament_id=entity_id, uid=uid)
            except Exception as exc:
                await self.db.rollback()
                raise StepError(str(exc) or type(exc).__name__) from exc
        self.changes.append({"entity": entity, "id": entity_id, "field": "tags", "new": uid})

    async def unlink_tag(self, entity: str, entity_id: int, uid: str) -> None:
        """See Store.unlink_tag."""
        from spoolman.database import tag as db_tag  # noqa: PLC0415

        with self.scope():
            try:
                if entity == "spool":
                    await db_tag.unlink_spool(db=self.db, spool_id=entity_id, uid=uid)
                else:
                    await db_tag.unlink_filament(db=self.db, filament_id=entity_id, uid=uid)
            except Exception as exc:
                await self.db.rollback()
                raise StepError(str(exc) or type(exc).__name__) from exc
        self.changes.append({"entity": entity, "id": entity_id, "field": "tags", "old": uid})

    async def dry(self, spool_id: int) -> None:
        """See Store.dry: the app's drying field if this server has it, else an entry in the history."""
        from spoolman.database import spool_event  # noqa: PLC0415

        spool = await self._fresh("spool", spool_id)
        now = datetime.now(tz=timezone.utc).replace(microsecond=0)
        if spool_event.DRYING_FIELD in self.extra_defs.get("spool", {}):
            await self.set_field("spool", spool_id, f"extra.{spool_event.DRYING_FIELD}", now, "always")
            return
        with self.scope():
            await spool_event.record(self.db, spool, spool_event.DRIED, spool_event.DRYING)
            await self.db.commit()
        self.changes.append({"entity": "spool", "id": spool_id, "field": "dried", "new": now})

    async def create(self, entity: str, data: dict[str, Any]) -> int:
        """See Store.create."""
        from spoolman.database import filament as db_filament  # noqa: PLC0415
        from spoolman.database import spool as db_spool  # noqa: PLC0415
        from spoolman.database import vendor as db_vendor  # noqa: PLC0415

        with self.scope():
            try:
                if entity == "spool":
                    row = await db_spool.create(db=self.db, **data)
                elif entity == "filament":
                    row = await db_filament.create(db=self.db, **data)
                else:
                    row = await db_vendor.create(db=self.db, **data)
            except Exception as exc:
                await self.db.rollback()
                raise StepError(str(exc) or type(exc).__name__) from exc
        self.changes.append({"entity": entity, "id": row.id, "field": "created", "new": row.id})
        return row.id

    async def duplicate_spool(self, spool_id: int) -> int:
        """See Store.duplicate_spool."""
        spool = await self._fresh("spool", spool_id)
        return await self.create(
            "spool",
            {
                "filament_id": spool.filament_id,
                "initial_weight": spool.initial_weight,
                "spool_weight": spool.spool_weight,
                "price": spool.price,
                "location": spool.location,
                "lot_nr": spool.lot_nr,
                "comment": spool.comment,
                "extra": {f.key: f.value for f in spool.extra},
            },
        )

    async def delete(self, entity: str, entity_id: int) -> None:
        """See Store.delete."""
        from spoolman.database import filament as db_filament  # noqa: PLC0415
        from spoolman.database import spool as db_spool  # noqa: PLC0415
        from spoolman.database import vendor as db_vendor  # noqa: PLC0415

        await self._fresh(entity, entity_id)
        with self.scope():
            try:
                if entity == "spool":
                    await db_spool.delete(self.db, entity_id)
                elif entity == "filament":
                    await db_filament.delete(self.db, entity_id)
                else:
                    await db_vendor.delete(self.db, entity_id)
            except Exception as exc:
                await self.db.rollback()
                if entity == "filament":
                    raise StepError("The filament still has spools, or cannot be deleted.") from exc
                raise StepError(str(exc) or type(exc).__name__) from exc
        self.changes.append({"entity": entity, "id": entity_id, "field": "deleted", "new": True})


def _combine(old: str | None, text: str, mode: str) -> str:
    if mode == "replace" or not old:
        result = text
    elif mode == "prepend":
        result = f"{text}\n{old}"
    else:
        result = f"{old}\n{text}"
    return result[:1024]


class SimStore(Store):
    """Applies changes to copies, so a simulation sees its own changes and touches nothing."""

    simulate = True

    def __init__(
        self,
        db: AsyncSession,
        types: dict[str, dict[str, str]],
        extra_defs: dict[str, dict[str, dict[str, Any]]],
        overrides: dict[str, dict[int, dict[str, Any]]] | None = None,
    ) -> None:
        """Start from the database, with records the person entered for the simulation."""
        super().__init__(db, types, extra_defs)
        self.copies: dict[tuple[str, int], dict[str, Any]] = {}
        self.deleted: set[tuple[str, int]] = set()
        self.tag_copies: dict[tuple[str, int], list[str]] = {}
        self.next_id = -1
        for entity, records in (overrides or {}).items():
            for entity_id, record in records.items():
                self.copies[(entity, entity_id)] = record

    async def load(self, entity: str, entity_id: int) -> dict[str, Any] | None:
        """See Store.load; simulated changes included."""
        key = (entity, entity_id)
        if key in self.deleted:
            return None
        if key not in self.copies:
            if entity_id < 0:
                return None
            loaded = await super().load(entity, entity_id)
            if loaded is None:
                return None
            self.copies[key] = loaded
        return copy.deepcopy(self.copies[key])

    def overlay(self, item: dict[str, Any]) -> dict[str, Any]:
        """See Store.overlay."""
        return copy.deepcopy(self.copies.get(("spool", item["id"]), item))

    def _write(self, entity: str, entity_id: int, path: str, value: Any) -> None:  # noqa: ANN401
        record = self.copies[(entity, entity_id)]
        if path.startswith("extra."):
            extra = record.setdefault("extra", {})
            if value is None:
                extra.pop(path[len("extra.") :], None)
            else:
                extra[path[len("extra.") :]] = value
        else:
            record[path] = value
        if entity == "spool" and path in ("remaining_weight", "used_weight", "initial_weight"):
            _recompute(record, path)

    async def set_field(
        self,
        entity: str,
        entity_id: int,
        path: str,
        value: Any,  # noqa: ANN401
        overwrite: str,
    ) -> tuple[bool, Any, Any, str]:
        """See Store.set_field."""
        current = await self.load(entity, entity_id)
        if current is None:
            raise StepError(f"The {entity} #{entity_id} does not exist.")
        old = _current(current, path)
        allowed, reason = guard_allows(overwrite, old, value)
        if not allowed:
            return False, old, old, reason
        self._write(entity, entity_id, path, value)
        self.changes.append({"entity": entity, "id": entity_id, "field": path, "old": old, "new": value})
        return True, old, value, ""

    async def note(self, spool_id: int, mode: str, text: str) -> tuple[Any, Any]:
        """See Store.note."""
        current = await self.load("spool", spool_id)
        if current is None:
            raise StepError(f"The spool #{spool_id} does not exist.")
        if mode == "history":
            return None, text
        old = current.get("comment")
        new = _combine(old, text, mode)
        self._write("spool", spool_id, "comment", new)
        return old, new

    async def weight(self, spool_id: int, mode: str, amount: float) -> float | None:
        """See Store.weight."""
        current = await self.load("spool", spool_id)
        if current is None:
            raise StepError(f"The spool #{spool_id} does not exist.")
        remaining = current.get("remaining_weight")
        if mode == "use":
            remaining = None if remaining is None else remaining - amount
        elif mode == "measure":
            tare = current.get("spool_weight") or 0
            remaining = amount - tare
        else:
            remaining = amount
        self._write("spool", spool_id, "remaining_weight", remaining)
        return remaining

    async def archive(self, spool_id: int, *, archived: bool) -> bool:
        """See Store.archive."""
        current = await self.load("spool", spool_id)
        if current is None:
            raise StepError(f"The spool #{spool_id} does not exist.")
        if bool(current.get("archived")) == archived:
            return False
        self._write("spool", spool_id, "archived", archived)
        return True

    async def tags(self, entity: str, entity_id: int) -> list[str]:
        """See Store.tags; simulated changes included."""
        if await self.load(entity, entity_id) is None:
            raise StepError(f"The {entity} #{entity_id} does not exist.")
        return sorted(await _sim_tags(self, entity, entity_id))

    async def tag_holder(self, uid: str) -> tuple[str, int] | None:
        """See Store.tag_holder; simulated changes included."""
        for (entity, entity_id), uids in self.tag_copies.items():
            if uid in uids:
                return entity, entity_id
        holder = await super().tag_holder(uid)
        if holder is not None and uid not in await _sim_tags(self, *holder):
            return None
        return holder

    async def link_tag(self, entity: str, entity_id: int, uid: str) -> None:
        """See Store.link_tag."""
        uids = await _sim_tags(self, entity, entity_id)
        if uid not in uids:
            uids.append(uid)
        self._sync_tags(entity, entity_id)
        self.changes.append({"entity": entity, "id": entity_id, "field": "tags", "new": uid})

    async def unlink_tag(self, entity: str, entity_id: int, uid: str) -> None:
        """See Store.unlink_tag."""
        uids = await _sim_tags(self, entity, entity_id)
        if uid not in uids:
            raise StepError(f"The tag {uid} is not linked to this {entity}.")
        uids.remove(uid)
        self._sync_tags(entity, entity_id)
        self.changes.append({"entity": entity, "id": entity_id, "field": "tags", "old": uid})

    def _sync_tags(self, entity: str, entity_id: int) -> None:
        record = self.copies.get((entity, entity_id))
        if record is not None and entity == "spool":
            uids = sorted(self.tag_copies[(entity, entity_id)])
            record["tags"] = uids
            record["tag"] = uids[0] if uids else None

    async def dry(self, spool_id: int) -> None:
        """See Store.dry."""
        from spoolman.database import spool_event  # noqa: PLC0415

        if await self.load("spool", spool_id) is None:
            raise StepError(f"The spool #{spool_id} does not exist.")
        now = datetime.now(tz=timezone.utc).replace(microsecond=0)
        if spool_event.DRYING_FIELD in self.extra_defs.get("spool", {}):
            self._write("spool", spool_id, f"extra.{spool_event.DRYING_FIELD}", now)
        self.changes.append({"entity": "spool", "id": spool_id, "field": "dried", "new": now})

    async def create(self, entity: str, data: dict[str, Any]) -> int:
        """See Store.create: a record with a negative id, which later steps of the simulation see."""
        new_id = self.next_id
        self.next_id -= 1
        record: dict[str, Any] = {k: v for k, v in data.items() if k != "extra"}
        record["id"] = new_id
        record["extra"] = {}
        if entity == "spool":
            filament = await self.load("filament", int(data["filament_id"]))
            if filament is None:
                raise StepError(f"The filament #{data['filament_id']} does not exist.")
            record["filament"] = filament
            record.setdefault("initial_weight", filament.get("weight"))
            if record.get("remaining_weight") is None:
                record["remaining_weight"] = record.get("initial_weight")
            record["used_weight"] = 0
            record["archived"] = False
            record["tags"], record["tag"] = [], None
            record["label"] = f"#{new_id} {filament.get('name') or ''}".strip()
        elif entity == "filament" and data.get("vendor_id") is not None:
            record["vendor"] = await self.load("vendor", int(data["vendor_id"]))
        self.copies[(entity, new_id)] = record
        self.changes.append({"entity": entity, "id": new_id, "field": "created", "new": new_id})
        return new_id

    async def duplicate_spool(self, spool_id: int) -> int:
        """See Store.duplicate_spool."""
        current = await self.load("spool", spool_id)
        if current is None:
            raise StepError(f"The spool #{spool_id} does not exist.")
        return await self.create(
            "spool",
            {
                "filament_id": current.get("filament_id"),
                "initial_weight": current.get("initial_weight"),
                "spool_weight": current.get("spool_weight"),
                "price": current.get("price"),
                "location": current.get("location"),
                "lot_nr": current.get("lot_nr"),
                "comment": current.get("comment"),
            },
        )

    async def delete(self, entity: str, entity_id: int) -> None:
        """See Store.delete."""
        if await self.load(entity, entity_id) is None:
            raise StepError(f"The {entity} #{entity_id} does not exist.")
        self.deleted.add((entity, entity_id))
        self.changes.append({"entity": entity, "id": entity_id, "field": "deleted", "new": True})


async def _sim_tags(store: SimStore, entity: str, entity_id: int) -> list[str]:
    key = (entity, entity_id)
    if key not in store.tag_copies:
        store.tag_copies[key] = [] if entity_id < 0 else await Store.tags(store, entity, entity_id)
    return store.tag_copies[key]


def _recompute(record: dict[str, Any], path: str) -> None:
    initial = record.get("initial_weight")
    if path == "remaining_weight" and initial is not None and record.get("remaining_weight") is not None:
        record["used_weight"] = max(initial - record["remaining_weight"], 0)
    elif path == "used_weight" and initial is not None:
        record["remaining_weight"] = initial - (record.get("used_weight") or 0)
    if initial:
        record["remaining_percent"] = round(max(record.get("remaining_weight") or 0, 0) / initial * 100, 2)
