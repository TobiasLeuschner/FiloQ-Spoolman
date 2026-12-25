# Changelog

Release notes are published with each [release](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases).
This file collects what is not released yet.

## Unreleased

### Change the level of an API key

* The API keys on the account page have a *Change level* action. The key itself stays the same, so
  nothing has to be set up again where it is used; the new level applies from its next request.
* As when creating a key, the level cannot be above your own, and a key cannot change itself or
  other keys. The audit log records the change as *API key changed*, with the old and the new level.
* API: `PATCH /api/v1/auth/apikey/{key_id}` with `{"level": …}`.

Workflows were released in [v0.38.0](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases/tag/v0.38.0), working
exports and no zoom into fields on phones in [v0.37.1](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases/tag/v0.37.1).
