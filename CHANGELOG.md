# Changelog

Release notes are published with each [release](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases).
This file collects what is not released yet.

## Unreleased

### Added

- History page: a new History tab lists what happened to all spools in one place, newest first,
  with the same filters and CSV export as a single spool's history. Each entry names its spool
  and links to it; entries of deleted spools are included.
- API: history entries now carry `spool_label` for existing spools too, not only for deleted
  ones, in the history listings and CSV exports.
