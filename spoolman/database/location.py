"""Helper functions for the extra fields and ids of locations.

Locations are not rows: a location is the string in `Spool.location`. Its extra field values
are therefore addressed by name. Its id (`location_id`) is only a number for that name, handed
out the first time it is asked for, and kept through a rename.
"""

import sqlalchemy
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from spoolman.database import models
from spoolman.database.extra_field_query import add_where_clause_extra_field
from spoolman.extra_field_links import with_linked_fields
from spoolman.extra_field_registry import EntityType, ExtraFieldType, get_extra_fields


async def get_extra(db: AsyncSession, name: str) -> dict[str, str]:
    """Get the extra field values of a location. Empty if it has none."""
    stmt = select(models.LocationField.key, models.LocationField.value).where(models.LocationField.location == name)
    rows = await db.execute(stmt)
    return dict(rows.tuples().all())


async def update_extra(db: AsyncSession, name: str, extra: dict[str, str | None], *, commit: bool = True) -> None:
    """Merge extra field values into a location, the same way as for the other entities.

    Only the keys present are touched, and a null value removes the location's value.
    """
    extra = await with_linked_fields(db, EntityType.location, extra, await get_extra(db, name))
    await db.execute(
        sqlalchemy.delete(models.LocationField).where(
            models.LocationField.location == name,
            models.LocationField.key.in_(list(extra)),
        ),
    )
    db.add_all(
        [models.LocationField(location=name, key=k, value=v) for k, v in extra.items() if v is not None],
    )
    if commit:
        await db.commit()
    else:
        await db.flush()


async def find_by_extra(db: AsyncSession, extra_field_filters: dict[str, str]) -> list[str]:
    """Find the locations matching all extra field filters.

    Candidates are the locations of spools and those with extra field values, so that an empty
    shelf can be found by its values too.
    """
    candidates = sqlalchemy.union(
        select(models.Spool.location.label("name")).where(models.Spool.location.is_not(None)),
        select(models.LocationField.location.label("name")),
    ).subquery()
    stmt = select(candidates.c.name)

    fields = {field.key: field for field in await get_extra_fields(db, EntityType.location)}
    for field_key, value in extra_field_filters.items():
        field = fields.get(field_key)
        if field is None:
            continue
        stmt = add_where_clause_extra_field(
            stmt=stmt,
            link_column=candidates.c.name,
            id_select=select(models.LocationField.location),
            field_table=models.LocationField,
            field_key=field_key,
            field_type=field.field_type,
            value=value,
            multi_choice=field.multi_choice if field.field_type == ExtraFieldType.choice else None,
        )

    rows = await db.execute(stmt)
    return sorted(row[0] for row in rows.all() if row[0] != "")


async def rename(db: AsyncSession, current_name: str, new_name: str) -> None:
    """Move the id and extra field values of a location to its new name. Does not commit.

    Renaming onto a location that already has values merges the two; where both have a value
    for a field, the target keeps its own. The ids of both locations are kept.
    """
    await _rename_id(db, current_name, new_name)
    source = await get_extra(db, current_name)
    if not source or current_name == new_name:
        return
    merged = {**source, **await get_extra(db, new_name)}

    # Both names are deleted before inserting: on a case-insensitive database they can be the
    # same rows, when only the case changes.
    await db.execute(
        sqlalchemy.delete(models.LocationField).where(
            models.LocationField.location.in_([current_name, new_name]),
        ),
    )
    db.add_all([models.LocationField(location=new_name, key=k, value=v) for k, v in merged.items()])


async def clear_extra_field(db: AsyncSession, key: str) -> None:
    """Delete all extra fields with a specific key."""
    await db.execute(
        sqlalchemy.delete(models.LocationField).where(models.LocationField.key == key),
    )
    await db.commit()


async def _rename_id(db: AsyncSession, current_name: str, new_name: str) -> None:
    # Every number of the old name moves to the new one. On a merge the target keeps its own
    # numbers too, so the labels printed for either location still open the merged one.
    await db.execute(
        sqlalchemy.update(models.LocationId).where(models.LocationId.name == current_name).values(name=new_name),
    )


async def find_names(db: AsyncSession) -> list[str]:
    """Find every location in use: the locations of spools and those with extra field values."""
    candidates = sqlalchemy.union(
        select(models.Spool.location.label("name")).where(models.Spool.location.is_not(None)),
        select(models.LocationField.location.label("name")),
    )
    rows = await db.execute(candidates)
    return [row[0] for row in rows.all() if row[0] != ""]


async def ensure_ids(db: AsyncSession, names: list[str]) -> dict[str, int]:
    """Get the id of each location name, handing out a new one where a name has none yet."""
    ids = await _lookup_ids(db, names)
    missing = [name for name in dict.fromkeys(names) if name not in ids]
    if not missing:
        return ids
    # Two requests numbering the same name at once both succeed; the name then has two ids,
    # both of which open it, and the lower one is the one listed.
    db.add_all([models.LocationId(name=name) for name in missing])
    await db.commit()
    return await _lookup_ids(db, names)


async def _lookup_ids(db: AsyncSession, names: list[str]) -> dict[str, int]:
    """Map each name to its lowest id; names without one are left out."""
    if not names:
        return {}
    rows = (
        await db.execute(select(models.LocationId.id, models.LocationId.name).where(models.LocationId.name.in_(names)))
    ).all()
    exact: dict[str, int] = {}
    folded: dict[str, int] = {}
    for id_, name in rows:
        exact[name] = min(id_, exact.get(name, id_))
        folded[name.casefold()] = min(id_, folded.get(name.casefold(), id_))
    ids: dict[str, int] = {}
    for name in names:
        # A case-insensitive database matches a name whose case differs.
        id_ = exact.get(name, folded.get(name.casefold()))
        if id_ is not None:
            ids[name] = id_
    return ids


async def all_ids(db: AsyncSession) -> list[tuple[int, str]]:
    """Get every (id, name) pair, ordered by id."""
    rows = await db.execute(select(models.LocationId.id, models.LocationId.name).order_by(models.LocationId.id))
    return [(id_, name) for id_, name in rows.tuples().all()]


async def get_name(db: AsyncSession, location_id: int) -> str | None:
    """Get the name of the location with this id, or None if no location has it."""
    row = await db.get(models.LocationId, location_id)
    return row.name if row is not None else None
