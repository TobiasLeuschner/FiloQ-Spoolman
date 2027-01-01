# Changelog

Release notes are published with each [release](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases).
This file collects what is not released yet.

## Unreleased

### New

* **Sensors**: the server reads humidity and temperature from Home Assistant or an HTTP/JSON endpoint
  (Node-RED, ESPHome) and writes them to the spools of a location, or to a single spool, and to the location.
  A new *Climate* page, linked from the dashboard, shows the latest values and their history with the humidity limit; administrators set up
  sources and assignments there, or in the FiloQ app, which stores them on the server. Tokens are stored
  encrypted. API keys get a new opt-in, *May set up sensors* (`edit_sensors`), that only administrators can give,
  like the one for workflows. The FiloQ app leaves reading sensors to a server that has this (`sensors` in
  `/capabilities`) and can hand its own setup over. See
  [documentation/SENSORS.md](documentation/SENSORS.md).

### Fixes

* A label design created with *New* while the labels page was still loading could vanish from the
  list, and the page then showed another design: the designs being loaded replaced the new one.

A default label design and printing straight from *Add & print label* were released in
[v0.42.0](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases/tag/v0.42.0), workflow steps for NFC tags, drying
and records in [v0.41.0](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases/tag/v0.41.0).
