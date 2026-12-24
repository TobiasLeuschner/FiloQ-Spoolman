"""Evaluating conditions.

A condition compares a value (``left``, a path or formula) with an operand using an operator
from spoolman.workflows.catalog.OPERATORS. Operators about change (changed, first set, cleared,
crossed a threshold) compare the value before the event with the value now; the value before is
the same path read from ``event.before`` (``spool.location`` -> ``event.before.spool.location``),
so they only mean something for paths of the run's entities.

Every evaluation returns an explanation as well, which the run log and the simulation show:
``Remaining weight (90) is less than 100``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta, timezone
from typing import Any

from spoolman.workflows import expressions
from spoolman.workflows.expressions import ExpressionError, compare, equals, is_empty, parse_datetime, to_number

_MISSING = object()


@dataclass
class Result:
    """Whether a condition holds, and why."""

    ok: bool
    explanation: str
    missing: set[str]


def _operand(spec: Any, variables: Mapping[str, Any], missing: set[str]) -> Any:  # noqa: ANN401
    if not isinstance(spec, dict):
        return None
    if "path" in spec:
        return expressions.evaluate(str(spec["path"]), variables, missing=missing)
    if "expression" in spec:
        return expressions.evaluate(str(spec["expression"]), variables, missing=missing)
    value = spec.get("value")
    if isinstance(value, str) and expressions.is_template(value):
        return expressions.render(value, variables, missing=missing)
    return value


def _exists(path: str, variables: Mapping[str, Any]) -> bool:
    missing: set[str] = set()
    try:
        expressions.evaluate(path, variables, missing=missing)
    except ExpressionError:
        return False
    return not missing


def _before_path(path: str) -> str | None:
    root = path.split(".", 1)[0]
    if root in ("spool", "filament", "vendor"):
        return f"event.before.{path}"
    return None


def _before_value(path: str, variables: Mapping[str, Any]) -> tuple[bool, Any]:
    """Return the value of a path before the event, and whether that is known."""
    before = _before_path(path)
    event = variables.get("event") if isinstance(variables, Mapping) else None
    if before is None or not isinstance(event, Mapping) or not isinstance(event.get("before"), Mapping):
        return False, None
    missing: set[str] = set()
    try:
        value = expressions.evaluate(before, variables, missing=missing)
    except ExpressionError:
        return False, None
    root = path.split(".", 1)[0]
    if root not in event["before"]:
        return False, None
    return True, value


def _days(value: Any) -> float:  # noqa: ANN401
    number = to_number(value)
    if number is None:
        raise ExpressionError("Enter a number of days.")
    return float(number)


def _show(value: Any) -> str:  # noqa: ANN401
    if value is None:
        return "empty"
    text = expressions.to_text(value)
    return text if len(text) <= 60 else text[:57] + "…"  # noqa: PLR2004


def evaluate_compare(cond: dict[str, Any], variables: Mapping[str, Any], now: Any, zone: Any) -> Result:  # noqa: ANN401, C901, PLR0911, PLR0912, PLR0915
    """Evaluate one comparison."""
    missing: set[str] = set()
    left_path = str(cond.get("left") or "")
    op = str(cond.get("op") or "eq")
    label = left_path
    if op == "exists":
        ok = _exists(left_path, variables)
        return Result(ok, f"{label} {'exists' if ok else 'does not exist'}", set())
    if op == "not_exists":
        ok = not _exists(left_path, variables)
        return Result(ok, f"{label} {'does not exist' if ok else 'exists'}", set())
    left = expressions.evaluate(left_path, variables, missing=missing)
    shown = f"{label} ({_show(left)})"

    if op in ("changed", "unchanged", "first_set", "cleared", "crossed_below", "crossed_above"):
        known, before = _before_value(left_path, variables)
        if not known:
            return Result(
                ok=False, explanation=f"{label}: the value before is not known for this trigger", missing=missing
            )
        if op == "changed":
            ok = not equals(before, left)
            return Result(
                ok, f"{label} {'changed' if ok else 'did not change'}: {_show(before)} → {_show(left)}", missing
            )
        if op == "unchanged":
            ok = equals(before, left)
            return Result(ok, f"{label} {'did not change' if ok else 'changed'}", missing=missing)
        if op == "first_set":
            ok = is_empty(before) and not is_empty(left)
            return Result(ok, f"{label}: {_show(before)} → {_show(left)}", missing=missing)
        if op == "cleared":
            ok = not is_empty(before) and is_empty(left)
            return Result(ok, f"{label}: {_show(before)} → {_show(left)}", missing=missing)
        threshold = _operand(cond.get("right"), variables, missing)
        if to_number(threshold) is None or to_number(before) is None or to_number(left) is None:
            return Result(
                ok=False,
                explanation=f"{label}: {_show(before)} → {_show(left)}, threshold {_show(threshold)}",
                missing=missing,
            )
        t, b, a = float(to_number(threshold) or 0), float(to_number(before) or 0), float(to_number(left) or 0)
        ok = (b >= t > a) if op == "crossed_below" else (b <= t < a)
        verb = "fell below" if op == "crossed_below" else "rose above"
        return Result(
            ok,
            f"{label} {verb if ok else 'did not cross'} {_show(threshold)}: {_show(before)} → {_show(left)}",
            missing,
        )

    if op == "empty":
        ok = is_empty(left)
        return Result(ok, f"{shown} is {'empty' if ok else 'not empty'}", missing=missing)
    if op == "not_empty":
        ok = not is_empty(left)
        return Result(ok, f"{shown} is {'not empty' if ok else 'empty'}", missing=missing)
    if op == "is_true":
        ok = left is True or (isinstance(left, str) and left.strip().lower() == "true")
        return Result(ok, f"{shown} is {'true' if ok else 'not true'}", missing=missing)
    if op == "is_false":
        ok = left is False or (isinstance(left, str) and left.strip().lower() == "false")
        return Result(ok, f"{shown} is {'false' if ok else 'not false'}", missing=missing)
    if op == "expression":
        ok = expressions.truthy(left)
        return Result(ok, f"{label} is {'true' if ok else 'false'}", missing=missing)

    moment = (
        parse_datetime(left)
        if op in ("today", "past", "future", "older_than", "younger_than", "within_next", "before", "after")
        else None
    )
    if op == "today":
        ok = moment is not None and moment.astimezone(zone).date() == now.astimezone(zone).date()
        return Result(ok, f"{shown} is {'today' if ok else 'not today'}", missing=missing)
    if op == "past":
        ok = moment is not None and moment < now
        return Result(ok, f"{shown} is {'in the past' if ok else 'not in the past'}", missing=missing)
    if op == "future":
        ok = moment is not None and moment > now
        return Result(ok, f"{shown} is {'in the future' if ok else 'not in the future'}", missing=missing)

    right = _operand(cond.get("right"), variables, missing)
    if op in ("older_than", "younger_than", "within_next"):
        days = _days(right)
        if moment is None:
            return Result(ok=False, explanation=f"{shown} is not a date", missing=missing)
        if op == "older_than":
            ok = moment < now - timedelta(days=days)
        elif op == "younger_than":
            ok = moment >= now - timedelta(days=days)
        else:
            ok = now <= moment <= now + timedelta(days=days)
        return Result(ok, f"{shown} {op.replace('_', ' ')} {days:g} days: {'yes' if ok else 'no'}", missing=missing)

    if op == "eq":
        ok = equals(left, right)
        return Result(ok, f"{shown} {'is' if ok else 'is not'} {_show(right)}", missing=missing)
    if op == "ne":
        ok = not equals(left, right)
        return Result(ok, f"{shown} {'is not' if ok else 'is'} {_show(right)}", missing=missing)
    symbols = {"gt": ">", "lt": "<", "ge": ">=", "le": "<=", "before": "<", "after": ">"}
    if op in symbols:
        ok = compare(symbols[op], left, right)
        return Result(ok, f"{shown} {symbols[op]} {_show(right)}: {'yes' if ok else 'no'}", missing=missing)
    if op in ("between", "outside"):
        upper = _operand(cond.get("right2"), variables, missing)
        inside = compare(">=", left, right) and compare("<=", left, upper)
        ok = inside if op == "between" else (left is not None and not inside)
        return Result(ok, f"{shown} {'is' if ok else 'is not'} {op} {_show(right)} and {_show(upper)}", missing=missing)
    if op in ("contains", "not_contains"):
        if isinstance(left, list):
            found = any(equals(item, right) for item in left)
        else:
            found = left is not None and expressions.to_text(right).casefold() in expressions.to_text(left).casefold()
        ok = found if op == "contains" else not found
        return Result(ok, f"{shown} {'contains' if found else 'does not contain'} {_show(right)}", missing=missing)
    if op == "starts_with":
        ok = left is not None and expressions.to_text(left).casefold().startswith(expressions.to_text(right).casefold())
        return Result(ok, f"{shown} {'starts' if ok else 'does not start'} with {_show(right)}", missing=missing)
    if op == "ends_with":
        ok = left is not None and expressions.to_text(left).casefold().endswith(expressions.to_text(right).casefold())
        return Result(ok, f"{shown} {'ends' if ok else 'does not end'} with {_show(right)}", missing=missing)
    if op in ("in", "not_in"):
        options = (
            right
            if isinstance(right, list)
            else [s.strip() for s in expressions.to_text(right).split(",") if s.strip()]
        )
        found = any(equals(left, option) for option in options)
        ok = found if op == "in" else not found
        return Result(
            ok, f"{shown} {'is' if found else 'is not'} one of {', '.join(_show(o) for o in options)}", missing
        )
    raise ExpressionError(f"Unknown operator {op}.")


def evaluate(cond: dict[str, Any] | None, variables: Mapping[str, Any], *, now: Any = None, zone: Any = None) -> Result:  # noqa: ANN401
    """Evaluate a condition tree. No condition holds."""
    if cond is None:
        return Result(ok=True, explanation="no conditions", missing=set())
    now = now or expressions._CLOCK.now()  # noqa: SLF001
    zone = zone or timezone.utc
    if cond.get("type") == "group":
        items = cond.get("items") or []
        if not items:
            return Result(ok=not cond.get("negate"), explanation="no conditions", missing=set())
        results = []
        missing: set[str] = set()
        for item in items:
            result = evaluate(item, variables, now=now, zone=zone)
            results.append(result)
            missing |= result.missing
            # Short-circuit like the words suggest: the rest is not needed.
            if cond.get("op") == "or" and result.ok:
                break
            if cond.get("op") != "or" and not result.ok:
                break
        ok = any(r.ok for r in results) if cond.get("op") == "or" else all(r.ok for r in results)
        joiner = " or " if cond.get("op") == "or" else " and "
        text = joiner.join(r.explanation for r in results)
        if cond.get("negate"):
            return Result(not ok, f"not ({text})", missing=missing)
        return Result(ok, text if len(results) == 1 else f"({text})", missing=missing)
    if cond.get("type") == "expression":
        missing = set()
        value = expressions.evaluate(str(cond.get("expression") or ""), variables, missing=missing)
        ok = expressions.truthy(value)
        return Result(ok, f"{cond.get('expression')} is {'true' if ok else 'false'}", missing=missing)
    return evaluate_compare(cond, variables, now, zone)
