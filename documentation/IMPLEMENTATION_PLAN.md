# FiloQ Spoolman ecosystem extensions: implementation plan

This plan is based on the code as it is on `master` (0.31.1). It lists what exists, what is
reused, and the decisions taken for the new features. The user-facing documentation lives in
`documentation/` next to this file.

## 1. What exists and is reused

| Area | Existing code | Reused for |
| --- | --- | --- |
| Permissions | `spoolman/auth/levels.py` (read < edit < manage), `require_level`, `require_user`, `require_admin` in `spoolman/auth/dependencies.py`, import-time route coverage check in `spoolman/auth/coverage.py` | Every new route is gated with these; the coverage check refuses to start a server with an ungated route. Admin-only: backups, restore, notification channels. |
| Principal | `Principal` (user / apikey / anonymous / disabled) | Attribution of history events (user name, API key name). |
| Audit log | `auth_audit_log`, deliberately security events only (see `spoolman/auth/audit.py`) | Not extended with data changes (its docstring explains why). A separate, domain-level `spool_event` table is used for the spool history. Backup, restore and channel changes are additionally audited there. |
| Instance secret | `spoolman/auth/secret.py` | Key derivation (HKDF) for encrypting channel and backup-target secrets at rest. |
| Settings | `setting` table, every value readable via `GET /setting` and broadcast on websocket | Only for non-secret options (thresholds, toggles, schedules). Never for credentials. |
| Websockets | `websocket_manager` (root tree) and `scan_websocket_manager` | Notifications get a third, separate manager so the root stream of existing consumers (Moonraker, Home Assistant) does not change. |
| Stocktake | `spoolman/database/stocktake.py` incl. `due()` | Overdue-stocktake notifications; corrections applied by a stocktake are recorded as `stocktake` events. |
| Extra fields | Registry + values per entity | Import/export/bulk; the FiloQ app's own fields (`filoq_min_stock` on filaments, `filoq_last_dried` on spools) drive restock and drying notifications, so the app and the server agree. |
| Export | `spoolman/export.py` incl. CSV formula escaping | Reused by all new CSV writers. |
| SQLite backup | `Database.backup` (sqlite3 online backup API, lock timeout) | Native snapshot inside the new backup archive for SQLite. |
| Update check | `spoolman/update_check.py` | Update-available notification. |

## 2. Cross-cutting foundations

* **Change context** (`spoolman/context.py`): a request-scoped context (ASGI middleware + the
  permission gate) carrying who made a change and where it came from. Optional headers
  `X-Spoolman-Source`, `X-Spoolman-Printer`, `X-Spoolman-Job`, `X-Request-Id`; otherwise the
  source is derived from the principal and the user agent (Moonraker, OctoPrint, FiloQ app).
  Third parties need no change.
* **Capabilities** (`GET /api/v1/capabilities`, plus an optional `features` list in `/info`):
  feature name to feature API version, so the app can enable exactly what the server offers.
* **Idempotency** (`Idempotency-Key` header) for consumption, weighing, spool creation, bulk and
  import. Stored per caller; a repeat returns the stored response, a reuse with another body
  is refused with 422.
* **Optimistic concurrency**: `GET /spool/{id}` returns an `ETag` (the id of the spool's latest
  history event); `PATCH /spool/{id}` with `If-Match` answers 412 when the spool changed.
* **Secrets at rest** (`spoolman/secretbox.py`): Fernet with a key derived from the instance
  secret. API responses never contain a secret, only whether one is set.
* **Outbound requests** (`spoolman/outbound.py`): http(s) only, no redirects, timeouts, the
  cloud metadata / link-local range always refused, loopback refused unless
  `SPOOLMAN_OUTBOUND_ALLOW_LOOPBACK` is set; private LAN addresses are allowed on purpose
  (ntfy, Gotify, Home Assistant are usually on the LAN). Error texts are redacted before they
  are logged or stored.

## 3. Spool history (`spool_event`)

One row per business event: date, spool, filament snapshot, type, category, field, old/new
value, weight delta, consumed weight, cost and currency, remaining weight after, location,
source, actor, client, printer, job, comment, batch id. Categories keep consumption apart
from corrections, stocktake differences, refills and master-data changes; only `consumption`
(and weight decreases from a scale) count as consumption. Consecutive consumption events of the
same spool from the same source/printer/job within 15 minutes are merged (Moonraker reports
every few seconds while printing). Recorded inside the same transaction as the change.
Nothing is back-filled; the migration records when tracking started.

## 4. Statistics

Computed on the server (`spoolman/stats.py`) from the spool table (inventory) and
`spool_event` (consumption, costs, stock development), with filters, granularity
day/week/month/year, IANA time zone, comparison period, per-currency amounts, and explicit
data-quality flags. CSV export of every statistic.

## 5. Notifications

Tables `notification`, `notification_read`, `notification_channel`, `notification_delivery`,
`notification_threshold`, `notification_preference`. Evaluator runs periodically and after
changes; a condition is reported once and again only after it cleared (dedup key). Delivery
worker with exponential back-off; permanent failures are recorded. Providers: in-app,
webhook (optional HMAC signature), ntfy, Gotify, Discord, Telegram, SMTP, Home Assistant.
Instant or daily digest per channel. Global (admin) and personal channels; per-user muted
events and read state. Push (APNs/FCM) is documented as a provider extension point.

## 6. CSV import/export and bulk editing

Two-step import (`preview`, `execute`) with encoding/delimiter detection, mapping, templates,
German/international number and date formats, duplicate detection, skip/update/create,
row-numbered errors, one transaction, limits on size and rows, and a revert that refuses when
a record changed after the import. Bulk endpoints for spools and filaments with dry run.

## 7. Backup and restore

Archive format `.fqbak` (zip): `manifest.json` (format version, app version, alembic
revision, database type, row counts, SHA-256 per member), one JSONL file per table, and for
SQLite additionally the native snapshot. Logical dumps are taken inside one transaction
(consistent snapshot) and work on all four databases. Optional AES-256-GCM encryption with a
scrypt-derived key. Targets: local directory (also mounted NAS shares / Docker volumes), S3
compatible (SigV4), WebDAV. Scheduling, retention by age and count, history table. Restore:
verify checksum, version and revision, show contents and impact, take a safety backup, enter
maintenance mode, replace all rows in one transaction preserving ids, reset sequences,
validate counts, leave maintenance mode. Sessions are dropped by a restore.

## 8. Order of work (one commit or more per step)

1. Foundations and capabilities
2. Spool history
3. Statistics and dashboard
4. Notifications
5. Import, export, bulk editing
6. Backup and restore
7. App integration documentation and app changes where feasible
8. Security review, tests, documentation
