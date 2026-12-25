"""The workflow document: its format, normalisation and validation.

A workflow's ``definition`` is a JSON object both editors write and the engine runs::

    {
      "format": 1,
      "triggers": [{"id": "t1", "type": "spool.tag_added", "config": {}}],
      "conditions": {"type": "group", "op": "and", "negate": false, "items": [...]} | null,
      "actions": [step, ...],
      "else_actions": [step, ...],
      "options": {"react_to_workflows": false, "cooldown_seconds": 0, ...}
    }

A step::

    {"id": "s1", "type": "spool.set_field", "name": "", "enabled": true, "config": {...},
     "condition": condition | null, "on_error": "stop" | "continue" | "else",
     "error_steps": [...], "then": [...], "else": [...], "steps": [...]}

A condition is a group (``and``/``or``, optionally negated) of conditions, or a leaf::

    {"type": "compare", "left": "spool.extra.opened_at", "op": "empty"}
    {"type": "compare", "left": "spool.remaining_weight", "op": "lt", "right": {"value": 100}}
    {"type": "compare", "left": "spool.remaining_weight", "op": "lt",
     "right": {"path": "filament.extra.filoq_min_stock"}}
    {"type": "expression", "expression": "spool.remaining_weight < 100"}

Paths name variables the way templates do (``spool.extra.opened_at``, ``steps.s3.body.id``).
Ids of triggers and steps are stable: references to a step's results use them, and the editors
show the step's name instead. :func:`validate` reports what would not work -- an unknown block, a
field that was deleted or changed its type, a reference to a step that has not run yet -- with
the place it is at, so an editor can mark it.
"""

from __future__ import annotations

import copy
import re
import secrets
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Final
from urllib.parse import urlsplit

from spoolman.workflows import catalog, expressions

ROOTS: Final = frozenset(
    {
        "spool",
        "filament",
        "vendor",
        "event",
        "webhook",
        "workflow",
        "variables",
        "steps",
        "item",
        "index",
        "now",
        "date",
        "time",
        "datetime",
        "timestamp",
        "timezone",
    },
)
ENTITIES: Final = ("spool", "filament", "vendor")
_ID = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_VARIABLE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
OVERWRITE_MODES: Final = ("always", "if_empty", "if_set", "if_different")
VALUE_MODES: Final = ("now", "today", "event_time", "fixed", "copy", "expression", "clear")
ON_ERROR: Final = ("stop", "continue", "else")

DEFAULT_OPTIONS: Final[dict[str, Any]] = {
    "react_to_workflows": False,
    "cooldown_seconds": 0,
    "max_duration_seconds": 300,
    "notify_on_failure": False,
    "include_bulk": True,
}


@dataclass
class Issue:
    """Something about a definition that does not work."""

    path: str
    message: str
    code: str
    severity: str = "error"
    step_id: str | None = None

    def out(self) -> dict[str, Any]:
        """Serialise."""
        return {
            "path": self.path,
            "message": self.message,
            "code": self.code,
            "severity": self.severity,
            "step_id": self.step_id,
        }


@dataclass
class Context:
    """What the validator checks references against: this server's fields and objects."""

    extra_fields: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    """entity -> key -> definition (field_type, name, choices ...)."""
    workflow_ids: set[int] | None = None
    credential_ids: dict[int, list[str]] | None = None
    """id -> allowed hosts."""
    webhook_ids: set[int] | None = None
    channel_ids: set[int] | None = None
    workflow_id: int | None = None


def new_id(prefix: str = "s") -> str:
    """Return a short random id for a trigger or step."""
    return prefix + secrets.token_hex(4)


def empty() -> dict[str, Any]:
    """Return a definition with nothing in it yet."""
    return {
        "format": catalog.FORMAT_VERSION,
        "triggers": [],
        "conditions": None,
        "actions": [],
        "else_actions": [],
        "options": dict(DEFAULT_OPTIONS),
    }


def migrate(definition: dict[str, Any]) -> dict[str, Any]:
    """Bring an older definition up to the current format. Version 1 is the first."""
    if not isinstance(definition, dict):
        raise TypeError("The definition must be a JSON object.")
    version = definition.get("format", catalog.FORMAT_VERSION)
    if not isinstance(version, int) or version < 1:
        raise ValueError("Unknown definition format.")
    if version > catalog.FORMAT_VERSION:
        raise ValueError(
            f"This workflow was made for a newer server (format {version}, this one supports "
            f"{catalog.FORMAT_VERSION}).",
        )
    return definition


def _normalize_condition(cond: Any) -> dict[str, Any] | None:  # noqa: ANN401
    if not isinstance(cond, dict):
        return None
    if cond.get("type") == "group":
        return {
            "type": "group",
            "op": "or" if cond.get("op") == "or" else "and",
            "negate": bool(cond.get("negate", False)),
            "items": [c for c in (_normalize_condition(i) for i in cond.get("items") or []) if c is not None],
        }
    if cond.get("type") == "expression":
        return {"type": "expression", "expression": str(cond.get("expression") or "")}
    out = {"type": "compare", "left": str(cond.get("left") or ""), "op": str(cond.get("op") or "eq")}
    for key in ("right", "right2"):
        if isinstance(cond.get(key), dict):
            out[key] = dict(cond[key])
    return out


def _normalize_steps(steps: Any, seen: set[str]) -> list[dict[str, Any]]:  # noqa: ANN401
    result: list[dict[str, Any]] = []
    for raw in steps if isinstance(steps, list) else []:
        if not isinstance(raw, dict):
            continue
        step_id = (
            raw.get("id")
            if isinstance(raw.get("id"), str) and _ID.match(raw["id"]) and raw["id"] not in seen
            else new_id()
        )
        seen.add(step_id)
        step: dict[str, Any] = {
            "id": step_id,
            "type": str(raw.get("type") or ""),
            "name": str(raw.get("name") or "")[:128],
            "enabled": raw.get("enabled", True) is not False,
            "config": dict(raw.get("config") or {}) if isinstance(raw.get("config"), dict) else {},
            "condition": _normalize_condition(raw.get("condition")),
            "on_error": raw.get("on_error") if raw.get("on_error") in ON_ERROR else "stop",
        }
        for key in ("then", "else", "steps", "error_steps"):
            if key in raw:
                step[key] = _normalize_steps(raw[key], seen)
        result.append(step)
    return result


def normalize(definition: Any) -> dict[str, Any]:  # noqa: ANN401
    """Fill in what is missing (ids, defaults) and drop what is not part of the format."""
    data = migrate(copy.deepcopy(definition) if isinstance(definition, dict) else {})
    seen: set[str] = set()
    triggers = []
    for raw in data.get("triggers") or []:
        if not isinstance(raw, dict):
            continue
        trigger_id = (
            raw.get("id")
            if isinstance(raw.get("id"), str) and _ID.match(raw["id"]) and raw["id"] not in seen
            else new_id("t")
        )
        seen.add(trigger_id)
        triggers.append(
            {
                "id": trigger_id,
                "type": str(raw.get("type") or ""),
                "config": dict(raw.get("config") or {}) if isinstance(raw.get("config"), dict) else {},
            },
        )
    options = dict(DEFAULT_OPTIONS)
    if isinstance(data.get("options"), dict):
        options.update({k: v for k, v in data["options"].items() if k in DEFAULT_OPTIONS})
    return {
        "format": catalog.FORMAT_VERSION,
        "triggers": triggers,
        "conditions": _normalize_condition(data.get("conditions")),
        "actions": _normalize_steps(data.get("actions"), seen),
        "else_actions": _normalize_steps(data.get("else_actions"), seen),
        "options": options,
    }


def trigger_types(definition: dict[str, Any]) -> list[str]:
    """Return the trigger types of a definition, for matching events quickly."""
    return sorted({t["type"] for t in definition.get("triggers", []) if t.get("type")})


def iter_steps(steps: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    """Every step, nested ones included, in order."""
    for step in steps:
        yield step
        for key in ("then", "else", "steps", "error_steps"):
            yield from iter_steps(step.get(key) or [])


def all_steps(definition: dict[str, Any]) -> list[dict[str, Any]]:
    """Every step of a definition."""
    return [*iter_steps(definition.get("actions", [])), *iter_steps(definition.get("else_actions", []))]


def references(definition: dict[str, Any]) -> dict[str, set[Any]]:
    """Return what a definition refers to outside itself: fields, credentials, webhooks, workflows, channels."""
    refs: dict[str, set[Any]] = {
        "fields": set(),
        "credentials": set(),
        "webhooks": set(),
        "workflows": set(),
        "channels": set(),
    }
    for trigger in definition.get("triggers", []):
        cfg = trigger.get("config", {})
        if trigger.get("type") == "webhook.received" and cfg.get("webhook_id") is not None:
            refs["webhooks"].add(cfg["webhook_id"])
    for step in all_steps(definition):
        cfg = step.get("config", {})
        if step.get("type") == "http.request" and cfg.get("credential_id") is not None:
            refs["credentials"].add(cfg["credential_id"])
        if step.get("type") == "workflow.run" and cfg.get("workflow_id") is not None:
            refs["workflows"].add(cfg["workflow_id"])
        if step.get("type") == "notify":
            refs["channels"].update(cfg.get("channels") or [])
    return refs


# Validation.


class _Validator:
    def __init__(self, definition: dict[str, Any], ctx: Context) -> None:
        self.d = definition
        self.ctx = ctx
        self.issues: list[Issue] = []
        self.step_count = 0
        self.entities: set[str] = set()

    def add(self, path: str, message: str, code: str, *, step_id: str | None = None, severity: str = "error") -> None:
        self.issues.append(Issue(path, message, code, severity, step_id))

    # Fields and paths.

    def field_type(self, entity: str, key: str) -> str | None:
        if key.startswith("extra."):
            extra = self.ctx.extra_fields.get(entity, {}).get(key[len("extra.") :])
            if extra is None:
                return None
            if extra["field_type"] == "choice":
                return catalog.LIST if extra.get("multi_choice") else catalog.CHOICE
            return catalog.EXTRA_TYPES.get(extra["field_type"], catalog.TEXT)
        f = catalog.entity_field(entity, key)
        return f.type if f is not None else None

    def check_field(
        self,
        path: str,
        entity: str,
        key: Any,  # noqa: ANN401
        *,
        writable: bool = False,
        step_id: str | None = None,
        types: tuple[str, ...] = (),
    ) -> str | None:
        if not isinstance(key, str) or not key:
            self.add(path, "Choose a field.", "field_missing", step_id=step_id)
            return None
        ftype = self.field_type(entity, key)
        if ftype is None:
            if key.startswith("extra."):
                self.add(
                    path,
                    f"The field {key[len('extra.') :]!r} of {entity}s no longer exists. Choose another field.",
                    "field_deleted",
                    step_id=step_id,
                )
            else:
                self.add(path, f"Unknown field {key!r}.", "field_unknown", step_id=step_id)
            return None
        if writable and not key.startswith("extra."):
            f = catalog.entity_field(entity, key)
            if f is not None and not f.writable:
                self.add(path, f"The field {key!r} cannot be changed.", "field_readonly", step_id=step_id)
        if types and ftype not in types:
            self.add(path, f"The field {key!r} is not of a suitable type.", "field_type", step_id=step_id)
        return ftype

    def check_path(self, path: str, where: str, available: set[str], *, step_id: str | None = None) -> None:
        parts = path.split(".")
        root = parts[0]
        if root not in ROOTS:
            self.add(where, f"Unknown variable {path!r}.", "variable_unknown", step_id=step_id)
            return
        if root in ENTITIES and len(parts) >= 2:  # noqa: PLR2004
            key = parts[1]
            if key == "extra":
                if len(parts) >= 3 and parts[2] not in self.ctx.extra_fields.get(root, {}):  # noqa: PLR2004
                    self.add(
                        where,
                        f"The field {parts[2]!r} of {root}s no longer exists.",
                        "field_deleted",
                        step_id=step_id,
                    )
            elif catalog.entity_field(root, key) is None and key not in ("filament", "vendor"):
                self.add(where, f"Unknown field {path!r}.", "field_unknown", step_id=step_id)
        if root == "steps" and len(parts) >= 2 and parts[1] not in available:  # noqa: PLR2004
            self.add(
                where,
                f"{path!r} refers to a step that has not run at this point.",
                "step_unavailable",
                step_id=step_id,
            )

    def check_expression(
        self,
        text: Any,  # noqa: ANN401
        where: str,
        available: set[str],
        *,
        step_id: str | None = None,
        required: bool = True,
    ) -> None:
        if text is None or (isinstance(text, str) and not text.strip()):
            if required:
                self.add(where, "Enter a value or a formula.", "expression_missing", step_id=step_id)
            return
        if isinstance(text, (int, float)) and not isinstance(text, bool):
            return
        try:
            node = expressions.parse(str(text))
        except expressions.ExpressionError as exc:
            self.add(where, str(exc), "expression_invalid", step_id=step_id)
            return
        for p in expressions.paths(node):
            self.check_path(p, where, available, step_id=step_id)

    def check_template(self, value: Any, where: str, available: set[str], *, step_id: str | None = None) -> None:  # noqa: ANN401
        try:
            found = expressions.structure_paths(value)
        except expressions.ExpressionError as exc:
            self.add(where, str(exc), "template_invalid", step_id=step_id)
            return
        for p in found:
            self.check_path(p, where, available, step_id=step_id)

    # Conditions.

    def check_condition(  # noqa: C901
        self,
        cond: dict[str, Any] | None,
        where: str,
        available: set[str],
        *,
        step_id: str | None = None,
        depth: int = 0,
    ) -> None:
        if cond is None:
            return
        if depth > 8:  # noqa: PLR2004
            self.add(where, "Conditions are nested too deeply.", "condition_depth", step_id=step_id)
            return
        if cond["type"] == "group":
            for i, item in enumerate(cond["items"]):
                self.check_condition(item, f"{where}.items[{i}]", available, step_id=step_id, depth=depth + 1)
            return
        if cond["type"] == "expression":
            self.check_expression(cond.get("expression"), f"{where}.expression", available, step_id=step_id)
            return
        op = cond.get("op")
        if op not in catalog.OPERATORS:
            self.add(f"{where}.op", f"Unknown operator {op!r}.", "operator_unknown", step_id=step_id)
            return
        left = cond.get("left") or ""
        if not left:
            self.add(f"{where}.left", "Choose a value to check.", "condition_left", step_id=step_id)
        else:
            self.check_expression(left, f"{where}.left", available, step_id=step_id)
        operands = catalog.OPERATORS[op][2]
        needed = {"none": (), "one": ("right",), "days": ("right",), "list": ("right",), "two": ("right", "right2")}[
            operands
        ]
        for key in needed:
            operand = cond.get(key)
            if not isinstance(operand, dict) or not ({"value", "path", "expression"} & set(operand)):
                self.add(f"{where}.{key}", "Enter a value to compare with.", "condition_right", step_id=step_id)
                continue
            if "path" in operand:
                self.check_path(str(operand["path"]), f"{where}.{key}", available, step_id=step_id)
            elif "expression" in operand:
                self.check_expression(operand["expression"], f"{where}.{key}", available, step_id=step_id)

    # Triggers.

    def check_triggers(self) -> None:
        triggers = self.d["triggers"]
        if not triggers:
            self.add("triggers", "Add a trigger: what should start this workflow?", "trigger_missing")
        if len(triggers) > catalog.MAX_TRIGGERS:
            self.add("triggers", f"At most {catalog.MAX_TRIGGERS} triggers.", "trigger_limit")
        for i, trigger in enumerate(triggers):
            where = f"triggers[{i}]"
            block = catalog.TRIGGERS.get(trigger["type"])
            if block is None:
                self.add(f"{where}.type", f"Unknown trigger {trigger['type']!r}.", "trigger_unknown")
                continue
            if block.entity:
                self.entities.add(block.entity)
            cfg = trigger["config"]
            for spec in block.config:
                if spec.required and cfg.get(spec.key) in (None, "", []):
                    self.add(f"{where}.config.{spec.key}", f"{spec.label['en']} is required.", "config_missing")
            self._check_trigger_config(trigger, where)
            if trigger["type"] == "manual" and cfg.get("entity") in ENTITIES:
                self.entities.add(cfg["entity"])

    def _check_trigger_config(self, trigger: dict[str, Any], where: str) -> None:  # noqa: C901, PLR0912
        kind, cfg = trigger["type"], trigger["config"]
        if kind.endswith(".field_changed") and cfg.get("field"):
            entity = kind.split(".")[0]
            self.check_field(f"{where}.config.field", entity, cfg.get("field"))
        if kind == "spool.threshold":
            if cfg.get("quantity"):
                self.check_field(
                    f"{where}.config.quantity", "spool", cfg["quantity"], types=(catalog.NUMBER, catalog.INTEGER)
                )
            self.check_expression(cfg.get("threshold"), f"{where}.config.threshold", set())
            if cfg.get("direction", "below") not in ("below", "above"):
                self.add(f"{where}.config.direction", "Choose below or above.", "config_invalid")
        if kind == "webhook.received":
            if self.ctx.webhook_ids is not None and cfg.get("webhook_id") not in self.ctx.webhook_ids:
                self.add(f"{where}.config.webhook_id", "This webhook does not exist (any more).", "webhook_missing")
            if cfg.get("spool_id"):
                self.check_expression(cfg["spool_id"], f"{where}.config.spool_id", set())
        if kind == "schedule.time":
            repeat = cfg.get("repeat", "daily")
            if repeat not in ("daily", "weekly", "monthly", "once", "interval"):
                self.add(f"{where}.config.repeat", "Unknown repetition.", "config_invalid")
            if repeat != "interval" and not _TIME.match(str(cfg.get("time", "08:00"))):
                self.add(f"{where}.config.time", "Enter a time as HH:MM.", "config_invalid")
            if repeat == "weekly":
                days = cfg.get("weekdays") or []
                if not days or not all(isinstance(d, int) and 0 <= d <= 6 for d in days):  # noqa: PLR2004
                    self.add(f"{where}.config.weekdays", "Choose at least one weekday.", "config_invalid")
            if repeat == "monthly":
                day = cfg.get("day_of_month", 1)
                if not isinstance(day, int) or not 0 <= day <= 31:  # noqa: PLR2004
                    self.add(
                        f"{where}.config.day_of_month",
                        "Enter a day from 1 to 31, or 0 for the last day.",
                        "config_invalid",
                    )
            if repeat == "once" and not _DATE.match(str(cfg.get("date") or "")):
                self.add(f"{where}.config.date", "Enter a date.", "config_invalid")
            if repeat == "interval":
                self._check_duration(cfg.get("interval"), f"{where}.config.interval", minimum_minutes=5)
            if cfg.get("for_each") in ("spool", "filament"):
                self.entities.add(cfg["for_each"])
                self.check_condition(_normalize_condition(cfg.get("filter")), f"{where}.config.filter", set())
        if kind == "schedule.date_field":
            entity = cfg.get("entity", "spool")
            if entity not in ("spool", "filament"):
                self.add(f"{where}.config.entity", "Choose spools or filaments.", "config_invalid")
                entity = "spool"
            self.entities.add(entity)
            self.check_field(f"{where}.config.field", entity, cfg.get("field"), types=(catalog.DATETIME,))
            if cfg.get("when", "after") != "on":
                self._check_duration(cfg.get("offset"), f"{where}.config.offset")
            if cfg.get("repeat_every"):
                self._check_duration(cfg.get("repeat_every"), f"{where}.config.repeat_every", minimum_minutes=60)
            self.check_condition(_normalize_condition(cfg.get("filter")), f"{where}.config.filter", set())
        if cfg.get("delay"):
            self._check_duration(cfg.get("delay"), f"{where}.config.delay")

    def _check_duration(self, value: Any, where: str, *, minimum_minutes: float = 0) -> None:  # noqa: ANN401
        if not isinstance(value, dict) or expressions.to_number(value.get("amount")) is None:
            self.add(where, "Enter an amount and a unit.", "duration_invalid")
            return
        unit = value.get("unit", "days")
        factor = {"minutes": 1, "hours": 60, "days": 1440, "weeks": 10080, "months": 43200, "years": 525600}.get(unit)
        if factor is None:
            self.add(where, "Unknown unit.", "duration_invalid")
            return
        amount = float(expressions.to_number(value.get("amount")) or 0)
        if amount < 0:
            self.add(where, "The amount must not be negative.", "duration_invalid")
        elif amount * factor < minimum_minutes:
            self.add(where, f"At least {int(minimum_minutes)} minutes.", "duration_invalid")

    # Steps.

    def check_steps(
        self, steps: list[dict[str, Any]], where: str, available: set[str], depth: int, *, top: bool
    ) -> set[str]:
        """Check steps in order. Returns the step ids whose results exist after them."""
        current = set(available)
        if depth > catalog.MAX_NESTING:
            self.add(where, f"Steps can be nested at most {catalog.MAX_NESTING} levels deep.", "nesting_limit")
            return current
        for i, step in enumerate(steps):
            self.step_count += 1
            self.check_step(step, f"{where}[{i}]", current, depth, top=top)
            current.add(step["id"])
        return current

    def check_step(self, step: dict[str, Any], where: str, available: set[str], depth: int, *, top: bool) -> None:  # noqa: C901, PLR0912, PLR0915
        sid = step["id"]
        block = catalog.ACTIONS.get(step["type"])
        if block is None:
            self.add(f"{where}.type", f"Unknown action {step['type']!r}.", "action_unknown", step_id=sid)
            return
        if not step["enabled"]:
            return
        cfg = step["config"]
        for spec in block.config:
            if spec.required and cfg.get(spec.key) in (None, "", [], {}):
                if spec.key == "value" and isinstance(cfg.get("value"), dict):
                    continue
                self.add(
                    f"{where}.config.{spec.key}", f"{spec.label['en']} is required.", "config_missing", step_id=sid
                )
        self.check_condition(step.get("condition"), f"{where}.condition", available, step_id=sid)
        kind = step["type"]
        if kind in ("spool.set_field", "filament.set_field", "vendor.set_field"):
            entity = kind.split(".")[0]
            self.entities.add(entity)
            ftype = self.check_field(f"{where}.config.field", entity, cfg.get("field"), writable=True, step_id=sid)
            self._check_value(cfg.get("value"), ftype, f"{where}.config.value", available, sid)
            if cfg.get("overwrite", "always") not in OVERWRITE_MODES:
                self.add(f"{where}.config.overwrite", "Unknown overwrite mode.", "config_invalid", step_id=sid)
        elif kind == "spool.set_location":
            self.check_template(cfg.get("location"), f"{where}.config.location", available, step_id=sid)
        elif kind == "spool.note":
            self.check_template(cfg.get("text"), f"{where}.config.text", available, step_id=sid)
        elif kind == "spool.weight":
            self.check_expression(cfg.get("amount"), f"{where}.config.amount", available, step_id=sid)
        elif kind == "spool.load":
            self.check_expression(cfg.get("value"), f"{where}.config.value", available, step_id=sid)
            self.entities.add("spool")
        elif kind in ("spool.tag", "filament.tag"):
            if cfg.get("mode", "add") not in ("add", "remove", "remove_all"):
                self.add(f"{where}.config.mode", "Unknown tag action.", "config_invalid", step_id=sid)
            elif cfg.get("mode", "add") != "remove_all":
                if not str(cfg.get("uid") or "").strip():
                    self.add(f"{where}.config.uid", "Tag UID is required.", "config_missing", step_id=sid)
                else:
                    self.check_template(cfg.get("uid"), f"{where}.config.uid", available, step_id=sid)
            if cfg.get("on_conflict", "fail") not in ("fail", "move", "skip"):
                self.add(f"{where}.config.on_conflict", "Unknown tag action.", "config_invalid", step_id=sid)
        elif kind in ("spool.create", "filament.create", "vendor.create"):
            for spec in block.config:
                if spec.kind == "expression":
                    self.check_expression(
                        cfg.get(spec.key),
                        f"{where}.config.{spec.key}",
                        available,
                        step_id=sid,
                        # A missing required one is reported above already.
                        required=False,
                    )
                elif spec.kind.startswith("template"):
                    self.check_template(cfg.get(spec.key), f"{where}.config.{spec.key}", available, step_id=sid)
        elif kind == "spool.duplicate":
            self.check_expression(cfg.get("count"), f"{where}.config.count", available, step_id=sid, required=False)
        elif kind == "spool.find":
            self.check_condition(
                _normalize_condition(cfg.get("filter")), f"{where}.config.filter", {"__entity__"}, step_id=sid
            )
        elif kind == "notify":
            self.check_template(cfg.get("title"), f"{where}.config.title", available, step_id=sid)
            self.check_template(cfg.get("message"), f"{where}.config.message", available, step_id=sid)
            if self.ctx.channel_ids is not None:
                missing = [c for c in cfg.get("channels") or [] if c not in self.ctx.channel_ids]
                if missing:
                    self.add(
                        f"{where}.config.channels",
                        "A chosen notification channel no longer exists.",
                        "channel_missing",
                        step_id=sid,
                    )
        elif kind == "http.request":
            self._check_http(cfg, where, available, sid)
        elif kind == "logic.set_variable":
            if not _VARIABLE.match(str(cfg.get("name") or "")):
                self.add(
                    f"{where}.config.name", "Use letters, digits and _ for the name.", "variable_name", step_id=sid
                )
            self.check_expression(cfg.get("value"), f"{where}.config.value", available, step_id=sid)
        elif kind == "logic.for_each":
            self.check_expression(cfg.get("list"), f"{where}.config.list", available, step_id=sid)
        elif kind == "logic.repeat":
            self.check_expression(cfg.get("times"), f"{where}.config.times", available, step_id=sid)
        elif kind == "logic.delay":
            self._check_duration(cfg.get("duration"), f"{where}.config.duration")
            if not top:
                self.add(where, "“Wait” can only be used at the top level of a workflow.", "delay_nested", step_id=sid)
        elif kind == "workflow.run":
            target = cfg.get("workflow_id")
            if self.ctx.workflow_id is not None and target == self.ctx.workflow_id:
                self.add(f"{where}.config.workflow_id", "A workflow cannot run itself.", "workflow_self", step_id=sid)
            elif self.ctx.workflow_ids is not None and target not in self.ctx.workflow_ids:
                self.add(
                    f"{where}.config.workflow_id",
                    "This workflow does not exist (any more).",
                    "workflow_missing",
                    step_id=sid,
                )
        elif kind in ("workflow.stop", "log"):
            self.check_template(cfg.get("message"), f"{where}.config.message", available, step_id=sid)
        if kind == "logic.if":
            self.check_condition(
                _normalize_condition(cfg.get("condition")), f"{where}.config.condition", available, step_id=sid
            )
            then_ids = self.check_steps(step.get("then") or [], f"{where}.then", available, depth + 1, top=False)
            else_ids = self.check_steps(step.get("else") or [], f"{where}.else", available, depth + 1, top=False)
            # Only results produced on both branches exist afterwards; the editor offers those.
            available |= then_ids & else_ids
        elif kind in ("logic.for_each", "logic.repeat"):
            self.check_steps(step.get("steps") or [], f"{where}.steps", available, depth + 1, top=False)
        if step.get("on_error") == "else":
            self.check_steps(step.get("error_steps") or [], f"{where}.error_steps", available, depth + 1, top=False)

    def _check_value(self, value: Any, ftype: str | None, where: str, available: set[str], sid: str) -> None:  # noqa: ANN401, C901
        if not isinstance(value, dict):
            self.add(where, "Choose what to set the field to.", "value_missing", step_id=sid)
            return
        mode = value.get("mode")
        if mode not in VALUE_MODES:
            self.add(f"{where}.mode", "Choose what to set the field to.", "value_mode", step_id=sid)
            return
        if mode in ("now", "today", "event_time") and ftype not in (catalog.DATETIME, catalog.TEXT, None):
            self.add(f"{where}.mode", "A date can only be written to a date or text field.", "value_type", step_id=sid)
        if mode == "copy":
            if not value.get("path"):
                self.add(f"{where}.path", "Choose the field to copy from.", "value_missing", step_id=sid)
            else:
                self.check_path(str(value["path"]), f"{where}.path", available, step_id=sid)
        if mode == "expression":
            self.check_expression(value.get("expression"), f"{where}.expression", available, step_id=sid)
        if mode == "fixed" and isinstance(value.get("value"), str):
            self.check_template(value["value"], f"{where}.value", available, step_id=sid)
        if value.get("offset"):
            if ftype not in (catalog.DATETIME, None) and mode not in ("now", "today", "event_time"):
                self.add(f"{where}.offset", "An offset only applies to dates.", "value_type", step_id=sid)
            offset = value["offset"]
            if not isinstance(offset, dict) or expressions.to_number(offset.get("amount")) is None:
                self.add(f"{where}.offset", "Enter an amount and a unit.", "duration_invalid", step_id=sid)

    def _check_http(self, cfg: dict[str, Any], where: str, available: set[str], sid: str) -> None:  # noqa: C901, PLR0912
        if str(cfg.get("method", "POST")).upper() not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            self.add(f"{where}.config.method", "Unknown method.", "config_invalid", step_id=sid)
        url = cfg.get("url") or ""
        self.check_template(url, f"{where}.config.url", available, step_id=sid)
        static = not expressions.is_template(url)
        parts = urlsplit(str(url))
        if static and parts.scheme not in ("http", "https"):
            self.add(f"{where}.config.url", "The URL must start with https:// or http://.", "url_invalid", step_id=sid)
        if parts.username or parts.password:
            self.add(
                f"{where}.config.url",
                "Do not put credentials into the URL; use saved credentials.",
                "url_credentials",
                step_id=sid,
            )
        if static and parts.scheme == "http":
            self.add(
                f"{where}.config.url",
                "The request is not encrypted (http).",
                "url_insecure",
                step_id=sid,
                severity="warning",
            )
        for key in ("query", "headers", "form"):
            for j, item in enumerate(cfg.get(key) or []):
                if not isinstance(item, dict):
                    self.add(
                        f"{where}.config.{key}[{j}]",
                        "Each entry needs a name and a value.",
                        "config_invalid",
                        step_id=sid,
                    )
                    continue
                self.check_template(item.get("key", ""), f"{where}.config.{key}[{j}].key", available, step_id=sid)
                self.check_template(item.get("value", ""), f"{where}.config.{key}[{j}].value", available, step_id=sid)
        body = cfg.get("body")
        if cfg.get("content_type", "application/json") == "application/json" and body not in (None, ""):
            parsed = body
            if isinstance(body, str):
                try:
                    import json  # noqa: PLC0415

                    parsed = json.loads(body)
                except ValueError as exc:
                    self.add(f"{where}.config.body", f"The body is not valid JSON: {exc}", "json_invalid", step_id=sid)
                    parsed = None
            if parsed is not None:
                self.check_template(parsed, f"{where}.config.body", available, step_id=sid)
        if cfg.get("text"):
            self.check_template(cfg["text"], f"{where}.config.text", available, step_id=sid)
        timeout = expressions.to_number(cfg.get("timeout", 10))
        if timeout is None or not 1 <= timeout <= 60:  # noqa: PLR2004
            self.add(f"{where}.config.timeout", "The timeout must be 1 to 60 seconds.", "config_invalid", step_id=sid)
        retries = expressions.to_number(cfg.get("retries", 0))
        if retries is None or not 0 <= retries <= 5:  # noqa: PLR2004
            self.add(f"{where}.config.retries", "At most 5 retries.", "config_invalid", step_id=sid)
        if not re.fullmatch(r"\s*(\dxx|\d{3})(\s*,\s*(\dxx|\d{3}))*\s*", str(cfg.get("expected_status") or "2xx")):
            self.add(
                f"{where}.config.expected_status",
                "Use codes like 200 or ranges like 2xx, separated by commas.",
                "config_invalid",
                step_id=sid,
            )
        credential = cfg.get("credential_id")
        if credential is not None and self.ctx.credential_ids is not None:
            hosts = self.ctx.credential_ids.get(credential)
            if hosts is None:
                self.add(
                    f"{where}.config.credential_id",
                    "These credentials no longer exist.",
                    "credential_missing",
                    step_id=sid,
                )
            elif static and parts.hostname and parts.hostname.lower() not in hosts:
                self.add(
                    f"{where}.config.credential_id",
                    f"These credentials may only be sent to {', '.join(hosts)}, not to {parts.hostname}.",
                    "credential_host",
                    step_id=sid,
                )

    def run(self) -> list[Issue]:
        self.check_triggers()
        self.check_condition(self.d.get("conditions"), "conditions", set())
        self.check_steps(self.d["actions"], "actions", set(), 1, top=True)
        self.check_steps(self.d["else_actions"], "else_actions", set(), 1, top=True)
        if self.step_count > catalog.MAX_STEPS:
            self.add("actions", f"At most {catalog.MAX_STEPS} steps.", "step_limit")
        if not self.d["actions"] and not self.d["else_actions"]:
            self.add("actions", "Add an action: what should happen?", "action_missing", severity="warning")
        options = self.d["options"]
        for key in ("cooldown_seconds", "max_duration_seconds"):
            if not isinstance(options.get(key), (int, float)) or options[key] < 0:
                self.add(f"options.{key}", "Enter a number of seconds.", "config_invalid")
        if isinstance(options.get("max_duration_seconds"), (int, float)) and options["max_duration_seconds"] > 3600:  # noqa: PLR2004
            self.add("options.max_duration_seconds", "At most one hour.", "config_invalid")
        return self.issues


def validate(definition: dict[str, Any], ctx: Context | None = None) -> list[Issue]:
    """Check a normalised definition against this server."""
    return _Validator(definition, ctx or Context()).run()


def has_errors(issues: list[Issue]) -> bool:
    """Whether any issue keeps the workflow from running."""
    return any(i.severity == "error" for i in issues)
