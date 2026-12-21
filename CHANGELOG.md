# Changelog

Release notes are published with each [release](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases).
This file collects what is not released yet.

## Unreleased

### Fixed

- Labels: a filament without a print temperature no longer prints "0 °C". An unset nozzle or bed
  temperature counts as missing, so a block like `{Nozzle {filament.nozzleTemp} °C}` is left out.
- Backups: "Test connection" tests what the form shows, before saving. It used to test the saved
  settings, so a new or changed S3, WebDAV or FTP target failed until it was saved. An empty
  password field still means the stored password.
