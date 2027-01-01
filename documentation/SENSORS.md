# Sensors

FiloQ Spoolman reads humidity and temperature from Home Assistant or any HTTP/JSON endpoint
(Node-RED, ESPHome, a script) and stores the values on your spools and locations. The server
reads them around the clock, also when no phone is on. Web client: **Dashboard → Climate** (`/climate`).

## What is stored

The same three extra fields the FiloQ app uses, so the app, older app versions and any other
client show the values without knowing about sensors:

| Key | Type | Unit |
| --- | --- | --- |
| `filoq_humidity` | float | % |
| `filoq_temperature` | float | °C |
| `filoq_climate_at` | datetime | time of the reading |

They are created on **spools** and **locations** the first time a sensor needs them.

* A sensor assigned to a **location** writes to every active (not archived) spool stored there
  and to the location's own extra fields. The assignment is kept by the location's id, so it
  survives renaming the location.
* A sensor assigned to a **single spool** (its own dry box) takes precedence over its
  location, per value: humidity from the box, temperature still from the room.
* Values are written only when they changed (humidity by at least 1 %, temperature by 0.5 °C)
  or the last write is six hours old. A reading is not a change of the spool: it does not
  appear in the spool's history.
* The **climate history** keeps one point per assignment at most every five minutes, for 90 days
  by default (`sensor_history_days`, 0 keeps everything). It is part of backups.

## Setting up (administrators)

In the web interface (below), or in the FiloQ app, which stores everything on the server (see
*The FiloQ app*).

1. Dashboard → Climate → **Setup** → **Add source**.
   * Home Assistant: the address (`http://homeassistant.local:8123`) and a long-lived access token
     (your profile → Security → Long-lived access tokens). **Test connection** checks the token.
   * HTTP / JSON: the base address, optionally headers such as an API key.
2. **Assign sensors**: pick a location (or enter a spool id) and the entities. For Home Assistant
   the humidity and temperature sensors of the instance are offered; for HTTP give the path
   (relative to the source, or a full URL) and the JSON path (`payload.humidity`,
   `sensors[0].value`; empty when the answer is the number itself). Optionally an own humidity
   limit; otherwise the general one applies.
3. Settings on the same page: read interval (`sensor_interval_minutes`, default 5), the general
   humidity limit (`sensor_humidity_limit`, default 40 %) and how long the history is kept.

Tokens and header values are encrypted with the instance's secret key and never returned by the
API. After restoring a backup on an instance with a different key, the source says so and the
token must be entered again. Requests go through the same address checks as webhooks:
link-local addresses (cloud metadata) are refused, loopback only with
`SPOOLMAN_OUTBOUND_ALLOW_LOOPBACK`, LAN addresses are allowed. Self-signed HTTPS certificates are
not accepted; use http inside the LAN or a trusted certificate.

Reading rules, the same as the FiloQ app's: Home Assistant's `GET /api/states/<entity>`;
`unavailable` and `unknown` count as no value; °F is converted. HTTP answers may be JSON or a
plain number, numbers may be strings with a decimal comma.

## The FiloQ app

A server with this feature lists `sensors` in `GET /api/v1/capabilities`. The FiloQ app then
reads no sensors itself for that server: it shows the values the server writes and the history.

Sources and assignments can be set up in the app too; they are stored here, and the server reads
them. API keys have no administrator rights, so the sensor setup is an opt-in per key, like editing
workflows: **May set up sensors** (`edit_sensors`), which only an administrator can give and which
only works while the key's owner is an administrator and the key has the Manage level. It covers
the `/sensor` setup routes and nothing else (users, keys, backups, the audit log and workflow
credentials still need a session). The app asks for it when an administrator signs in; for a key
the app made before, it offers to turn it on once, with the administrator's password (sign in,
`PATCH /auth/apikey/{id}`, sign out; the password is not kept). `GET /auth/session` tells whether
the caller may (`can_edit_sensors`).

A sensor setup made in the app before can be taken over in one step (`POST /sensor/import`), with
a key that may set up sensors or, otherwise, in an administrator session as above.
With original Spoolman, older FiloQ Spoolman releases and the library on the device, the app
keeps reading sensors itself.

## API

| Endpoint | Level | |
| --- | --- | --- |
| `GET /sensor/bindings` | read | Assignments with their latest values: `last_humidity`, `last_temperature`, `last_read`, `limit`, `too_humid`, `last_error`. |
| `GET /sensor/history?binding_id=\|location_id=\|spool_id=&hours=168` | read | `{"binding_id", "limit", "since", "points": [{"at", "humidity", "temperature"}]}`, at most 500 points, averaged where there are more. For a spool: its own assignment, else its location's. |
| `POST /sensor/read` | manage | Read every sensor now. |
| `GET`, `POST /sensor/sources`, `GET`, `PATCH`, `DELETE /sensor/sources/{id}` | administrator or `edit_sensors` key | `{"name", "kind": "home_assistant\|http", "url", "token", "headers"}`. Responses give `token_set` and `header_names`, never the values. |
| `POST /sensor/sources/test`, `POST /sensor/sources/{id}/test` | administrator or `edit_sensors` key | `{"ok": false, "kind": "unauthorized", "error": "unauthorized: 401"}` |
| `GET /sensor/sources/{id}/entities` | administrator or `edit_sensors` key | Home Assistant's humidity and temperature sensors. |
| `POST /sensor/bindings`, `PATCH`, `DELETE /sensor/bindings/{id}` | administrator or `edit_sensors` key | `{"source_id", "location_id" or "location" or "spool_id", "humidity": {"entity", "path", "fahrenheit"}, "temperature": {...}, "max_humidity"}`. One assignment per location and per spool (409 otherwise). |
| `POST /sensor/import` | administrator or `edit_sensors` key | Takes over the app's setup: sources (reused when kind and URL match) and assignments by location name or spool id. |

Assignments are for administrators too: an assignment decides which URL the server fetches.
Assignments cannot be moved to another place with `PATCH`; delete and create them instead.
