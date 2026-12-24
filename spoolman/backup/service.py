"""Making, checking and restoring backups, on demand and on a schedule.

What a backup holds: every table of the data model (vendors, filaments, spools and their
history, locations, settings, extra fields, tags, stocktakes, users with their permissions and
password hashes, API key records, the audit log, notifications with their channels, thresholds
and preferences, the import journal), ids included.

What it leaves out: signed-in sessions (a restore signs everyone out), idempotency records
(short-lived), and the backup history and configuration of this instance.

Credentials: user passwords and API keys are only stored as hashes, so they keep working after
a restore anywhere. Notification channel credentials are stored encrypted with the instance's
secret key: restored on the same instance (same key) they keep working, elsewhere they must be
entered again (the channel says so). Backup target credentials and the backup passphrase are
not in the backup at all.

Reading is consistent: from a native SQLite snapshot (the sqlite3 backup API) for SQLite, in one
REPEATABLE READ transaction for PostgreSQL and MySQL/MariaDB, and in CockroachDB's default
serializable transaction there.
"""

# ruff: noqa: C901, PERF203

import asyncio
import json
import logging
import shutil
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Final
from zoneinfo import ZoneInfo

import sqlalchemy
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from spoolman import env, maintenance, secretbox
from spoolman.auth.secret import get_secret_key
from spoolman.backup import archive, targets
from spoolman.database import database, models

logger = logging.getLogger(__name__)

SECRET_PURPOSE: Final = "backup-config"  # noqa: S105 - a key-derivation label
EXCLUDED: Final = frozenset(
    {"idempotency_record", "auth_session", "backup_record", "backup_config", "workflow_event"},
)
CLEARED_ON_RESTORE: Final = frozenset({"idempotency_record", "auth_session", "workflow_event"})
KINDS: Final = ("manual", "scheduled", "pre_restore", "uploaded")
SCHEDULES: Final = ("off", "hourly", "daily", "weekly")
KEEP_PRE_RESTORE: Final = 3
REMOTE_TARGETS: Final = ("s3", "webdav", "ftp")
INSERT_BATCH: Final = 500
RETRY_FAILED_AFTER: Final = timedelta(hours=1)

DEFAULT_CONFIG: Final[dict[str, Any]] = {
    "schedule": "off",
    "time": "03:00",
    "weekday": 0,
    "keep_count": 14,
    "keep_days": 0,
    "compression": 6,
    "encrypt": False,
    "upload_to": [],
    "s3": None,
    "webdav": None,
    "ftp": None,
}

_lock = asyncio.Lock()
_last_scheduled_attempt: datetime | None = None


class BackupError(Exception):
    """A backup or restore could not be done. The message is safe to show."""


def _now() -> datetime:
    return datetime.utcnow().replace(microsecond=0)


# Configuration.


@dataclass
class Config:
    """The backup configuration with its secrets."""

    values: dict[str, Any]
    secrets: dict[str, Any]


async def load_config(db: AsyncSession) -> Config:
    """Load the configuration; secrets that cannot be decrypted are treated as unset."""
    row = await db.get(models.BackupConfig, 1)
    values = dict(DEFAULT_CONFIG)
    secrets: dict[str, Any] = {}
    if row is not None:
        try:
            values.update(json.loads(row.config))
        except ValueError:
            logger.warning("The backup configuration is not valid JSON; using defaults.")
        try:
            secrets = secretbox.decrypt_json(SECRET_PURPOSE, row.secret)
        except secretbox.SecretUnavailableError:
            secrets = {}
    return Config(values, secrets)


def _check_time(value: str) -> str:
    try:
        hour, minute = (int(p) for p in value.split(":"))
    except (ValueError, AttributeError):
        raise ValueError("time must be HH:MM.") from None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):  # noqa: PLR2004
        raise ValueError("time must be HH:MM.")
    return f"{hour:02d}:{minute:02d}"


def validate_config(values: dict[str, Any], secrets: dict[str, Any]) -> dict[str, Any]:
    """Check a complete configuration; return the cleaned plain part."""
    if values.get("schedule") not in SCHEDULES:
        raise ValueError(f"schedule must be one of: {', '.join(SCHEDULES)}.")
    clean: dict[str, Any] = {"schedule": values["schedule"], "time": _check_time(str(values.get("time", "03:00")))}
    weekday = values.get("weekday", 0)
    if not isinstance(weekday, int) or not 0 <= weekday <= 6:  # noqa: PLR2004
        raise ValueError("weekday must be 0 (Monday) to 6 (Sunday).")
    clean["weekday"] = weekday
    for key, low, high in (("keep_count", 1, 1000), ("keep_days", 0, 3650), ("compression", 0, 9)):
        value = values.get(key, DEFAULT_CONFIG[key])
        if not isinstance(value, int) or not low <= value <= high:
            raise ValueError(f"{key} must be a whole number from {low} to {high}.")
        clean[key] = value
    clean["encrypt"] = bool(values.get("encrypt"))
    if clean["encrypt"] and not secrets.get("passphrase"):
        raise ValueError("Encrypted backups need a passphrase.")
    if secrets.get("passphrase") and len(str(secrets["passphrase"])) < 12:  # noqa: PLR2004
        raise ValueError("The passphrase must have at least 12 characters.")
    upload_to = values.get("upload_to") or []
    if not isinstance(upload_to, list) or any(t not in REMOTE_TARGETS for t in upload_to):
        raise ValueError(f"upload_to may list {', '.join(REMOTE_TARGETS)}.")
    clean["upload_to"] = list(dict.fromkeys(upload_to))
    for name in REMOTE_TARGETS:
        target_values = values.get(name)
        if target_values:
            target_secrets = (secrets.get(name) or {}) if isinstance(secrets.get(name), dict) else {}
            clean[name] = targets.TARGETS[name].validate(target_values, target_secrets)
        else:
            clean[name] = None
        if name in clean["upload_to"] and clean[name] is None:
            raise ValueError(f"Configure {name} before uploading to it.")
    return clean


async def save_config(db: AsyncSession, values: dict[str, Any], secrets_patch: dict[str, Any]) -> Config:
    """Merge and store a configuration change. Absent secrets are kept, empty ones removed."""
    current = await load_config(db)
    merged_values = {**current.values, **values}
    merged_secrets = dict(current.secrets)
    for key, value in secrets_patch.items():
        if isinstance(value, dict):
            inner = dict(merged_secrets.get(key) or {})
            for inner_key, inner_value in value.items():
                if inner_value in (None, ""):
                    inner.pop(inner_key, None)
                else:
                    inner[inner_key] = inner_value
            merged_secrets[key] = inner
        elif value in (None, ""):
            merged_secrets.pop(key, None)
        else:
            merged_secrets[key] = value
    clean = validate_config(merged_values, merged_secrets)
    row = await db.get(models.BackupConfig, 1)
    encoded = secretbox.encrypt_json(SECRET_PURPOSE, merged_secrets) if merged_secrets else None
    if row is None:
        db.add(models.BackupConfig(id=1, config=json.dumps(clean), secret=encoded, updated=_now()))
    else:
        row.config, row.secret, row.updated = json.dumps(clean), encoded, _now()
    await db.commit()
    return Config(clean, merged_secrets)


def target(config: Config, name: str) -> targets.Target:
    """Build a configured target."""
    if name == "local":
        return targets.Local({}, {})
    values = config.values.get(name)
    if not values:
        raise BackupError(f"{name} is not configured.")
    secrets = config.secrets.get(name) if isinstance(config.secrets.get(name), dict) else {}
    return targets.TARGETS[name](values, secrets or {})


def unsaved_target(config: Config, name: str, values: dict[str, Any], secrets: dict[str, Any]) -> targets.Target:
    """Build a target from settings not saved yet; empty credentials fall back to the stored ones."""
    if name not in REMOTE_TARGETS:
        raise BackupError(f"{name} cannot be tested with other settings.")
    cls = targets.TARGETS[name]
    stored = config.secrets.get(name) if isinstance(config.secrets.get(name), dict) else {}
    given = {k: v for k, v in secrets.items() if k in cls.secret_keys and v not in (None, "")}
    merged = {**(stored or {}), **given}
    return cls(cls.validate(values, merged), merged)


# Making a backup.


def backup_tables() -> list[sqlalchemy.Table]:
    """Return the tables a backup holds, parents before children."""
    return [t for t in models.Base.metadata.sorted_tables if t.name not in EXCLUDED]


def _ordered(table: sqlalchemy.Table) -> sqlalchemy.Select:
    statement = sqlalchemy.select(table)
    return statement.order_by(*table.primary_key.columns) if table.primary_key.columns else statement


def _dump_sqlite_snapshot(snapshot: Path, writer: archive.Writer) -> dict[str, list[str]]:
    engine = sqlalchemy.create_engine(f"sqlite:///{snapshot}")
    columns: dict[str, list[str]] = {}
    try:
        with engine.connect() as conn:
            for table in backup_tables():
                columns[table.name] = [c.name for c in table.columns]
                with writer.table(table.name) as out:
                    for row in conn.execution_options(yield_per=1000).execute(_ordered(table)).mappings():
                        out.write(dict(row))
    finally:
        engine.dispose()
    return columns


async def _dump_connection(conn: AsyncConnection, writer: archive.Writer) -> dict[str, list[str]]:
    columns: dict[str, list[str]] = {}
    for table in backup_tables():
        columns[table.name] = [c.name for c in table.columns]
        with writer.table(table.name) as out:
            result = await conn.stream(_ordered(table))
            async for row in result.mappings():
                out.write(dict(row))
    return columns


async def schema_revision(conn: AsyncConnection | AsyncSession) -> str | None:
    """Read the database's alembic revision."""
    try:
        return await conn.scalar(sqlalchemy.text("SELECT version_num FROM alembic_version"))
    except sqlalchemy.exc.DBAPIError:
        return None


async def _write_archive(path: Path, compression: int) -> dict[str, Any]:
    """Write the unencrypted archive; return the manifest."""
    db = database.get_database()
    writer = archive.Writer(path, compression)
    try:
        engine = database.get_engine()
        async with engine.connect() as conn:
            revision = await schema_revision(conn)
        if db.is_file_based_sqlite():
            with tempfile.TemporaryDirectory(dir=targets.local_dir()) as scratch:
                snapshot = Path(scratch) / "snapshot.db"
                await asyncio.to_thread(db.backup, snapshot)
                columns = await asyncio.to_thread(_dump_sqlite_snapshot, snapshot, writer)
        else:
            dialect = engine.dialect.name
            options = {"isolation_level": "REPEATABLE READ"} if dialect in ("postgresql", "mysql", "mariadb") else {}
            async with engine.connect() as raw:
                conn = await raw.execution_options(**options)
                async with conn.begin():
                    columns = await _dump_connection(conn, writer)
        manifest = {
            "created": _now().isoformat() + "Z",
            "app_version": env.get_version(),
            "schema_revision": revision,
            "database": engine.dialect.name,
            "columns": columns,
            "excluded": sorted(EXCLUDED),
        }
        return writer.finish(manifest, get_secret_key())
    except BaseException:
        writer.zip.close()
        path.unlink(missing_ok=True)
        raise


def _filename(kind: str, now: datetime, record_id: int) -> str:
    stamp = now.strftime("%Y%m%d-%H%M%S")
    return f"filoq-spoolman-{stamp}-{kind.replace('_', '-')}-{record_id}{archive.EXTENSION}"


async def _session():  # noqa: ANN202
    generator = database.get_db_session()
    return generator, await anext(generator)


async def create(kind: str = "manual", note: str | None = None) -> models.BackupRecord:  # noqa: PLR0915
    """Make a backup, upload it where configured and apply the retention. Own sessions."""
    if kind not in KINDS:
        raise ValueError(f"Unknown kind {kind}.")
    async with _lock:
        generator, db = await _session()
        try:
            config = await load_config(db)
            now = _now()
            record = models.BackupRecord(
                created=now,
                kind=kind,
                status="running",
                encrypted=bool(config.values.get("encrypt")),
                app_version=env.get_version(),
                local=False,
                note=(note or None) and note[:256],
            )
            db.add(record)
            await db.flush()
            name = record.filename = _filename(kind, now, record.id)
            await db.commit()
            final = targets.local_path(name)
            try:
                with tempfile.TemporaryDirectory(dir=targets.local_dir()) as scratch:
                    plain = Path(scratch) / "backup.zip"
                    manifest = await _write_archive(plain, int(config.values.get("compression", 6)))
                    if record.encrypted:
                        await asyncio.to_thread(
                            archive.encrypt_file,
                            plain,
                            final,
                            str(config.secrets["passphrase"]),
                        )
                    else:
                        shutil.move(plain, final)
                record.local = True
                record.size = final.stat().st_size
                record.sha256 = await asyncio.to_thread(archive.file_sha256, final)
                record.schema_revision = manifest.get("schema_revision")
                record.counts = json.dumps({t: e["rows"] for t, e in manifest["tables"].items()})
                results: dict[str, str] = {"local": "ok"}
                if kind != "pre_restore":
                    for remote in config.values.get("upload_to") or []:
                        try:
                            await target(config, remote).put(final, name)
                            results[remote] = "ok"
                        except (targets.TargetError, BackupError) as exc:
                            results[remote] = str(exc)[:500]
                record.targets = json.dumps(results)
                failed_uploads = {k: v for k, v in results.items() if v != "ok"}
                record.status = "success"
                if failed_uploads:
                    record.error = "; ".join(f"{k}: {v}" for k, v in failed_uploads.items())[:1024]
                await db.commit()
            except Exception as exc:
                logger.exception("Backup failed.")
                final.unlink(missing_ok=True)
                record.status = "failed"
                record.error = f"{type(exc).__name__}: {exc}"[:1024]
                await db.commit()
                await _notify_failure(record.error)
                raise BackupError(f"The backup failed: {record.error}") from None
            if record.error:
                await _notify_failure(record.error)
            else:
                await _notify_success(record)
            try:
                await apply_retention(db, config)
            except Exception:
                logger.exception("Applying the backup retention failed.")
            return record
        finally:
            await generator.aclose()


def _human_size(size: int | None) -> str:
    value = float(size or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":  # noqa: PLR2004
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


async def _notify_success(record: models.BackupRecord) -> None:
    from spoolman.notifications import engine, events  # noqa: PLC0415

    await engine.emit(
        events.BACKUP_SUCCEEDED,
        {"name": record.filename, "size": _human_size(record.size), "backup_id": record.id},
        dedup_key=f"backup:{record.id}",
    )


async def _notify_failure(error: str) -> None:
    from spoolman.notifications import engine, events  # noqa: PLC0415

    await engine.emit(
        events.BACKUP_FAILED,
        {"error": error},
        dedup_key="backup:failed",
        dedup_window=timedelta(hours=6),
    )


# Retention.


async def apply_retention(db: AsyncSession, config: Config) -> int:
    """Delete local and remote backups beyond the configured count and age. Returns how many."""
    keep_count = int(config.values.get("keep_count", 14))
    keep_days = int(config.values.get("keep_days", 0))
    cutoff = _now() - timedelta(days=keep_days) if keep_days else None
    removed = 0

    rows = (
        await db.execute(
            sqlalchemy.select(models.BackupRecord)
            .where(models.BackupRecord.local.is_(True), models.BackupRecord.status == "success")
            .order_by(models.BackupRecord.created.desc(), models.BackupRecord.id.desc()),
        )
    ).scalars()
    regular = 0
    safety = 0
    for record in rows:
        if record.kind == "uploaded":
            continue
        if record.kind == "pre_restore":
            safety += 1
            drop = safety > KEEP_PRE_RESTORE
        else:
            regular += 1
            drop = regular > keep_count or (cutoff is not None and record.created < cutoff)
        if drop and record.filename:
            targets.local_path(record.filename).unlink(missing_ok=True)
            record.local = False
            removed += 1
    await db.commit()

    for remote in config.values.get("upload_to") or []:
        try:
            store = target(config, remote)
            files = sorted(
                (f for f in await store.list() if not f.name.endswith("-uploaded.fqbak")),
                key=lambda f: f.name,
                reverse=True,
            )
            for index, item in enumerate(files):
                stamp = _stamp(item.name)
                if index >= keep_count or (cutoff is not None and stamp is not None and stamp < cutoff):
                    await store.delete(item.name)
                    removed += 1
        except (targets.TargetError, BackupError) as exc:
            logger.warning("Retention on %s failed: %s", remote, exc)
    return removed


def _stamp(name: str) -> datetime | None:
    parts = name.split("-")
    try:
        return datetime.strptime(f"{parts[2]}{parts[3]}", "%Y%m%d%H%M%S")  # noqa: DTZ007 - names are UTC
    except (IndexError, ValueError):
        return None


# Inspecting and restoring.


@dataclass
class Prepared:
    """A backup ready to read: decrypted, opened and checked."""

    opened: archive.Opened
    workdir: tempfile.TemporaryDirectory
    encrypted: bool

    def close(self) -> None:
        """Release the files."""
        self.opened.zip.close()
        self.workdir.cleanup()


def prepare(path: Path, passphrase: str | None) -> Prepared:
    """Decrypt if needed, open and verify every checksum. Blocking: run in a thread."""
    workdir = tempfile.TemporaryDirectory(dir=targets.local_dir())
    try:
        encrypted = archive.is_encrypted(path)
        source = path
        if encrypted:
            source = Path(workdir.name) / "plain.zip"
            archive.decrypt_file(path, source, passphrase)
        opened = archive.open_zip(source)
        try:
            archive.verify_all(opened)
        except Exception:
            opened.zip.close()
            raise
    except Exception:
        workdir.cleanup()
        raise
    return Prepared(opened, workdir, encrypted)


@dataclass
class Inspection:
    """What a backup holds and whether it can be restored here."""

    created: str | None
    app_version: str | None
    schema_revision: str | None
    database: str | None
    encrypted: bool
    signature: str
    compatible: bool
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    tables: list[dict[str, Any]] = field(default_factory=list)


def _known_revisions() -> tuple[str | None, list[str]]:
    from alembic.config import Config as AlembicConfig  # noqa: PLC0415
    from alembic.script import ScriptDirectory  # noqa: PLC0415

    root = Path(__file__).parent.parent.parent
    config = AlembicConfig(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    scripts = ScriptDirectory.from_config(config)
    return scripts.get_current_head(), [s.revision for s in scripts.walk_revisions()]


async def inspect(db: AsyncSession, prepared: Prepared) -> Inspection:
    """Compare a backup with this server."""
    manifest = prepared.opened.manifest
    signed = archive.verify(prepared.opened.manifest_bytes, prepared.opened.signature, get_secret_key())
    result = Inspection(
        created=manifest.get("created"),
        app_version=manifest.get("app_version"),
        schema_revision=manifest.get("schema_revision"),
        database=manifest.get("database"),
        encrypted=prepared.encrypted,
        signature="this_instance" if signed else ("other" if prepared.opened.signature else "unsigned"),
        compatible=True,
    )
    if not signed:
        result.warnings.append(
            "This backup was not made by this server (or was changed since). Restore it only if you trust it.",
        )
    head, known = await asyncio.to_thread(_known_revisions)
    revision = manifest.get("schema_revision")
    if revision != head:
        if revision in known:
            result.warnings.append(
                f"The backup was made with an older database schema ({revision}); it is restored into the current one.",
            )
        else:
            result.compatible = False
            result.problems.append("The backup was made by a newer or unknown version of FiloQ Spoolman.")
    backup_columns: dict[str, list[str]] = manifest.get("columns") or {}
    current_tables = {t.name: t for t in backup_tables()}
    for name in manifest["tables"]:
        if name not in current_tables:
            result.warnings.append(f"The table {name} is not known here and is skipped.")
    for name, table in current_tables.items():
        entry = manifest["tables"].get(name)
        current = await db.scalar(sqlalchemy.select(sqlalchemy.func.count()).select_from(table))
        result.tables.append({"name": name, "backup_rows": entry["rows"] if entry else 0, "current_rows": current})
        if entry is None:
            continue
        present = set(backup_columns.get(name) or [c.name for c in table.columns])
        for column in table.columns:
            if column.name in present:
                continue
            if not column.nullable and column.default is None and column.server_default is None:
                result.compatible = False
                result.problems.append(f"The backup lacks the required column {name}.{column.name}.")
    return result


def _convert(table: sqlalchemy.Table, row: dict[str, Any]) -> dict[str, Any]:
    values = {}
    for column in table.columns:
        if column.name not in row:
            continue
        value = row[column.name]
        if value is not None and isinstance(column.type, sqlalchemy.DateTime) and isinstance(value, str):
            value = datetime.fromisoformat(value)
        values[column.name] = value
    return values


async def _reset_sequences(conn: AsyncConnection, tables: Iterable[sqlalchemy.Table]) -> None:
    """Move PostgreSQL sequences past the restored ids. MySQL and SQLite do it themselves."""
    if conn.dialect.name != "postgresql":
        return
    for table in tables:
        pk = list(table.primary_key.columns)
        if len(pk) != 1 or not isinstance(pk[0].type, sqlalchemy.Integer):
            continue
        sequence = await conn.scalar(
            sqlalchemy.text("SELECT pg_get_serial_sequence(:table, :column)"),
            {"table": table.name, "column": pk[0].name},
        )
        if sequence:
            await conn.execute(
                sqlalchemy.text(
                    f'SELECT setval(:seq, COALESCE((SELECT MAX("{pk[0].name}") FROM "{table.name}"), 1), '  # noqa: S608
                    f'(SELECT MAX("{pk[0].name}") FROM "{table.name}") IS NOT NULL)',
                ),
                {"seq": sequence},
            )


async def _replace_data(prepared: Prepared) -> dict[str, int]:
    """Replace every backed-up table's rows with the backup's, in one transaction."""
    manifest = prepared.opened.manifest
    tables = backup_tables()
    all_tables = models.Base.metadata.sorted_tables
    engine = database.get_engine()
    counts: dict[str, int] = {}
    async with engine.begin() as conn:
        for table in reversed(all_tables):
            if table.name in EXCLUDED and table.name not in CLEARED_ON_RESTORE:
                continue
            await conn.execute(table.delete())
        for table in tables:
            if table.name not in manifest["tables"]:
                counts[table.name] = 0
                continue
            batch: list[dict[str, Any]] = []
            total = 0
            iterator = archive.rows(prepared.opened, table.name)
            while True:
                row = await asyncio.to_thread(next, iterator, None)
                if row is None:
                    break
                batch.append(_convert(table, row))
                if len(batch) >= INSERT_BATCH:
                    await conn.execute(table.insert(), batch)
                    total += len(batch)
                    batch = []
            if batch:
                await conn.execute(table.insert(), batch)
                total += len(batch)
            counts[table.name] = total
        await _reset_sequences(conn, tables)
        for table in tables:
            actual = await conn.scalar(sqlalchemy.select(sqlalchemy.func.count()).select_from(table))
            if actual != counts[table.name]:
                raise BackupError(
                    f"Check after restore failed: {table.name} has {actual} rows, expected {counts[table.name]}."
                )
    return counts


def _clear_caches() -> None:
    from spoolman.extra_field_registry import extra_field_cache  # noqa: PLC0415

    extra_field_cache.clear()


async def restore(record_id: int, passphrase: str | None) -> dict[str, Any]:
    """Restore a backup. Makes a safety backup first; all or nothing. Own sessions."""
    generator, db = await _session()
    try:
        record = await db.get(models.BackupRecord, record_id)
        if record is None or not record.local or record.status != "success" or not record.filename:
            raise BackupError("This backup is not available on this server.")
        path = targets.local_path(record.filename)
        try:
            prepared = await asyncio.to_thread(prepare, path, passphrase)
        except archive.PassphraseError:
            raise
        except archive.ArchiveError as exc:
            raise BackupError(str(exc)) from None
        try:
            inspection = await inspect(db, prepared)
            if not inspection.compatible:
                raise BackupError("; ".join(inspection.problems))
            await db.close()
            try:
                safety = await create("pre_restore", note=f"Before restoring backup #{record_id}")
            except BackupError as exc:
                raise BackupError(f"The safety backup failed, so nothing was restored. {exc}") from None
            with maintenance.enter(f"restore of backup #{record_id}"):
                await maintenance.wait_for_requests()
                try:
                    counts = await _replace_data(prepared)
                except BackupError:
                    raise
                except Exception as exc:
                    logger.exception("Restore failed; the transaction was rolled back.")
                    raise BackupError(
                        f"The restore failed and nothing was changed: {type(exc).__name__}: {exc}"[:1000],
                    ) from None
                _clear_caches()
        finally:
            await asyncio.to_thread(prepared.close)
        return {
            "restored_from": record_id,
            "safety_backup": safety.id,
            "counts": counts,
            "warnings": inspection.warnings,
        }
    finally:
        await generator.aclose()


# Scheduling.


def _slot(config: dict[str, Any], now_local: datetime) -> datetime | None:
    """Return the latest scheduled moment at or before now, in local time."""
    schedule = config.get("schedule")
    if schedule == "off":
        return None
    hour, minute = (int(p) for p in str(config.get("time", "03:00")).split(":"))
    if schedule == "hourly":
        slot = now_local.replace(minute=minute, second=0, microsecond=0)
        return slot if slot <= now_local else slot - timedelta(hours=1)
    slot = now_local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if schedule == "daily":
        return slot if slot <= now_local else slot - timedelta(days=1)
    slot -= timedelta(days=(slot.weekday() - int(config.get("weekday", 0))) % 7)
    return slot if slot <= now_local else slot - timedelta(days=7)


async def _zone(db: AsyncSession) -> ZoneInfo | timezone:
    from spoolman.notifications import engine  # noqa: PLC0415

    return await engine.time_zone(db)


async def due(db: AsyncSession, now: datetime | None = None) -> bool:
    """Tell whether a scheduled backup is due."""
    config = await load_config(db)
    zone = await _zone(db)
    now = now or _now()
    slot = _slot(config.values, now.replace(tzinfo=timezone.utc).astimezone(zone))
    if slot is None:
        return False
    slot_utc = slot.astimezone(timezone.utc).replace(tzinfo=None)
    last = await db.scalar(
        sqlalchemy.select(sqlalchemy.func.max(models.BackupRecord.created)).where(
            models.BackupRecord.kind == "scheduled",
            models.BackupRecord.status == "success",
        ),
    )
    return last is None or last < slot_utc


async def tick() -> None:
    """Run a scheduled backup when one is due. Called every minute."""
    global _last_scheduled_attempt  # noqa: PLW0603
    if maintenance.active() or _lock.locked():
        return
    if _last_scheduled_attempt is not None and _now() - _last_scheduled_attempt < RETRY_FAILED_AFTER:
        return
    try:
        generator, db = await _session()
        try:
            is_due = await due(db)
        finally:
            await generator.aclose()
        if not is_due:
            return
        try:
            await create("scheduled")
            _last_scheduled_attempt = None
        except BackupError:
            _last_scheduled_attempt = _now()
    except Exception:
        logger.exception("The backup schedule check failed.")


def schedule_tasks(scheduler: Any) -> None:  # noqa: ANN401
    """Check the schedule every minute."""
    scheduler.cyclic(timedelta(minutes=1), tick)
