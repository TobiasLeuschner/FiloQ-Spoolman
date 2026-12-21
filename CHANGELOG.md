# Changelog

Release notes are published with each [release](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases).
This file collects what is not released yet.

## Unreleased

### Fixed

- Labels: a filament without a print temperature no longer prints "0 °C". An unset nozzle or bed
  temperature counts as missing, so a block like `{Nozzle {filament.nozzleTemp} °C}` is left out.
