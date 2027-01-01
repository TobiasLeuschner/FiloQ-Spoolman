"""The sensor run: read every assigned sensor, write the values, keep the history.

Every ``sensor_interval_minutes`` (or when asked to) the server reads the sensors of every
binding and writes what it read:

* to the extra fields ``filoq_humidity``, ``filoq_temperature`` and ``filoq_climate_at`` of the
  spools -- those of the FiloQ app, so the app, older app versions and any other client show the
  values without knowing about this module. A location binding writes to every active (not
  archived) spool stored there; a spool binding wins over its location's, per value.
* to the same extra fields of the location, for a binding to a location.
* to the climate history (``sensor_reading``), at most every few minutes per binding.

A value is written only when it changed (humidity by 1 %, temperature by 0.5 °C) or the last
write is six hours old, the same steps as the app, so the values do not churn websocket events.
The writes bypass ``spool.update`` on purpose: a climate reading is not a change of the spool
and must not fill its history. The extra fields are created when a binding first needs them.
"""

import json
import logging
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final

import sqlalchemy
from sqlalchemy.ext.asyncio import AsyncSession

from spoolman import secretbox
from spoolman.database import location as db_location
from spoolman.database import models
from spoolman.database import setting as db_setting
from spoolman.extra_field_registry import (
    EntityType,
    ExtraField,
    ExtraFieldType,
    add_or_update_extra_field,
    get_extra_fields,
)
from spoolman.sensors.reader import HUMIDITY, METRICS, TEMPERATURE, Reader, Ref, SensorError, Source
from spoolman.sensors.reader import ErrorKind as ReaderErrorKind

logger = logging.getLogger(__name__)

SECRET_PURPOSE: Final = "sensor-source"  # noqa: S105 - a key-derivation label

HUMIDITY_KEY: Final = "filoq_humidity"
TEMPERATURE_KEY: Final = "filoq_temperature"
CLIMATE_AT_KEY: Final = "filoq_climate_at"

HUMIDITY_STEP: Final = 1.0
TEMPERATURE_STEP: Final = 0.5
REFRESH: Final = timedelta(hours=6)
# The history keeps at most one point per binding this often, whatever the interval.
HISTORY_STEP: Final = timedelta(minutes=5)

MIN_INTERVAL: Final = 1
MAX_INTERVAL: Final = 24 * 60
DEFAULT_INTERVAL: Final = 5
DEFAULT_LIMIT: Final = 40.0
DEFAULT_HISTORY_DAYS: Final = 90
MAX_HISTORY_DAYS: Final = 3650

# Extra fields a binding needs: (key, English name, type, unit).
_FIELDS: Final = (
    (HUMIDITY_KEY, "Humidity", ExtraFieldType.float, "%"),
    (TEMPERATURE_KEY, "Temperature", ExtraFieldType.float, "°C"),
    (CLIMATE_AT_KEY, "Climate measured at", ExtraFieldType.datetime, None),
)


def _now() -> datetime:
    return datetime.utcnow().replace(microsecond=0)


# Settings.


async def _number(db: AsyncSession, key: str, default: float, low: float, high: float) -> float:
    try:
        value = float(await db_setting.get_value(db, key))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if math.isnan(value):
        return default
    return min(max(value, low), high)


async def interval(db: AsyncSession) -> timedelta:
    """Return how often the sensors are read."""
    minutes = await _number(db, "sensor_interval_minutes", DEFAULT_INTERVAL, MIN_INTERVAL, MAX_INTERVAL)
    return timedelta(minutes=minutes)


async def humidity_limit(db: AsyncSession) -> float:
    """Return the general humidity limit in percent."""
    return await _number(db, "sensor_humidity_limit", DEFAULT_LIMIT, 0, 100)


async def history_days(db: AsyncSession) -> int:
    """Return how many days of climate history are kept. Zero keeps everything."""
    return int(await _number(db, "sensor_history_days", DEFAULT_HISTORY_DAYS, 0, MAX_HISTORY_DAYS))


# Sources.


def source_config(source: models.SensorSource) -> dict[str, Any]:
    """Return the stored configuration of a source (no secrets)."""
    try:
        value = json.loads(source.config or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def reader_source(source: models.SensorSource) -> Source:
    """Return the source with its decrypted credentials.

    Raises:
        SensorError: The credentials cannot be decrypted (the instance key changed).

    """
    try:
        secrets = secretbox.decrypt_json(SECRET_PURPOSE, source.secret)
    except secretbox.SecretUnavailableError:
        raise SensorError(ReaderErrorKind.SECRET_UNAVAILABLE, "enter the token again") from None
    config = source_config(source)
    headers = secrets.get("headers") if isinstance(secrets.get("headers"), dict) else {}
    return Source(
        kind=source.kind,
        url=str(config.get("url", "")),
        token=secrets.get("token") if isinstance(secrets.get("token"), str) else None,
        headers={str(k): str(v) for k, v in headers.items()},
    )


# Writing.


async def ensure_fields(db: AsyncSession, entity_type: EntityType) -> None:
    """Create the climate extra fields of an entity type where they are missing."""
    existing = {f.key: f for f in await get_extra_fields(db, entity_type)}
    order = max((f.order for f in existing.values()), default=0)
    for key, name, field_type, unit in _FIELDS:
        if key in existing:
            continue
        order += 1
        await add_or_update_extra_field(
            db,
            entity_type,
            ExtraField(key=key, name=name, field_type=field_type, unit=unit, order=order, entity_type=entity_type),
        )


def _float(stored: str | None) -> float | None:
    if stored is None:
        return None
    try:
        value = json.loads(stored)
    except ValueError:
        return None
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return None
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _datetime(stored: str | None) -> datetime | None:
    if stored is None:
        return None
    try:
        value = json.loads(stored)
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def climate_patch(
    stored: dict[str, str],
    *,
    humidity: float | None,
    temperature: float | None,
    now: datetime,
) -> dict[str, str] | None:
    """Return the extra values to write, or None when the stored ones are close and recent."""
    if humidity is None and temperature is None:
        return None
    h, t, at = (
        _float(stored.get(HUMIDITY_KEY)),
        _float(stored.get(TEMPERATURE_KEY)),
        _datetime(stored.get(CLIMATE_AT_KEY)),
    )
    changed = (
        (humidity is not None and (h is None or abs(humidity - h) >= HUMIDITY_STEP))
        or (temperature is not None and (t is None or abs(temperature - t) >= TEMPERATURE_STEP))
        or at is None
        or now - at >= REFRESH
    )
    if not changed:
        return None
    patch = {CLIMATE_AT_KEY: json.dumps(now.strftime("%Y-%m-%dT%H:%M:%SZ"))}
    if humidity is not None:
        patch[HUMIDITY_KEY] = json.dumps(humidity)
    if temperature is not None:
        patch[TEMPERATURE_KEY] = json.dumps(temperature)
    return patch


async def _write_spool(db: AsyncSession, spool_id: int, patch: dict[str, str]) -> None:
    await db.execute(
        sqlalchemy.delete(models.SpoolField).where(
            models.SpoolField.spool_id == spool_id,
            models.SpoolField.key.in_(list(patch)),
        ),
    )
    db.add_all([models.SpoolField(spool_id=spool_id, key=k, value=v) for k, v in patch.items()])


async def _write_location(db: AsyncSession, name: str, patch: dict[str, str]) -> None:
    await db.execute(
        sqlalchemy.delete(models.LocationField).where(
            models.LocationField.location == name,
            models.LocationField.key.in_(list(patch)),
        ),
    )
    db.add_all([models.LocationField(location=name, key=k, value=v) for k, v in patch.items()])


# The run.


@dataclass
class Reading:
    """What one binding read in a run."""

    binding: models.SensorBinding
    values: dict[str, float] = field(default_factory=dict)
    errors: dict[str, SensorError] = field(default_factory=dict)


@dataclass
class RunResult:
    """What a run did."""

    readings: list[Reading] = field(default_factory=list)
    spools_written: list[int] = field(default_factory=list)
    locations_written: list[str] = field(default_factory=list)


async def read_binding(
    binding: models.SensorBinding,
    source: models.SensorSource | None,
    reader: Reader,
) -> Reading:
    """Read both values of a binding. Errors are kept per value, never raised."""
    reading = Reading(binding)
    refs = {HUMIDITY: Ref.parse(binding.humidity), TEMPERATURE: Ref.parse(binding.temperature)}
    if source is None:
        return reading
    try:
        resolved = reader_source(source)
    except SensorError as exc:
        reading.errors = {m: exc for m, ref in refs.items() if ref is not None}
        return reading
    for metric in METRICS:
        ref = refs[metric]
        if ref is None:
            continue
        try:
            reading.values[metric] = await reader.read(resolved, ref, metric)
        except SensorError as exc:
            reading.errors[metric] = exc
        except Exception as exc:  # noqa: BLE001 - a broken sensor must not stop the others
            reading.errors[metric] = SensorError(ReaderErrorKind.SERVER, type(exc).__name__)
    return reading


async def run(db: AsyncSession, *, now: datetime | None = None, reader: Reader | None = None) -> RunResult:  # noqa: C901, PLR0912, PLR0915
    """Read every binding and write the values. Commits."""
    now = now or _now()
    reader = reader or Reader()
    bindings = list(
        (await db.execute(sqlalchemy.select(models.SensorBinding).order_by(models.SensorBinding.id))).scalars()
    )
    if not bindings:
        return RunResult()
    sources = {s.id: s for s in (await db.execute(sqlalchemy.select(models.SensorSource))).scalars()}
    names = dict(await db_location.all_ids(db))

    result = RunResult()
    source_ok: dict[int, bool] = {}
    source_error: dict[int, str] = {}
    for binding in bindings:
        reading = await read_binding(binding, sources.get(binding.source_id), reader)
        result.readings.append(reading)
        if reading.values:
            source_ok[binding.source_id] = True
        elif reading.errors:
            source_error.setdefault(binding.source_id, next(iter(reading.errors.values())).describe())
        _remember(db, binding, reading, now)

    for source_id, source in sources.items():
        if source_ok.get(source_id):
            source.last_success = now
        elif source_id in source_error:
            source.last_error, source.last_error_at = source_error[source_id], now

    # Spool id -> (humidity, temperature); locations first, spool bindings override per value.
    targets: dict[int, list[float | None]] = {}
    location_values: dict[str, list[float | None]] = {}
    for reading in result.readings:
        binding = reading.binding
        if binding.location_id is None or not reading.values:
            continue
        name = names.get(binding.location_id)
        if not name:
            continue
        values = [reading.values.get(HUMIDITY), reading.values.get(TEMPERATURE)]
        location_values[name] = values
        rows = await db.execute(
            sqlalchemy.select(models.Spool.id).where(
                models.Spool.location == name,
                models.Spool.archived.is_not(True),
            ),
        )
        for (spool_id,) in rows.all():
            previous = targets.get(spool_id, [None, None])
            targets[spool_id] = [v if v is not None else p for v, p in zip(values, previous, strict=True)]
    for reading in result.readings:
        binding = reading.binding
        if binding.spool_id is None or not reading.values:
            continue
        spool = await db.get(models.Spool, binding.spool_id)
        if spool is None or spool.archived:
            continue
        previous = targets.get(binding.spool_id, [None, None])
        values = [reading.values.get(HUMIDITY), reading.values.get(TEMPERATURE)]
        targets[binding.spool_id] = [v if v is not None else p for v, p in zip(values, previous, strict=True)]

    if targets:
        await ensure_fields(db, EntityType.spool)
    if location_values:
        await ensure_fields(db, EntityType.location)

    for spool_id, (humidity, temperature) in targets.items():
        stored = dict(
            (
                await db.execute(
                    sqlalchemy.select(models.SpoolField.key, models.SpoolField.value).where(
                        models.SpoolField.spool_id == spool_id,
                        models.SpoolField.key.in_([HUMIDITY_KEY, TEMPERATURE_KEY, CLIMATE_AT_KEY]),
                    ),
                )
            )
            .tuples()
            .all(),
        )
        patch = climate_patch(stored, humidity=humidity, temperature=temperature, now=now)
        if patch is not None:
            await _write_spool(db, spool_id, patch)
            result.spools_written.append(spool_id)
    for name, (humidity, temperature) in location_values.items():
        patch = climate_patch(
            await db_location.get_extra(db, name), humidity=humidity, temperature=temperature, now=now
        )
        if patch is not None:
            await _write_location(db, name, patch)
            result.locations_written.append(name)

    await db.commit()
    await _notify_spools(db, result.spools_written)
    return result


def _remember(db: AsyncSession, binding: models.SensorBinding, reading: Reading, now: datetime) -> None:
    """Keep the latest values and error on the binding; add a history point when it is time.

    A value that failed keeps the last good one (shown with the error); a value that is not
    assigned (any more) is cleared.
    """
    configured = {HUMIDITY: binding.humidity is not None, TEMPERATURE: binding.temperature is not None}
    if reading.values:
        binding.last_read = now
    for metric, attribute in ((HUMIDITY, "last_humidity"), (TEMPERATURE, "last_temperature")):
        if metric in reading.values:
            setattr(binding, attribute, reading.values[metric])
        elif not configured[metric]:
            setattr(binding, attribute, None)
    if reading.errors:
        binding.last_error = "; ".join(f"{m}: {e.describe()}" for m, e in reading.errors.items())[:500]
        binding.last_error_at = now
    else:
        binding.last_error = None
    if reading.values and (binding.last_stored is None or now - binding.last_stored >= HISTORY_STEP):
        binding.last_stored = now
        db.add(
            models.SensorReading(
                binding_id=binding.id,
                at=now,
                humidity=reading.values.get(HUMIDITY),
                temperature=reading.values.get(TEMPERATURE),
            ),
        )


async def _notify_spools(db: AsyncSession, spool_ids: list[int]) -> None:
    """Tell websocket clients about the new values, like any other change of a spool."""
    if not spool_ids:
        return
    from spoolman.api.v1.models import EventType  # noqa: PLC0415
    from spoolman.database import spool as db_spool  # noqa: PLC0415 - imports this package's users

    for spool_id in spool_ids:
        try:
            spool = await db_spool.get_by_id(db, spool_id)
        except Exception:  # noqa: BLE001, S112 - deleted meanwhile
            continue
        await db_spool.spool_changed(spool, EventType.UPDATED)


async def prune(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Remove history points older than the retention. Commits."""
    days = await history_days(db)
    if days <= 0:
        return 0
    cutoff = (now or _now()) - timedelta(days=days)
    result = await db.execute(sqlalchemy.delete(models.SensorReading).where(models.SensorReading.at < cutoff))
    await db.commit()
    return result.rowcount or 0


async def detach_spool(db: AsyncSession, spool_id: int) -> None:
    """Remove the bindings of a spool that is being deleted, with their history. Does not commit."""
    ids = list(
        (
            await db.execute(
                sqlalchemy.select(models.SensorBinding.id).where(models.SensorBinding.spool_id == spool_id)
            )
        ).scalars(),
    )
    if not ids:
        return
    await db.execute(sqlalchemy.delete(models.SensorReading).where(models.SensorReading.binding_id.in_(ids)))
    await db.execute(sqlalchemy.delete(models.SensorBinding).where(models.SensorBinding.id.in_(ids)))


async def delete_binding(db: AsyncSession, binding: models.SensorBinding) -> None:
    """Delete a binding with its history. Does not commit."""
    await db.execute(sqlalchemy.delete(models.SensorReading).where(models.SensorReading.binding_id == binding.id))
    await db.delete(binding)


# Scheduling.

_last_run: datetime | None = None
_requested = False


def request_run() -> None:
    """Read the sensors at the next tick, e.g. after a binding was added."""
    global _requested  # noqa: PLW0603
    _requested = True


async def _with_session(work, *args: Any) -> Any:  # noqa: ANN001, ANN401
    from spoolman.database.database import get_db_session  # noqa: PLC0415

    generator = get_db_session()
    db = await anext(generator)
    try:
        return await work(db, *args)
    finally:
        await generator.aclose()


async def _due(db: AsyncSession) -> bool:
    global _requested  # noqa: PLW0603
    if _requested:
        _requested = False
        return True
    return _last_run is None or _now() - _last_run >= await interval(db)


async def _tick(db: AsyncSession) -> None:
    global _last_run  # noqa: PLW0603
    if not await _due(db):
        return
    _last_run = _now()
    await run(db)


async def tick() -> None:
    """Read the sensors when it is time. Runs every few seconds."""
    from spoolman import maintenance  # noqa: PLC0415

    if maintenance.active():
        return
    try:
        await _with_session(_tick)
    except Exception:
        logger.exception("Reading the sensors failed.")


async def daily() -> None:
    """Apply the history retention."""
    try:
        removed = await _with_session(prune)
        if removed:
            logger.info("Pruned %d old climate readings.", removed)
    except Exception:
        logger.exception("Pruning the climate history failed.")
