"""The variables a run sees: its spool, filament and vendor, the event, the webhook, the steps.

Entities become plain dictionaries with the same field names as the API (``spool.location``,
``filament.material``) plus a few computed ones (``spool.remaining_weight``,
``spool.remaining_percent``, ``spool.label``, ``spool.tag``). Extra fields are decoded from their
stored JSON into ``<entity>.extra.<key>``, so a number is a number and a date a date; a field
without a value is absent, not empty, which is what "exists" in a condition tests.
"""

from __future__ import annotations

import json
import time as _time
from datetime import datetime, timezone
from typing import Any

import sqlalchemy
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from spoolman.database import models
from spoolman.workflows import expressions

DATETIME_FIELDS = frozenset({"first_used", "last_used", "registered"})


def _decode(value: str | None) -> Any:  # noqa: ANN401
    if value is None:
        return None
    try:
        return json.loads(value)
    except ValueError:
        return value


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def decode_extra(entity: str, raw: dict[str, str | None], types: dict[str, str] | None = None) -> dict[str, Any]:  # noqa: ARG001
    """Decode stored extra field values; dates become datetimes."""
    result: dict[str, Any] = {}
    for key, value in raw.items():
        decoded = _decode(value)
        if types and types.get(key) == "datetime" and isinstance(decoded, str):
            decoded = expressions.parse_datetime(decoded) or decoded
        result[key] = decoded
    return result


def vendor_vars(vendor: models.Vendor | None, types: dict[str, str] | None = None) -> dict[str, Any] | None:
    """Return a vendor as variables."""
    if vendor is None:
        return None
    return {
        "id": vendor.id,
        "name": vendor.name,
        "empty_spool_weight": vendor.empty_spool_weight,
        "comment": vendor.comment,
        "external_id": vendor.external_id,
        "registered": _aware(vendor.registered),
        "extra": decode_extra("vendor", {f.key: f.value for f in vendor.extra}, types),
    }


def filament_vars(
    filament: models.Filament | None,
    types: dict[str, str] | None = None,
    vendor_types: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """Return a filament as variables, with its vendor."""
    if filament is None:
        return None
    return {
        "id": filament.id,
        "name": filament.name,
        "material": filament.material,
        "vendor_id": filament.vendor_id,
        "vendor": vendor_vars(filament.vendor, vendor_types),
        "color_hex": filament.color_hex,
        "multi_color_hexes": filament.multi_color_hexes,
        "diameter": filament.diameter,
        "density": filament.density,
        "weight": filament.weight,
        "spool_weight": filament.spool_weight,
        "price": filament.price,
        "article_number": filament.article_number,
        "comment": filament.comment,
        "settings_extruder_temp": filament.settings_extruder_temp,
        "settings_bed_temp": filament.settings_bed_temp,
        "external_id": filament.external_id,
        "registered": _aware(filament.registered),
        "extra": decode_extra("filament", {f.key: f.value for f in filament.extra}, types),
    }


def spool_label(spool: models.Spool) -> str:
    """How a spool is named in messages: vendor, filament and material, with its id."""
    filament = spool.filament
    parts = []
    if filament is not None:
        if filament.vendor is not None:
            parts.append(filament.vendor.name)
        parts.extend(p for p in (filament.name, filament.material) if p)
    return f"#{spool.id} " + " ".join(parts) if parts else f"#{spool.id}"


def spool_vars(spool: models.Spool, types: dict[str, dict[str, str]] | None = None) -> dict[str, Any]:
    """Return a spool as variables: its fields, computed values and extra fields."""
    types = types or {}
    filament = spool.filament
    initial = (
        spool.initial_weight
        if spool.initial_weight is not None
        else (filament.weight if filament is not None else None)
    )
    remaining = None if initial is None else initial - spool.used_weight
    percent = None if not initial else round(max(remaining or 0, 0) / initial * 100, 2)
    tags = sorted(t.uid for t in spool.tags)
    return {
        "id": spool.id,
        "label": spool_label(spool),
        "filament_id": spool.filament_id,
        "remaining_weight": round(remaining, 3) if remaining is not None else None,
        "used_weight": spool.used_weight,
        "initial_weight": initial,
        "remaining_percent": percent,
        "spool_weight": spool.spool_weight
        if spool.spool_weight is not None
        else (filament.spool_weight if filament is not None else None),
        "price": spool.price if spool.price is not None else (filament.price if filament is not None else None),
        "location": spool.location,
        "lot_nr": spool.lot_nr,
        "comment": spool.comment,
        "first_used": _aware(spool.first_used),
        "last_used": _aware(spool.last_used),
        "registered": _aware(spool.registered),
        "archived": bool(spool.archived),
        "tags": tags,
        "tag": tags[0] if tags else None,
        "extra": decode_extra("spool", {f.key: f.value for f in spool.extra}, types.get("spool")),
    }


def entity_context(
    *,
    spool: dict[str, Any] | None = None,
    filament: dict[str, Any] | None = None,
    vendor: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the entity part of the variables: a spool brings its filament and vendor along."""
    if spool is not None and filament is None:
        filament = spool.get("filament")
    if filament is not None and vendor is None:
        vendor = filament.get("vendor")
    result: dict[str, Any] = {}
    if spool is not None:
        result["spool"] = {k: v for k, v in spool.items() if k != "filament"}
    if filament is not None:
        result["filament"] = {k: v for k, v in filament.items() if k != "vendor"}
    if vendor is not None:
        result["vendor"] = vendor
    return result


async def fetch_spool(db: AsyncSession, spool_id: int) -> models.Spool | None:
    """Return a spool as it is in the database now, with filament, vendor, extra fields and tags.

    ``populate_existing`` matters: a run reads a spool again after each change, and the
    session's identity map would otherwise hand back what it read before.
    """
    stmt = (
        sqlalchemy.select(models.Spool)
        .where(models.Spool.id == spool_id)
        .options(joinedload(models.Spool.filament).joinedload(models.Filament.vendor))
        .execution_options(populate_existing=True)
    )
    return (await db.execute(stmt)).unique().scalar_one_or_none()


async def fetch_filament(db: AsyncSession, filament_id: int) -> models.Filament | None:
    """Return a filament as it is in the database now, with its vendor."""
    stmt = (
        sqlalchemy.select(models.Filament)
        .where(models.Filament.id == filament_id)
        .options(joinedload(models.Filament.vendor))
        .execution_options(populate_existing=True)
    )
    return (await db.execute(stmt)).unique().scalar_one_or_none()


async def fetch_vendor(db: AsyncSession, vendor_id: int) -> models.Vendor | None:
    """Return a vendor as it is in the database now."""
    stmt = (
        sqlalchemy.select(models.Vendor).where(models.Vendor.id == vendor_id).execution_options(populate_existing=True)
    )
    return (await db.execute(stmt)).unique().scalar_one_or_none()


async def load_spool(
    db: AsyncSession, spool_id: int, types: dict[str, dict[str, str]] | None = None
) -> dict[str, Any] | None:
    """Return a spool with its filament and vendor as variables, or None if it does not exist."""
    spool = await fetch_spool(db, spool_id)
    if spool is None:
        return None
    types = types or {}
    result = spool_vars(spool, types)
    result["filament"] = filament_vars(spool.filament, types.get("filament"), types.get("vendor"))
    return result


async def load_filament(
    db: AsyncSession, filament_id: int, types: dict[str, dict[str, str]] | None = None
) -> dict[str, Any] | None:
    """Return a filament with its vendor as variables, or None."""
    filament = await fetch_filament(db, filament_id)
    if filament is None:
        return None
    types = types or {}
    return filament_vars(filament, types.get("filament"), types.get("vendor"))


async def load_vendor(
    db: AsyncSession, vendor_id: int, types: dict[str, dict[str, str]] | None = None
) -> dict[str, Any] | None:
    """Return a vendor as variables, or None."""
    vendor = await fetch_vendor(db, vendor_id)
    if vendor is None:
        return None
    return vendor_vars(vendor, (types or {}).get("vendor"))


async def extra_types(db: AsyncSession) -> dict[str, dict[str, str]]:
    """Entity -> extra field key -> field type, to decode values."""
    from spoolman.extra_fields import EntityType, get_extra_fields  # noqa: PLC0415

    result: dict[str, dict[str, str]] = {}
    for entity in (EntityType.spool, EntityType.filament, EntityType.vendor):
        fields = await get_extra_fields(db, entity)
        result[entity.value] = {f.key: f.field_type.value for f in fields}
    return result


async def extra_definitions(db: AsyncSession) -> dict[str, dict[str, dict[str, Any]]]:
    """Entity -> key -> definition, for the validator and the catalog."""
    from spoolman.extra_fields import EntityType, get_extra_fields  # noqa: PLC0415

    result: dict[str, dict[str, dict[str, Any]]] = {}
    for entity in (EntityType.spool, EntityType.filament, EntityType.vendor):
        fields = await get_extra_fields(db, entity)
        result[entity.value] = {
            f.key: {
                "key": f.key,
                "name": f.name,
                "field_type": f.field_type.value,
                "unit": f.unit,
                "choices": f.choices,
                "multi_choice": f.multi_choice,
                "default_value": f.default_value,
                "order": f.order,
            }
            for f in fields
        }
    return result


def general(now: datetime, zone: Any, workflow: dict[str, Any]) -> dict[str, Any]:  # noqa: ANN401
    """Return the variables every run has."""
    local = now.astimezone(zone)
    return {
        "now": now,
        "date": local.strftime("%Y-%m-%d"),
        "time": local.strftime("%H:%M"),
        "datetime": local.replace(microsecond=0).isoformat(),
        "timestamp": int(now.timestamp()) if now else int(_time.time()),
        "timezone": str(zone),
        "workflow": workflow,
    }


def apply_changes(entity: dict[str, Any] | None, changes: dict[str, tuple[Any, Any]]) -> dict[str, Any] | None:
    """Return the state of an entity before changes: each changed field set back to its old value.

    ``changes`` maps a field path (``location``, ``extra.opened_at``) to (old, new).
    """
    if entity is None:
        return None
    before = {**entity, "extra": dict(entity.get("extra") or {})}
    for path, (old, _new) in changes.items():
        if path.startswith("extra."):
            key = path[len("extra.") :]
            if old is None:
                before["extra"].pop(key, None)
            else:
                before["extra"][key] = old
        else:
            before[path] = expressions.parse_datetime(old) if path in DATETIME_FIELDS and old is not None else old
    if "tags" in changes:
        before["tag"] = (before.get("tags") or [None])[0]
    return before
