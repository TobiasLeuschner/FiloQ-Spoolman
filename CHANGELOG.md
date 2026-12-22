# Changelog

Release notes are published with each [release](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases).
This file collects what is not released yet.

## Unreleased

### Added

- Write off the rest of a spool: with "Archive empty spools automatically" on, the new setting
  "Write off the rest below" (`auto_archive_below_weight`, in grams) archives a spool as soon as
  it falls below that weight. What is left on it is written off to 0 g, recorded in its history
  as "Rest written off" (category correction, so it is not counted as consumption). 0 g keeps
  the old behaviour. Clients detect it through the `write_off_remainder` capability.
