"""The notification events: what can be reported, how severe it is, and its text.

Event type names are stable identifiers stored in the database, in channel filters and in
user preferences, and read by the FiloQ app. Add rather than rename.

Each notification is stored with its ``event_type`` and ``data`` (the message parameters), so
clients can show their own translation, and with a ``title`` and ``message`` rendered in the
``notification_language`` setting for channels and clients that do not translate.
"""

import math
from dataclasses import dataclass
from typing import Any, Final

INFO: Final = "info"
WARNING: Final = "warning"
ERROR: Final = "error"
SEVERITIES: Final = (INFO, WARNING, ERROR)
_SEVERITY_RANK: Final = {INFO: 0, WARNING: 1, ERROR: 2}

LOW_STOCK: Final = "low_stock"
SPOOL_LOW: Final = "spool_low"
SPOOL_EMPTY: Final = "spool_empty"
STOCKTAKE_DUE: Final = "stocktake_due"
DRYING_DUE: Final = "drying_due"
WEIGHT_DEVIATION: Final = "weight_deviation"
UPDATE_AVAILABLE: Final = "update_available"
BACKUP_SUCCEEDED: Final = "backup_succeeded"
BACKUP_FAILED: Final = "backup_failed"
INTEGRATION_FAILED: Final = "integration_failed"
WORKFLOW: Final = "workflow"
WORKFLOW_FAILED: Final = "workflow_failed"
TEST: Final = "test"

LANGUAGES: Final = ("en", "de")


@dataclass(frozen=True)
class EventType:
    """One kind of notification."""

    name: str
    severity: str
    condition: bool
    """A condition holds for a while and is reported once until it clears; an event happens once."""
    titles: dict[str, str]
    messages: dict[str, str]


EVENTS: Final[dict[str, EventType]] = {
    e.name: e
    for e in (
        EventType(
            LOW_STOCK,
            WARNING,
            condition=True,
            titles={"en": "Low stock: {filament}", "de": "Niedriger Bestand: {filament}"},
            messages={
                "en": "{stock} g left in stock, the minimum is {minimum} g.",
                "de": "Noch {stock} g auf Lager, Mindestbestand {minimum} g.",
            },
        ),
        EventType(
            SPOOL_LOW,
            INFO,
            condition=True,
            titles={"en": "Spool #{spool_id} is nearly empty", "de": "Spule #{spool_id} ist fast leer"},
            messages={
                "en": "{filament}: {remaining} g left (threshold {threshold} g).",
                "de": "{filament}: noch {remaining} g (Grenzwert {threshold} g).",
            },
        ),
        EventType(
            SPOOL_EMPTY,
            INFO,
            condition=True,
            titles={"en": "Spool #{spool_id} is used up", "de": "Spule #{spool_id} ist aufgebraucht"},
            messages={"en": "{filament} has no filament left.", "de": "{filament} ist leer."},
        ),
        EventType(
            STOCKTAKE_DUE,
            INFO,
            condition=True,
            titles={"en": "Stocktake due: {location}", "de": "Inventur fällig: {location}"},
            messages={
                "en": "{location} was last counted {last}. The interval is {interval} days.",
                "de": "{location} wurde zuletzt {last} gezählt. Das Intervall beträgt {interval} Tage.",
            },
        ),
        EventType(
            DRYING_DUE,
            INFO,
            condition=True,
            titles={"en": "Drying due: spool #{spool_id}", "de": "Trocknen fällig: Spule #{spool_id}"},
            messages={
                "en": "{filament} should be dried, due since {due}.",
                "de": "{filament} sollte getrocknet werden, fällig seit {due}.",
            },
        ),
        EventType(
            WEIGHT_DEVIATION,
            WARNING,
            condition=False,
            titles={
                "en": "Unexpected weight of spool #{spool_id}",
                "de": "Auffälliges Gewicht von Spule #{spool_id}",
            },
            messages={
                "en": "{filament}: {detail}",
                "de": "{filament}: {detail}",
            },
        ),
        EventType(
            UPDATE_AVAILABLE,
            INFO,
            condition=True,
            titles={"en": "Update available: {version}", "de": "Update verfügbar: {version}"},
            messages={
                "en": "FiloQ Spoolman {version} is available. This server runs {current}.",
                "de": "FiloQ Spoolman {version} ist verfügbar. Dieser Server läuft mit {current}.",
            },
        ),
        EventType(
            BACKUP_SUCCEEDED,
            INFO,
            condition=False,
            titles={"en": "Backup created", "de": "Backup erstellt"},
            messages={"en": "{name} ({size}).", "de": "{name} ({size})."},
        ),
        EventType(
            BACKUP_FAILED,
            ERROR,
            condition=False,
            titles={"en": "Backup failed", "de": "Backup fehlgeschlagen"},
            messages={"en": "{error}", "de": "{error}"},
        ),
        EventType(
            INTEGRATION_FAILED,
            ERROR,
            condition=False,
            titles={"en": "Integration failed: {integration}", "de": "Integration fehlgeschlagen: {integration}"},
            messages={"en": "{error}", "de": "{error}"},
        ),
        # Written by workflows (spoolman.workflows): the text is the workflow's own, so the
        # templates only pass it through. The severity is chosen per step.
        EventType(
            WORKFLOW,
            INFO,
            condition=False,
            titles={"en": "{title}", "de": "{title}"},
            messages={"en": "{message}", "de": "{message}"},
        ),
        EventType(
            WORKFLOW_FAILED,
            ERROR,
            condition=False,
            titles={"en": "Workflow failed: {workflow}", "de": "Workflow fehlgeschlagen: {workflow}"},
            messages={"en": "{error}", "de": "{error}"},
        ),
        EventType(
            TEST,
            INFO,
            condition=False,
            titles={"en": "FiloQ Spoolman test", "de": "FiloQ-Spoolman-Test"},
            messages={
                "en": "This channel works. Sent at {time}.",
                "de": "Dieser Kanal funktioniert. Gesendet um {time}.",
            },
        ),
    )
}

# Events a user can switch on and off; the test message is not one of them.
CONFIGURABLE: Final = tuple(name for name in EVENTS if name != TEST)


def severity_at_least(severity: str, minimum: str) -> bool:
    """Check whether a severity reaches a minimum."""
    return _SEVERITY_RANK.get(severity, 0) >= _SEVERITY_RANK.get(minimum, 0)


def _format_value(value: Any) -> str:  # noqa: ANN401
    if isinstance(value, float):
        if not math.isfinite(value):
            return "?"
        return f"{value:.0f}" if abs(value) >= 10 else f"{value:.1f}"  # noqa: PLR2004
    if value is None:
        return "-"
    return str(value)


class _Params(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def render(event_type: str, data: dict[str, Any], language: str) -> tuple[str, str]:
    """Render the title and message of a notification in a language (English as fallback)."""
    event = EVENTS[event_type]
    lang = language if language in LANGUAGES else "en"
    params = _Params({key: _format_value(value) for key, value in data.items()})
    return event.titles[lang].format_map(params)[:256], event.messages[lang].format_map(params)
