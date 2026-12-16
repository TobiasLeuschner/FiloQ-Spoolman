"""Changing many spools or filaments at once.

A bulk operation is all or nothing: it runs in one transaction and, when any object cannot be
changed, nothing is. A dry run does the same work and rolls it back, so the preview shows
exactly what would happen. Spool changes appear in each spool's history with one batch id.
"""

import logging
from dataclasses import dataclass, field
from typing import Any, Final

import sqlalchemy
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from spoolman import context as change_context
from spoolman.database import filament as db_filament
from spoolman.database import models, snapshots, spool_event
from spoolman.database import spool as db_spool
from spoolman.exceptions import ItemCreateError, ItemNotFoundError
from spoolman.extra_field_registry import EntityType, get_extra_fields, validate_extra_field_dict

logger = logging.getLogger(__name__)

MAX_IDS: Final = 5000
SPOOL_ACTIONS: Final = ("update", "archive", "unarchive", "delete")
FILAMENT_ACTIONS: Final = ("update", "delete")


class BulkError(ValueError):
    """The request itself is wrong."""


@dataclass
class ItemResult:
    """What happens to one object."""

    id: int
    label: str | None = None
    changes: dict[str, list[Any]] = field(default_factory=dict)
    error: str | None = None


@dataclass
class BulkResult:
    """What a bulk operation did, or would do."""

    entity: str
    action: str
    dry_run: bool
    applied: bool
    matched: int
    changed: int
    unchanged: int
    missing: list[int]
    failed: list[ItemResult]
    items: list[ItemResult]
    batch_id: str | None = None


def _check(ids: list[int], action: str, actions: tuple[str, ...], data: dict[str, Any] | None) -> list[int]:
    if action not in actions:
        raise BulkError(f"action must be one of: {', '.join(actions)}.")
    unique = list(dict.fromkeys(ids))
    if not unique:
        raise BulkError("No ids given.")
    if len(unique) > MAX_IDS:
        raise BulkError(f"At most {MAX_IDS} objects at once.")
    if action == "update" and not data:
        raise BulkError("Nothing to change.")
    return unique


async def _validate_extra(db: AsyncSession, entity: EntityType, data: dict[str, Any]) -> None:
    if data.get("extra"):
        try:
            validate_extra_field_dict(await get_extra_fields(db, entity), data["extra"])
        except ValueError as exc:
            raise BulkError(str(exc)) from None


async def spools(  # noqa: C901
    db: AsyncSession,
    ids: list[int],
    action: str,
    data: dict[str, Any] | None,
    *,
    dry_run: bool,
) -> BulkResult:
    """Update, archive, unarchive or delete spools."""
    unique = _check(ids, action, SPOOL_ACTIONS, data)
    data = dict(data or {})
    if action == "archive":
        data = {"archived": True}
    elif action == "unarchive":
        data = {"archived": False}
    await _validate_extra(db, EntityType.spool, data)
    if "filament_id" in data and await db.get(models.Filament, data["filament_id"]) is None:
        raise BulkError(f"There is no filament with ID {data['filament_id']}.")

    found = {
        s.id: s
        for s in (
            await db.execute(
                sqlalchemy.select(models.Spool)
                .options(joinedload(models.Spool.filament).joinedload(models.Filament.vendor))
                .where(models.Spool.id.in_(unique)),
            )
        )
        .unique()
        .scalars()
    }
    missing = [i for i in unique if i not in found]
    items: list[ItemResult] = []
    failed: list[ItemResult] = []
    changed: list[models.Spool] = []
    deleted: list[models.Spool] = []
    batch_id = change_context.new_batch_id()
    with change_context.change_scope(source=change_context.SOURCE_BULK, batch_id=batch_id):
        for spool_id in unique:
            spool = found.get(spool_id)
            if spool is None:
                continue
            item = ItemResult(id=spool_id, label=spool_event.spool_label(spool))
            items.append(item)
            if action == "delete":
                item.changes = {"deleted": [False, True]}
                deleted.append(await db_spool.delete(db, spool_id, commit=False))
                continue
            before = snapshots.take("spool", spool)
            try:
                await db_spool.update(db=db, spool_id=spool_id, data=dict(data), commit=False)
            except (ItemCreateError, ItemNotFoundError, ValueError) as exc:
                item.error = str(exc)
                failed.append(item)
                continue
            item.changes = snapshots.diff(before, snapshots.take("spool", spool))
            if item.changes:
                changed.append(spool)
    result = BulkResult(
        entity="spool",
        action=action,
        dry_run=dry_run,
        applied=False,
        matched=len(found),
        changed=sum(1 for i in items if i.changes),
        unchanged=sum(1 for i in items if not i.changes and not i.error),
        missing=missing,
        failed=failed,
        items=items,
    )
    if dry_run or failed or missing or not result.changed:
        await db.rollback()
        return result
    await db.commit()
    result.applied, result.batch_id = True, batch_id
    from spoolman.api.v1.models import EventType  # noqa: PLC0415

    for spool in changed:
        await db_spool.spool_changed(spool, EventType.UPDATED)
    for spool in deleted:
        await db_spool.spool_changed(spool, EventType.DELETED)
    return result


async def filaments(  # noqa: C901
    db: AsyncSession,
    ids: list[int],
    action: str,
    data: dict[str, Any] | None,
    *,
    dry_run: bool,
) -> BulkResult:
    """Update or delete filaments. A filament that still has spools cannot be deleted."""
    unique = _check(ids, action, FILAMENT_ACTIONS, data)
    data = dict(data or {})
    await _validate_extra(db, EntityType.filament, data)
    if data.get("vendor_id") is not None and await db.get(models.Vendor, data["vendor_id"]) is None:
        raise BulkError(f"There is no vendor with ID {data['vendor_id']}.")

    found = {
        f.id: f
        for f in (
            await db.execute(
                sqlalchemy.select(models.Filament)
                .options(joinedload(models.Filament.vendor))
                .where(models.Filament.id.in_(unique)),
            )
        )
        .unique()
        .scalars()
    }
    missing = [i for i in unique if i not in found]
    in_use: dict[int, int] = {}
    if action == "delete":
        rows = await db.execute(
            sqlalchemy.select(models.Spool.filament_id, sqlalchemy.func.count(models.Spool.id))
            .where(models.Spool.filament_id.in_(list(found)))
            .group_by(models.Spool.filament_id),
        )
        in_use = {fid: int(count) for fid, count in rows.all()}
    items: list[ItemResult] = []
    failed: list[ItemResult] = []
    changed: list[models.Filament] = []
    deleted: list[models.Filament] = []
    for filament_id in unique:
        filament = found.get(filament_id)
        if filament is None:
            continue
        label = " ".join(
            p for p in (filament.vendor.name if filament.vendor else None, filament.name, filament.material) if p
        )
        item = ItemResult(id=filament_id, label=label or None)
        items.append(item)
        if action == "delete":
            if in_use.get(filament_id):
                item.error = f"{in_use[filament_id]} spools use this filament."
                failed.append(item)
                continue
            item.changes = {"deleted": [False, True]}
            await db.delete(filament)
            deleted.append(filament)
            continue
        before = snapshots.take("filament", filament)
        try:
            await db_filament.update(db=db, filament_id=filament_id, data=dict(data), commit=False)
        except (ItemNotFoundError, ValueError) as exc:
            item.error = str(exc)
            failed.append(item)
            continue
        item.changes = snapshots.diff(before, snapshots.take("filament", filament))
        if item.changes:
            changed.append(filament)
    await db.flush()
    result = BulkResult(
        entity="filament",
        action=action,
        dry_run=dry_run,
        applied=False,
        matched=len(found),
        changed=sum(1 for i in items if i.changes),
        unchanged=sum(1 for i in items if not i.changes and not i.error),
        missing=missing,
        failed=failed,
        items=items,
    )
    if dry_run or failed or missing or not result.changed:
        await db.rollback()
        return result
    await db.commit()
    result.applied = True
    from spoolman.api.v1.models import EventType  # noqa: PLC0415

    for filament in changed:
        await db_filament.filament_changed(filament, EventType.UPDATED)
    for filament in deleted:
        await db_filament.filament_changed(filament, EventType.DELETED)
    return result
