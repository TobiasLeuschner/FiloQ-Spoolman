"""The problems found in a workflow, in the language of the person reading them.

Issues are found and stored in English (spoolman.workflows.definition), which is also what the
logs and the history keep. The API translates them on the way out: each English sentence is a
pattern here, with its variable parts as named groups, and the German one reuses them. A
sentence without a pattern (an error of a newer building block, say) stays English.

The language comes from the request: ``?lang=de`` or the ``Accept-Language`` header, set for
the whole request by :func:`from_request`, a dependency of the workflow router.
"""

from __future__ import annotations

import re
from contextvars import ContextVar
from typing import Any, Final

from fastapi import Request

from spoolman.workflows import catalog

_LANG: ContextVar[str] = ContextVar("workflow_lang", default="en")

# English pattern -> German. ``{name}`` is any text; the same names appear in the German one.
_PAIRS: Final[tuple[tuple[str, str], ...]] = (
    ("Choose a field.", "Bitte ein Feld wählen."),
    (
        "The field {field} of {entity}s no longer exists. Choose another field.",
        "Das Feld {field} gibt es nicht mehr. Bitte ein anderes Feld wählen.",
    ),
    ("The field {field} of {entity}s no longer exists.", "Das Feld {field} gibt es nicht mehr."),
    ("Unknown field {field}.", "Unbekanntes Feld {field}."),
    ("The field {field} cannot be changed.", "Das Feld {field} kann nicht geändert werden."),
    ("The field {field} is not of a suitable type.", "Das Feld {field} hat keinen passenden Typ."),
    ("Unknown variable {name}.", "Unbekannte Variable {name}."),
    (
        "{path} refers to a step that has not run at this point.",
        "{path} verweist auf einen Schritt, der an dieser Stelle noch nicht gelaufen ist.",
    ),
    ("Enter a value or a formula.", "Bitte einen Wert oder eine Formel eingeben."),
    ("Conditions are nested too deeply.", "Die Bedingungen sind zu tief verschachtelt."),
    ("Unknown operator {op}.", "Unbekannter Operator {op}."),
    ("Choose a value to check.", "Bitte wählen, was geprüft werden soll."),
    ("Enter a value to compare with.", "Bitte einen Vergleichswert eingeben."),
    ("Add a trigger: what should start this workflow?", "Füge einen Auslöser hinzu: Was soll diesen Workflow starten?"),
    ("At most {n} triggers.", "Höchstens {n} Auslöser."),
    ("Unknown trigger {type}.", "Unbekannter Auslöser {type}."),
    ("{label} is required.", "{label} fehlt."),
    ("Unknown tag action.", "Unbekannte Tag-Aktion."),
    ("Choose below or above.", "Bitte „unter“ oder „über“ wählen."),
    ("This webhook does not exist (any more).", "Diesen Webhook gibt es nicht (mehr)."),
    ("Unknown repetition.", "Unbekannte Wiederholung."),
    ("Enter a time as HH:MM.", "Bitte eine Uhrzeit als HH:MM eingeben."),
    ("Choose at least one weekday.", "Bitte mindestens einen Wochentag wählen."),
    (
        "Enter a day from 1 to 31, or 0 for the last day.",
        "Bitte einen Tag von 1 bis 31 eingeben, oder 0 für den letzten Tag.",
    ),
    ("Enter a date.", "Bitte ein Datum eingeben."),
    ("Choose spools or filaments.", "Bitte Spulen oder Filamente wählen."),
    ("Enter an amount and a unit.", "Bitte eine Anzahl und eine Einheit eingeben."),
    ("Unknown unit.", "Unbekannte Einheit."),
    ("The amount must not be negative.", "Die Anzahl darf nicht negativ sein."),
    ("At least {n} minutes.", "Mindestens {n} Minuten."),
    ("Steps can be nested at most {n} levels deep.", "Schritte lassen sich höchstens {n} Ebenen tief verschachteln."),
    ("Unknown action {type}.", "Unbekannter Schritt {type}."),
    ("Unknown overwrite mode.", "Unbekannte Überschreib-Regel."),
    ("A chosen notification channel no longer exists.", "Einen gewählten Benachrichtigungskanal gibt es nicht mehr."),
    ("Use letters, digits and _ for the name.", "Für den Namen Buchstaben, Ziffern und _ verwenden."),
    (
        "“Wait” can only be used at the top level of a workflow.",
        "„Warten“ geht nur auf der obersten Ebene eines Workflows.",
    ),
    ("A workflow cannot run itself.", "Ein Workflow kann sich nicht selbst ausführen."),
    ("This workflow does not exist (any more).", "Diesen Workflow gibt es nicht (mehr)."),
    ("Choose what to set the field to.", "Bitte wählen, worauf das Feld gesetzt werden soll."),
    (
        "A date can only be written to a date or text field.",
        "Ein Datum lässt sich nur in ein Datums- oder Textfeld schreiben.",
    ),
    ("Choose the field to copy from.", "Bitte das Feld wählen, aus dem kopiert wird."),
    ("An offset only applies to dates.", "Eine Verschiebung gibt es nur bei Daten."),
    ("Unknown method.", "Unbekannte Methode."),
    ("The URL must start with https:// or http://.", "Die URL muss mit https:// oder http:// beginnen."),
    (
        "Do not put credentials into the URL; use saved credentials.",
        "Keine Zugangsdaten in die URL schreiben, sondern gespeicherte Zugangsdaten verwenden.",
    ),
    ("The request is not encrypted (http).", "Die Anfrage ist nicht verschlüsselt (http)."),
    ("Each entry needs a name and a value.", "Jeder Eintrag braucht einen Namen und einen Wert."),
    ("The body is not valid JSON: {error}", "Der Inhalt ist kein gültiges JSON: {error}"),
    ("The timeout must be 1 to 60 seconds.", "Das Zeitlimit muss 1 bis 60 Sekunden betragen."),
    ("At most 5 retries.", "Höchstens 5 Wiederholungen."),
    (
        "Use codes like 200 or ranges like 2xx, separated by commas.",
        "Codes wie 200 oder Bereiche wie 2xx verwenden, mit Kommas getrennt.",
    ),
    ("These credentials no longer exist.", "Diese Zugangsdaten gibt es nicht mehr."),
    (
        "These credentials may only be sent to {hosts}, not to {host}.",
        "Diese Zugangsdaten dürfen nur an {hosts} gesendet werden, nicht an {host}.",
    ),
    ("At most {n} steps.", "Höchstens {n} Schritte."),
    ("Add an action: what should happen?", "Füge einen Schritt hinzu: Was soll passieren?"),
    ("Enter a number of seconds.", "Bitte eine Anzahl Sekunden eingeben."),
    ("At most one hour.", "Höchstens eine Stunde."),
    ("Fix the errors before switching the workflow on.", "Behebe die Fehler, bevor du den Workflow einschaltest."),
    # Formulas.
    ("The expression is too long.", "Die Formel ist zu lang."),
    ("Unexpected character {char} at position {pos}.", "Unerwartetes Zeichen {char} an Stelle {pos}."),
    ("Expected {want} at position {pos}, found {found}.", "{want} erwartet an Stelle {pos}, gefunden: {found}."),
    ("Unexpected {found} at position {pos}.", "Unerwartet: {found} an Stelle {pos}."),
    ("The expression is nested too deeply.", "Die Formel ist zu tief verschachtelt."),
    ("Expected a name after '.' at position {pos}.", "Nach „.“ an Stelle {pos} fehlt ein Name."),
    ("Unknown function {name}().", "Unbekannte Funktion {name}()."),
    ("{fn}: wrong number of arguments.", "{fn}: falsche Anzahl an Argumenten."),
    ("Division by zero.", "Division durch null."),
    ("The text is too long.", "Der Text ist zu lang."),
    ("The list is too long.", "Die Liste ist zu lang."),
)


def _compile(pattern: str) -> re.Pattern[str]:
    parts = re.split(r"\{(\w+)\}", pattern)
    regex = "".join(f"(?P<{p}>.+?)" if i % 2 else re.escape(p) for i, p in enumerate(parts))
    return re.compile(f"^{regex}$", re.DOTALL)


_COMPILED: Final = tuple((_compile(en), de) for en, de in _PAIRS)


def _labels() -> dict[str, str]:
    """German labels of all settings, by their English ones, for "<label> is required."."""
    found: dict[str, str] = {}
    for block in (*catalog.TRIGGERS.values(), *catalog.ACTIONS.values()):
        for spec in block.config:
            if isinstance(spec.label, dict) and spec.label.get("de"):
                found.setdefault(spec.label["en"], spec.label["de"])
    return found


_LABELS: Final = _labels()


def language(value: str | None) -> str:
    """Pick de or en for a ``lang`` value or an ``Accept-Language`` header."""
    return "de" if value and value.strip().lower().startswith("de") else "en"


async def from_request(request: Request) -> None:
    """Router dependency: remember the language the caller wants for this request."""
    _LANG.set(language(request.query_params.get("lang") or request.headers.get("accept-language")))


def text(message: str, lang: str | None = None) -> str:
    """Translate one message, if it is known."""
    lang = lang or _LANG.get()
    if lang == "en" or not message:
        return message
    for regex, de in _COMPILED:
        match = regex.match(message)
        if match is None:
            continue
        values = match.groupdict()
        if "label" in values:
            values["label"] = _LABELS.get(values["label"], values["label"])
        return de.format(**values)
    return message


def localize(issues: list[dict[str, Any]], lang: str | None = None) -> list[dict[str, Any]]:
    """Return issues as the API sends them, with their messages translated."""
    return [{**issue, "message": text(str(issue.get("message", "")), lang)} for issue in issues]
