# Upgrading to 0.32.0 (the ecosystem extensions)

The upgrade is a normal image update. On start, the database migrations run and add new tables;
**no existing table, column or id is changed**, so the upgrade cannot lose data. A backup of the
database before the upgrade is still a good idea (for SQLite the server makes one automatically
before migrating).

## Database migrations

The migrations use only portable operations (new tables, indexes, foreign keys). Upgrade, full
downgrade and re-upgrade were run on SQLite (test suite), MySQL 9, MariaDB 13.1, PostgreSQL 11 and
CockroachDB 23.1, and the integration test suite passes against each of them.

| Revision | Adds | Downgrade |
| --- | --- | --- |
| `a1f0c2d3e4b5` | `idempotency_record` | Drops it (only short-lived retry records). |
| `b2e1d3f4a5c6` | `spool_event` (spool history), setting `spool_history_since` | Drops them: **the recorded history is lost**. |
| `c3d2e4f5a6b7` | `notification`, `notification_read`, `notification_channel`, `notification_delivery`, `notification_threshold`, `notification_preference` | Drops them: notifications, channels and their credentials, thresholds and preferences are lost. |
| `d4e3f5a6b7c8` | `import_batch`, `import_item` | Drops the import journal. Imported data stays; imports can no longer be reverted. |
| `e5f4a6b7c8d9` | `backup_record`, `backup_config` | Drops the backup list and settings. Backup files on disk stay. |

The history starts when `b2e1d3f4a5c6` runs. Nothing is reconstructed for earlier changes: a spool
that existed before shows "recorded since …", and statistics for periods before that are marked as
partial.

To go back to the previous version, downgrade the schema **before** starting the older image:

```sh
docker compose stop spoolman
docker compose run --rm --user 1000:1000 --entrypoint python spoolman -m alembic downgrade 9c2e5f7a1b38
```

(`--entrypoint` because the image's entrypoint always starts the server; use your `PUID:PGID`
instead of `1000:1000` if you changed them, so a SQLite file keeps its owner.)

Better: restore the database backup you made before the upgrade.

## New environment variables

| Variable | Default | |
| --- | --- | --- |
| `SPOOLMAN_BACKUP_UPLOAD_LIMIT_MB` | `1024` | Largest backup file that can be uploaded for a restore. |
| `SPOOLMAN_OUTBOUND_ALLOW_LOOPBACK` | `FALSE` | Lets notification channels and backup targets reach `localhost` / `127.0.0.1` (a Gotify or ntfy on the same host). Off by default so that the server cannot be used to probe services on its own host. |

Existing variables keep their meaning. `SPOOLMAN_DIR_BACKUPS` now also holds the new backups (in
the subfolder `filoq`). `SPOOLMAN_AUTOMATIC_BACKUP` still controls Spoolman's nightly SQLite copy;
the new scheduled backups are set in the web client and are off until you switch them on.

## After the upgrade

* *Notifications → Server*: check the language and time zone; add channels if you want
  notifications outside the web client and the app. The first check only records what already
  holds and sends nothing out.
* *Settings → Data → Backups*: switch on scheduled backups and, if you like, a remote target.
* Integrations need no change.

## Changes in behaviour

* Every change to a spool is now recorded. Writes take one extra insert; nothing else is slower.
* `GET /info` lists the supported features in a new `features` field.
* `GET /spool/{id}` returns an `ETag` header.
* Weighings that cannot be right are reported as notifications; they are applied as before.
