# Changelog

Release notes are published with each [release](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases).
This file collects what is not released yet.

## Unreleased

### Edit workflows from the FiloQ app

* An API key of an administrator can be allowed to edit workflows: *May edit workflows* on the key
  on the account page, off for keys made there. It needs the manage level and gives no other
  administrator right; credentials and webhooks still need a signed-in administrator.
* The FiloQ app asks for it for the key it creates when an administrator connects it, so workflows
  can be edited in the app. An app connected before has to be connected again, or its key allowed
  on the account page.
* API: `edit_workflows` on `POST` and `PATCH /api/v1/auth/apikey`, in the key listing, and
  `can_edit_workflows` in `GET /api/v1/auth/session`.

Changing the level of an API key was released in
[v0.39.0](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases/tag/v0.39.0), workflows in
[v0.38.0](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases/tag/v0.38.0).
