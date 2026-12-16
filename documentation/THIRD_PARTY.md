# Third-party software

Nothing that talks to Spoolman needs a change for FiloQ Spoolman's extensions. The existing API,
its fields and its websocket messages are unchanged; `tests/test_api_compatibility.py` compares the
API with the recorded one of original Spoolman 0.27 and of FiloQ Spoolman 0.31.1 on every test run.
With sign-in on (the default), integrations need an API key – that part is not new, see the
README's *Sign-in* section.

| Software | Talks to | Notes |
| --- | --- | --- |
| **Moonraker / Klipper** (and Fluidd, Mainsail, KlipperScreen through it) | `GET /spool/{id}`, `PUT /spool/{id}/use`, the root websocket | Bookings appear in the spool history as *Moonraker* (recognised by the user agent) with the API key's name. Reports of one print that arrive within minutes are merged into one entry. Without an `X-Spoolman-Printer` header the printer is the API key's name, so give each printer's Moonraker its own key named after the printer. |
| **Fluidd, Mainsail** live updates | the websocket, from the browser | Unchanged. Notifications use their own websocket (`/api/v1/notification`), so the root stream carries exactly the messages it carried before. |
| **OctoPrint** (Spoolman plugin) | `PUT /spool/{id}/use` | Recognised as *OctoPrint*. |
| **Home Assistant** (spoolman integration) | read endpoints | Unchanged. In addition, Home Assistant can *receive* notifications: add a Home Assistant channel (persistent notification, a `notify` service or the event `filoq_spoolman_notification`). |
| **SpoolmanScale** and other scales | `PUT /spool/{id}/measure` | Recognised as *Scale*. A reading that cannot be right (more filament than before, less than the empty spool) is reported as `weight_deviation`, and still applied as before. |
| **NFC/RFID tags**, QR labels | tags, ids | Ids never change: not through imports (matched by id, tag or name), bulk changes or restores. Tags and labels keep working. |
| **Spoolman API clients, scripts** | anything | Unchanged. New optional headers (`Idempotency-Key`, `X-Spoolman-*`, `If-Match`) are ignored unless sent. |
| **MCP server** (spoolman-mcp) | REST API | Unchanged. |
| **Prometheus** | `/metrics` | Unchanged. |
| **The FiloQ app** | everything | See [APP_INTEGRATION.md](APP_INTEGRATION.md). Older app versions work as before. |

Things to know:

* **Consumption vs. corrections.** Only bookings (`/use`) and weighings that lower the weight count
  as consumption in the history and statistics. Editing `remaining_weight` or `used_weight` by hand
  is a correction. Clients that want to mark a weight change explicitly send
  `X-Spoolman-Reason: consumption|correction|refill|stocktake`.
* **During a restore** every endpoint except `/health`, `/info` and `/backups/status` answers 503
  with `Retry-After` for as long as the restore takes, usually seconds. Moonraker reports a
  temporary error and books with the next update.
* **Original Spoolman** cannot open a database that FiloQ Spoolman has migrated. Reusing the data
  directory is a one-way move (see the README).
