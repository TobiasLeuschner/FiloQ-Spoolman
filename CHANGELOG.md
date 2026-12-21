# Changelog

Release notes are published with each [release](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases).
This file collects what is not released yet.

## Unreleased

### Added

- Labels: a new QR code link, **FiloQ app**. The phone's camera then opens the spool in the FiloQ app,
  in whichever library holds it. Each spool gets a QR code of its own the first time its label is
  printed or saved, linked to it as a tag (format `qr`) and reused afterwards: the same codes the FiloQ
  app prints, as `https://filoq.de/t/<code>`. Filament and location labels keep the default code.
- Scanner and stocktake: these links, and NFC tag links printed as QR codes, find their spool.
