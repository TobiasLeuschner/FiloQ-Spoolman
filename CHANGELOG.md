# Changelog

Release notes are published with each [release](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases).
This file collects what is not released yet.

## Unreleased

### Workflows

Automations that run on the server when something happens, at a time, on a webhook call or by
hand. See [documentation/WORKFLOWS.md](documentation/WORKFLOWS.md).

* Triggers for spool, filament and vendor changes (also of your own fields), weight thresholds,
  NFC tags (added, removed, replaced, moved, scanned, unknown, written), times and dates relative to
  a date field, webhooks, manual runs and other workflows.
* Conditions with AND/OR/NOT and an *otherwise* branch; steps to set, copy, calculate or clear
  fields with overwrite protection, notes, weights, archiving, notifications, HTTP requests with
  stored credentials, loops, variables, waiting and calling other workflows.
* Runs once per event, never in a loop and never into the past; waiting runs survive restarts.
* Simulation, run history with a log of every step, templates, export and import.
* API: `/api/v1/workflow` (capability `workflows`); incoming webhooks at
  `/api/v1/workflow/hook/{slug}`.

* Web client: a *Workflows* page with the list, the history, webhooks and credentials, and an
  editor (When, Only if, Then, Otherwise) that checks the workflow as you build it, offers the
  variables of each place, tests it on a spool and starts from templates.
* Workflows to run by hand appear as a button on the spools, filaments and manufacturers they are
  for.

Working exports and no zoom into fields on phones were released in
[v0.37.1](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases/tag/v0.37.1), writing off the rest of a spool below
a weight in [v0.37.0](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases/tag/v0.37.0).
