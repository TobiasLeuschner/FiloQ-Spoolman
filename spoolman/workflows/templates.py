"""Built-in workflow templates: ready-made workflows for common cases, to adapt.

A template can ask for parameters before it becomes a workflow, for things only the person
knows: which of their own fields holds "Opened at", how many days a reminder waits. In the
definition a parameter is a placeholder object, ``{"$param": "key"}``, replaced by the chosen
value when the template is used (:func:`instantiate`). FiloQ has no built-in "Opened at" field,
so the templates that need one ask which field to use.

Saved templates (models.WorkflowTemplate) are stored definitions without parameters.
"""

from __future__ import annotations

import copy
from typing import Any, Final

from spoolman.workflows import catalog
from spoolman.workflows.catalog import T, _t, tr


def _p(key: str) -> dict[str, str]:
    return {"$param": key}


def _step(sid: str, kind: str, config: dict[str, Any], **extra: Any) -> dict[str, Any]:  # noqa: ANN401
    return {
        "id": sid,
        "type": kind,
        "name": "",
        "enabled": True,
        "config": config,
        "condition": None,
        "on_error": "stop",
        **extra,
    }


def _trigger(tid: str, kind: str, config: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"id": tid, "type": kind, "config": config or {}}


def _definition(
    triggers: list[dict[str, Any]],
    actions: list[dict[str, Any]],
    conditions: dict[str, Any] | None = None,
    **options: Any,  # noqa: ANN401
) -> dict[str, Any]:
    return {
        "format": catalog.FORMAT_VERSION,
        "triggers": triggers,
        "conditions": conditions,
        "actions": actions,
        "else_actions": [],
        "options": options,
    }


def _date_field(label: T) -> dict[str, Any]:
    return {
        "key": "date_field",
        "kind": "field",
        "entity": "spool",
        "types": [catalog.DATETIME],
        "writable": True,
        "required": True,
        "label": label,
    }


_OPENED = _t("Which of your fields holds “Opened at”?", "Welches eigene Feld enthält „Geöffnet am“?")

TEMPLATES: Final[list[dict[str, Any]]] = [
    {
        "id": "nfc_first_used",
        "category": "nfc",
        "icon": "nfc",
        "color": "#2563eb",
        "name": _t("Tag added → set first used", "Tag hinzugefügt → Erste Verwendung setzen"),
        "description": _t(
            "When a spool gets an NFC tag, set its first use to now, unless it already has one.",
            "Bekommt eine Spule einen NFC-Tag, wird „Erste Verwendung“ auf jetzt gesetzt, sofern noch leer.",
        ),
        "parameters": [],
        "definition": _definition(
            [_trigger("t1", "spool.tag_added", {"first_only": False})],
            [
                _step(
                    "a1", "spool.set_field", {"field": "first_used", "value": {"mode": "now"}, "overwrite": "if_empty"}
                )
            ],
        ),
    },
    {
        "id": "nfc_opened_at",
        "category": "nfc",
        "icon": "package-open",
        "color": "#0891b2",
        "name": _t("Tag added → set opened at", "Tag hinzugefügt → Geöffnet am setzen"),
        "description": _t(
            "When a spool gets an NFC tag, write today's date into your own “Opened at” field, unless it is set.",
            "Bekommt eine Spule einen NFC-Tag, wird das heutige Datum in dein eigenes Feld „Geöffnet am“ "
            "geschrieben, sofern noch leer.",
        ),
        "parameters": [_date_field(_OPENED)],
        "definition": _definition(
            [_trigger("t1", "spool.tag_added", {"first_only": False})],
            [
                _step(
                    "a1",
                    "spool.set_field",
                    {"field": _p("date_field"), "value": {"mode": "now"}, "overwrite": "if_empty"},
                )
            ],
        ),
    },
    {
        "id": "nfc_first_used_and_opened",
        "category": "nfc",
        "icon": "nfc",
        "color": "#7c3aed",
        "name": _t("Tag added → first used and opened at", "Tag hinzugefügt → Erste Verwendung und Geöffnet am"),
        "description": _t(
            "Sets both dates when a spool gets a tag; each only if it is still empty.",
            "Setzt beide Daten, wenn eine Spule einen Tag bekommt; jedes nur, wenn es noch leer ist.",
        ),
        "parameters": [_date_field(_OPENED)],
        "definition": _definition(
            [_trigger("t1", "spool.tag_added", {"first_only": False})],
            [
                _step(
                    "a1",
                    "spool.set_field",
                    {"field": "first_used", "value": {"mode": "now"}, "overwrite": "if_empty"},
                    on_error="continue",
                ),
                _step(
                    "a2",
                    "spool.set_field",
                    {"field": _p("date_field"), "value": {"mode": "now"}, "overwrite": "if_empty"},
                ),
            ],
        ),
    },
    {
        "id": "opened_reminder",
        "category": "time",
        "icon": "calendar-clock",
        "color": "#d97706",
        "name": _t("Reminder after opening", "Erinnerung nach dem Öffnen"),
        "description": _t(
            "Some days after a spool was opened, send a notification, e.g. to dry it.",
            "Einige Tage nach dem Öffnen einer Spule eine Benachrichtigung senden, z. B. zum Trocknen.",
        ),
        "parameters": [
            _date_field(_OPENED),
            {
                "key": "days",
                "kind": "integer",
                "default": 30,
                "required": True,
                "label": _t("After how many days?", "Nach wie vielen Tagen?"),
            },
        ],
        "definition": _definition(
            [
                _trigger(
                    "t1",
                    "schedule.date_field",
                    {
                        "entity": "spool",
                        "field": _p("date_field"),
                        "when": "after",
                        "offset": {"amount": _p("days"), "unit": "days"},
                    },
                ),
            ],
            [
                _step(
                    "a1",
                    "notify",
                    {
                        "title": "{{spool.label}}",
                        "message": {"$message": "opened"},
                        "severity": "info",
                        "channels": [],
                    },
                ),
            ],
        ),
    },
    {
        "id": "low_stock",
        "category": "spool",
        "icon": "gauge",
        "color": "#dc2626",
        "name": _t("Running low", "Wird knapp"),
        "description": _t(
            "Notify once when a spool's remaining weight falls below a threshold.",
            "Einmal benachrichtigen, wenn das Restgewicht einer Spule unter einen Grenzwert fällt.",
        ),
        "parameters": [
            {
                "key": "grams",
                "kind": "number",
                "default": 100,
                "required": True,
                "label": _t("Threshold in grams", "Grenzwert in Gramm"),
            }
        ],
        "definition": _definition(
            [
                _trigger(
                    "t1",
                    "spool.threshold",
                    {"quantity": "remaining_weight", "direction": "below", "threshold": _p("grams")},
                )
            ],
            [
                _step(
                    "a1",
                    "notify",
                    {
                        "title": "{{spool.label}}",
                        "message": "Only {{round(spool.remaining_weight)}} g left.",
                        "severity": "warning",
                        "channels": [],
                    },
                ),
            ],
        ),
    },
    {
        "id": "used_up_archive",
        "category": "spool",
        "icon": "archive",
        "color": "#6b7280",
        "name": _t("Used up → archive", "Aufgebraucht → archivieren"),
        "description": _t("Archive a spool when it is used up.", "Eine Spule archivieren, wenn sie aufgebraucht ist."),
        "parameters": [],
        "definition": _definition(
            [_trigger("t1", "spool.used_up")],
            [_step("a1", "spool.archive", {"archived": "archive"})],
        ),
    },
    {
        "id": "location_history",
        "category": "spool",
        "icon": "map-pin",
        "color": "#059669",
        "name": _t("Note location changes", "Ortswechsel notieren"),
        "description": _t(
            "Add an entry to the spool's history whenever it moves.",
            "Bei jedem Ortswechsel einen Eintrag im Verlauf der Spule hinzufügen.",
        ),
        "parameters": [],
        "definition": _definition(
            [_trigger("t1", "spool.location_changed")],
            [
                _step(
                    "a1",
                    "spool.note",
                    {
                        "mode": "history",
                        "text": "Moved from {{coalesce(event.old_value, '—')}} to {{coalesce(event.new_value, '—')}}",
                    },
                )
            ],
        ),
    },
    {
        "id": "last_used_on_consumption",
        "category": "spool",
        "icon": "printer",
        "color": "#4f46e5",
        "name": _t("Consumption → set last used", "Verbrauch → Letzte Verwendung setzen"),
        "description": _t(
            "When a printer books consumption, set the spool's last use to now.",
            "Bucht ein Drucker Verbrauch, wird „Letzte Verwendung“ der Spule auf jetzt gesetzt.",
        ),
        "parameters": [],
        "definition": _definition(
            [_trigger("t1", "spool.consumed")],
            [_step("a1", "spool.set_field", {"field": "last_used", "value": {"mode": "now"}, "overwrite": "always"})],
        ),
    },
    {
        "id": "weekly_low_report",
        "category": "time",
        "icon": "clock",
        "color": "#0d9488",
        "name": _t("Weekly stock report", "Wöchentlicher Bestandsbericht"),
        "description": _t(
            "Every Monday morning, list the spools with less than 200 g left.",
            "Jeden Montagmorgen die Spulen mit weniger als 200 g Rest auflisten.",
        ),
        "parameters": [],
        "definition": _definition(
            [_trigger("t1", "schedule.time", {"repeat": "weekly", "time": "08:00", "weekdays": [0]})],
            [
                _step(
                    "a1",
                    "spool.find",
                    {
                        "filter": {
                            "type": "compare",
                            "left": "spool.remaining_weight",
                            "op": "lt",
                            "right": {"value": 200},
                        },
                        "include_archived": False,
                        "limit": 100,
                    },
                ),
                _step(
                    "a2",
                    "notify",
                    {
                        "title": "{{steps.a1.count}} spools running low",
                        "message": "{{join(pluck(steps.a1.spools, 'label'), ', ')}}",
                        "severity": "info",
                        "channels": [],
                    },
                    condition={"type": "compare", "left": "steps.a1.count", "op": "gt", "right": {"value": 0}},
                ),
            ],
        ),
    },
]


def listing(lang: str) -> list[dict[str, Any]]:
    """Return the built-in templates in a language."""
    return [
        {
            "id": t["id"],
            "builtin": True,
            "category": t["category"],
            "icon": t["icon"],
            "color": t["color"],
            "name": tr(t["name"], lang),
            "description": tr(t["description"], lang),
            "parameters": [{**p, "label": tr(p["label"], lang)} for p in t["parameters"]],
            "definition": t["definition"],
        }
        for t in TEMPLATES
    ]


def find(template_id: str) -> dict[str, Any] | None:
    """Return a built-in template."""
    return next((t for t in TEMPLATES if t["id"] == template_id), None)


class TemplateError(ValueError):
    """A parameter is missing or wrong."""


def instantiate(template: dict[str, Any], params: dict[str, Any], lang: str) -> dict[str, Any]:  # noqa: C901
    """Return the template's definition with the parameters filled in. Raises TemplateError."""
    values: dict[str, Any] = {}
    for spec in template["parameters"]:
        value = params.get(spec["key"], spec.get("default"))
        if value in (None, "") and spec.get("required"):
            raise TemplateError(f"Choose a value for “{tr(spec['label'], lang)}”.")
        if spec["kind"] in ("integer", "number") and value is not None:
            try:
                value = int(value) if spec["kind"] == "integer" else float(value)
            except (TypeError, ValueError) as exc:
                raise TemplateError(f"“{tr(spec['label'], lang)}” must be a number.") from exc
        if (
            spec["kind"] == "field"
            and value is not None
            and not str(value).startswith("extra.")
            and "." not in str(value)
        ):
            # A bare key of an own field is accepted too.
            value = str(value)
        values[spec["key"]] = value

    def fill(node: Any) -> Any:  # noqa: ANN401
        if isinstance(node, dict):
            if set(node) == {"$param"}:
                return values.get(node["$param"])
            if set(node) == {"$message"}:
                path = str(values.get("date_field") or "")
                key = path.removeprefix("extra.")
                ref = f"spool.extra.{key}" if path.startswith("extra.") else f"spool.{key}"
                if lang.startswith("de"):
                    return f"Seit {{{{days_between({ref}, now)}}}} Tagen geöffnet."
                return f"Opened {{{{days_between({ref}, now)}}}} days ago."
            return {k: fill(v) for k, v in node.items()}
        if isinstance(node, list):
            return [fill(v) for v in node]
        return node

    return fill(copy.deepcopy(template["definition"]))
