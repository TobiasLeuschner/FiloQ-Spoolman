# Changelog

Release notes are published with each [release](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases).
This file collects what is not released yet.

## Unreleased

### Added

- Add spool: a new "Add & print label" button creates the spools and opens the label page's Print tab
  with exactly those spools selected, so the labels can be printed right away.

### Fixed

- Sign-in: when the browser sends an API key by itself, the web client now runs as the signed-in user
  again. A browser that was given the key for the Fluidd or Mainsail live updates keeps sending it to
  Spoolman's address as basic credentials; the key used to win over the session, so the account page
  could not list API keys and admin pages were refused. A key sent as `X-Api-Key` or bearer token still
  wins ([#12](https://github.com/TobiasLeuschner/FiloQ-Spoolman/issues/12)).
