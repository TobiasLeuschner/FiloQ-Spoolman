# Changelog

Release notes are published with each [release](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases).
This file collects what is not released yet.

## Unreleased

### Fixed

- Import, export & bulk edit: the downloads of spools, filaments, vendors and locations failed with an error, because
  the page did not ask for a format. They download as CSV again.
- On phones and tablets, tapping into a text field (for example when signing in) no longer zooms the page in. Text
  fields use at least 16px there, the size below which iOS zooms; pinch-zoom still works.
