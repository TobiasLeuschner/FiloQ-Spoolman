<p align="center">
  <img alt="FiloQ Spoolman logo: a filament spool on a teal background" src=".github/media/filoq-spoolman.svg" width="128">
</p>

# FiloQ Spoolman

_Keep track of your inventory of 3D-printer filament spools — in the look of the [FiloQ](https://www.filoq.de) app._

> [!NOTE]
> **FiloQ Spoolman is an unofficial fork of [Spoolman](https://github.com/Donkie/Spoolman) by Donkie (Daniel Hultgren).**
> It is not affiliated with or supported by the original project. Please report problems with this fork
> [here](https://github.com/TobiasLeuschner/FiloQ-Spoolman/issues), not upstream.
> If you like Spoolman itself, consider [sponsoring its author](https://github.com/sponsors/Donkie).

### What is different from Spoolman
* **FiloQ design**: teal/orange FiloQ colors, the FiloQ logo and the self-hosted Inter font (no Google Fonts requests).
* **Extra fields for locations**, like for spools, filaments and vendors.
* **Mobile fixes**: the inspector's number inputs fit on phone widths, no iOS zoom on form fields, comboboxes stay on screen with the iOS keyboard, long values no longer cause horizontal scrolling.
* **Sign-in, on by default**: on first start you create the owner account; after that the web client asks for a
  username and password. Further users, permission levels (read / edit / manage), API keys and an audit log are
  managed in the web client. This is upstream Spoolman's not yet released sign-in, so the API matches it.
* **Migration assistant**: copies everything from an existing Spoolman instance into a fresh FiloQ Spoolman,
  keeping all IDs (see [Moving from Spoolman](#moving-from-spoolman)).
* **Spool history**: every booking, weighing, correction, refill and move of a spool, with who and what
  (web client, FiloQ app, Moonraker, OctoPrint, scale) made it, a weight curve and a CSV export.
  Corrections are kept apart from consumption.
* **Statistics**: stock value, consumption and its value by period, material, vendor, color, printer and
  location, comparisons with the period before, CSV reports. Money is shown per currency, never added up
  across currencies.
* **Notifications**: nearly empty spools, low stock, due stocktakes and dryings, implausible weighings,
  updates and backups, in the web client and the app and optionally by webhook, ntfy, Gotify, Discord,
  Telegram, e-mail or Home Assistant. Thresholds per spool, filament or material; instant or daily digest.
* **Sensors**: humidity and temperature from Home Assistant or any HTTP/JSON endpoint, read by the server
  around the clock and assigned to a location or a single spool, with a climate history and a limit per place.
  The values go to the spools' extra fields, so the FiloQ app and other clients show them.
* **CSV import and bulk changes**: an import wizard with column mapping, preview, validation, a journal and
  undo; exports of a selection; bulk edits of location, filament, prices and extra fields, archive and delete.
* **Backups**: manual and scheduled, compressed and optionally encrypted, to local storage, a NAS, S3,
  WebDAV or FTP/FTPS, with retention, checksums and a restore wizard that makes a safety backup first. Administrators only.
* **Capabilities for clients**: `GET /api/v1/capabilities` tells apps what this server can do; idempotency
  keys make retried bookings safe. The Spoolman API itself is unchanged.
* The update check and the links in the web client point to this repository.

Documentation: [API extensions](documentation/API.md) · [Notifications](documentation/NOTIFICATIONS.md) ·
[Backups](documentation/BACKUPS.md) · [Sensors](documentation/SENSORS.md) · [Third-party software](documentation/THIRD_PARTY.md) ·
[FiloQ app integration](documentation/APP_INTEGRATION.md) · [Upgrading](documentation/UPGRADING.md)

### FiloQ app
FiloQ Spoolman has a companion app for iPhone and Android: **FiloQ** shows your spools on the phone,
scans their QR labels and NFC tags, and books filament usage straight into your FiloQ Spoolman (or any
Spoolman) instance.

[![Download on the App Store](https://img.shields.io/badge/App%20Store-FiloQ-0E7C6B?logo=apple)](https://apps.apple.com/app/id6832207903)
[![FiloQ website](https://img.shields.io/badge/filoq.de-Android%20%26%20more-F58C28)](https://www.filoq.de)

Everything else, including the API, the database and all integrations, works like upstream Spoolman; the
additions above are new endpoints and optional fields only.
With sign-in switched on, integrations such as Moonraker or OctoPrint need an API key (see [Sign-in](#sign-in)).

Spoolman is a self-hosted web service designed to help you efficiently manage your 3D printer filament spools and monitor their usage. It acts as a centralized database that seamlessly integrates with popular 3D printing software like [OctoPrint](https://octoprint.org/) and [Klipper](https://www.klipper3d.org/)/[Moonraker](https://moonraker.readthedocs.io/en/latest/). When connected, it automatically updates spool weights as printing progresses, giving you real-time insights into filament usage.

[![Spoolman Wiki](https://img.shields.io/badge/Spoolman%20Wiki-blue)](https://github.com/Donkie/Spoolman/wiki)
[![GitHub Release](https://img.shields.io/github/v/release/TobiasLeuschner/FiloQ-Spoolman)](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases)

### Features
* **Filament Management**: Keep comprehensive records of filament types, manufacturers, and individual spools.
* **API Integration**: The [REST API](https://tobiasleuschner.github.io/FiloQ-Spoolman/) allows easy integration with other software, facilitating automated workflows and data exchange.
* **Real-Time Updates**: Stay informed with live spool updates through Websockets, providing immediate feedback during printing operations.
* **Central Filament Database**: A community-supported database of manufacturers and filaments simplify adding new spools to your inventory. Contribute by heading to [SpoolmanDB](https://github.com/Donkie/SpoolmanDB).
* **Web-Based Client**: Spoolman includes a built-in web client that lets you manage data effortlessly:
  * View, create, edit, and delete filament data.
  * Search, group and filter your inventory by manufacturer, material, location and more.
  * Add custom fields to tailor information to your specific needs.
  * Design and print labels with QR codes for easy spool identification and tracking.
  * Contribute to its translation into 18 languages via [Weblate](https://hosted.weblate.org/projects/spoolman/).
* **Database Support**: SQLite, PostgreSQL, MySQL, and CockroachDB.
* **Multi-Printer Management**: Handles spool updates from several printers simultaneously.
* **Advanced Monitoring**: Integrate with [Prometheus](https://prometheus.io/) for detailed historical analysis of filament usage, helping you track and optimize your printing processes. See the [Wiki](https://github.com/Donkie/Spoolman/wiki/Filament-Usage-History) for instructions on how to set it up.

**Spoolman integrates with:**
  * [Moonraker](https://moonraker.readthedocs.io/en/latest/configuration/#spoolman) and most front-ends (Fluidd, KlipperScreen, Mainsail, ...)
  * [OctoPrint](https://github.com/mdziekon/octoprint-spoolman)
  * [OctoEverywhere](https://octoeverywhere.com/spoolman?source=github_spoolman)
  * [Home Assistant](https://github.com/Disane87/spoolman-homeassistant)
  * [MCP Server](https://github.com/Disane87/spoolman-mcp) - Manage your filament inventory through AI assistants like Claude using the Model Context Protocol

**Web client preview:**
![The FiloQ Spoolman web client, showing the spool library with a spool's details open alongside it](.github/media/client-screenshot.png)

<table>
  <tr>
    <td width="50%"><img alt="The FiloQ Spoolman dashboard, showing spools as draggable cards grouped by storage location" src=".github/media/dashboard-screenshot.png"></td>
    <td width="50%"><img alt="The FiloQ Spoolman label designer, showing a 50 by 25 mm spool label with a QR code, filament name and colour swatch" src=".github/media/label-designer-screenshot.png"></td>
  </tr>
  <tr>
    <td align="center"><sub>Dashboard — spools as cards, grouped by location or any other field. Drag one to move it.</sub></td>
    <td align="center"><sub>Label designer — QR labels built from any spool, filament or vendor field.</sub></td>
  </tr>
</table>

## Installation
FiloQ Spoolman is a drop-in replacement for Spoolman: it uses the same database, environment variables and ports.
With Docker, replace the image in your `docker-compose.yml`:

```yaml
services:
  spoolman:
    image: ghcr.io/tobiasleuschner/filoq-spoolman:latest
    restart: unless-stopped
    volumes:
      - ./data:/home/app/.local/share/spoolman
    ports:
      - "7912:8000"
    environment:
      - TZ=Europe/Berlin
```

On **Unraid**, search for *FiloQ Spoolman* in the Apps tab (Community Applications). The template
lives in [TobiasLeuschner/unraid-templates](https://github.com/TobiasLeuschner/unraid-templates) and keeps
its data in `/mnt/user/appdata/filoq-spoolman`.

For everything else, the [Installation page of the Spoolman Wiki](https://github.com/Donkie/Spoolman/wiki/Installation) applies.

If the new client misbehaves on your setup, set `SPOOLMAN_LEGACY_CLIENT=TRUE` to go back to
the previous one. Both ship in every release and talk to the same API, so your data is
untouched either way — but please [report the problem](https://github.com/TobiasLeuschner/FiloQ-Spoolman/issues)
so it can be fixed.

### Sign-in
Sign-in is on by default. The first person to open a new instance creates the owner account, so set it up
before you make the instance reachable for others.

* **Moonraker, OctoPrint, Home Assistant and scripts** cannot type a password. Create an API key in the web client
  under *Account → API keys* and send it as an `X-Api-Key` header or as a bearer token
  (`Authorization: Bearer <key>`). An integration that takes nothing but a server URL can carry the key in the
  URL instead, as the password of basic authentication: `http://moonraker:<key>@<host>:7912`. The user name is
  ignored. An integration that can do none of these will be refused; for that one, switch sign-in off.
* **Moonraker** (Klipper, also on printers like the Snapmaker U1) is such an integration. Create a key with the
  level *edit*, which is enough to book the filament a print used, and put it in `moonraker.conf`:
  ```ini
  [spoolman]
  server: http://moonraker:spoolman_xxxx.yyyy@192.168.1.10:7912
  ```
  Moonraker writes this URL, key included, to its log, and anyone who can open Fluidd or Mainsail can read the
  config. Give Moonraker a key of its own, so you can revoke it without touching anything else.
* **Fluidd and Mainsail live updates** come from a websocket the browser opens straight to Spoolman, from the
  printer's address. Add that address to `SPOOLMAN_CORS_ORIGIN`, exactly as it appears in the browser's address bar,
  e.g. `SPOOLMAN_CORS_ORIGIN=http://192.168.1.50`. They reuse the URL from `moonraker.conf`, key included, so nothing
  else needs configuring: Spoolman asks a browser on a listed address for that key, and the browser sends it.
  The browser then keeps sending the key to Spoolman's address by itself. When you are signed in to the web
  client, your session wins over it, so the web client still runs with your own rights.
  With sign-in off, the origin alone is enough.
* **The [FiloQ app](https://www.filoq.de)** signs in with your username and password once, creates its own API
  key and keeps only that key. Choose *Spoolman account* as the authentication when you add the instance; the app
  also suggests it by itself when it finds sign-in switched on.
* **To switch sign-in off**, set `SPOOLMAN_AUTH_ENABLED=FALSE`. FiloQ Spoolman then behaves like upstream
  Spoolman without sign-in: everyone who can reach it can change everything.

### Moving from Spoolman
There are two ways:

* **Reuse the data directory or database.** Point FiloQ Spoolman at the same `data` volume (or the same
  database). Its migrations run on start and add the tables for sign-in and NFC tags. There is no way back:
  original Spoolman will not start on that database afterwards, so make a backup first.
* **Use the migration assistant** if you would rather keep the old instance as it is, or move to another host or
  database. Start FiloQ Spoolman with an empty database, sign in, and open *Settings → Move from another instance*
  (an empty library also links to it). Enter the old instance's address as this server reaches it, check what
  will be copied, and migrate. Vendors, filaments, spools (archived ones too), extra fields and their values,
  settings and, from another FiloQ Spoolman, NFC tags and location fields come over with their IDs intact, so
  printed QR labels and the active spool in Moonraker stay valid. The base URL for labels and the sign-in
  settings are not copied, and the old instance is not changed. The assistant only runs on an instance that has
  no vendors, filaments or spools yet, and only for administrators.

## License
MIT, like Spoolman. See [LICENSE](LICENSE). Spoolman is © Daniel Hultgren; the FiloQ changes are © Tobias Leuschner.
The bundled Inter font is licensed under the SIL Open Font License (see `client_v2/src/lib/assets/fonts/OFL.txt`).
