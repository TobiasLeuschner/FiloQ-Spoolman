# Changelog

Release notes are published with each [release](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases).
This file collects what is not released yet.

## Unreleased

### Default label design, and Add & print label prints right away

* *Add & print label* opens the print dialog for the new spools at once, with the default label
  design (or, without one, the first spool design) and its print layout, instead of going to the
  labels page. Only with no spool design yet does it go there, to create one.
* A label design can be made the default: *Make default* on the labels page. The labels page opens
  on it, and the design list marks it. Choosing it changes no design.
* API: the `label_default_design` setting holds the default design's id (`""`: none).
* The labels page, when already open, showed the spools of the previous *Add & print label*
  instead of the new ones. It now shows the new ones.

Workflow steps for NFC tags, drying and records were released in
[v0.41.0](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases/tag/v0.41.0), editing workflows with an API key in
[v0.40.0](https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases/tag/v0.40.0).
