"""Running an import: the preview, the import itself, and undoing it.

The preview runs the complete import in a transaction and rolls it back, so what it reports is
exactly what the import does, database checks included. The import runs the same code and
commits once: either every valid row is written or, when a row is invalid and invalid rows are
not to be skipped, nothing is.

An empty cell leaves a value as it is; it never clears one.
"""

# ruff: noqa: C901, PLR0912, PLR0915, PERF203

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import sqlalchemy
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from spoolman import context as change_context
from spoolman.database import filament as db_filament
from spoolman.database import location as db_location
from spoolman.database import models, snapshots, spool_event
from spoolman.database import spool as db_spool
from spoolman.database import tag as db_tag
from spoolman.database import vendor as db_vendor
from spoolman.exceptions import ItemCreateError, ItemNotFoundError, TagConflictError
from spoolman.export import FORMULA_PREFIXES
from spoolman.extra_field_registry import EntityType, ExtraFieldType, get_extra_fields, validate_extra_field_value
from spoolman.importer import fields, parse
from spoolman.tags import normalize_uid

logger = logging.getLogger(__name__)

ON_EXISTING: Final = ("skip", "update", "create")
WEIGHT_UNITS: Final = ("g", "kg")
MAX_REPORTED_ROWS: Final = 1000

CREATE: Final = "create"
UPDATE: Final = "update"
UNCHANGED: Final = "unchanged"
SKIP: Final = "skip"
ERROR: Final = "error"

# Used when a new filament's density is not in the file. Grams per cubic centimetre.
DENSITIES: Final = {
    "PLA": 1.24,
    "PETG": 1.27,
    "PET": 1.38,
    "ABS": 1.04,
    "ASA": 1.07,
    "TPU": 1.21,
    "PA": 1.14,
    "PC": 1.20,
    "PVA": 1.23,
    "HIPS": 1.04,
    "PP": 0.9,
}
DEFAULT_DENSITY: Final = 1.24
DEFAULT_DIAMETER: Final = 1.75


class ImportFailedError(ValueError):
    """The import cannot run at all: unreadable file, bad options or mapping."""


class RevertConflictError(Exception):
    """An import cannot be reverted because what it wrote has changed since."""

    def __init__(self, conflicts: list[str]) -> None:
        """Keep the reasons."""
        super().__init__("; ".join(conflicts))
        self.conflicts = conflicts


@dataclass
class Options:
    """How to read the file and what to do with it."""

    entity: str
    mapping: dict[str, str] | None = None
    delimiter: str | None = "auto"
    encoding: str | None = "auto"
    number_format: str = "auto"
    date_format: str = "auto"
    weight_unit: str = "g"
    time_zone: str = "UTC"
    on_existing: str = "update"
    create_missing: bool = True
    skip_invalid: bool = False
    filename: str | None = None


@dataclass
class RowResult:
    """What happens to one line."""

    line: int
    action: str
    entity_id: int | str | None = None
    label: str | None = None
    changes: dict[str, list[Any]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class Result:
    """What an import did, or would do."""

    entity: str
    encoding: str
    delimiter: str
    number_format: str
    headers: list[str]
    mapping: dict[str, str]
    ignored_columns: list[str]
    total_rows: int
    summary: dict[str, int]
    references_created: dict[str, int]
    rows: list[RowResult]
    rows_truncated: bool = False
    applied: bool = False
    batch_id: int | None = None


@dataclass
class _Journal:
    """Everything written, to undo it and to tell websocket listeners."""

    items: list[models.ImportItem] = field(default_factory=list)
    created: list[tuple[str, Any]] = field(default_factory=list)
    updated: list[tuple[str, Any]] = field(default_factory=list)

    def add_created(self, entity: str, obj: Any, key: str, line: int | None, after: dict | None) -> None:  # noqa: ANN401
        self.created.append((entity, obj))
        self.items.append(
            models.ImportItem(
                entity=entity,
                entity_key=key,
                action="created",
                line=line,
                after=json.dumps(after, default=str) if after is not None else None,
            ),
        )

    def add_updated(self, entity: str, obj: Any, key: str, line: int, changes: dict[str, list[Any]]) -> None:  # noqa: ANN401
        self.updated.append((entity, obj))
        self.items.append(
            models.ImportItem(
                entity=entity,
                entity_key=key,
                action="updated",
                line=line,
                before=json.dumps({k: v[0] for k, v in changes.items()}, default=str),
                after=json.dumps({k: v[1] for k, v in changes.items()}, default=str),
            ),
        )


class _RowError(Exception):
    pass


def _check_options(options: Options) -> ZoneInfo | timezone:
    if options.entity not in fields.ENTITIES:
        raise ImportFailedError(f"entity must be one of: {', '.join(fields.ENTITIES)}.")
    if options.on_existing not in ON_EXISTING:
        raise ImportFailedError(f"on_existing must be one of: {', '.join(ON_EXISTING)}.")
    if options.number_format not in parse.NUMBER_FORMATS:
        raise ImportFailedError(f"number_format must be one of: {', '.join(parse.NUMBER_FORMATS)}.")
    if options.date_format not in parse.DATE_FORMATS:
        raise ImportFailedError(f"date_format must be one of: {', '.join(parse.DATE_FORMATS)}.")
    if options.weight_unit not in WEIGHT_UNITS:
        raise ImportFailedError("weight_unit must be g or kg.")
    try:
        return ZoneInfo(options.time_zone) if options.time_zone and options.time_zone != "UTC" else timezone.utc
    except (ZoneInfoNotFoundError, ValueError):
        raise ImportFailedError(f"Unknown time zone {options.time_zone}.") from None


class _Reader:
    """Turns the cells of one row into typed values."""

    def __init__(self, options: Options, number_format: str, zone: ZoneInfo | timezone) -> None:
        self.options = options
        self.number_format = number_format
        self.zone = zone

    def value(self, target: fields.Target, text: str) -> Any:  # noqa: ANN401, PLR0911
        kind = target.kind
        if kind == "text":
            if target.max_length and len(text) > target.max_length:
                raise parse.ParseError(f"is longer than {target.max_length} characters")
            return text
        if kind in ("weight", "number", "money"):
            if kind == "weight":
                value = parse.weight(text, self.number_format, self.options.weight_unit)
            else:
                value, _ = parse.number(text, self.number_format)
            if value < 0:
                raise parse.ParseError("must not be negative")
            return value
        if kind in ("integer", "id"):
            value = parse.integer(text, self.number_format)
            if kind == "id" and value < 1:
                raise parse.ParseError("is not a valid id")
            return value
        if kind == "date":
            return parse.date_time(text, self.options.date_format, self.zone)
        if kind == "boolean":
            return parse.boolean(text)
        if kind == "color":
            return parse.color(text)
        if kind == "colors":
            value = parse.colors(text)
            if target.max_length and len(value) > target.max_length:
                raise parse.ParseError(f"is longer than {target.max_length} characters")
            return value
        if kind == "enum":
            lowered = text.strip().lower()
            if lowered not in target.options:
                raise parse.ParseError(f"must be one of: {', '.join(target.options)}")
            return lowered
        if kind == "tags":
            try:
                return [normalize_uid(uid) for uid in parse.items(text)]
            except ValueError as exc:
                raise parse.ParseError(str(exc)) from None
        if kind == "extra":
            return self.extra(target, text)  # noqa: S610 - not Django
        raise parse.ParseError(f"unknown kind {kind}")

    def extra(self, target: fields.Target, text: str) -> str:
        """Return the stored JSON of an extra field value."""
        spec = target.extra
        assert spec is not None  # noqa: S101
        # The exports write the stored JSON; accept it back as it is.
        try:
            validate_extra_field_value(spec, text)
        except ValueError:
            pass
        else:
            return text
        kind = spec.field_type
        value: Any
        if kind == ExtraFieldType.text:
            value = text
        elif kind == ExtraFieldType.integer:
            value = parse.integer(text, self.number_format)
        elif kind == ExtraFieldType.float:
            value, _ = parse.number(text, self.number_format)
        elif kind == ExtraFieldType.boolean:
            value = parse.boolean(text)
        elif kind == ExtraFieldType.datetime:
            value = parse.date_time(text, self.options.date_format, self.zone).isoformat() + "Z"
        elif kind == ExtraFieldType.choice:
            value = parse.items(text) if spec.multi_choice else text
        elif kind in (ExtraFieldType.integer_range, ExtraFieldType.float_range):
            parts = [p.strip() for p in text.replace("..", "|").replace("\u2013", "|").replace(";", "|").split("|")]
            if len(parts) == 1 and parts[0].count("-") == 1 and not parts[0].startswith("-"):
                parts = parts[0].split("-")
            if len(parts) != 2:  # noqa: PLR2004
                raise parse.ParseError("must be a range like 200-220")
            convert = (
                (lambda p: parse.integer(p, self.number_format))
                if kind == ExtraFieldType.integer_range
                else (lambda p: parse.number(p, self.number_format)[0])
            )
            value = [convert(p) if p else None for p in parts]
        else:
            raise parse.ParseError(f"unknown field type {kind}")
        encoded = json.dumps(value)
        try:
            validate_extra_field_value(spec, encoded)
        except ValueError as exc:
            raise parse.ParseError(str(exc)) from None
        return encoded


class _Importer:
    """One run over a file."""

    def __init__(self, db: AsyncSession, options: Options, reader: _Reader) -> None:
        self.db = db
        self.options = options
        self.reader = reader
        self.journal = _Journal()
        self.references = {"vendor": 0, "filament": 0}
        self.vendors: dict[str, models.Vendor] = {}
        self.filaments: list[models.Filament] = []
        self.seen_ids: set[Any] = set()
        self.seen_tags: set[str] = set()

    async def load(self) -> None:
        vendors = (await self.db.execute(sqlalchemy.select(models.Vendor).order_by(models.Vendor.id))).scalars()
        for vendor in vendors:
            self.vendors.setdefault((vendor.name or "").casefold(), vendor)
        self.filaments = list(
            (
                await self.db.execute(
                    sqlalchemy.select(models.Filament)
                    .options(selectinload(models.Filament.vendor))
                    .order_by(models.Filament.id),
                )
            ).scalars(),
        )

    async def get(self, model: type, key: int) -> Any:  # noqa: ANN401
        """Load one object with what labels and snapshots read, so nothing loads lazily."""
        statement = sqlalchemy.select(model).where(model.id == key)
        if model is models.Spool:
            statement = statement.options(joinedload(models.Spool.filament).joinedload(models.Filament.vendor))
        elif model is models.Filament:
            statement = statement.options(joinedload(models.Filament.vendor))
        return (await self.db.execute(statement)).unique().scalar_one_or_none()

    # References.

    async def vendor_by_name(self, name: str, row: RowResult) -> models.Vendor:
        vendor = self.vendors.get(name.casefold())
        if vendor is not None:
            return vendor
        if not self.options.create_missing:
            raise _RowError(f"There is no vendor '{name}'.")
        vendor = await db_vendor.create(db=self.db, name=name, commit=False)
        self.vendors[name.casefold()] = vendor
        self.references["vendor"] += 1
        self.journal.add_created("vendor", vendor, str(vendor.id), None, snapshots.take("vendor", vendor))
        row.warnings.append(f"Vendor '{name}' is created.")
        return vendor

    def find_filament(self, values: dict[str, Any], prefix: str) -> models.Filament | None:
        name = values.get(f"{prefix}name")
        material = values.get(f"{prefix}material")
        vendor_name = values.get(f"{prefix}vendor.name")
        color = values.get(f"{prefix}color_hex")
        external_id = values.get(f"{prefix}external_id")
        if external_id:
            for candidate in self.filaments:
                if candidate.external_id == external_id:
                    return candidate
        if not (name or material):
            return None
        for candidate in self.filaments:
            if name is not None and (candidate.name or "").casefold() != name.casefold():
                continue
            if material is not None and (candidate.material or "").casefold() != material.casefold():
                continue
            if vendor_name is not None:
                candidate_vendor = candidate.vendor.name if candidate.vendor is not None else ""
                if (candidate_vendor or "").casefold() != vendor_name.casefold():
                    continue
            if color is not None and (candidate.color_hex or "").upper() != color.upper():
                continue
            return candidate
        return None

    async def filament_id_for_vendor(self, values: dict[str, Any], prefix: str, row: RowResult) -> int | None:
        vendor_id = values.get(f"{prefix}vendor.id")
        if vendor_id is not None:
            if await self.get(models.Vendor, vendor_id) is None:
                raise _RowError(f"There is no vendor with ID {vendor_id}.")
            return vendor_id
        name = values.get(f"{prefix}vendor.name")
        if name:
            return (await self.vendor_by_name(name, row)).id
        return None

    def filament_columns(self, values: dict[str, Any], prefix: str) -> dict[str, Any]:
        own = {t.key for t in fields._FILAMENT_OWN}  # noqa: SLF001
        return {k[len(prefix) :]: v for k, v in values.items() if k.startswith(prefix) and k[len(prefix) :] in own}

    async def new_filament(self, values: dict[str, Any], prefix: str, row: RowResult) -> models.Filament:
        data = self.filament_columns(values, prefix)
        material = data.get("material")
        if "density" not in data:
            key = (material or "").upper().split(" ")[0]
            data["density"] = DENSITIES.get(key, DEFAULT_DENSITY)
            row.warnings.append(f"Density {data['density']} g/cm³ assumed.")
        if "diameter" not in data:
            data["diameter"] = DEFAULT_DIAMETER
        vendor_id = await self.filament_id_for_vendor(values, prefix, row)
        extra = {k[6:]: v for k, v in values.items() if k.startswith("extra.")} if not prefix else {}
        filament = await db_filament.create(db=self.db, vendor_id=vendor_id, extra=extra, commit=False, **data)
        self.filaments.append(filament)
        return filament

    # Rows.

    async def row(self, line: int, values: dict[str, Any]) -> RowResult:
        row = RowResult(line=line, action=ERROR)
        handler: Callable[[RowResult, dict[str, Any]], Awaitable[None]] = getattr(self, f"_{self.options.entity}")
        try:
            await handler(row, values)
        except _RowError as exc:
            row.action = ERROR
            row.errors.append(str(exc))
        return row

    def claim(self, key: Any, what: str) -> None:  # noqa: ANN401
        if key in self.seen_ids:
            raise _RowError(f"{what} appears in an earlier line of this file.")
        self.seen_ids.add(key)

    def check_tags(self, uids: list[str]) -> None:
        for uid in uids:
            if uid in self.seen_tags:
                raise _RowError(f"Tag {uid} appears in an earlier line of this file.")
        self.seen_tags.update(uids)

    async def link_tags(self, entity: str, obj: Any, uids: list[str]) -> None:  # noqa: ANN401
        for uid in uids:
            try:
                if entity == "spool":
                    await db_tag.link_spool(db=self.db, spool_id=obj.id, uid=uid, commit=False)
                else:
                    await db_tag.link_filament(db=self.db, filament_id=obj.id, uid=uid, commit=False)
            except TagConflictError as exc:
                raise _RowError(str(exc)) from None

    async def precheck_tags(self, uids: list[str], entity: str, own_id: int | None) -> None:
        if not uids:
            return
        rows = await self.db.execute(
            sqlalchemy.select(models.Tag.uid, models.Tag.spool_id, models.Tag.filament_id).where(
                models.Tag.uid.in_(uids),
            ),
        )
        for uid, spool_id, filament_id in rows.all():
            holder = spool_id if entity == "spool" else filament_id
            if own_id is None or holder != own_id:
                raise _RowError(f"Tag {uid} is already linked to something else.")

    def extras(self, values: dict[str, Any]) -> dict[str, str]:
        return {k[6:]: v for k, v in values.items() if k.startswith("extra.")}

    def decide(self, row: RowResult, existing: Any) -> str:  # noqa: ANN401
        if existing is None:
            return CREATE
        if self.options.on_existing == "skip":
            row.action, row.entity_id = SKIP, existing.id
            row.warnings.append("Already exists; skipped.")
            return SKIP
        if self.options.on_existing == "create":
            return CREATE
        return UPDATE

    async def apply_update(
        self,
        row: RowResult,
        entity: str,
        obj: Any,  # noqa: ANN401
        update: Callable[..., Awaitable[Any]],
        data: dict[str, Any],
        tags: list[str],
    ) -> None:
        before = snapshots.take(entity, obj)
        if data:
            await update(db=self.db, data=data, commit=False, **{f"{entity}_id": obj.id})
        await self.link_tags(entity, obj, [t for t in tags if t not in before.get("tags", [])])
        await self.db.flush()
        changes = snapshots.diff(before, snapshots.take(entity, obj))
        row.entity_id = obj.id
        row.changes = changes
        if not changes:
            row.action = UNCHANGED
            return
        row.action = UPDATE
        self.journal.add_updated(entity, obj, str(obj.id), row.line, changes)

    async def _vendor(self, row: RowResult, values: dict[str, Any]) -> None:
        existing = None
        if "id" in values:
            existing = await self.get(models.Vendor, values["id"])
            if existing is None:
                raise _RowError(f"There is no vendor with ID {values['id']}.")
        elif values.get("name"):
            existing = self.vendors.get(values["name"].casefold())
        row.label = values.get("name") or (existing.name if existing else None)
        if existing is not None:
            self.claim(("vendor", existing.id), f"Vendor {existing.id}")
        action = self.decide(row, existing)
        data = {k: v for k, v in values.items() if k in ("name", "comment", "empty_spool_weight", "external_id")}
        extra = self.extras(values)
        if action == CREATE:
            if not values.get("name"):
                raise _RowError("A name is required.")
            vendor = await db_vendor.create(db=self.db, extra=extra, commit=False, **data)
            self.vendors.setdefault(vendor.name.casefold(), vendor)
            row.action, row.entity_id = CREATE, vendor.id
            self.journal.add_created("vendor", vendor, str(vendor.id), row.line, snapshots.take("vendor", vendor))
        elif action == UPDATE:
            if extra:
                data["extra"] = extra
            await self.apply_update(row, "vendor", existing, db_vendor.update, data, [])

    async def _filament(self, row: RowResult, values: dict[str, Any]) -> None:
        existing = None
        if "id" in values:
            existing = await self.get(models.Filament, values["id"])
            if existing is None:
                raise _RowError(f"There is no filament with ID {values['id']}.")
        else:
            existing = self.find_filament(values, "")
        row.label = " ".join(
            str(p) for p in (values.get("vendor.name"), values.get("name"), values.get("material")) if p
        ) or (existing.name if existing else None)
        if existing is not None:
            self.claim(("filament", existing.id), f"Filament {existing.id}")
        tags = values.get("tags") or []
        self.check_tags(tags)
        action = self.decide(row, existing)
        if action == SKIP:
            return
        await self.precheck_tags(tags, "filament", existing.id if action == UPDATE else None)
        if action == CREATE:
            if not (values.get("name") or values.get("material")):
                raise _RowError("A name or a material is required.")
            filament = await self.new_filament(values, "", row)
            await self.link_tags("filament", filament, tags)
            row.action, row.entity_id = CREATE, filament.id
            self.journal.add_created("filament", filament, str(filament.id), row.line, None)
            return
        data = self.filament_columns(values, "")
        vendor_id = await self.filament_id_for_vendor(values, "", row)
        if vendor_id is not None:
            data["vendor_id"] = vendor_id
        if extra := self.extras(values):
            data["extra"] = extra
        await self.apply_update(row, "filament", existing, db_filament.update, data, tags)

    async def spool_filament(self, values: dict[str, Any], row: RowResult) -> models.Filament | None:
        if "filament.id" in values:
            filament = await self.get(models.Filament, values["filament.id"])
            if filament is None:
                raise _RowError(f"There is no filament with ID {values['filament.id']}.")
            return filament
        if not any(k.startswith("filament.") for k in values):
            return None
        filament = self.find_filament(values, "filament.")
        if filament is not None:
            return filament
        if not (values.get("filament.name") or values.get("filament.material")):
            raise _RowError("The filament needs a name or a material.")
        if not self.options.create_missing:
            raise _RowError("No matching filament exists.")
        filament = await self.new_filament(values, "filament.", row)
        self.references["filament"] += 1
        self.journal.add_created("filament", filament, str(filament.id), None, None)
        row.warnings.append(f"Filament '{filament.name or filament.material}' is created.")
        return filament

    async def _spool(self, row: RowResult, values: dict[str, Any]) -> None:
        tags = values.get("tags") or []
        existing = None
        if "id" in values:
            existing = await self.get(models.Spool, values["id"])
            if existing is None:
                raise _RowError(f"There is no spool with ID {values['id']}.")
        elif tags:
            holders = await self.db.execute(
                sqlalchemy.select(models.Tag.spool_id).where(
                    models.Tag.uid.in_(tags), models.Tag.spool_id.is_not(None)
                ),
            )
            ids = {i for (i,) in holders.all()}
            if len(ids) > 1:
                raise _RowError("The tags belong to different spools.")
            if ids:
                existing = await self.get(models.Spool, ids.pop())
        if existing is not None:
            self.claim(("spool", existing.id), f"Spool {existing.id}")
        self.check_tags(tags)
        if "used_weight" in values and "remaining_weight" in values:
            row.warnings.append("Both used and remaining weight are given; the used weight is imported.")
            del values["remaining_weight"]
        action = self.decide(row, existing)
        if action == SKIP:
            return
        await self.precheck_tags(tags, "spool", existing.id if action == UPDATE else None)
        filament = await self.spool_filament(values, row)
        own = (
            "initial_weight",
            "remaining_weight",
            "used_weight",
            "spool_weight",
            "price",
            "location",
            "lot_nr",
            "comment",
            "first_used",
            "last_used",
            "archived",
        )
        data = {k: v for k, v in values.items() if k in own}
        extra = self.extras(values)
        if action == CREATE:
            if filament is None:
                raise _RowError("Which filament? Give filament.id, or the filament's name or material.")
            if "remaining_weight" in data and "initial_weight" not in data and not filament.weight:
                # Inventory lists often only say what is left. Without a full weight anywhere, the
                # spool starts with what is left, rather than the line being refused.
                data["initial_weight"] = data["remaining_weight"]
                row.warnings.append("No initial weight is known; the remaining weight is taken as the initial one.")
            try:
                spool = await db_spool.create(db=self.db, filament_id=filament.id, extra=extra, commit=False, **data)
            except (ValueError, ItemCreateError) as exc:
                raise _RowError(str(exc)) from None
            if "registered" in values:
                spool.registered = values["registered"]
            await self.link_tags("spool", spool, tags)
            await self.db.flush()
            row.action, row.entity_id = CREATE, spool.id
            row.label = spool_event.spool_label(spool)
            self.journal.add_created("spool", spool, str(spool.id), row.line, None)
            return
        if filament is not None and filament.id != existing.filament_id:
            data["filament_id"] = filament.id
        if "registered" in values:
            data["registered"] = values["registered"]
        if extra:
            data["extra"] = extra
        try:
            await self.apply_update(row, "spool", existing, db_spool.update, data, tags)
        except (ValueError, ItemCreateError) as exc:
            raise _RowError(str(exc)) from None
        row.label = spool_event.spool_label(existing)

    async def _location(self, row: RowResult, values: dict[str, Any]) -> None:
        name = values.get("name")
        if not name:
            raise _RowError("A name is required.")
        row.label = name
        self.claim(("location", name.casefold()), f"Location {name}")
        extra = self.extras(values)
        if not extra:
            row.action = UNCHANGED
            row.warnings.append("No extra field values to import.")
            return
        known = {n.casefold(): n for n in await db_location.find_names(self.db)}
        existing = known.get(name.casefold())
        if existing is not None and self.options.on_existing == "skip":
            row.action = SKIP
            return
        target = existing or name
        before_all = await db_location.get_extra(self.db, target)
        before = {f"extra.{k}": before_all.get(k) for k in extra}
        await db_location.update_extra(self.db, target, dict(extra), commit=False)
        after = {f"extra.{k}": v for k, v in extra.items()}
        changes = snapshots.diff(before, after)
        row.entity_id = target
        row.changes = changes
        if not changes:
            row.action = UNCHANGED
            return
        row.action = UPDATE if existing is not None else CREATE
        self.journal.add_updated("location", None, target, row.line, changes)


async def _extra_fields(db: AsyncSession, entity: str) -> list:
    return await get_extra_fields(db, EntityType(entity))


async def describe(db: AsyncSession, entity: str) -> list[fields.Target]:
    """List the targets of an entity."""
    if entity not in fields.ENTITIES:
        raise ImportFailedError(f"entity must be one of: {', '.join(fields.ENTITIES)}.")
    return fields.targets(entity, await _extra_fields(db, entity))


async def run(db: AsyncSession, content: bytes, options: Options, *, apply: bool) -> Result:
    """Preview (apply=False) or execute an import. Commits only when it applies."""
    zone = _check_options(options)
    try:
        table = parse.read(content, encoding=options.encoding, delimiter=options.delimiter)
    except parse.ParseError as exc:
        raise ImportFailedError(str(exc)) from None
    available = await describe(db, options.entity)
    by_key = {t.key: t for t in available}
    if options.mapping is None:
        mapping = fields.auto_map(table.headers, available)
    else:
        mapping = {}
        used: set[str] = set()
        for header, key in options.mapping.items():
            if not key:
                continue
            if header not in table.headers:
                raise ImportFailedError(f"The file has no column '{header}'.")
            if key not in by_key:
                raise ImportFailedError(f"'{key}' cannot be imported into a {options.entity}.")
            if key in used:
                raise ImportFailedError(f"Two columns are mapped to '{key}'.")
            used.add(key)
            mapping[header] = key
    if not mapping:
        raise ImportFailedError("No column is mapped to anything that can be imported.")
    if options.entity == "location" and "name" not in mapping.values():
        raise ImportFailedError("A column must hold the location's name.")
    columns = [(i, header, by_key[mapping[header]]) for i, header in enumerate(table.headers) if header in mapping]

    number_format = options.number_format
    if number_format == "auto":
        numeric = [i for i, _, t in columns if t.kind in ("weight", "number", "money", "integer")]
        samples = [cells[i] for _, cells in table.rows[:2000] for i in numeric if i < len(cells) and cells[i]]
        number_format = parse.guess_number_format(samples)
    reader = _Reader(options, number_format, zone)

    importer = _Importer(db, options, reader)
    await importer.load()
    batch_key = change_context.new_batch_id()
    rows: list[RowResult] = []
    with change_context.change_scope(
        source=change_context.SOURCE_IMPORT,
        batch_id=batch_key,
        comment=f"Import {options.filename}" if options.filename else "CSV import",
    ):
        for line, cells in table.rows:
            values: dict[str, Any] = {}
            errors: list[str] = []
            if len(cells) > len(table.headers):
                errors.append(f"The line has {len(cells)} cells but there are {len(table.headers)} columns.")
            for i, header, target in columns:
                text = cells[i] if i < len(cells) else ""
                if not text:
                    continue
                # The exports put a quote before text a spreadsheet would run as a formula.
                if len(text) > 1 and text[0] == "'" and text[1] in FORMULA_PREFIXES:
                    text = text[1:]
                try:
                    values[target.key] = reader.value(target, text)
                except parse.ParseError as exc:
                    errors.append(f"{header}: {exc}")
            if errors:
                rows.append(RowResult(line=line, action=ERROR, errors=errors))
                continue
            if not values:
                rows.append(RowResult(line=line, action=SKIP, warnings=["Nothing to import in this line."]))
                continue
            rows.append(await importer.row(line, values))

    summary = dict.fromkeys((CREATE, UPDATE, UNCHANGED, SKIP, ERROR), 0)
    for row in rows:
        summary[row.action] += 1
    shown = [r for r in rows if r.action == ERROR][:MAX_REPORTED_ROWS]
    shown += [r for r in rows if r.action != ERROR][: max(MAX_REPORTED_ROWS - len(shown), 0)]
    shown.sort(key=lambda r: r.line)
    result = Result(
        entity=options.entity,
        encoding=table.encoding,
        delimiter=table.delimiter,
        number_format=number_format,
        headers=table.headers,
        mapping=mapping,
        ignored_columns=[h for h in table.headers if h not in mapping],
        total_rows=len(rows),
        summary=summary,
        references_created=dict(importer.references),
        rows=shown,
        rows_truncated=len(shown) < len(rows),
    )
    nothing = not importer.journal.items
    if not apply or (summary[ERROR] and not options.skip_invalid) or nothing:
        await db.rollback()
        return result

    principal = change_context.current().principal
    mark = await db.scalar(sqlalchemy.select(sqlalchemy.func.max(models.SpoolEvent.id)))
    batch = models.ImportBatch(
        created=datetime.utcnow().replace(microsecond=0),
        entity=options.entity,
        filename=(options.filename or "")[:256] or None,
        batch_key=batch_key,
        actor_user_id=principal.user_id if principal else None,
        actor_name=(principal.username if principal and principal.username else None),
        options=json.dumps({k: v for k, v in asdict(options).items() if k != "filename"} | {"mapping": mapping}),
        summary=json.dumps({"rows": summary, "references_created": importer.references}),
        event_mark=int(mark or 0),
        status="applied",
    )
    db.add(batch)
    await db.flush()
    for item in importer.journal.items:
        item.batch_id = batch.id
        db.add(item)
    await db.commit()
    result.applied = True
    result.batch_id = batch.id
    await _announce(importer.journal.created, importer.journal.updated)
    return result


async def _announce(created: list[tuple[str, Any]], updated: list[tuple[str, Any]]) -> None:
    from spoolman.api.v1.models import EventType  # noqa: PLC0415

    for kind, items in ((EventType.ADDED, created), (EventType.UPDATED, updated)):
        for entity, obj in items:
            try:
                if entity == "spool":
                    await db_spool.spool_changed(obj, kind)
                elif entity == "filament":
                    await db_filament.filament_changed(obj, kind)
                elif entity == "vendor":
                    await db_vendor.vendor_changed(obj, kind)
            except Exception:
                logger.exception("Failed to announce an imported %s.", entity)


# Reverting.


async def _revert_conflicts(db: AsyncSession, batch: models.ImportBatch, items: list[models.ImportItem]) -> list[str]:
    conflicts: list[str] = []
    created = {(i.entity, i.entity_key) for i in items if i.action == "created"}
    for item in items:
        what = f"{item.entity} {item.entity_key}"
        if item.entity == "spool":
            spool_id = int(item.entity_key)
            later = await db.scalar(
                sqlalchemy.select(sqlalchemy.func.count(models.SpoolEvent.id)).where(
                    models.SpoolEvent.spool_id == spool_id,
                    models.SpoolEvent.id > (batch.event_mark or 0),
                ),
            )
            if later:
                conflicts.append(f"Spool {spool_id} has changed since the import.")
            elif item.action == "updated" and await db.get(models.Spool, spool_id) is None:
                conflicts.append(f"Spool {spool_id} has been deleted since the import.")
            continue
        if item.entity == "location":
            current = await db_location.get_extra(db, item.entity_key)
            after = json.loads(item.after or "{}")
            if any(current.get(k[6:]) != v for k, v in after.items()):
                conflicts.append(f"The extra fields of location {item.entity_key} have changed since the import.")
            continue
        model = models.Filament if item.entity == "filament" else models.Vendor
        obj = await db.get(model, int(item.entity_key))
        if obj is None:
            if item.action == "updated":
                conflicts.append(f"The {what} has been deleted since the import.")
            continue
        current = snapshots.take(item.entity, obj)
        if item.action == "updated":
            after = json.loads(item.after or "{}")
            if any(current.get(k) != v for k, v in after.items()):
                conflicts.append(f"The {what} has changed since the import.")
            continue
        # Created: nothing may have come to depend on it except what this import created too.
        if item.entity == "filament":
            users = (
                await db.execute(sqlalchemy.select(models.Spool.id).where(models.Spool.filament_id == obj.id))
            ).scalars()
            if any(("spool", str(u)) not in created for u in users):
                conflicts.append(f"Filament {obj.id} is used by spools that were not imported.")
        else:
            users = (
                await db.execute(sqlalchemy.select(models.Filament.id).where(models.Filament.vendor_id == obj.id))
            ).scalars()
            if any(("filament", str(u)) not in created for u in users):
                conflicts.append(f"Vendor {obj.id} is used by filaments that were not imported.")
    return conflicts


def _restore_data(before: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    data: dict[str, Any] = {}
    extra: dict[str, str | None] = {}
    for key, value in before.items():
        if key == "tags":
            continue
        if key.startswith("extra."):
            extra[key[6:]] = value
        elif key in snapshots.DATE_COLUMNS:
            data[key] = snapshots.parse_date(value)
        else:
            data[key] = value
    if extra:
        data["extra"] = extra
    return data, before.get("tags") or []


async def revert(db: AsyncSession, batch_id: int) -> models.ImportBatch:
    """Undo an import, if nothing it wrote has changed since. Commits."""
    batch = await db.get(models.ImportBatch, batch_id)
    if batch is None:
        raise ItemNotFoundError(f"No import with ID {batch_id} found.")
    if batch.status != "applied":
        raise RevertConflictError(["This import has already been reverted."])
    items = list(
        (
            await db.execute(
                sqlalchemy.select(models.ImportItem)
                .where(models.ImportItem.batch_id == batch_id)
                .order_by(models.ImportItem.id.desc()),
            )
        ).scalars(),
    )
    conflicts = await _revert_conflicts(db, batch, items)
    if conflicts:
        raise RevertConflictError(conflicts)

    from spoolman.api.v1.models import EventType  # noqa: PLC0415
    from spoolman.database import stocktake  # noqa: PLC0415

    deleted: list[tuple[str, Any]] = []
    updated: list[tuple[str, Any]] = []
    order = {"spool": 0, "location": 1, "filament": 2, "vendor": 3}
    with change_context.change_scope(
        source=change_context.SOURCE_IMPORT,
        batch_id=change_context.new_batch_id(),
        comment=f"Revert of import #{batch.id}",
    ):
        for item in sorted(items, key=lambda i: (order[i.entity], -i.id)):
            if item.entity == "location":
                before = json.loads(item.before or "{}")
                await db_location.update_extra(db, item.entity_key, {k[6:]: v for k, v in before.items()}, commit=False)
                continue
            key = int(item.entity_key)
            if item.action == "created":
                if item.entity == "spool":
                    spool = await db.get(models.Spool, key)
                    if spool is None:
                        continue
                    await stocktake.detach_spool(db, key)
                    await db.execute(sqlalchemy.delete(models.SpoolEvent).where(models.SpoolEvent.spool_id == key))
                    await db.delete(spool)
                    deleted.append(("spool", spool))
                else:
                    model = models.Filament if item.entity == "filament" else models.Vendor
                    obj = await db.get(model, key)
                    if obj is not None:
                        await db.delete(obj)
                        deleted.append((item.entity, obj))
                await db.flush()
                continue
            before, before_tags = _restore_data(json.loads(item.before or "{}"))
            after_tags = json.loads(item.after or "{}").get("tags") or []
            if item.entity == "spool":
                obj = await db_spool.update(db=db, spool_id=key, data=before, commit=False) if before else None
                obj = obj or await db.get(models.Spool, key)
            elif item.entity == "filament":
                obj = await db_filament.update(db=db, filament_id=key, data=before, commit=False) if before else None
                obj = obj or await db.get(models.Filament, key)
            else:
                obj = await db_vendor.update(db=db, vendor_id=key, data=before, commit=False) if before else None
                obj = obj or await db.get(models.Vendor, key)
            added = set(after_tags) - set(before_tags)
            if added and obj is not None:
                for tag in [t for t in obj.tags if t.uid in added]:
                    obj.tags.remove(tag)
                    if item.entity == "spool":
                        await spool_event.record(
                            db,
                            obj,
                            spool_event.TAG_UNLINKED,
                            spool_event.TAG,
                            field="tag",
                            old=tag.uid,
                        )
                await db.flush()
            if obj is not None:
                updated.append((item.entity, obj))
    batch.status = "reverted"
    batch.reverted = datetime.utcnow().replace(microsecond=0)
    await db.commit()
    for entity, obj in deleted:
        try:
            if entity == "spool":
                await db_spool.spool_changed(obj, EventType.DELETED)
            elif entity == "filament":
                await db_filament.filament_changed(obj, EventType.DELETED)
            else:
                await db_vendor.vendor_changed(obj, EventType.DELETED)
        except Exception:
            logger.exception("Failed to announce a reverted %s.", entity)
    await _announce([], updated)
    return batch
