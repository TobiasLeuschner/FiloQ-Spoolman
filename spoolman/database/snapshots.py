"""Plain, JSON-ready pictures of vendors, filaments and spools, and their differences.

Used to show what an import or a bulk edit is about to change, and to undo an import.
"""

from datetime import datetime
from typing import Any, Final

import sqlalchemy

from spoolman.database import models

COLUMNS: Final[dict[str, tuple[str, ...]]] = {
    "vendor": ("name", "comment", "empty_spool_weight", "external_id"),
    "filament": (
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
    ),
    "spool": (
        "filament_id",
        "initial_weight",
        "spool_weight",
        "used_weight",
        "price",
        "location",
        "lot_nr",
        "comment",
        "archived",
        "registered",
        "first_used",
        "last_used",
    ),
}

DATE_COLUMNS: Final = frozenset({"registered", "first_used", "last_used"})


def _plain(value: Any) -> Any:  # noqa: ANN401
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _related_id(obj: object, relationship: str, column: str) -> Any:  # noqa: ANN401
    """Read a foreign key, from the related object if one was assigned (and not flushed yet).

    Never loads the relationship: that would be a lazy load, which async sessions refuse.
    """
    loaded = sqlalchemy.inspect(obj).attrs[relationship].loaded_value
    if loaded is not sqlalchemy.orm.base.NO_VALUE:
        return loaded.id if loaded is not None else None
    return getattr(obj, column)


def take(entity: str, obj: models.Vendor | models.Filament | models.Spool) -> dict[str, Any]:
    """Capture an object's columns, extra field values (as stored JSON) and tag UIDs."""
    picture: dict[str, Any] = {}
    for column in COLUMNS[entity]:
        if column == "filament_id" and isinstance(obj, models.Spool):
            value = _related_id(obj, "filament", "filament_id")
        elif column == "vendor_id" and isinstance(obj, models.Filament):
            value = _related_id(obj, "vendor", "vendor_id")
        elif column == "archived":
            value = bool(getattr(obj, column))
        else:
            value = getattr(obj, column)
        picture[column] = _plain(value)
    for item in obj.extra:
        picture[f"extra.{item.key}"] = item.value
    if isinstance(obj, (models.Filament, models.Spool)):
        picture["tags"] = sorted(t.uid for t in obj.tags)
    return picture


def diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, list[Any]]:
    """Map every changed key to [old, new]. A key missing on one side is null there."""
    changes: dict[str, list[Any]] = {}
    for key in dict.fromkeys([*before, *after]):
        old, new = before.get(key), after.get(key)
        if old != new and not (isinstance(old, float) and isinstance(new, float) and abs(old - new) < 1e-9):  # noqa: PLR2004
            changes[key] = [old, new]
    return changes


def parse_date(value: str | None) -> datetime | None:
    """Turn a captured date back into a datetime."""
    return datetime.fromisoformat(value) if value else None
