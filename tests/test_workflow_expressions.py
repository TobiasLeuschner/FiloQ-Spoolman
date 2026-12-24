"""The workflow expression and template language."""

from datetime import datetime, timezone

import pytest

from spoolman.workflows import expressions as ex

VARS = {
    "spool": {
        "id": 3,
        "remaining_weight": 250.0,
        "location": "Shelf",
        "extra": {"opened at": "2026-01-31T10:00:00Z"},
        "tags": ["A", "B"],
    },
    "steps": {"h1": {"body": {"items": [{"label": "x"}, {"label": "y"}]}}},
}


def test_arithmetic_and_comparison() -> None:
    assert ex.evaluate("spool.remaining_weight / 10", VARS) == 25
    assert ex.evaluate("spool.remaining_weight < 300 && spool.location == 'Shelf'", VARS) is True
    assert ex.evaluate("round(spool.remaining_weight * 1.005, 1)", VARS) == pytest.approx(251.2, abs=0.05)


def test_templates_keep_types_only_for_a_single_placeholder() -> None:
    assert ex.render("{{spool.id}}", VARS) == 3
    assert ex.render("#{{spool.id}}", VARS) == "#3"
    assert ex.render("{{spool.id}} and {{spool.location}}", VARS) == "3 and Shelf"


def test_bracket_keys_and_lists() -> None:
    assert ex.evaluate('spool.extra["opened at"]', VARS) == "2026-01-31T10:00:00Z"
    assert ex.evaluate("spool.tags[1]", VARS) == "B"
    assert ex.evaluate("join(pluck(steps.h1.body.items, 'label'), ', ')", VARS) == "x, y"


def test_missing_paths_are_reported() -> None:
    missing: set[str] = set()
    assert ex.render("{{spool.nothing}}", VARS, missing=missing) is None
    assert missing == {"spool.nothing"}


def test_dates() -> None:
    start = datetime(2026, 1, 31, 10, tzinfo=timezone.utc)
    assert ex.add_period(start, 1, "months") == datetime(2026, 2, 28, 10, tzinfo=timezone.utc)
    with ex.Environment(now=datetime(2026, 3, 2, tzinfo=timezone.utc), zone=timezone.utc):
        assert ex.evaluate("days_between(spool.extra['opened at'], now())", VARS) == 30


@pytest.mark.parametrize(
    "source", ["__import__('os')", "spool.__class__", "().__class__", "spool.id(", "'a' * 99999999"]
)
def test_nothing_unsafe_or_broken_runs(source: str) -> None:
    try:
        value = ex.evaluate(source, VARS)
    except ex.ExpressionError:
        return
    assert value is None or isinstance(value, (str, int, float))
    assert not isinstance(value, str) or len(value) <= ex.MAX_STRING


def test_every_issue_message_has_a_german_one() -> None:
    import ast  # noqa: PLC0415
    import pathlib  # noqa: PLC0415

    from spoolman.workflows import messages  # noqa: PLC0415

    source = pathlib.Path(messages.__file__).with_name("definition.py").read_text()
    missing = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "add" and len(node.args) >= 2):
            continue
        message = node.args[1]
        if isinstance(message, ast.Constant):
            sample = message.value
        elif isinstance(message, ast.JoinedStr):
            sample = "".join(v.value if isinstance(v, ast.Constant) else "X" for v in message.values)
        else:
            continue  # An error text from elsewhere, e.g. of a formula.
        if messages.text(sample, "de") == sample:
            missing.append(sample)
    assert not missing
