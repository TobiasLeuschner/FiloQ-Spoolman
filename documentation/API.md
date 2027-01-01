# FiloQ Spoolman API extensions

FiloQ Spoolman keeps the complete Spoolman API (`/api/v1/...`) unchanged. Everything on this page
is an addition: optional headers, optional response fields and new endpoints. A client written for
original Spoolman works without change; a client that wants the additions detects them first
(see [Capabilities](#capabilities)).

The interactive reference of every endpoint, with all fields, is served by the server itself at
`/api/v1/docs` (Swagger UI) and `/api/v1/openapi.json`. This page explains the conventions and
gives examples.

Contents: [Capabilities](#capabilities) · [Conventions](#conventions) · [Errors](#errors) ·
[Spool history](#spool-history) · [Statistics](#statistics) · [Notifications](#notifications) ·
[Import, export and bulk changes](#import-export-and-bulk-changes) · [Backups](#backups) ·
[Workflows](#workflows) ·
[Endpoint list with permissions](#endpoint-list-with-permissions)

## Capabilities

```http
GET /api/v1/capabilities
```

```json
{
  "server": "filoq-spoolman",
  "version": "0.32.0",
  "api_version": "1.0",
  "features": {
    "auth": 1, "tags": 1, "search": 1, "spool_groups": 1, "location_extra_fields": 1,
    "location_ids": 1, "stocktake": 1, "spool_history": 1, "spool_etag": 1, "statistics": 1,
    "cost_statistics": 1, "notifications": 1, "notification_channels": 1, "csv_import": 1,
    "bulk_edit": 1, "export_selection": 1, "backups": 1, "idempotency_keys": 1,
    "change_source_headers": 1, "workflows": 1, "workflow_webhooks": 1, "workflow_http": 1,
    "workflow_schedules": 1, "sensors": 1
  }
}
```

* Needs the `read` level (like every read endpoint; with sign-in off, nothing).
* `features` maps a feature to the version of its API. **A feature that is missing is not
  supported.** A feature's version goes up when its endpoints gain something worth detecting; an
  incompatible change gets a new feature name, so an old client never misreads a new server.
* `api_version` is the version of this document. Its major number changes only if the shape of
  the document changes incompatibly. Ignore features you do not know.
* Original Spoolman and FiloQ Spoolman before 0.32 answer **404**. Fall back to probing the
  endpoints you need (as the FiloQ app does) and assume none of the features below.
* `GET /api/v1/info` additionally lists the feature names in `features`, for clients that read
  `/info` anyway.

## Conventions

### Times
All times are UTC, ISO 8601. Responses end in `Z`. Query parameters accept an offset
(`2026-03-01T00:00:00+01:00`); a time without one is read as UTC.

### Paging
List endpoints take `limit` and `offset` and return the total in the `X-Total-Count` header, like
Spoolman's own lists. `GET /notification` also returns `X-Unread-Count`.

### Change source headers (`change_source_headers`)
Optional headers on any write request. They end up in the spool history; nothing else depends
on them.

| Header | Meaning |
| --- | --- |
| `X-Spoolman-Source` | Where the change comes from. Known names: `web`, `api`, `filoq-app`, `moonraker`, `octoprint`, `home-assistant`, `scale`. Other names are stored as given, lowercased and reduced to safe characters. |
| `X-Spoolman-Printer` | The printer, e.g. `Voron 2.4`. |
| `X-Spoolman-Job` | The print job, e.g. the file name. |
| `X-Spoolman-Reason` | For weight changes: `consumption`, `correction`, `refill` or `stocktake`. Decides whether a change counts as consumption. |
| `X-Spoolman-Comment` | A comment stored with the history entry. |
| `X-Request-Id` | Echoed in logs. |

Without the headers the source is derived from the credential and the user agent (Moonraker,
OctoPrint, the FiloQ app and the Home Assistant integration are recognised), so third-party
software needs no change.

### Idempotency keys (`idempotency_keys`)
A client that may repeat a write (a phone that lost the connection while booking) sends
`Idempotency-Key: <1 to 128 printable characters>`, a new random value per intended change and the
same value on every retry of it.

* Supported on consumption (`PUT /spool/{id}/use`), weighing (`PUT /spool/{id}/measure`) and spool
  creation (`POST /spool`): the writes a phone repeats. Bulk changes and imports are not covered;
  they are started by hand and their result is shown before anything else happens.
* A repeat returns the stored response of the first request with the header
  `Idempotent-Replayed: true`; the change runs once.
* Keys are scoped to the credential (a user, or an API key) and kept for **24 hours**.
* The same key with a different body or endpoint: **422**. A repeat while the first request is
  still running: **409**, retry shortly. Failed requests (5xx) are not stored and can be retried.
* Without the header nothing changes.

```http
PUT /api/v1/spool/12/use
Idempotency-Key: filoq-5f0c8e1d9a7b4c3e2f1a0b9c8d7e6f5a
Content-Type: application/json

{"use_weight": 23.5}
```

### Optimistic concurrency (`spool_etag`)
`GET /spool/{id}` returns an `ETag`. Send it back as `If-Match` with `PATCH /spool/{id}`; if the
spool changed in between, the answer is **412** and nothing is written. Without `If-Match` a
PATCH behaves as in Spoolman (last write wins).

### Maintenance
While a backup is restored, every endpoint except `/health`, `/info` and `/backups/status` answers
**503** with `Retry-After` and `{"maintenance": true}`. Websockets are
closed with code 1013. Clients should wait and retry, not report an error.

## Errors

Errors are JSON with a `message`:

```json
{"message": "This operation requires the 'manage' permission level."}
```

| Status | Meaning |
| --- | --- |
| 400 | A parameter is out of range or inconsistent (e.g. `date_to` before `date_from`, an unknown time zone). |
| 401 | Not signed in (sign-in on, no credential). |
| 403 | Signed in but not allowed: the level is too low, or administrator rights are needed. |
| 404 | The item does not exist. On original Spoolman also: the endpoint does not exist. |
| 409 | A duplicate request with the same idempotency key is still running; or a restore/backup is already running. |
| 412 | `If-Match` did not match: the spool changed. |
| 413 | Request body larger than 32 MB (checked before anything else, for every route), or a backup upload larger than `SPOOLMAN_BACKUP_UPLOAD_LIMIT_MB`. |
| 422 | Validation error (FastAPI format with `detail`), or an idempotency key reused with another body. |
| 503 | Maintenance (restore running). |

## Spool history

Every change to a spool is recorded in `spool_event`: consumption, corrections, weighing, refills,
moves, master data changes, archiving, tags, drying and notes. Consumption and corrections are
kept apart: only `category: consumption` counts as consumption in the statistics. Reports of the
same print that arrive within minutes (Moonraker reports in steps) are merged into one entry
(`merged_count`, `date_end`).

The history starts when the migration that created it ran (setting `spool_history_since`). Nothing
is reconstructed for earlier changes; `complete: false` in the summary says so.

```http
GET /api/v1/spool/12/history?category=consumption,correction&limit=50&offset=0&order=desc
```

```json
[
  {
    "id": 311, "date": "2026-11-18T22:44:21Z", "date_end": "2026-11-19T01:10:02Z",
    "spool_id": 12, "filament_id": 3, "event_type": "consumed", "category": "consumption",
    "old_value": 1000.0, "new_value": 892.3, "weight_delta": -107.7, "consumed": 107.7,
    "cost": 2.69, "currency": "EUR", "remaining_weight": 892.3, "location": "Shelf A",
    "source": "moonraker", "actor_kind": "apikey", "actor_name": "moonraker",
    "printer": "Voron", "job": "benchy.gcode", "merged_count": 4
  }
]
```

Filters (all optional, comma-separated where it says so): `event_type`, `category`, `source`,
`printer`, `batch_id`, `date_from`, `date_to`. Categories: `consumption`, `correction`,
`stocktake`, `refill`, `movement`, `master_data`, `lifecycle`, `tag`, `drying`, `note`.

| Endpoint | Level | |
| --- | --- | --- |
| `GET /spool/{id}/history` | read | Entries of one spool, newest first. |
| `GET /spool/{id}/history/summary` | read | Consumed amount, per day, cost per currency, by source and printer, weight curve, `complete`. |
| `GET /spool/{id}/history/export` | read | CSV (`delimiter=comma\|semicolon\|tab`). |
| `POST /spool/{id}/history` | edit | Record `dried` or `note` by hand: `{"event_type": "dried", "date": null, "comment": "4 h at 55 °C"}`. Other entries are written by the server only. |
| `GET /history` | read | All spools; also `spool_id`, `filament_id`. Entries of deleted spools keep `spool_label`. |
| `GET /history/export` | read | CSV of the above. |
| `PATCH /history/{id}` | edit | Change the comment only: `{"comment": "..."}`. Amounts and dates cannot be edited. |

## Statistics

Computed on the server from the spool history and the current stock. Amounts of money are returned
**per currency** (`{"EUR": 12.5, "USD": 3.0}`) and never added up across currencies. Every response
has `data_quality` saying what could not be counted (spools without price, consumption before
the history started, consumption without printer).

Common filters: `vendor_id`, `material`, `color`, `location`, `printer` (consumption only),
`filament_id`; comma-separated. Ranges: `date_from` (default 30 days ago), `date_to` (default now,
exclusive), `granularity=day|week|month|year`, `tz` (IANA name; default the server's notification
time zone).

| Endpoint | Level | |
| --- | --- | --- |
| `GET /stats/inventory` | read | Spools, weights, stock value, purchase cost, average price per kg, nearly empty / used up / unused. |
| `GET /stats/consumption` | read | Consumption and value per period, `group_by=material\|vendor\|color\|printer\|location\|filament\|source`, top and least used filaments (a filament in the top list is not repeated in the least used one), `compare=true` adds the period before. |
| `GET /stats/stock` | read | Remaining weight and value per period, worked back from today through the history; `null` before the history started. |
| `GET /stats/spool-values` | read | Value of each spool. |
| `GET /stats/export` | read | CSV of `report=consumption\|groups\|stock\|spool-values\|inventory`. |

```http
GET /api/v1/stats/consumption?date_from=2026-01-01T00:00:00Z&date_to=2026-03-01T00:00:00Z&granularity=month&group_by=material&compare=true
```

```json
{
  "consumed": 400.0, "cost": {"EUR": 8.0}, "events": 2, "unvalued": 0.0,
  "average_per_day": 6.78, "average_per_month": 206.4,
  "series": [{"period": "2026-01", "start": "2026-01-01", "consumed": 100.0, "cost": {"EUR": 2.0}, "events": 1, "unvalued": 0.0, "groups": {"pla": 100.0}}],
  "groups": [{"key": "petg", "label": "PETG", "share": 0.75, "consumed": 300.0, "cost": {"EUR": 6.0}, "events": 1, "unvalued": 0.0}],
  "previous": {"date_from": "2025-11-01T00:00:00Z", "date_to": "2026-01-01T00:00:00Z", "consumed": 250.0, "cost": {"EUR": 5.0}, "partial": false},
  "data_quality": {"history_since": "2025-01-01T00:00:00Z", "partial": false}
}
```

Averages are taken over the part of the range that is covered: from the later of the range start
and the start of the history (or the earliest recorded consumption, if that is earlier).

## Notifications

See [NOTIFICATIONS.md](NOTIFICATIONS.md) for what is reported and how channels behave.

| Endpoint | Level | |
| --- | --- | --- |
| `GET /notification` | read | Newest first with `read` for the caller. `unread_only`, `active_only`, `event_type`, `severity`, `include_muted`, `include_deliveries` (delivery status per channel), `lang=en\|de` renders title and message in that language. A websocket on the same path announces new ones. |
| `GET /notification/summary` | read | `{"unread": 3, "active": 5, "unread_by_severity": {"warning": 1, "info": 2}}` |
| `POST /notification/{id}/read`, `/unread`, `POST /notification/read-all` | read, signed in | Read status per user. API keys share the status of the user who owns them. Anonymous callers get 403. |
| `DELETE /notification/{id}` | manage | |
| `GET`/`PUT /notification/preferences` | read, signed in | `{"muted_events": ["spool_low"]}`: events this user does not want to see. |
| `GET /notification/events` | read | Event types with their default severity and whether they are on. |
| `GET /notification/thresholds`, `PUT`, `DELETE /notification/thresholds/{id}` | read / edit | Nearly-empty thresholds: `{"scope": "spool\|filament\|material", "scope_key": "12", "low_weight": 150}`. |
| `POST /notification/evaluate` | manage | Check the conditions now. |
| `GET /notification/providers`, `/notification/channels...` | administrator | Channels; see NOTIFICATIONS.md. Secrets are write-only: responses say which are set, never their value. |

## Import, export and bulk changes

| Endpoint | Level | |
| --- | --- | --- |
| `GET /import/targets` | manage | What can be imported (`spool`, `filament`, `vendor`, `location`) and its columns. |
| `GET /import/template?entity=spool` | manage | An empty CSV with the right columns. |
| `POST /import/preview` | manage | Detects delimiter, encoding and columns, validates every row, writes nothing. |
| `POST /import` | manage | Runs the import in one transaction: all rows or none (unless `skip_invalid`, which leaves out the invalid rows). |
| `GET /import/batches`, `GET /import/batches/{id}` | manage | Import journal with counts and row errors. |
| `POST /import/batches/{id}/revert` | manage | Takes an import back: created items are deleted, updated ones get their old values. Refused for items changed since. |
| `GET /export/spools?ids=1,2&delimiter=semicolon` (also `filaments`, `vendors`, `locations`) | manage | Selection, filtered or all. Cells starting with `=`, `+`, `-`, `@`, tab or CR are prefixed so spreadsheets do not run them as formulas. |
| `POST /bulk/spool`, `POST /bulk/filament` | edit | `{"ids": [1,2,3], "action": "update\|archive\|unarchive\|delete", "data": {...}, "dry_run": true}`. `dry_run` shows what would change. `delete` needs the manage level, as for single items; a filament that still has spools is not deleted. IDs, NFC tags and QR codes stay. |

Import body:

```json
{
  "entity": "spool",
  "content": "<the file, base64>",
  "filename": "spools.csv",
  "mapping": {"Gewicht": "remaining_weight", "Ort": "location"},
  "delimiter": "auto", "encoding": "auto",
  "number_format": "auto", "date_format": "auto", "weight_unit": "g", "time_zone": "Europe/Berlin",
  "on_existing": "update", "create_missing": true, "skip_invalid": false
}
```

`mapping` maps a column name to a target key from `/import/targets`; left out, columns are
recognised by their English or German names. `number_format`: `auto`, `de` (1.234,5) or `en`
(1,234.5). `date_format`: `auto`, `dmy`, `mdy` or `ymd`. `on_existing` (`skip`, `update` or
`create`) decides what happens to a line that matches an existing item by id, NFC tag or name.

Limits: 10 MB per file and 50 000 rows.

## Backups

Administrators only (`manage` level **and** administrator rights; API keys never qualify). See
[BACKUPS.md](BACKUPS.md).

| Endpoint | |
| --- | --- |
| `GET /backups/status` | read level: `{"maintenance": false, "backup_running": false}` (for clients that see 503s). |
| `GET`/`PUT /backups/config` | Schedule, retention, compression, encryption, S3/WebDAV/FTP targets. Secrets are write-only. |
| `POST /backups/targets/{local\|s3\|webdav\|ftp}/test` | Lists the target's backups: `{"ok": true, "files": 3}` or `{"ok": false, "error": "..."}`. |
| `GET /backups`, `POST /backups` (`{"note": "..."}`) | List, create now. |
| `GET /backups/{id}/download`, `DELETE /backups/{id}` | |
| `POST /backups/upload?filename=...` | Body: the `.fqbak` file (`application/octet-stream`). |
| `GET /backups/remote/{name}`, `POST /backups/remote/{name}/fetch` | Backups at a target, copy one here. |
| `POST /backups/{id}/inspect` | Checksums, format and schema version, compatibility, what a restore would replace. Optional `{"passphrase": "..."}`. |
| `POST /backups/{id}/restore` | `{"confirm": true, "passphrase": null}`. Makes a safety backup first, then replaces everything. 409 while another restore or backup runs. |

## Workflows

See [WORKFLOWS.md](WORKFLOWS.md) for what workflows do. Creating and changing them is for
administrators; everyone who can read sees them and their runs.

The problems the server finds in a definition (`issues`) and its refusals come in English, or in
German with `?lang=de` or an `Accept-Language: de` header on any of these endpoints. The `code` of
an issue stays the same in every language.

| Endpoint | Level | |
| --- | --- | --- |
| `GET /workflow` | read | All workflows. A websocket on the same path announces changes to workflows (`added`, `updated`, `deleted`) and runs (`execution`). |
| `GET /workflow/{id}` | read | With its `definition`, `revision`, `issues` (what would not work) and the last run. |
| `GET /workflow/catalog?lang=de` | read | The building blocks: triggers, actions, operators, functions, fields of spools, filaments and vendors (your own fields included), variables, units, limits; and the workflows, credentials, webhooks and channels a definition can refer to. Editors build their pickers from it. |
| `GET /workflow/manual?entity_type=spool` | read | Enabled workflows to run by hand on a spool (for its menu). |
| `POST /workflow/{id}/run` | edit | `{"entity_type": "spool", "entity_ids": [12, 13]}` or `{}`. Runs a workflow with a *Run by hand* trigger now and returns the runs. |
| `GET /workflow/executions` | read | Runs, newest first: `workflow_id`, `status`, `entity_type`, `entity_id`, `trigger_type`, `limit`, `offset`; total in `x-total-count`. |
| `GET /workflow/executions/{id}` | read | With the step log and the event. |
| `POST /workflow/executions/{id}/cancel`, `DELETE /workflow/executions/{id}`, `DELETE /workflow/executions` | administrator | Cancel a waiting run, delete one, delete the finished ones. |
| `POST /workflow` | administrator | `{"name", "description", "icon", "color", "enabled", "definition"}`. Switching on with errors in the definition is refused (400 with `issues`). |
| `PUT /workflow/{id}` | administrator | Send `revision` with the change; if someone saved in the meantime, 409 with `current`. |
| `POST /workflow/{id}/enabled` | administrator | `{"enabled": true}`. Switching on reacts only to what happens from then on. |
| `POST /workflow/{id}/duplicate`, `DELETE /workflow/{id}` | administrator | A copy starts switched off. Deleting cancels waiting runs; finished runs stay in the history. |
| `POST /workflow/validate` | administrator | `{"definition", "workflow_id"}`: the definition normalised, with `issues` (`path`, `message`, `code`, `severity`, `step_id`). Saves nothing. |
| `POST /workflow/simulate` | administrator | `{"definition", "inputs": {"spool_id": 12, "spool": {"location": "Shelf"}, "event": {"changes": {"location": {"old": "A", "new": "B"}}}, "responses": {"h1": {"status": 200, "body": {}}}}}`. Step log and changes; changes nothing, sends nothing. |
| `POST /workflow/http-test` | administrator | `{"config": <HTTP step config>, "inputs": {...}, "send": false}`: what would be sent (credentials masked); with `send`, also the answer. |
| `POST /workflow/schedule-preview` | read | The next times of an *At a time* trigger config. |
| `GET /workflow/templates?lang=de`, `POST /workflow/templates`, `DELETE /workflow/templates/{id}`, `POST /workflow/templates/{id}/use` | read / administrator | Built-in and saved templates. `use` fills in the template's parameters (`{"params": {"date_field": "extra.opened_at"}}`) and returns the checked definition; it creates nothing. |
| `GET /workflow/export?ids=1,2`, `POST /workflow/import` | administrator | `{"format": "filoq-workflows", "version": 1, "workflows": [...]}`. Imported workflows start switched off. Credentials are never exported. |
| `GET`, `POST /workflow/credentials`, `PATCH`, `DELETE /workflow/credentials/{id}` | administrator | `{"name", "kind": "basic\|bearer\|api_key\|headers", "config", "secrets", "allowed_hosts"}`. Secrets are write-only; responses list which are set (`secrets_set`) and which workflows use them (`used_by`). Deleting credentials in use: 409. |
| `GET`, `POST /workflow/webhooks`, `PATCH`, `DELETE /workflow/webhooks/{id}`, `POST /workflow/webhooks/{id}/rotate` | administrator | Creating and rotating return the `token` once. |
| `POST /workflow/hook/{slug}` | none (webhook token) | For other systems. Token as `X-Webhook-Token`, `Authorization: Bearer …` or `?token=`. 202 accepted, 401 wrong token, 404 unknown or switched off, 413 over 64 KB, 429 over the rate limit. |
| `POST /workflow/device-event` | edit | `{"kind": "tag.written", "uid": "04A1…", "spool_id": 12, "device": "Pixel"}`: events only a device sees (the FiloQ app wrote a tag). |

A definition:

```json
{
  "format": 1,
  "triggers": [{"id": "t1", "type": "spool.tag_added", "config": {"first_only": false}}],
  "conditions": {"type": "group", "op": "and", "negate": false, "items": [
    {"type": "compare", "left": "spool.archived", "op": "is_false"}
  ]},
  "actions": [
    {"id": "a1", "type": "spool.set_field",
     "config": {"field": "first_used", "value": {"mode": "now"}, "overwrite": "if_empty"}},
    {"id": "a2", "type": "spool.set_field",
     "config": {"field": "extra.opened_at", "value": {"mode": "now"}, "overwrite": "if_empty"},
     "on_error": "continue"}
  ],
  "else_actions": [],
  "options": {"react_to_workflows": false, "cooldown_seconds": 0, "max_duration_seconds": 300,
              "notify_on_failure": false, "include_bulk": true}
}
```

Steps can also have `name`, `enabled`, `condition` (skips only that step), `on_error`
(`stop`, `continue`, `else` with `error_steps`), and nested steps (`then`/`else` for `logic.if`,
`steps` for loops). The catalog lists every trigger, step and setting with its options.

Run statuses: `pending`, `scheduled` (waiting; `resume_at`), `running`, `success`, `partial`,
`skipped` (with the reason in `summary`, e.g. a prevented loop), `failed`, `cancelled`.

## Sensors (`sensors`)

Humidity and temperature read by the server; see [SENSORS.md](SENSORS.md) for the endpoints.

## Endpoint list with permissions

Levels: **read** < **edit** < **manage**; **administrator** additionally needs the administrator
flag. With sign-in off (`SPOOLMAN_AUTH_ENABLED=FALSE`) every check passes, like in Spoolman.
The server refuses to start if a route has no permission check.

| Method | Path | Level |
| --- | --- | --- |
| GET | /capabilities | read |
| GET | /spool/{id}/history, /spool/{id}/history/summary, /spool/{id}/history/export | read |
| POST | /spool/{id}/history | edit |
| GET | /history, /history/export | read |
| PATCH | /history/{id} | edit |
| GET | /stats/inventory, /stats/consumption, /stats/stock, /stats/spool-values, /stats/export | read |
| GET | /notification, /notification/summary, /notification/events, /notification/thresholds | read |
| POST | /notification/{id}/read, /notification/{id}/unread, /notification/read-all | read (signed in) |
| GET, PUT | /notification/preferences | read (signed in) |
| PUT, DELETE | /notification/thresholds, /notification/thresholds/{id} | edit |
| POST | /notification/evaluate | manage |
| DELETE | /notification/{id} | manage |
| GET, POST, PATCH, DELETE | /notification/providers, /notification/channels, /notification/channels/{id}, /notification/channels/{id}/test | administrator |
| GET | /sensor/bindings, /sensor/history | read |
| POST | /sensor/read | manage |
| GET, POST, PATCH, DELETE | /sensor/sources, /sensor/sources/{id}, /sensor/sources/test, /sensor/sources/{id}/test, /sensor/sources/{id}/entities, /sensor/bindings, /sensor/bindings/{id}, /sensor/import | administrator, or an API key with `edit_sensors` |
| GET, POST | /import/targets, /import/template, /import/preview, /import, /import/batches, /import/batches/{id}, /import/batches/{id}/revert | manage |
| GET | /export/spools, /export/filaments, /export/vendors, /export/locations | manage |
| POST | /bulk/spool, /bulk/filament | edit (action `delete`: manage) |
| GET | /workflow, /workflow/{id}, /workflow/catalog, /workflow/manual, /workflow/executions, /workflow/executions/{id}, /workflow/templates | read |
| POST | /workflow/schedule-preview | read |
| POST | /workflow/{id}/run, /workflow/device-event | edit |
| POST, PUT, DELETE | /workflow, /workflow/{id}, /workflow/{id}/enabled, /workflow/{id}/duplicate, /workflow/validate, /workflow/simulate, /workflow/http-test, /workflow/import, /workflow/templates..., /workflow/executions... | administrator |
| GET, POST, PATCH, DELETE | /workflow/export, /workflow/credentials..., /workflow/webhooks... | administrator |
| POST | /workflow/hook/{slug} | none: the webhook's token |
| GET | /backups/status | read |
| all | every other /backups route | administrator |
