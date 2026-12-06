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
* The update check and the links in the web client point to this repository.

Everything else, including the API, the database and all integrations, works exactly like upstream Spoolman.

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

For everything else, the [Installation page of the Spoolman Wiki](https://github.com/Donkie/Spoolman/wiki/Installation) applies.

If the new client misbehaves on your setup, set `SPOOLMAN_LEGACY_CLIENT=TRUE` to go back to
the previous one. Both ship in every release and talk to the same API, so your data is
untouched either way — but please [report the problem](https://github.com/TobiasLeuschner/FiloQ-Spoolman/issues)
so it can be fixed.

## License
MIT, like Spoolman. See [LICENSE](LICENSE). Spoolman is © Daniel Hultgren; the FiloQ changes are © Tobias Leuschner.
The bundled Inter font is licensed under the SIL Open Font License (see `client_v2/src/lib/assets/fonts/OFL.txt`).
