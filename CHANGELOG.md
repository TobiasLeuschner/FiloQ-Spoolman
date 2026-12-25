# Changelog

Release notes are published with each [release](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases).
This file collects what is not released yet.

## Unreleased

### Fixes

* Workflow editor: the presets in *Choose a trigger* and *Choose a step* (such as *Set first used*,
  *Clear a field value*, *Copy a field value* or *Material changed*) did nothing when clicked, and
  *Duplicate* on a step did not work either. The editor copied them with `structuredClone`, which
  cannot copy the state they live in.

Editing workflows with an API key was released in
[v0.40.0](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases/tag/v0.40.0), changing the level of an API key in
[v0.39.0](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases/tag/v0.39.0).
