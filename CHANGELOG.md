# Changelog

Release notes are published with each [release](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases).
This file collects what is not released yet.

## Unreleased

### Added
- Spool history: every change to a spool with its origin, user, printer and job; per-spool summary
  with consumption, value per currency and weight curve; CSV export; drying and notes by hand.
  Consumption and corrections are kept apart; nothing is reconstructed for the time before the update.
- Statistics: stock and its value, consumption and its value by period and by material, vendor, color,
  printer, location, filament or source, comparison with the period before, stock development, CSV
  reports. A statistics page in the web client with key figures, charts, filters and data tables.
- Notification center: ten event types, per-user read status and muting, nearly-empty thresholds per
  spool, filament or material, channels (webhook, ntfy, Gotify, Discord, Telegram, e-mail, Home
  Assistant) with event filter, minimum severity, instant or daily digest, test button, retries and
  delivery status. Texts in English and German.
- CSV import with detection of delimiter and encoding, column mapping (English and German names),
  templates, preview, validation, duplicate handling, one transaction, journal and undo. Exports of a
  selection or filter, with a choice of delimiter. Bulk changes of spools and filaments with a dry run.
- Backups of all data as `.fqbak` (JSON per table, checksums, signed manifest, optional AES-256-GCM
  encryption) to the local backup folder, S3, WebDAV or FTP/FTPS, manual or hourly/daily/weekly with retention;
  restore with a check, a safety backup, maintenance mode and one transaction. Administrators only.
- `GET /api/v1/capabilities`, `Idempotency-Key`, `ETag`/`If-Match` on spools, `X-Spoolman-*` change
  headers.

### Fixed
- Average consumption per day or month no longer jumps when consumption predates the start of the
  history (imported or dated back).

### Upgrade notes
- New tables only; see [documentation/UPGRADING.md](documentation/UPGRADING.md) for the migrations,
  how to downgrade and the new environment variables `SPOOLMAN_BACKUP_UPLOAD_LIMIT_MB` and
  `SPOOLMAN_OUTBOUND_ALLOW_LOOPBACK`.
