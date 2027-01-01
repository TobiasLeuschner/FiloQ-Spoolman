# FiloQ app integration

How the FiloQ app (iOS and Android, Flutter) works with FiloQ Spoolman's extensions, and what any
other mobile client needs to do the same. The app's source is in its own repository; the changes
described here are on its branch `feature/filoq-spoolman-extensions`.

## Principles

* **The app keeps working with every server it worked with before**: original Spoolman, FiloQ
  Spoolman before 0.32, this version, and the demo and on-device library modes. Nothing in the
  server API was removed or tightened (checked by `tests/test_api_compatibility.py` against the
  recorded API of Spoolman 0.27 and FiloQ Spoolman 0.31.1).
* **Detect, don't assume.** The app enables a screen only when the server lists its feature in
  `GET /api/v1/capabilities`. On a server without the document (404), it falls back to probing as
  before and shows none of the new screens.
* **Read-mostly on the phone.** History, notifications and statistics are shown in the app.
  Configuration (channels, thresholds, backups, imports, bulk changes) stays in the web client:
  those are rare, administrative and better done on a large screen.

## Capability detection

`lib/core/api/capabilities.dart`:

1. `GET /capabilities`. If the answer is an object with `features`, every flag comes from it, and
   no probe runs (one request instead of six).
2. Otherwise (404 on original Spoolman, a timeout, a proxy page), the existing probes run, and the
   new flags are off.

| `ServerCapabilities` | Feature | Used for |
| --- | --- | --- |
| `search`, `spoolGroup`, `tags`, `locationExtra`, `stocktake`, `locationIds` | `search`, `spool_groups`, `tags`, `location_extra_fields`, `stocktake`, `location_ids` | as before |
| `spoolHistory` | `spool_history` | Spool → History |
| `statistics` | `statistics` | More → Statistics |
| `notifications` | `notifications` | More → Server notifications |
| `idempotencyKeys` | `idempotency_keys` | Safe resend of offline bookings |
| `serverSensors` | `sensors` | The server reads the sensors; the app reads none for the instance (see below) |
| `csvImport`, `bulkEdit`, `backups` | `csv_import`, `bulk_edit`, `backups` | Detected; handled in the web client |
| `featureVersion(name)` | any | For future feature versions |

The document is cached by the app's offline cache like every GET, so the right screens show while
offline. The demo and the on-device library (`ServerCapabilities.all`) have none of the new
features.

## Change source

Every request carries `X-Spoolman-Source: filoq-app` (`SourceHeaderInterceptor`), so the spool
history shows *FiloQ app* as the origin. Servers without the history ignore the header. The server
also recognises the app by its user agent, so older app versions are attributed too.

## Offline bookings and idempotency

The app queues usage bookings it cannot deliver (`BookingQueue`, table `pending_bookings` in the
per-instance cache database). Before, a booking whose answer got lost ("unconfirmed") was checked
against the spool's used weight before sending again, and became a conflict for the user to decide
when another client had booked in between.

Now every booking gets an `Idempotency-Key` (`filoq-` + 128 random bits), stored with the queued
entry (new nullable column `request_key`, cache schema 3; entries of older app versions keep
`null` and the old check) and sent with every attempt. When the server has `idempotency_keys` and
the entry is younger than 23 hours (the server keeps keys for 24), an unconfirmed booking is simply
sent again: if the first attempt arrived, the server answers from it and books nothing. Older
entries, older app data and servers without the feature keep the previous check. Weighing is still
never queued.

## Screens

| Screen | Route | Server calls |
| --- | --- | --- |
| Spool → History | `/spool/:id/history` | `GET /spool/{id}/history?category=&limit=30&offset=` (endless list), `GET /spool/{id}/history/summary` |
| More → Server notifications | `/server-notifications` | `GET /notification?lang=<app language>&unread_only=&limit=30&offset=`, `GET /notification/summary` (badge), `POST /notification/{id}/read`/`unread`, `POST /notification/read-all` |
| More → Statistics | `/statistics` | `GET /stats/inventory`, `GET /stats/consumption?date_from=&date_to=&granularity=day\|week\|month&group_by=material&compare=true` |
| Settings → Sensors | `/sensors` | `GET /sensor/bindings` (every minute while open), `GET /sensor/history?binding_id=&hours=24\|168\|720\|2160`, `POST /sensor/read`, `POST /sensor/import` (administrator session) |

* **History**: consumed amount, per day, value per currency, number of entries, the remaining
  weight as a step line, a note when the spool is older than the history, filter chips per
  category, every entry with date, origin (FiloQ app, web, Moonraker, …), user, printer and the
  number of merged reports. Unknown event types and sources of a newer server are shown by their
  name instead of failing.
* **Server notifications**: all or unread, in the app's language, severity icon with a label for
  screen readers, mark one or all as read, a tap opens the spool. The unread count is shown on the
  More tab entry. The app's own background alerts (stock, drying, sensors, printers) are separate
  and keep working with any server.
* **Statistics**: stock figures, consumption over 30 days, 90 days or 12 months with the change to
  the period before, a bar per period and the share per material. Money is shown per currency.

Errors use the app's existing error views (`ApiException`): 401/403 show the permission message,
offline shows cached data where available, 503 during a restore is a temporary server error and the
pull-to-refresh retries.

## Sensors

With `sensors` the server reads humidity and temperature ([SENSORS.md](SENSORS.md)) and the app
stops its own reading for that instance, in the foreground and in the background task, so nothing
runs twice and nothing is set up twice. Until the capabilities are known the app reads nothing;
when they cannot be fetched, the last answer (kept per instance for the background task) counts.

* The climate badges on locations, the spool detail and the dashboard's "humidity too high" use the
  server's assignments and `limit` instead of the app's setup.
* The humidity notification stays an app feature: the background task asks `GET /sensor/bindings`
  and notifies for `last_humidity` above `limit`, once per condition, as before.
* Setup in the app: when `GET /auth/session` says `can_edit_sensors`, Settings → Sensors lists the
  server's sources and assignments and edits them with the app's own screens, through the `/sensor`
  routes (`ServerSensorSetup`; `LocalSensorSetup` is the app's own setup). Tokens and header values
  are write-only: an empty field keeps the stored one. An administrator's app key is issued with
  `edit_sensors`; for an older key the app offers to turn it on once in an administrator session
  (`AccountAuth.asAdmin`: sign in, `PATCH /auth/apikey/{keyId}`, sign out; the password is not
  kept). That works only for the administrator's own key.
* Hand-over of the app's setup: `POST /sensor/import` with the app's key, on 403 in an
  administrator session. After a complete import the app removes its own setup.

## Permissions

The app signs in with a user's password once and then uses its own API key. An API key inherits at
most its user's level. History, statistics and notifications need the `read` level; marking
notifications as read needs a signed-in principal (an API key counts and shares its user's read
status with the web client). Backups are administrator-only and API keys never have administrator
rights, so the app cannot reach them even by accident.

## Tests

In the app repository:

* `test/core/api/capabilities_test.dart`: the document replaces the probes; an unusable document
  and original Spoolman fall back to probing; demo/local have none of the features.
* `test/core/idempotent_booking_test.dart`: the same key on every attempt and the source header;
  answer lost and someone else booked meanwhile → booked once without a conflict; without server
  support → conflict as before; keys older than 23 hours are not trusted; queue entries of an older
  app version survive the cache migration from schema 2 to 3.
* `test/widget/filoq_spoolman_extensions_test.dart`: the three screens against a simulated server
  (currencies not added, filters, read status, language parameter, range switch), and that none of
  them appears on original Spoolman, which only sees one extra request (`GET /capabilities`).
* `test/support/api_contract.dart` checks every request the app sends in widget tests against the
  routes and parameters of FiloQ Spoolman.
* `test/integration/filoq_extensions_test.dart` runs against a real server
  (`FILOQ_SPOOLMAN_URL`, `FILOQ_SPOOLMAN_KEY`): capability document, an idempotent booking that is
  booked once and attributed to the app, notifications in German and the read status, statistics
  for every range. It was run against this branch together with the existing stocktake and
  location-id integration tests.

Not tested: the app on a physical device or simulator (only widget tests and API-level integration
tests ran), and the native layers of iOS and Android (no platform code was changed: the features
are Dart only).

## Open points

* Push notifications while the app is closed need APNs/FCM and are not built (see
  [NOTIFICATIONS.md](NOTIFICATIONS.md)); the app shows server notifications when opened. ntfy is
  the recommended way to get them on a phone today.
* Statistics periods use the server's time zone (`notification_time_zone`): the app does not send
  `tz`, because Flutter has no portable way to get the device's IANA zone without a new plugin.
* Adding history notes or drying entries from the app, and editing thresholds, are possible through
  the API but not offered in the app yet.
