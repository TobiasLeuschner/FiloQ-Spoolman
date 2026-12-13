"""Linked extra fields: a write to one field of an entity is copied to another.

Different programs store the same fact under different keys: a SpoolmanScale writes the drying
date of a spool to ``last_dried``, the FiloQ app to ``filoq_last_dried``. The user can link such
fields in the settings, in both directions or only in one.

The links live in the ``extra_field_links`` setting: per entity type a list of
``{"a": key, "b": key, "direction": "both" | "a_to_b" | "b_to_a"}``. Links form chains: with
a linked to b and b to c, a write to a reaches c, as far as the directions allow.

Text, datetime and boolean fields can be mixed. A boolean then means "the other field has a
value": it follows the others, but says nothing about which value they have, so switching it by
hand leaves them alone. Any other type can only be linked with its own kind.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from enum import Enum
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, TypeAdapter
from pydantic import ValidationError as PydanticValidationError

from spoolman.database import setting as db_setting
from spoolman.extra_field_registry import (
    EntityType,
    ExtraField,
    ExtraFieldType,
    get_extra_fields,
    validate_extra_field_value,
)
from spoolman.settings import parse_setting

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

SETTING_KEY = "extra_field_links"

_MIXABLE_TYPES = frozenset({ExtraFieldType.text, ExtraFieldType.datetime, ExtraFieldType.boolean})


class LinkDirection(Enum):
    both = "both"
    a_to_b = "a_to_b"
    b_to_a = "b_to_a"


class FieldLink(BaseModel):
    a: str
    b: str
    direction: LinkDirection = LinkDirection.both


_links_adapter = TypeAdapter(list[FieldLink])


def _compatible(a: ExtraField, b: ExtraField) -> bool:
    """Whether values can be copied between two fields."""
    if a.field_type in _MIXABLE_TYPES and b.field_type in _MIXABLE_TYPES:
        return True
    return a.field_type == b.field_type and bool(a.multi_choice) == bool(b.multi_choice) and a.unit == b.unit


async def validate_links_setting(db: AsyncSession, key: str, value: str) -> None:  # noqa: C901
    """Validate a value written to the ``extra_field_links`` setting. Does nothing for other keys.

    Raises:
        ValueError: If it is malformed, or links fields that don't exist or don't fit together.

    """
    if key != SETTING_KEY:
        return
    for entity_name, entries in json.loads(value).items():
        try:
            entity_type = EntityType(entity_name)
        except ValueError:
            raise ValueError(f"Unknown entity type {entity_name!r}.") from None
        try:
            links = _links_adapter.validate_python(entries)
        except PydanticValidationError as e:
            raise ValueError(f"The links of {entity_name} are not valid: {e}") from None

        fields = {field.key: field for field in await get_extra_fields(db, entity_type)}
        seen: set[frozenset[str]] = set()
        for link in links:
            for field_key in (link.a, link.b):
                if field_key not in fields:
                    raise ValueError(f"Unknown extra field {field_key}.")
            if link.a == link.b:
                raise ValueError(f"Extra field {link.a} can't be linked with itself.")
            if frozenset((link.a, link.b)) in seen:
                raise ValueError(f"Extra fields {link.a} and {link.b} are linked more than once.")
            seen.add(frozenset((link.a, link.b)))
            if not _compatible(fields[link.a], fields[link.b]):
                raise ValueError(f"Extra fields {link.a} and {link.b} can't be linked, their types differ.")


async def _get_links(db: AsyncSession, entity_type: EntityType) -> list[FieldLink]:
    links = await db_setting.get_value(db, SETTING_KEY)
    try:
        return _links_adapter.validate_python(links.get(entity_type.value, []) if isinstance(links, dict) else [])
    except PydanticValidationError:
        # Writes to the setting are validated, but a broken one must not make entities read-only.
        logger.warning("Ignoring the extra field links of %s, they are not valid.", entity_type.name)
        return []


async def remove_field(db: AsyncSession, entity_type: EntityType, key: str) -> None:
    """Drop the links of a deleted field, so a later field with the same key isn't linked by surprise."""
    links = await _get_links(db, entity_type)
    remaining = [link for link in links if key not in (link.a, link.b)]
    if len(remaining) == len(links):
        return
    setting = await db_setting.get_value(db, SETTING_KEY)
    setting[entity_type.value] = [link.model_dump(mode="json") for link in remaining]
    await db_setting.update(db=db, definition=parse_setting(SETTING_KEY), value=json.dumps(setting))


def _decode(value: str | None) -> Any:  # noqa: ANN401
    """Decode a stored value. Every way of spelling "no value" becomes None."""
    data = None if value is None else json.loads(value)
    if isinstance(data, str) and not data.strip():
        return None
    if isinstance(data, list) and all(item is None for item in data):
        return None
    return data


def _to_iso(value: str) -> str:
    """Spell a date the way the clients store it: UTC, milliseconds, Z. Filters compare it as text.

    A date without an offset is taken as UTC, one without a time as midnight.
    """
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00").replace("z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _instant(value: str | None) -> str:
    """Get a sortable spelling of the date a value holds, empty if it holds none."""
    data = _decode(value)
    try:
        return _to_iso(data) if isinstance(data, str) else ""
    except (ValueError, OverflowError):
        return ""


def _convert(source: ExtraField, target: ExtraField, value: str | None) -> str | None:
    """Convert a value of one field to what the other stores, None being no value.

    Raises:
        ValueError: If the target can't hold the value.

    """
    data = _decode(value)
    if target.field_type == ExtraFieldType.boolean and source.field_type != ExtraFieldType.boolean:
        return json.dumps(data is not None)
    if source.field_type == ExtraFieldType.boolean and target.field_type != ExtraFieldType.boolean:
        raise ValueError("A boolean doesn't say what the value is.")
    if value is None or data is None:
        return None
    if source.field_type != target.field_type:  # text and datetime
        try:
            value = json.dumps(_to_iso(data))
        except (ValueError, OverflowError):
            if target.field_type == ExtraFieldType.datetime:
                raise ValueError("Not a date.") from None
    validate_extra_field_value(target, value)
    return value


def _targets(links: Iterable[FieldLink], key: str, *, any_direction: bool = False) -> list[str]:
    """Get the fields a field is copied to directly."""
    targets = [link.b for link in links if link.a == key and (any_direction or link.direction != LinkDirection.b_to_a)]
    targets += [link.a for link in links if link.b == key and (any_direction or link.direction != LinkDirection.a_to_b)]
    return targets


def _reachable(links: Iterable[FieldLink], key: str, *, any_direction: bool = False) -> set[str]:
    """Get all fields connected to a field, directly or through others, without the field itself."""
    found = {key}
    queue = [key]
    while queue:
        for target in _targets(links, queue.pop(), any_direction=any_direction):
            if target not in found:
                found.add(target)
                queue.append(target)
    return found - {key}


def _pick_sources(
    links: list[FieldLink],
    fields: Mapping[str, ExtraField],
    written: Mapping[str, str | None],
    current: Mapping[str, str],
) -> list[str]:
    """Pick the written fields whose values others take over, the one that counts most first.

    A client may send back every field it knows with only one of them edited, so next to other
    fields it is linked with, a value only counts if it differs from the stored one.
    """
    sources = [
        key
        for key in written
        if key in fields
        and (
            _reachable(links, key, any_direction=True).isdisjoint(written)
            or _decode(written[key]) != _decode(current.get(key))
        )
    ]
    # Several linked ones were edited at once: a value beats a mere yes or no, and any value beats
    # none. Then the one the other follows counts, and then the later date: a client that sends
    # every field back from an outdated copy repeats an old date next to the one just entered.
    return sorted(
        sources,
        key=lambda key: (
            fields[key].field_type != ExtraFieldType.boolean,
            _decode(written[key]) is not None,
            len(_reachable(links, key)),
            _instant(written[key]),
        ),
        reverse=True,
    )


async def with_linked_fields(
    db: AsyncSession,
    entity_type: EntityType,
    written: Mapping[str, str | None],
    current: Mapping[str, str] | None = None,
) -> dict[str, str | None]:
    """Extend extra field values about to be written with those of the fields linked to them.

    Args:
        db: Database session.
        entity_type: The type of the entity being written.
        written: The values in the request, already validated. None clears a value.
        current: The values the entity has stored, if it exists already.

    Returns:
        dict[str, str | None]: The values to write, including the ones in the request.

    """
    result = dict(written)
    links = await _get_links(db, entity_type) if written else []
    if not links:
        return result
    fields = {field.key: field for field in await get_extra_fields(db, entity_type)}
    links = [link for link in links if link.a in fields and link.b in fields]
    settled: set[str] = set()
    for source in _pick_sources(links, fields, written, current or {}):
        if source in settled:
            continue
        settled.add(source)
        queue = [source]
        while queue:
            for target in _targets(links, queue.pop()):
                if target in settled:
                    continue
                try:
                    result[target] = _convert(fields[source], fields[target], written[source])
                except ValueError as e:
                    logger.debug("Not copying extra field %s to %s: %s", source, target, e)
                    continue
                settled.add(target)
                queue.append(target)
    return result
