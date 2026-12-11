"""Move everything from another Spoolman instance into this one.

The source is read over its REST API, so it can be an original Spoolman release (any
version that serves `/api/v1/info`) or another FiloQ Spoolman. The data is written
straight into this instance's tables in one transaction, keeping every ID: printed QR
labels, Moonraker's active spool and the FiloQ app's offline references all keep
pointing at the right spool. Keeping IDs is only possible on an instance that holds no
vendors, filaments or spools yet, which is why the migration refuses otherwise.

What moves:

* vendors, filaments and spools (archived ones too), with timestamps, used weight and
  extra field values;
* NFC tags linked to spools and filaments, extra field values of locations and the
  locations' stable ids (so printed location labels keep working), when the source is a
  FiloQ Spoolman;
* settings this instance knows, except instance-specific ones (the base URL and the
  sign-in settings). Extra field definitions are merged: a field this instance already
  has keeps its definition.

Nothing on the source is changed.
"""

import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

import httpx
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from spoolman.database import models
from spoolman.extra_field_registry import invalidate_extra_field_cache
from spoolman.settings import SETTINGS
from spoolman.tags import TARGET_FILAMENT, TARGET_SPOOL

logger = logging.getLogger(__name__)

# Mirrors the Spool.location column width.
LOCATION_MAX_LENGTH = 64

# Settings that describe this instance rather than the data in it.
EXCLUDED_SETTINGS = frozenset({"base_url", "auth_anonymous_read", "auth_audit_retention_days"})

EXTRA_FIELD_SETTINGS = frozenset(
    {"extra_fields_vendor", "extra_fields_filament", "extra_fields_spool", "extra_fields_location"},
)

TIMEOUT = httpx.Timeout(30.0, connect=10.0)

# Tests swap in an httpx.MockTransport here instead of reaching a real source.
source_transport: httpx.AsyncBaseTransport | None = None

# Tables whose IDs are kept, in insertion order.
ID_TABLES = ("vendor", "filament", "spool")


class MigrationError(Exception):
    """The migration cannot start or could not finish. The message is shown to the user."""

    def __init__(self, code: str, message: str) -> None:
        """Create the error with a machine-readable code and a readable message."""
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class SourceData:
    """Everything read from the source instance."""

    version: str
    vendors: list[dict[str, Any]]
    filaments: list[dict[str, Any]]
    spools: list[dict[str, Any]]
    settings: dict[str, str]
    locations: dict[str, dict[str, str]] = field(default_factory=dict)
    # (id, name) of every location id, merged and unused ones included.
    location_ids: list[tuple[int, str]] = field(default_factory=list)


@dataclass
class MigrationCounts:
    """How much there is (preview) or how much was imported (run)."""

    vendors: int = 0
    filaments: int = 0
    spools: int = 0
    archived_spools: int = 0
    tags: int = 0
    locations: int = 0
    settings: int = 0
    extra_fields: int = 0

    def as_dict(self) -> dict[str, int]:
        """Plain dict for the API response."""
        return asdict(self)


def normalize_source_url(url: str) -> str:
    """Turn what the user typed into the base URL of the source, without `/api/v1`."""
    url = url.strip()
    if not url:
        raise MigrationError("invalid_url", "Enter the address of the Spoolman instance to migrate from.")
    if "://" not in url:
        url = "http://" + url
    parsed = httpx.URL(url)
    if parsed.scheme not in {"http", "https"} or not parsed.host:
        raise MigrationError("invalid_url", "The address must be an http or https URL.")
    path = parsed.path.rstrip("/")
    for suffix in ("/api/v1", "/api"):
        if path.endswith(suffix):
            path = path[: -len(suffix)]
            break
    return str(parsed.copy_with(path=path or "", query=None, fragment=None)).rstrip("/")


class SourceClient:
    """Reads the source instance's REST API."""

    def __init__(self, url: str, api_key: str | None = None, transport: httpx.AsyncBaseTransport | None = None) -> None:
        """Prepare a client for the source at `url`."""
        self.base = normalize_source_url(url)
        headers = {"Accept": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key.strip()}"
        self._client = httpx.AsyncClient(
            base_url=self.base + "/api/v1",
            headers=headers,
            timeout=TIMEOUT,
            transport=transport or source_transport,
            follow_redirects=True,
        )

    async def __aenter__(self) -> "SourceClient":
        """Enter the async context."""
        return self

    async def __aexit__(self, *_: object) -> None:
        """Close the HTTP client."""
        await self._client.aclose()

    async def get(self, path: str, params: dict[str, str] | None = None, *, optional: bool = False) -> Any:  # noqa: ANN401
        """GET a JSON document. With `optional`, a missing endpoint returns None."""
        try:
            response = await self._client.get(path, params=params)
        except httpx.TimeoutException as exc:
            raise MigrationError("unreachable", f"{self.base} did not answer in time.") from exc
        except httpx.HTTPError as exc:
            raise MigrationError("unreachable", f"{self.base} could not be reached: {exc}") from exc
        if optional and response.status_code in {404, 405}:
            return None
        if response.status_code in {401, 403}:
            raise MigrationError(
                "unauthorized",
                f"{self.base} refused access (HTTP {response.status_code}). Enter an API key for it.",
            )
        if response.status_code != 200:  # noqa: PLR2004
            raise MigrationError(
                "source_error",
                f"{self.base}{self._client.base_url.path}{path} answered HTTP {response.status_code}.",
            )
        try:
            return response.json()
        except ValueError as exc:
            raise MigrationError("not_spoolman", f"{self.base} does not look like a Spoolman instance.") from exc

    async def fetch(self) -> SourceData:
        """Read everything that will be migrated."""
        info = await self.get("/info", optional=True)
        if not isinstance(info, dict) or "version" not in info:
            raise MigrationError("not_spoolman", f"{self.base} does not look like a Spoolman instance.")

        vendors = await self.get("/vendor")
        filaments = await self.get("/filament")
        spools = await self.get("/spool", {"allow_archived": "true"})
        if not all(isinstance(items, list) for items in (vendors, filaments, spools)):
            raise MigrationError("not_spoolman", f"{self.base} answered with unexpected data.")

        raw_settings = await self.get("/setting/", optional=True) or {}
        settings = {
            key: entry["value"]
            for key, entry in raw_settings.items()
            if isinstance(entry, dict) and entry.get("is_set") and isinstance(entry.get("value"), str)
        }

        # Location extra fields exist on FiloQ Spoolman only. One request per location:
        # there is no bulk endpoint, and an instance rarely has more than a few dozen.
        locations: dict[str, dict[str, str]] = {}
        if json.loads(settings.get("extra_fields_location", "[]") or "[]"):
            names = await self.get("/location", optional=True) or []
            for name in names:
                if not isinstance(name, str):
                    continue
                loc = await self.get(f"/location/{quote(name, safe='')}", optional=True)
                extra = loc.get("extra") if isinstance(loc, dict) else None
                if extra:
                    locations[name] = {k: v for k, v in extra.items() if isinstance(v, str)}

        # Stable location ids exist on FiloQ Spoolman only; all=true lists every one.
        location_ids: list[tuple[int, str]] = []
        for ref in await self.get("/location-id", {"all": "true"}, optional=True) or []:
            if not isinstance(ref, dict):
                continue
            id_, name = ref.get("id"), ref.get("name")
            if isinstance(id_, int) and isinstance(name, str) and name and len(name) <= LOCATION_MAX_LENGTH:
                location_ids.append((id_, name))

        return SourceData(
            version=str(info["version"]),
            vendors=vendors,
            filaments=filaments,
            spools=spools,
            settings=settings,
            locations=locations,
            location_ids=location_ids,
        )


async def target_counts(db: AsyncSession) -> dict[str, int]:
    """How many vendors, filaments and spools this instance already has."""
    return {
        "vendors": await db.scalar(select(func.count()).select_from(models.Vendor)) or 0,
        "filaments": await db.scalar(select(func.count()).select_from(models.Filament)) or 0,
        "spools": await db.scalar(select(func.count()).select_from(models.Spool)) or 0,
    }


def _settings_to_import(source: SourceData) -> dict[str, str]:
    return {
        key: value
        for key, value in source.settings.items()
        if key in SETTINGS and key not in EXCLUDED_SETTINGS and key not in EXTRA_FIELD_SETTINGS
    }


def _tags(source: SourceData) -> list[tuple[str, str, int, dict[str, Any]]]:
    """(target_type, entity, id, tag) for every tag on a spool or filament."""
    out = []
    for target, items in ((TARGET_FILAMENT, source.filaments), (TARGET_SPOOL, source.spools)):
        for item in items:
            out.extend((target, target, item["id"], tag) for tag in item.get("tags") or [] if tag.get("uid"))
    return out


def count(source: SourceData) -> MigrationCounts:
    """Count what a migration of `source` would bring over."""
    extra = 0
    for key in EXTRA_FIELD_SETTINGS:
        try:
            extra += len(json.loads(source.settings.get(key, "[]") or "[]"))
        except ValueError:  # noqa: PERF203
            continue
    return MigrationCounts(
        vendors=len(source.vendors),
        filaments=len(source.filaments),
        spools=len(source.spools),
        archived_spools=sum(1 for s in source.spools if s.get("archived")),
        tags=len(_tags(source)),
        locations=len(source.locations),
        settings=len(_settings_to_import(source)),
        extra_fields=extra,
    )


def _dt(value: Any) -> datetime | None:  # noqa: ANN401
    """Parse an API timestamp into the naive UTC datetime the database stores."""
    if not isinstance(value, str) or not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _extra(item: dict[str, Any]) -> dict[str, str]:
    extra = item.get("extra") or {}
    return {k: v for k, v in extra.items() if isinstance(k, str) and isinstance(v, str)}


async def _merge_extra_field_settings(db: AsyncSession, source: SourceData, now: datetime) -> int:
    """Add the source's extra field definitions this instance does not have yet."""
    added = 0
    for key in sorted(EXTRA_FIELD_SETTINGS):
        try:
            incoming = json.loads(source.settings.get(key, "[]") or "[]")
        except ValueError:
            continue
        if not incoming:
            continue
        row = await db.get(models.Setting, key)
        existing = json.loads(row.value) if row is not None and row.value else []
        known = {f.get("key") for f in existing if isinstance(f, dict)}
        new = [f for f in incoming if isinstance(f, dict) and f.get("key") not in known]
        if not new:
            continue
        added += len(new)
        await db.merge(models.Setting(key=key, value=json.dumps(existing + new), last_updated=now))
    return added


async def _reset_sequences(db: AsyncSession) -> None:
    """Move PostgreSQL's ID sequences past the imported IDs.

    Rows were inserted with explicit IDs, which PostgreSQL's sequences do not notice; the
    next spool created by hand would otherwise collide with spool 1. MariaDB and SQLite
    adjust on their own, and CockroachDB's SERIAL columns have no sequence to move.
    """
    if db.bind.dialect.name != "postgresql":
        return
    for table in (*ID_TABLES, "tag", "location_id"):
        await db.execute(
            text(
                f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "  # noqa: S608 - fixed table names
                f"COALESCE((SELECT MAX(id) FROM {table}), 0) + 1, false) "
                f"WHERE pg_get_serial_sequence('{table}', 'id') IS NOT NULL",
            ),
        )


async def _add_rows(db: AsyncSession, source: SourceData, now: datetime) -> int:
    """Add the source's rows, keeping their IDs. Returns the number of tags added."""
    for v in source.vendors:
        db.add(
            models.Vendor(
                id=v["id"],
                registered=_dt(v.get("registered")) or now,
                name=v.get("name") or f"Vendor {v['id']}",
                empty_spool_weight=v.get("empty_spool_weight"),
                comment=v.get("comment"),
                external_id=v.get("external_id"),
                extra=[models.VendorField(key=k, value=val) for k, val in _extra(v).items()],
            ),
        )
    await db.flush()

    for f in source.filaments:
        vendor = f.get("vendor")
        db.add(
            models.Filament(
                id=f["id"],
                registered=_dt(f.get("registered")) or now,
                name=f.get("name"),
                vendor_id=vendor.get("id") if isinstance(vendor, dict) else None,
                material=f.get("material"),
                price=f.get("price"),
                density=f.get("density") or 1.24,
                diameter=f.get("diameter") or 1.75,
                weight=f.get("weight"),
                spool_weight=f.get("spool_weight"),
                article_number=f.get("article_number"),
                comment=f.get("comment"),
                settings_extruder_temp=f.get("settings_extruder_temp"),
                settings_bed_temp=f.get("settings_bed_temp"),
                color_hex=f.get("color_hex"),
                multi_color_hexes=f.get("multi_color_hexes"),
                multi_color_direction=f.get("multi_color_direction"),
                external_id=f.get("external_id"),
                extra=[models.FilamentField(key=k, value=val) for k, val in _extra(f).items()],
            ),
        )
    await db.flush()

    for s in source.spools:
        filament = s.get("filament")
        filament_id = filament.get("id") if isinstance(filament, dict) else s.get("filament_id")
        db.add(
            models.Spool(
                id=s["id"],
                registered=_dt(s.get("registered")) or now,
                first_used=_dt(s.get("first_used")),
                last_used=_dt(s.get("last_used")),
                price=s.get("price"),
                filament_id=filament_id,
                initial_weight=s.get("initial_weight"),
                spool_weight=s.get("spool_weight"),
                used_weight=s.get("used_weight") or 0,
                location=s.get("location"),
                lot_nr=s.get("lot_nr"),
                comment=s.get("comment"),
                archived=bool(s.get("archived")),
                extra=[models.SpoolField(key=k, value=val) for k, val in _extra(s).items()],
            ),
        )
    await db.flush()

    seen_uids: set[str] = set()
    for target, _, item_id, tag in _tags(source):
        uid = str(tag["uid"])
        if uid in seen_uids:
            continue
        seen_uids.add(uid)
        db.add(
            models.Tag(
                uid=uid,
                target_type=target,
                spool_id=item_id if target == TARGET_SPOOL else None,
                filament_id=item_id if target == TARGET_FILAMENT else None,
                format=tag.get("format"),
                added=_dt(tag.get("added")) or now,
            ),
        )

    for location, extra in source.locations.items():
        for key, value in extra.items():
            db.add(models.LocationField(location=location, key=key, value=value))
    return len(seen_uids)


async def _add_location_ids(db: AsyncSession, source: SourceData) -> None:
    """Take over the source's location ids, so labels printed there keep working here."""
    if not source.location_ids:
        return
    # This instance holds no spools, so any ids it has are for names that come back with the
    # source's numbers; the source's ids replace them.
    await db.execute(delete(models.LocationId))
    seen: set[int] = set()
    for id_, name in source.location_ids:
        if id_ not in seen:
            seen.add(id_)
            db.add(models.LocationId(id=id_, name=name))


async def run(db: AsyncSession, source: SourceData) -> MigrationCounts:
    """Write `source` into this instance. All or nothing."""
    existing = await target_counts(db)
    if any(existing.values()):
        raise MigrationError(
            "target_not_empty",
            "This instance already has vendors, filaments or spools. A migration keeps the source's IDs, "
            "so it needs an empty instance.",
        )

    now = datetime.utcnow().replace(microsecond=0)
    result = count(source)
    try:
        for key, value in _settings_to_import(source).items():
            await db.merge(models.Setting(key=key, value=value, last_updated=now))
        result.extra_fields = await _merge_extra_field_settings(db, source, now)

        result.tags = await _add_rows(db, source, now)
        await _add_location_ids(db, source)
        await db.flush()
        await _reset_sequences(db)
        await db.commit()
    except MigrationError:
        await db.rollback()
        raise
    except Exception as exc:
        await db.rollback()
        logger.exception("Migration failed, nothing was imported.")
        raise MigrationError("import_failed", f"The import failed and nothing was changed: {exc}") from exc

    for key in EXTRA_FIELD_SETTINGS:
        invalidate_extra_field_cache(key)
    logger.info(
        "Migrated %d vendors, %d filaments and %d spools from Spoolman %s.",
        result.vendors,
        result.filaments,
        result.spools,
        source.version,
    )
    return result
