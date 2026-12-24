"""Expressions and templates of the workflow engine.

Workflow definitions hold small formulas (``spool.remaining_weight / spool.initial_weight * 100``)
and templates with placeholders (``Spool {{spool.id}} has {{round(spool.remaining_weight)}} g
left``). Both are evaluated by the hand-written parser below, never by ``eval``: the grammar has
no attribute access on Python objects, no imports and no way to call anything but the functions
in :data:`FUNCTIONS`. Values are plain JSON-like data (None, bool, int, float, str, list, dict)
plus ``datetime`` and ``date``.

Grammar, lowest precedence first::

    expr     := or
    or       := and (("or" | "||") and)*
    and      := not (("and" | "&&") not)*
    not      := ("not" | "!") not | compare
    compare  := add (("==" | "!=" | "<" | "<=" | ">" | ">=") add)?
    add      := mul (("+" | "-") mul)*
    mul      := unary (("*" | "/" | "%") unary)*
    unary    := "-" unary | postfix
    postfix  := primary ("." name | "[" expr "]")*
    primary  := number | string | "true" | "false" | "null" | name "(" args ")" | path
              | "(" expr ")" | "[" (expr ("," expr)*)? "]"

A path is a name followed by ``.name`` or ``["key"]`` parts, so keys with spaces or dots are
reachable (``spool.extra["opened at"]``). A path that leads nowhere evaluates to None and is
recorded in :attr:`Evaluation.missing`, so a step can report it instead of silently working
with a wrong value. Arithmetic with None gives None; dividing by zero is an error.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Final, Self

MAX_EXPRESSION_LENGTH: Final = 4000
MAX_DEPTH: Final = 64
MAX_STRING: Final = 100_000
MAX_LIST: Final = 10_000

_PLACEHOLDER = re.compile(r"\{\{(.+?)\}\}", re.DOTALL)


class ExpressionError(ValueError):
    """An expression cannot be parsed or evaluated."""


# Tokens.

_TOKEN = re.compile(
    r"""
    (?P<ws>\s+)
  | (?P<number>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)
  | (?P<string>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<op>==|!=|<=|>=|&&|\|\||[-+*/%<>!()\[\].,])
    """,
    re.VERBOSE,
)


@dataclass(frozen=True)
class _Tok:
    kind: str
    value: str
    pos: int


def _tokenize(text: str) -> list[_Tok]:
    if len(text) > MAX_EXPRESSION_LENGTH:
        raise ExpressionError("The expression is too long.")
    tokens: list[_Tok] = []
    pos = 0
    while pos < len(text):
        match = _TOKEN.match(text, pos)
        if match is None:
            raise ExpressionError(f"Unexpected character {text[pos]!r} at position {pos + 1}.")
        kind = match.lastgroup or ""
        if kind != "ws":
            tokens.append(_Tok(kind, match.group(), pos))
        pos = match.end()
    tokens.append(_Tok("end", "", pos))
    return tokens


def _unquote(raw: str) -> str:
    """Read a quoted string with the usual backslash escapes, in single or double quotes."""
    escapes = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "'": "'"}
    body, out, i = raw[1:-1], [], 0
    while i < len(body):
        ch = body[i]
        if ch == "\\" and i + 1 < len(body):
            out.append(escapes.get(body[i + 1], body[i + 1]))
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


# Syntax tree. Tuples keep it cheap and immutable: (kind, ...).

Node = tuple[Any, ...]


class _Parser:
    def __init__(self, text: str) -> None:
        self.tokens = _tokenize(text)
        self.i = 0
        self.depth = 0

    def peek(self) -> _Tok:
        return self.tokens[self.i]

    def take(self) -> _Tok:
        tok = self.tokens[self.i]
        self.i += 1
        return tok

    def accept(self, *values: str) -> _Tok | None:
        tok = self.peek()
        if tok.kind in ("op", "name") and tok.value in values:
            self.i += 1
            return tok
        return None

    def expect(self, value: str) -> None:
        if self.accept(value) is None:
            tok = self.peek()
            found = tok.value or "the end"
            raise ExpressionError(f"Expected {value!r} at position {tok.pos + 1}, found {found!r}.")

    def parse(self) -> Node:
        node = self.expr()
        if self.peek().kind != "end":
            tok = self.peek()
            raise ExpressionError(f"Unexpected {tok.value!r} at position {tok.pos + 1}.")
        return node

    def expr(self) -> Node:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise ExpressionError("The expression is nested too deeply.")
        try:
            return self.or_()
        finally:
            self.depth -= 1

    def or_(self) -> Node:
        node = self.and_()
        while self.accept("or", "||"):
            node = ("or", node, self.and_())
        return node

    def and_(self) -> Node:
        node = self.not_()
        while self.accept("and", "&&"):
            node = ("and", node, self.not_())
        return node

    def not_(self) -> Node:
        if self.accept("not", "!"):
            return ("not", self.not_())
        return self.compare()

    def compare(self) -> Node:
        node = self.add()
        tok = self.accept("==", "!=", "<", "<=", ">", ">=")
        if tok is not None:
            node = ("cmp", tok.value, node, self.add())
        return node

    def add(self) -> Node:
        node = self.mul()
        while True:
            tok = self.accept("+", "-")
            if tok is None:
                return node
            node = ("bin", tok.value, node, self.mul())

    def mul(self) -> Node:
        node = self.unary()
        while True:
            tok = self.accept("*", "/", "%")
            if tok is None:
                return node
            node = ("bin", tok.value, node, self.unary())

    def unary(self) -> Node:
        if self.accept("-"):
            return ("neg", self.unary())
        return self.postfix()

    def postfix(self) -> Node:
        node = self.primary()
        while True:
            if self.accept("."):
                tok = self.take()
                if tok.kind not in ("name", "number"):
                    raise ExpressionError(f"Expected a name after '.' at position {tok.pos + 1}.")
                node = ("get", node, ("lit", tok.value))
            elif self.accept("["):
                key = self.expr()
                self.expect("]")
                node = ("get", node, key)
            else:
                return node

    def primary(self) -> Node:  # noqa: C901, PLR0911, PLR0912
        tok = self.take()
        if tok.kind == "number":
            return ("lit", int(tok.value) if tok.value.isdigit() else float(tok.value))
        if tok.kind == "string":
            return ("lit", _unquote(tok.value))
        if tok.kind == "name":
            if tok.value == "true":
                return ("lit", True)
            if tok.value == "false":
                return ("lit", False)
            if tok.value in ("null", "none"):
                return ("lit", None)
            if self.accept("("):
                if tok.value not in FUNCTIONS:
                    raise ExpressionError(f"Unknown function {tok.value}().")
                args: list[Node] = []
                if not self.accept(")"):
                    args.append(self.expr())
                    while self.accept(","):
                        args.append(self.expr())
                    self.expect(")")
                return ("call", tok.value, tuple(args))
            return ("var", tok.value)
        if tok.kind == "op" and tok.value == "(":
            node = self.expr()
            self.expect(")")
            return node
        if tok.kind == "op" and tok.value == "[":
            items: list[Node] = []
            if not self.accept("]"):
                items.append(self.expr())
                while self.accept(","):
                    items.append(self.expr())
                self.expect("]")
            return ("list", tuple(items))
        found = tok.value or "the end"
        raise ExpressionError(f"Unexpected {found!r} at position {tok.pos + 1}.")


_CACHE: dict[str, Node] = {}
_CACHE_LIMIT: Final = 2048


def parse(text: str) -> Node:
    """Parse an expression. Raises ExpressionError."""
    node = _CACHE.get(text)
    if node is None:
        node = _Parser(text).parse()
        if len(_CACHE) >= _CACHE_LIMIT:
            _CACHE.clear()
        _CACHE[text] = node
    return node


def paths(node: Node) -> list[str]:  # noqa: C901
    """Return the variable paths an expression reads, as dotted strings (``spool.extra.x``).

    Used by the validator to check references against the variables that exist.
    """
    found: list[str] = []

    def path_of(n: Node) -> str | None:
        if n[0] == "var":
            return n[1]
        if n[0] == "get" and n[2][0] == "lit":
            base = path_of(n[1])
            return None if base is None else f"{base}.{n[2][1]}"
        return None

    def walk(n: Node) -> None:  # noqa: C901
        kind = n[0]
        if kind in ("var", "get"):
            p = path_of(n)
            if p is not None:
                found.append(p)
                return
            if kind == "get":
                walk(n[1])
                walk(n[2])
            return
        if kind in ("or", "and", "bin", "cmp"):
            for child in n[1:]:
                if isinstance(child, tuple):
                    walk(child)
        elif kind in ("not", "neg"):
            walk(n[1])
        elif kind == "call":
            for arg in n[2]:
                walk(arg)
        elif kind == "list":
            for item in n[1]:
                walk(item)

    walk(node)
    return found


# Values.


def parse_datetime(value: Any) -> datetime | None:  # noqa: ANN401
    """Read a date or a date and time. Naive values are UTC (that is how the database stores them)."""
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text.replace(" ", "T", 1) if len(text) > 10 else text)  # noqa: PLR2004
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def to_number(value: Any) -> float | int | None:  # noqa: ANN401
    """Convert to a number, or None when it is not one. Booleans are not numbers."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return value if not (isinstance(value, float) and not math.isfinite(value)) else None
    if isinstance(value, str):
        text = value.strip().replace(",", ".") if value.count(",") == 1 and "." not in value else value.strip()
        try:
            number = float(text)
        except ValueError:
            return None
        if not math.isfinite(number):
            return None
        return int(number) if number.is_integer() and re.fullmatch(r"-?\d+", text) else number
    return None


def to_text(value: Any) -> str:  # noqa: ANN401, PLR0911
    """Render a value as text, the way templates insert it."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if value.is_integer() and abs(value) < 1e15:  # noqa: PLR2004
            return str(int(value))
        return f"{value:.6g}" if abs(value) >= 1e6 else str(round(value, 6))  # noqa: PLR2004
    if isinstance(value, datetime):
        return iso(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (list, dict)):
        return json.dumps(jsonable(value), ensure_ascii=False)
    return str(value)


def iso(value: datetime) -> str:
    """Return the ISO form clients store: UTC, seconds, with a Z."""
    aware = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    return aware.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def jsonable(value: Any) -> Any:  # noqa: ANN401
    """Turn a value into something json.dumps accepts."""
    if isinstance(value, datetime):
        return iso(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def is_empty(value: Any) -> bool:  # noqa: ANN401
    """Whether a value counts as empty: None, "", only blanks, or an empty list or object.

    0 and false are values, not emptiness.
    """
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    if isinstance(value, (list, dict)):
        return len(value) == 0
    return False


def truthy(value: Any) -> bool:  # noqa: ANN401
    """Whether a value counts as true in a condition."""
    if isinstance(value, str):
        return value.strip().lower() not in ("", "false", "0", "no")
    return bool(value)


# Comparison, shared with the condition operators.


def _comparable(a: Any, b: Any) -> tuple[Any, Any] | None:  # noqa: ANN401
    """Bring two values to a type they can be ordered in, or None when they cannot be."""
    if isinstance(a, (datetime, date)) or isinstance(b, (datetime, date)):
        da, db_ = parse_datetime(a), parse_datetime(b)
        return (da, db_) if da is not None and db_ is not None else None
    na, nb = to_number(a), to_number(b)
    if na is not None and nb is not None:
        return na, nb
    if isinstance(a, str) and isinstance(b, str):
        return a.casefold(), b.casefold()
    return None


def equals(a: Any, b: Any) -> bool:  # noqa: ANN401
    """Loose equality: numbers by value, text case-insensitive, dates by instant.

    None equals only None; 0, "" and false are all different from None and from each other.
    """
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, bool) or isinstance(b, bool):
        if isinstance(a, bool) and isinstance(b, bool):
            return a == b
        other = b if isinstance(a, bool) else a
        flag = a if isinstance(a, bool) else b
        return isinstance(other, str) and other.strip().lower() == ("true" if flag else "false")
    pair = _comparable(a, b)
    if pair is not None:
        return pair[0] == pair[1]
    return jsonable(a) == jsonable(b)


def compare(op: str, a: Any, b: Any) -> bool:  # noqa: ANN401, PLR0911
    """Evaluate one comparison operator. Ordering with None or incomparable values is false."""
    if op == "==":
        return equals(a, b)
    if op == "!=":
        return not equals(a, b)
    if a is None or b is None:
        return False
    pair = _comparable(a, b)
    if pair is None:
        return False
    x, y = pair
    if op == "<":
        return x < y
    if op == "<=":
        return x <= y
    if op == ">":
        return x > y
    if op == ">=":
        return x >= y
    raise ExpressionError(f"Unknown operator {op}.")


# Functions.


def _need_number(name: str, value: Any) -> float | int | None:  # noqa: ANN401
    if value is None:
        return None
    number = to_number(value)
    if number is None:
        raise ExpressionError(f"{name}(): {to_text(value)!r} is not a number.")
    return number


def _round(value: Any, digits: Any = 0) -> Any:  # noqa: ANN401
    number = _need_number("round", value)
    if number is None:
        return None
    places = int(_need_number("round", digits) or 0)
    result = round(float(number), places)
    return int(result) if places <= 0 else result


_UNITS: Final = {
    "minute": "minutes",
    "minutes": "minutes",
    "hour": "hours",
    "hours": "hours",
    "day": "days",
    "days": "days",
    "week": "weeks",
    "weeks": "weeks",
    "month": "months",
    "months": "months",
    "year": "years",
    "years": "years",
}


def add_period(value: datetime, amount: float, unit: str) -> datetime:
    """Add an amount of a unit to a moment. Months and years keep the day where it exists."""
    unit = _UNITS.get(unit.lower().strip())
    if unit is None:
        raise ExpressionError("The unit must be minutes, hours, days, weeks, months or years.")
    if unit in ("months", "years"):
        months = int(amount) * (12 if unit == "years" else 1)
        index = value.month - 1 + months
        year, month = value.year + index // 12, index % 12 + 1
        last = [
            31,
            29 if (year % 4 == 0 and year % 100 != 0) or year % 400 == 0 else 28,
            31,
            30,
            31,
            30,
            31,
            31,
            30,
            31,
            30,
            31,
        ]
        return value.replace(year=year, month=month, day=min(value.day, last[month - 1]))
    return value + timedelta(**{unit: amount})


def _add(value: Any, amount: Any, unit: Any = "days") -> Any:  # noqa: ANN401
    moment = parse_datetime(value)
    if moment is None:
        return None
    number = _need_number("add", amount)
    if number is None:
        return None
    return add_period(moment, float(number), str(unit))


def _days_between(a: Any, b: Any) -> Any:  # noqa: ANN401
    """Calendar days in the server's time zone: from 23:00 to 01:00 the next day is one day."""
    start, end = parse_datetime(a), parse_datetime(b)
    if start is None or end is None:
        return None
    zone = _ZONE.get()
    return (end.astimezone(zone).date() - start.astimezone(zone).date()).days


def _format_date(value: Any, pattern: Any = "%Y-%m-%d") -> Any:  # noqa: ANN401
    moment = parse_datetime(value)
    if moment is None:
        return None
    zone = _ZONE.get()
    text = str(pattern)
    if len(text) > 64 or not set(text) <= set("%YmdHMSjaAbBpyIZz-:./ T,"):  # noqa: PLR2004
        raise ExpressionError("format_date(): the pattern may only use %Y %m %d %H %M %S %y %I %p %j %a %A %b %B.")
    return moment.astimezone(zone).strftime(text)


def _json_get(value: Any, path: Any) -> Any:  # noqa: ANN401
    data = value
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            return None
    for part in [p for p in re.split(r"\.|\[(\d+)\]", str(path)) if p]:
        if isinstance(data, dict):
            data = data.get(part)
        elif isinstance(data, list) and part.isdigit() and int(part) < len(data):
            data = data[int(part)]
        else:
            return None
    return data


def _substr(value: Any, start: Any, length: Any = None) -> Any:  # noqa: ANN401
    if value is None:
        return None
    text = to_text(value)
    first = int(_need_number("substr", start) or 0)
    if length is None:
        return text[first:]
    return text[first : first + int(_need_number("substr", length) or 0)]


def _text(value: Any) -> str:  # noqa: ANN401
    return to_text(value)[:MAX_STRING]


def _concat(*values: Any) -> str:  # noqa: ANN401
    result = "".join(to_text(v) for v in values)
    if len(result) > MAX_STRING:
        raise ExpressionError("The text is too long.")
    return result


def _replace(value: Any, old: Any, new: Any) -> Any:  # noqa: ANN401
    if value is None:
        return None
    result = to_text(value).replace(to_text(old), to_text(new))
    if len(result) > MAX_STRING:
        raise ExpressionError("The text is too long.")
    return result


def _contains(haystack: Any, needle: Any) -> bool:  # noqa: ANN401
    if haystack is None:
        return False
    if isinstance(haystack, list):
        return any(equals(item, needle) for item in haystack)
    return to_text(needle).casefold() in to_text(haystack).casefold()


def _length(value: Any) -> Any:  # noqa: ANN401
    if value is None:
        return 0
    if isinstance(value, (list, dict, str)):
        return len(value)
    return len(to_text(value))


def _number(value: Any) -> Any:  # noqa: ANN401
    return to_number(value)


def _boolean(value: Any) -> bool:  # noqa: ANN401
    return truthy(value)


def _date(value: Any) -> Any:  # noqa: ANN401
    return parse_datetime(value)


def _percent(part: Any, whole: Any) -> Any:  # noqa: ANN401
    p, w = _need_number("percent", part), _need_number("percent", whole)
    if p is None or w is None:
        return None
    if w == 0:
        raise ExpressionError("percent(): division by zero.")
    return p / w * 100


def _if(condition: Any, then: Any, otherwise: Any = None) -> Any:  # noqa: ANN401
    return then if truthy(condition) else otherwise


def _coalesce(*values: Any) -> Any:  # noqa: ANN401
    for value in values:
        if not is_empty(value):
            return value
    return None


def _min(*values: Any) -> Any:  # noqa: ANN401
    numbers = [n for n in (_need_number("min", v) for v in _flatten(values)) if n is not None]
    return min(numbers) if numbers else None


def _max(*values: Any) -> Any:  # noqa: ANN401
    numbers = [n for n in (_need_number("max", v) for v in _flatten(values)) if n is not None]
    return max(numbers) if numbers else None


def _sum(*values: Any) -> Any:  # noqa: ANN401
    numbers = [n for n in (_need_number("sum", v) for v in _flatten(values)) if n is not None]
    return sum(numbers)


def _flatten(values: tuple[Any, ...]) -> list[Any]:
    flat: list[Any] = []
    for value in values:
        if isinstance(value, list):
            flat.extend(value)
        else:
            flat.append(value)
    return flat


def _join(values: Any, separator: Any = ", ") -> Any:  # noqa: ANN401
    if values is None:
        return ""
    items = values if isinstance(values, list) else [values]
    return to_text(separator).join(to_text(v) for v in items)


def _pluck(values: Any, key: Any) -> Any:  # noqa: ANN401
    if not isinstance(values, list):
        return []
    return [_json_get(item, key) for item in values]


class _ZoneVar:
    """The time zone dates are formatted and calendar days are counted in, per evaluation."""

    def __init__(self) -> None:
        self.zone: Any = timezone.utc

    def get(self) -> Any:  # noqa: ANN401
        return self.zone


_ZONE = _ZoneVar()


def _now() -> datetime:
    return _CLOCK.now()


def _today() -> datetime:
    local = _CLOCK.now().astimezone(_ZONE.get())
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


class _Clock:
    """The time ``now()`` and ``today()`` read. A simulation sets it to the moment it simulates."""

    def __init__(self) -> None:
        self.fixed: datetime | None = None

    def now(self) -> datetime:
        return self.fixed or datetime.now(tz=timezone.utc).replace(microsecond=0)


_CLOCK = _Clock()


@dataclass(frozen=True)
class Function:
    """One function an expression may call, with what the editor shows about it."""

    impl: Callable[..., Any]
    min_args: int
    max_args: int | None
    category: str
    signature: str
    description: str


FUNCTIONS: Final[dict[str, Function]] = {
    # Numbers.
    "round": Function(_round, 1, 2, "number", "round(value, digits)", "Round to a number of decimal places."),
    "floor": Function(
        lambda v: None if (n := _need_number("floor", v)) is None else math.floor(n),
        1,
        1,
        "number",
        "floor(value)",
        "Round down.",
    ),
    "ceil": Function(
        lambda v: None if (n := _need_number("ceil", v)) is None else math.ceil(n),
        1,
        1,
        "number",
        "ceil(value)",
        "Round up.",
    ),
    "abs": Function(
        lambda v: None if (n := _need_number("abs", v)) is None else abs(n),
        1,
        1,
        "number",
        "abs(value)",
        "Absolute value.",
    ),
    "min": Function(_min, 1, None, "number", "min(a, b, ...)", "The smallest value."),
    "max": Function(_max, 1, None, "number", "max(a, b, ...)", "The largest value."),
    "sum": Function(_sum, 1, None, "number", "sum(list)", "The sum of the values."),
    "percent": Function(_percent, 2, 2, "number", "percent(part, whole)", "part / whole * 100."),
    # Text.
    "concat": Function(_concat, 1, None, "text", "concat(a, b, ...)", "Join texts together."),
    "replace": Function(_replace, 3, 3, "text", "replace(text, old, new)", "Replace every occurrence."),
    "substr": Function(_substr, 2, 3, "text", "substr(text, start, length)", "Cut out part of a text."),
    "upper": Function(lambda v: None if v is None else to_text(v).upper(), 1, 1, "text", "upper(text)", "Upper case."),
    "lower": Function(lambda v: None if v is None else to_text(v).lower(), 1, 1, "text", "lower(text)", "Lower case."),
    "trim": Function(
        lambda v: None if v is None else to_text(v).strip(), 1, 1, "text", "trim(text)", "Remove surrounding blanks."
    ),
    "length": Function(_length, 1, 1, "text", "length(value)", "Number of characters or list items."),
    "contains": Function(
        _contains, 2, 2, "text", "contains(text or list, value)", "Whether a text or a list contains a value."
    ),
    "starts_with": Function(
        lambda a, b: a is not None and to_text(a).casefold().startswith(to_text(b).casefold()),
        2,
        2,
        "text",
        "starts_with(text, prefix)",
        "Whether a text starts with another.",
    ),
    "ends_with": Function(
        lambda a, b: a is not None and to_text(a).casefold().endswith(to_text(b).casefold()),
        2,
        2,
        "text",
        "ends_with(text, suffix)",
        "Whether a text ends with another.",
    ),
    "join": Function(_join, 1, 2, "text", "join(list, separator)", "Join list items into one text."),
    # Dates.
    "now": Function(_now, 0, 0, "date", "now()", "The current date and time."),
    "today": Function(_today, 0, 0, "date", "today()", "Today at midnight, in the server's time zone."),
    "add": Function(_add, 2, 3, "date", "add(date, amount, unit)", "Add minutes, hours, days, weeks, months or years."),
    "subtract": Function(
        lambda d, a, u="days": _add(d, -(to_number(a) or 0), u),
        2,
        3,
        "date",
        "subtract(date, amount, unit)",
        "Subtract a period.",
    ),
    "days_between": Function(
        _days_between,
        2,
        2,
        "date",
        "days_between(from, to)",
        "Calendar days from one date to another (negative if earlier).",
    ),
    "age_days": Function(
        lambda d: None if (x := _days_between(d, _now())) is None else x,
        1,
        1,
        "date",
        "age_days(date)",
        "How many days ago a date was.",
    ),
    "format_date": Function(_format_date, 1, 2, "date", "format_date(date, pattern)", "Format a date, e.g. %d.%m.%Y."),
    # Conversion.
    "number": Function(_number, 1, 1, "convert", "number(value)", "Text to number; null when it is not one."),
    "text": Function(_text, 1, 1, "convert", "text(value)", "Any value as text."),
    "date": Function(_date, 1, 1, "convert", "date(text)", "Text to date."),
    "boolean": Function(_boolean, 1, 1, "convert", "boolean(value)", "Any value as true or false."),
    "json_get": Function(
        _json_get, 2, 2, "convert", "json_get(value, path)", "Read a value from JSON, e.g. items[0].id."
    ),
    "pluck": Function(_pluck, 2, 2, "convert", "pluck(list, key)", "The value of one key of every list item."),
    # Logic.
    "if": Function(_if, 2, 3, "logic", "if(condition, then, else)", "Choose a value."),
    "coalesce": Function(_coalesce, 1, None, "logic", "coalesce(a, b, ...)", "The first value that is not empty."),
    "is_empty": Function(is_empty, 1, 1, "logic", "is_empty(value)", "Whether a value is empty."),
}


# Evaluation.


@dataclass
class Evaluation:
    """The state of one evaluation: the variables and the paths that were missing."""

    variables: Mapping[str, Any]
    missing: set[str] = field(default_factory=set)


_MISSING = object()


def _lookup(container: Any, key: Any) -> Any:  # noqa: ANN401
    if isinstance(container, Mapping):
        if key in container:
            return container[key]
        return _MISSING
    if isinstance(container, list):
        index = to_number(key)
        if isinstance(index, int) and -len(container) <= index < len(container):
            return container[index]
        return _MISSING
    return _MISSING


def _path(node: Node) -> str:
    if node[0] == "var":
        return node[1]
    if node[0] == "get":
        key = node[2][1] if node[2][0] == "lit" else "[...]"
        return f"{_path(node[1])}.{key}"
    return "(value)"


def _eval(node: Node, ev: Evaluation) -> Any:  # noqa: ANN401, C901, PLR0911, PLR0912
    kind = node[0]
    if kind == "lit":
        return node[1]
    if kind == "var":
        value = _lookup(ev.variables, node[1])
        if value is _MISSING:
            ev.missing.add(node[1])
            return None
        return value
    if kind == "get":
        base = _eval(node[1], ev)
        if base is None:
            return None
        key = _eval(node[2], ev)
        value = _lookup(base, key)
        if value is _MISSING:
            ev.missing.add(_path(node))
            return None
        return value
    if kind == "or":
        left = _eval(node[1], ev)
        return left if truthy(left) else _eval(node[2], ev)
    if kind == "and":
        left = _eval(node[1], ev)
        return _eval(node[2], ev) if truthy(left) else left
    if kind == "not":
        return not truthy(_eval(node[1], ev))
    if kind == "cmp":
        return compare(node[1], _eval(node[2], ev), _eval(node[3], ev))
    if kind == "neg":
        value = _eval(node[1], ev)
        number = _need_number("-", value)
        return None if number is None else -number
    if kind == "bin":
        return _binary(node[1], _eval(node[2], ev), _eval(node[3], ev))
    if kind == "list":
        items = [_eval(item, ev) for item in node[1]]
        if len(items) > MAX_LIST:
            raise ExpressionError("The list is too long.")
        return items
    if kind == "call":
        fn = FUNCTIONS[node[1]]
        args = [_eval(arg, ev) for arg in node[2]]
        if len(args) < fn.min_args or (fn.max_args is not None and len(args) > fn.max_args):
            raise ExpressionError(f"{fn.signature}: wrong number of arguments.")
        try:
            return fn.impl(*args)
        except ExpressionError:
            raise
        except (TypeError, ValueError, OverflowError) as exc:
            raise ExpressionError(f"{node[1]}(): {exc}") from exc
    raise ExpressionError(f"Unknown expression node {kind}.")


def _binary(op: str, a: Any, b: Any) -> Any:  # noqa: ANN401, C901, PLR0911, PLR0912
    if op == "+":
        if isinstance(a, str) or isinstance(b, str):
            if a is None or b is None:
                return to_text(a) + to_text(b)
            return _concat(a, b)
        if isinstance(a, datetime) and to_number(b) is not None:
            return a + timedelta(days=float(to_number(b) or 0))
    if a is None or b is None:
        return None
    if op == "-" and isinstance(a, (datetime, date)) and isinstance(b, (datetime, date)):
        return _days_between(b, a)
    if op == "-" and isinstance(a, datetime) and to_number(b) is not None:
        return a - timedelta(days=float(to_number(b) or 0))
    x, y = _need_number(op, a), _need_number(op, b)
    if x is None or y is None:
        return None
    if op == "+":
        return x + y
    if op == "-":
        return x - y
    if op == "*":
        return x * y
    if op in ("/", "%"):
        if y == 0:
            raise ExpressionError("Division by zero.")
        return x / y if op == "/" else x % y
    raise ExpressionError(f"Unknown operator {op}.")


class Environment:
    """Settings an evaluation runs under: the clock and the time zone."""

    def __init__(self, *, now: datetime | None = None, zone: Any = None) -> None:  # noqa: ANN401
        """Use a fixed moment (a simulation) and a time zone, or the real clock and UTC."""
        self.now = now
        self.zone = zone or timezone.utc

    def __enter__(self) -> Self:
        """Apply the settings."""
        self._saved = (_CLOCK.fixed, _ZONE.zone)
        _CLOCK.fixed = self.now
        _ZONE.zone = self.zone
        return self

    def __exit__(self, *_: object) -> None:
        """Restore the previous settings."""
        _CLOCK.fixed, _ZONE.zone = self._saved


def evaluate(text: str, variables: Mapping[str, Any], *, missing: set[str] | None = None) -> Any:  # noqa: ANN401
    """Evaluate an expression. Paths that lead nowhere are added to ``missing``."""
    ev = Evaluation(variables)
    try:
        return _eval(parse(text), ev)
    finally:
        if missing is not None:
            missing |= ev.missing


def is_template(value: Any) -> bool:  # noqa: ANN401
    """Whether a string contains at least one placeholder."""
    return isinstance(value, str) and "{{" in value and _PLACEHOLDER.search(value) is not None


def single_placeholder(text: str) -> str | None:
    """Return the expression of a string that is exactly one placeholder, else None."""
    match = _PLACEHOLDER.fullmatch(text.strip())
    if match is None or "}}" in match.group(1) or "{{" in match.group(1):
        # "{{a}} and {{b}}" also matches as a whole; it is two placeholders, not one.
        return None
    return match.group(1).strip()


def render(text: str, variables: Mapping[str, Any], *, missing: set[str] | None = None, typed: bool = True) -> Any:  # noqa: ANN401
    """Fill in a template.

    A string that is exactly one placeholder keeps the type of its value when ``typed`` (a number
    stays a number in a JSON body); anything else is text with the values inserted.
    """
    if not isinstance(text, str):
        return text
    if typed:
        single = single_placeholder(text)
        if single is not None:
            return evaluate(single, variables, missing=missing)

    def fill(match: re.Match[str]) -> str:
        return to_text(evaluate(match.group(1).strip(), variables, missing=missing))

    result = _PLACEHOLDER.sub(fill, text)
    if len(result) > MAX_STRING:
        raise ExpressionError("The text is too long.")
    return result


def render_structure(value: Any, variables: Mapping[str, Any], *, missing: set[str] | None = None) -> Any:  # noqa: ANN401
    """Fill in every string of a JSON structure, keys as text and values typed."""
    if isinstance(value, str):
        return jsonable(render(value, variables, missing=missing))
    if isinstance(value, list):
        return [render_structure(item, variables, missing=missing) for item in value]
    if isinstance(value, dict):
        return {
            to_text(render(key, variables, missing=missing, typed=False)): render_structure(
                item, variables, missing=missing
            )
            for key, item in value.items()
        }
    return value


def template_paths(text: str) -> list[str]:
    """Return the variable paths a template reads. Raises ExpressionError for a broken placeholder."""
    found: list[str] = []
    for match in _PLACEHOLDER.finditer(text):
        found.extend(paths(parse(match.group(1).strip())))
    return found


def structure_paths(value: Any) -> list[str]:  # noqa: ANN401
    """Return the variable paths of every template in a JSON structure."""
    if isinstance(value, str):
        return template_paths(value)
    if isinstance(value, list):
        return [p for item in value for p in structure_paths(item)]
    if isinstance(value, dict):
        return [p for k, v in value.items() for p in (*structure_paths(k), *structure_paths(v))]
    return []
