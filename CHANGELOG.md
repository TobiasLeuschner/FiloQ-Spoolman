# Changelog

Release notes are published with each [release](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases).
This file collects what is not released yet.

## Unreleased

### Features

* Workflows: new steps for NFC tags, drying and records. *Spool NFC tag* and *Filament NFC tag* link a
  tag (for example the one just scanned, `{{event.uid}}`), unlink one or unlink all; a tag that belongs
  elsewhere fails the step, is moved, or is left there. *Record drying* sets *Last dried* or adds a
  drying to the history. *Create spool*, *Create filament*, *Create vendor* and *Duplicate spool* add
  records, and later steps can continue with the new one. *Delete spool*, *Delete filament* and
  *Delete vendor* remove records. *Set field* can now change a spool's filament. The FiloQ app runs
  them too, with the library on the device and with Spoolman.

### Fixes

* Workflow editor: the presets in *Choose a trigger* and *Choose a step* (such as *Set first used*,
  *Clear a field value*, *Copy a field value* or *Material changed*) did nothing when clicked, and
  *Duplicate* on a step did not work either. The editor copied them with `structuredClone`, which
  cannot copy the state they live in.
* Workflow editor: fields side by side now line up when one label wraps onto a second line, such
  as *Pause between runs for the same record* next to *Longest run* in the options.

Editing workflows with an API key was released in
[v0.40.0](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases/tag/v0.40.0), changing the level of an API key in
[v0.39.0](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases/tag/v0.39.0).
