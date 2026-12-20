# Changelog

Release notes are published with each [release](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases).
This file collects what is not released yet.

## Unreleased

### Added

- Labels: label designs can be exported and imported. "Export / Import" on the label page downloads
  the current design or all of them as a `.filoq-labels.json` file, and reads such a file back in on
  any instance. An import only ever adds designs: existing ones are never changed, and a name that is
  already taken gets a number appended.
