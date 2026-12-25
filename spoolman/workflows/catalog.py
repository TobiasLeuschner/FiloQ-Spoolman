"""What workflows can be built from: triggers, condition operators, actions, fields and functions.

This is the registry both editors (the web client and the FiloQ app) draw themselves from:
``GET /workflow/catalog`` returns it with the texts in the requested language and the extra
fields of this server merged in. A new building block needs an entry here and its
implementation (spoolman.workflows.triggers or .actions); an editor that knows the config field
kinds below shows it without an update.

Config field kinds an editor has to know:

``text``, ``textarea``, ``template`` (text with ``{{variables}}``), ``template_multiline``,
``expression`` (a formula), ``number``, ``integer``, ``boolean``, ``select`` (``options``),
``multiselect``, ``field`` (a field of an entity, see ``filter``), ``value`` (what to write into
a field: now, today, a fixed value, another field, a formula, with an optional offset),
``duration`` (``{"amount": 3, "unit": "days"}``), ``condition`` (a condition tree), ``steps``
(nested actions), ``credential``, ``webhook``, ``channels``, ``workflow``, ``kv_list`` (list of
``{"key", "value"}`` templates), ``json_template``, ``variable_name``, ``time`` (``HH:MM``),
``weekdays`` (list of 0 = Monday .. 6), ``date`` (``YYYY-MM-DD``), ``http_response`` (sample
response for the simulation).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

LANGUAGES: Final = ("en", "de")

# Types of values, shared by fields, variables and operators.
TEXT: Final = "text"
NUMBER: Final = "number"
INTEGER: Final = "integer"
BOOLEAN: Final = "boolean"
DATETIME: Final = "datetime"
CHOICE: Final = "choice"
LIST: Final = "list"
OBJECT: Final = "object"
RANGE: Final = "range"
ANY: Final = "any"

T = dict[str, str]


def _t(en: str, de: str) -> T:
    return {"en": en, "de": de}


def tr(text: T | str | None, lang: str) -> str | None:
    """Pick a translation, English as fallback."""
    if text is None or isinstance(text, str):
        return text
    return text.get(lang) or text.get("en")


@dataclass(frozen=True)
class ConfigField:
    """One setting of a building block, drawn by the editor according to its kind."""

    key: str
    kind: str
    label: T
    required: bool = False
    default: Any = None
    options: tuple[tuple[str, T], ...] = ()
    help: T | None = None
    filter: dict[str, Any] | None = None
    """For ``field``: which fields to offer, e.g. ``{"entity": "spool", "writable": true}``."""
    advanced: bool = False
    show_if: dict[str, Any] | None = None
    """Show only when another setting has one of these values: ``{"mode": ["fixed"]}``."""

    def out(self, lang: str) -> dict[str, Any]:
        """Serialise for the API."""
        return {
            "key": self.key,
            "kind": self.kind,
            "label": tr(self.label, lang),
            "required": self.required,
            "default": self.default,
            "options": [{"value": v, "label": tr(label, lang)} for v, label in self.options],
            "help": tr(self.help, lang),
            "filter": self.filter,
            "advanced": self.advanced,
            "show_if": self.show_if,
        }


@dataclass(frozen=True)
class Block:
    """A trigger or an action, with what the editor shows about it."""

    type: str
    category: str
    label: T
    description: T
    icon: str
    config: tuple[ConfigField, ...] = ()
    entity: str | None = None
    """The entity the run is about (spool, filament, vendor), if any: decides the variables."""
    outputs: tuple[tuple[str, str, T], ...] = ()
    """For actions: values later steps can use as ``steps.<id>.<key>``: key, type, label."""
    requires: tuple[str, ...] = ()
    """Server features or permissions this needs, for the editor's explanation."""
    device: bool = False
    """Triggers that only a device can report (a tag written by the app)."""
    container: bool = False
    """Actions with nested steps (if, for each, repeat)."""
    presets: tuple[tuple[str, T, T, dict[str, Any]], ...] = ()
    """Variants offered as their own entries in the picker: id, label, description, config."""

    def out(self, lang: str) -> dict[str, Any]:
        """Serialise for the API."""
        return {
            "type": self.type,
            "category": self.category,
            "label": tr(self.label, lang),
            "description": tr(self.description, lang),
            "icon": self.icon,
            "entity": self.entity,
            "config": [c.out(lang) for c in self.config],
            "outputs": [{"key": k, "type": t, "label": tr(label, lang)} for k, t, label in self.outputs],
            "requires": list(self.requires),
            "device": self.device,
            "container": self.container,
            "presets": [
                {"id": pid, "label": tr(label, lang), "description": tr(desc, lang), "config": cfg}
                for pid, label, desc, cfg in self.presets
            ],
        }


# Common pieces.

UNITS: Final = (
    ("minutes", _t("Minutes", "Minuten")),
    ("hours", _t("Hours", "Stunden")),
    ("days", _t("Days", "Tage")),
    ("weeks", _t("Weeks", "Wochen")),
    ("months", _t("Months", "Monate")),
    ("years", _t("Years", "Jahre")),
)

_DELAY = ConfigField(
    "delay",
    "duration",
    _t("Run later", "Später ausführen"),
    help=_t(
        "Wait this long after the event before running, e.g. 30 days after a tag was added.",
        "So lange nach dem Ereignis warten, z. B. 30 Tage nach dem Hinzufügen eines Tags.",
    ),
    advanced=True,
)
_SOURCES = ConfigField(
    "sources",
    "multiselect",
    _t("Only changes from", "Nur Änderungen von"),
    options=(
        ("web", _t("Web interface", "Weboberfläche")),
        ("filoq-app", _t("FiloQ app", "FiloQ-App")),
        ("moonraker", _t("Moonraker", "Moonraker")),
        ("octoprint", _t("OctoPrint", "OctoPrint")),
        ("home-assistant", _t("Home Assistant", "Home Assistant")),
        ("scale", _t("Scale", "Waage")),
        ("api", _t("Other API clients", "Andere API-Clients")),
        ("stocktake", _t("Stocktake", "Inventur")),
        ("import", _t("Import", "Import")),
        ("bulk", _t("Bulk edit", "Massenbearbeitung")),
        ("workflow", _t("Workflows", "Workflows")),
    ),
    help=_t("Empty: every source.", "Leer: alle Quellen."),
    advanced=True,
)
_EVENT_COMMON = (_SOURCES, _DELAY)

_CHANGE_KIND = ConfigField(
    "change",
    "select",
    _t("Change", "Änderung"),
    default="any",
    options=(
        ("any", _t("Any change", "Jede Änderung")),
        ("set", _t("Set or changed to a value", "Auf einen Wert gesetzt oder geändert")),
        ("first_set", _t("Set for the first time", "Erstmals gesetzt")),
        ("cleared", _t("Cleared", "Geleert")),
        ("to_value", _t("Changed to a specific value", "Auf einen bestimmten Wert geändert")),
        ("from_to", _t("Changed from one value to another", "Von einem Wert auf einen anderen geändert")),
    ),
)
_FROM = ConfigField("from", "template", _t("From", "Von"), show_if={"change": ["from_to"]})
_TO = ConfigField("to", "template", _t("To", "Auf"), show_if={"change": ["to_value", "from_to"]})


def _field_trigger(entity: str, label: T, description: T, icon: str, presets: tuple = ()) -> Block:
    return Block(
        f"{entity}.field_changed",
        entity,
        label,
        description,
        icon,
        entity=entity,
        config=(
            ConfigField("field", "field", _t("Field", "Feld"), required=True, filter={"entity": entity}),
            _CHANGE_KIND,
            _FROM,
            _TO,
            *_EVENT_COMMON,
        ),
        presets=presets,
    )


TRIGGERS: Final[dict[str, Block]] = {
    b.type: b
    for b in (
        # Spools.
        Block(
            "spool.created",
            "spool",
            _t("Spool created", "Spule erstellt"),
            _t("A spool was added, by hand, by scanning a tag or by an import.", "Eine Spule wurde angelegt."),
            "plus-circle",
            entity="spool",
            config=_EVENT_COMMON,
        ),
        Block(
            "spool.updated",
            "spool",
            _t("Spool edited", "Spule bearbeitet"),
            _t(
                "Any change to a spool. Runs once per save, however many fields changed.",
                "Jede Änderung an einer Spule, einmal pro Speichern.",
            ),
            "pencil",
            entity="spool",
            config=(
                ConfigField(
                    "include_weight",
                    "boolean",
                    _t("Also on weight changes", "Auch bei Gewichtsänderungen"),
                    default=False,
                    help=_t(
                        "Printers report consumption every few seconds.",
                        "Drucker melden den Verbrauch alle paar Sekunden.",
                    ),
                ),
                *_EVENT_COMMON,
            ),
        ),
        Block(
            "spool.deleted",
            "spool",
            _t("Spool deleted", "Spule gelöscht"),
            _t("A spool was deleted. Only its last known values are available.", "Eine Spule wurde gelöscht."),
            "trash",
            entity="spool",
            config=_EVENT_COMMON,
        ),
        Block(
            "spool.archived",
            "spool",
            _t("Spool archived", "Spule archiviert"),
            _t("A spool was archived, by hand or automatically.", "Eine Spule wurde archiviert."),
            "archive",
            entity="spool",
            config=_EVENT_COMMON,
        ),
        Block(
            "spool.unarchived",
            "spool",
            _t("Spool restored", "Spule wiederhergestellt"),
            _t("An archived spool was taken out of the archive.", "Eine archivierte Spule wurde wiederhergestellt."),
            "archive-restore",
            entity="spool",
            config=_EVENT_COMMON,
        ),
        Block(
            "spool.first_used",
            "spool",
            _t("Spool used for the first time", "Spule erstmals verwendet"),
            _t("“First used” was set on a spool that had none.", "„Erste Verwendung“ wurde erstmals gesetzt."),
            "play",
            entity="spool",
            config=_EVENT_COMMON,
        ),
        Block(
            "spool.used_up",
            "spool",
            _t("Spool used up", "Spule vollständig verbraucht"),
            _t("The remaining weight reached 0 g, or the rest was written off.", "Das Restgewicht hat 0 g erreicht."),
            "battery",
            entity="spool",
            config=_EVENT_COMMON,
        ),
        Block(
            "spool.weight_changed",
            "spool",
            _t("Remaining weight changed", "Restgewicht geändert"),
            _t("Consumption, a weighing, a correction or a refill.", "Verbrauch, Wiegen, Korrektur oder Nachfüllen."),
            "scale",
            entity="spool",
            config=_EVENT_COMMON,
        ),
        Block(
            "spool.consumed",
            "spool",
            _t("Filament consumed", "Verbrauch erfasst"),
            _t("A printer or a person booked consumption.", "Ein Drucker oder eine Person hat Verbrauch gebucht."),
            "printer",
            entity="spool",
            config=_EVENT_COMMON,
        ),
        Block(
            "spool.threshold",
            "spool",
            _t("Threshold crossed", "Grenzwert über- oder unterschritten"),
            _t(
                "Fires once when a value goes past a threshold: 120 g → 90 g crosses 100 g, 90 g → 80 g does not.",
                "Löst einmal aus, wenn ein Wert eine Grenze passiert: 120 g → 90 g unterschreitet 100 g, 90 g → "
                "80 g nicht erneut.",
            ),
            "gauge",
            entity="spool",
            config=(
                ConfigField(
                    "quantity",
                    "field",
                    _t("Value", "Wert"),
                    required=True,
                    default="remaining_weight",
                    filter={"entity": "spool", "types": [NUMBER, INTEGER], "computed": True},
                ),
                ConfigField(
                    "direction",
                    "select",
                    _t("Direction", "Richtung"),
                    default="below",
                    options=(
                        ("below", _t("Falls below", "Unterschreitet")),
                        ("above", _t("Rises above", "Überschreitet")),
                    ),
                ),
                ConfigField(
                    "threshold",
                    "expression",
                    _t("Threshold", "Grenzwert"),
                    required=True,
                    default="100",
                    help=_t(
                        "A number or a formula, e.g. filament.extra.filoq_min_stock.",
                        "Eine Zahl oder Formel, z. B. filament.extra.filoq_min_stock.",
                    ),
                ),
                *_EVENT_COMMON,
            ),
        ),
        Block(
            "spool.location_changed",
            "spool",
            _t("Location changed", "Lagerort geändert"),
            _t("A spool was moved.", "Eine Spule wurde umgelagert."),
            "map-pin",
            entity="spool",
            config=(
                ConfigField("from", "template", _t("Only from", "Nur von"), advanced=True),
                ConfigField("to", "template", _t("Only to", "Nur nach"), advanced=True),
                *_EVENT_COMMON,
            ),
        ),
        Block(
            "spool.note_changed",
            "spool",
            _t("Note changed", "Notiz geändert"),
            _t("The comment of a spool changed.", "Die Notiz einer Spule wurde geändert."),
            "sticky-note",
            entity="spool",
            config=_EVENT_COMMON,
        ),
        Block(
            "spool.dried",
            "spool",
            _t("Spool dried", "Spule getrocknet"),
            _t("A drying was recorded (FiloQ's “Last dried”).", "Eine Trocknung wurde erfasst."),
            "flame",
            entity="spool",
            config=_EVENT_COMMON,
        ),
        _field_trigger(
            "spool",
            _t("Field changed", "Feld geändert"),
            _t(
                "A specific field, also one of your own, changed.",
                "Ein bestimmtes Feld, auch ein eigenes, wurde geändert.",
            ),
            "list-checks",
        ),
        # NFC.
        Block(
            "spool.tag_added",
            "nfc",
            _t("NFC tag added to a spool", "NFC-Tag einer Spule hinzugefügt"),
            _t(
                "A tag was linked to a spool, also when a spool is created from a tag. Scanning does not link "
                "anything.",
                "Ein Tag wurde einer Spule zugeordnet, auch beim Anlegen aus einem Tag. Scannen ordnet nichts zu.",
            ),
            "nfc",
            entity="spool",
            config=(
                ConfigField(
                    "first_only",
                    "boolean",
                    _t("Only the spool's first tag", "Nur den ersten Tag der Spule"),
                    default=False,
                ),
                *_EVENT_COMMON,
            ),
        ),
        Block(
            "spool.tag_removed",
            "nfc",
            _t("NFC tag removed from a spool", "NFC-Tag von einer Spule entfernt"),
            _t("A tag was unlinked from a spool.", "Ein Tag wurde von einer Spule entfernt."),
            "nfc-off",
            entity="spool",
            config=_EVENT_COMMON,
        ),
        Block(
            "spool.tag_replaced",
            "nfc",
            _t("NFC tag replaced", "NFC-Tag ersetzt"),
            _t(
                "A spool got a new tag within five minutes of losing another one.",
                "Eine Spule hat innerhalb von fünf Minuten nach dem Entfernen eines Tags einen neuen bekommen.",
            ),
            "replace",
            entity="spool",
            config=_EVENT_COMMON,
        ),
        Block(
            "spool.tag_moved",
            "nfc",
            _t("NFC tag moved to another spool", "NFC-Tag einer anderen Spule zugeordnet"),
            _t(
                "A tag that belonged to another spool within the last five minutes was linked to this one.",
                "Ein Tag, der in den letzten fünf Minuten zu einer anderen Spule gehörte, wurde dieser zugeordnet.",
            ),
            "arrow-right-left",
            entity="spool",
            config=_EVENT_COMMON,
        ),
        Block(
            "spool.tag_changed",
            "nfc",
            _t("NFC assignment changed", "NFC-Zuordnung geändert"),
            _t("Any tag added to or removed from a spool.", "Ein Tag wurde hinzugefügt oder entfernt."),
            "nfc",
            entity="spool",
            config=_EVENT_COMMON,
        ),
        Block(
            "tag.scanned",
            "nfc",
            _t("NFC tag scanned", "NFC-Tag gescannt"),
            _t(
                "A reader or the FiloQ app reported a scan of a known tag. Repeats within a few seconds count once.",
                "Ein Lesegerät oder die FiloQ-App hat einen bekannten Tag gescannt. Wiederholungen binnen "
                "Sekunden zählen einmal.",
            ),
            "scan",
            entity="spool",
            config=(
                ConfigField(
                    "readers",
                    "text",
                    _t("Only readers (comma-separated ids)", "Nur Lesegeräte (IDs, kommagetrennt)"),
                    advanced=True,
                ),
                _DELAY,
            ),
        ),
        Block(
            "tag.unknown",
            "nfc",
            _t("Unknown NFC tag scanned", "Unbekannter NFC-Tag erkannt"),
            _t(
                "A scanned tag belongs to no spool and no filament.",
                "Ein gescannter Tag gehört zu keiner Spule und keinem Filament.",
            ),
            "scan-search",
            config=(_DELAY,),
        ),
        Block(
            "tag.written",
            "nfc",
            _t("NFC tag written", "NFC-Tag erfolgreich beschrieben"),
            _t("The FiloQ app wrote a tag for a spool.", "Die FiloQ-App hat einen Tag für eine Spule beschrieben."),
            "pen-line",
            entity="spool",
            device=True,
            config=(_DELAY,),
        ),
        # Filaments.
        Block(
            "filament.created",
            "filament",
            _t("Filament created", "Filament erstellt"),
            _t("A filament was added.", "Ein Filament wurde angelegt."),
            "plus-circle",
            entity="filament",
            config=_EVENT_COMMON,
        ),
        Block(
            "filament.updated",
            "filament",
            _t("Filament edited", "Filament bearbeitet"),
            _t("Any change to a filament. It may be shared by many spools.", "Jede Änderung an einem Filament."),
            "pencil",
            entity="filament",
            config=_EVENT_COMMON,
        ),
        Block(
            "filament.deleted",
            "filament",
            _t("Filament deleted", "Filament gelöscht"),
            _t("A filament was deleted.", "Ein Filament wurde gelöscht."),
            "trash",
            entity="filament",
            config=_EVENT_COMMON,
        ),
        _field_trigger(
            "filament",
            _t("Filament field changed", "Filamentfeld geändert"),
            _t(
                "Material, vendor, colour, price or one of your own fields.",
                "Material, Hersteller, Farbe, Preis oder ein eigenes Feld.",
            ),
            "list-checks",
            presets=(
                ("material", _t("Material changed", "Material geändert"), _t("", ""), {"field": "material"}),
                ("vendor", _t("Vendor changed", "Hersteller geändert"), _t("", ""), {"field": "vendor_id"}),
                ("color", _t("Colour changed", "Farbe geändert"), _t("", ""), {"field": "color_hex"}),
                ("price", _t("Price changed", "Preis geändert"), _t("", ""), {"field": "price"}),
            ),
        ),
        # Vendors.
        Block(
            "vendor.created",
            "vendor",
            _t("Vendor created", "Hersteller erstellt"),
            _t("A vendor was added.", "Ein Hersteller wurde angelegt."),
            "plus-circle",
            entity="vendor",
            config=_EVENT_COMMON,
        ),
        Block(
            "vendor.updated",
            "vendor",
            _t("Vendor edited", "Hersteller bearbeitet"),
            _t("Any change to a vendor.", "Jede Änderung an einem Hersteller."),
            "pencil",
            entity="vendor",
            config=_EVENT_COMMON,
        ),
        Block(
            "vendor.deleted",
            "vendor",
            _t("Vendor deleted", "Hersteller gelöscht"),
            _t("A vendor was deleted.", "Ein Hersteller wurde gelöscht."),
            "trash",
            entity="vendor",
            config=_EVENT_COMMON,
        ),
        _field_trigger(
            "vendor",
            _t("Vendor field changed", "Herstellerfeld geändert"),
            _t("A field of a vendor, also one of your own, changed.", "Ein Feld eines Herstellers wurde geändert."),
            "list-checks",
        ),
        # Time.
        Block(
            "schedule.time",
            "time",
            _t("At a time", "Zeitplan"),
            _t(
                "At a time of day, on weekdays, monthly, once, or every few minutes or hours. Missed runs are "
                "made up once after a restart.",
                "Zu einer Uhrzeit, an Wochentagen, monatlich, einmalig oder in einem Intervall. Verpasste Termine "
                "werden nach einem Neustart einmal nachgeholt.",
            ),
            "clock",
            config=(
                ConfigField(
                    "repeat",
                    "select",
                    _t("Repeat", "Wiederholung"),
                    default="daily",
                    options=(
                        ("daily", _t("Daily", "Täglich")),
                        ("weekly", _t("On weekdays", "An Wochentagen")),
                        ("monthly", _t("Monthly", "Monatlich")),
                        ("once", _t("Once, on a date", "Einmalig an einem Datum")),
                        ("interval", _t("Every …", "Alle …")),
                    ),
                ),
                ConfigField(
                    "time",
                    "time",
                    _t("Time", "Uhrzeit"),
                    default="08:00",
                    show_if={"repeat": ["daily", "weekly", "monthly", "once"]},
                ),
                ConfigField(
                    "weekdays", "weekdays", _t("Weekdays", "Wochentage"), default=[0], show_if={"repeat": ["weekly"]}
                ),
                ConfigField(
                    "day_of_month",
                    "integer",
                    _t("Day of the month (0 = last)", "Tag im Monat (0 = letzter)"),
                    default=1,
                    show_if={"repeat": ["monthly"]},
                ),
                ConfigField("date", "date", _t("Date", "Datum"), show_if={"repeat": ["once"]}),
                ConfigField(
                    "interval",
                    "duration",
                    _t("Interval", "Intervall"),
                    default={"amount": 6, "unit": "hours"},
                    show_if={"repeat": ["interval"]},
                ),
                ConfigField(
                    "for_each",
                    "select",
                    _t("Run", "Ausführen"),
                    default="once",
                    options=(
                        ("once", _t("Once", "Einmal")),
                        ("spool", _t("For each matching spool", "Für jede passende Spule")),
                        ("filament", _t("For each matching filament", "Für jedes passende Filament")),
                    ),
                    advanced=True,
                ),
                ConfigField(
                    "filter",
                    "condition",
                    _t("Which records", "Welche Datensätze"),
                    show_if={"for_each": ["spool", "filament"]},
                    advanced=True,
                ),
                ConfigField(
                    "include_archived",
                    "boolean",
                    _t("Include archived spools", "Archivierte Spulen einbeziehen"),
                    default=False,
                    advanced=True,
                ),
            ),
        ),
        Block(
            "schedule.date_field",
            "time",
            _t("Relative to a date field", "Relativ zu einem Datumsfeld"),
            _t(
                "For each spool: a time before or after one of its dates, e.g. 30 days after “Opened at”. Fires "
                "once per date; changing the date arms it again.",
                "Für jede Spule: eine Zeit vor oder nach einem ihrer Datumswerte, z. B. 30 Tage nach „Geöffnet "
                "am“. Einmal pro Datum; ein geändertes Datum aktiviert es erneut.",
            ),
            "calendar-clock",
            entity="spool",
            config=(
                ConfigField(
                    "entity",
                    "select",
                    _t("Records", "Datensätze"),
                    default="spool",
                    options=(("spool", _t("Spools", "Spulen")), ("filament", _t("Filaments", "Filamente"))),
                ),
                ConfigField(
                    "field",
                    "field",
                    _t("Date field", "Datumsfeld"),
                    required=True,
                    filter={"entity_from": "entity", "types": [DATETIME]},
                ),
                ConfigField(
                    "when",
                    "select",
                    _t("When", "Wann"),
                    default="after",
                    options=(
                        ("after", _t("After the date", "Nach dem Datum")),
                        ("before", _t("Before the date", "Vor dem Datum")),
                        ("on", _t("When the date is reached", "Bei Erreichen des Datums")),
                    ),
                ),
                ConfigField(
                    "offset",
                    "duration",
                    _t("Time", "Zeitraum"),
                    default={"amount": 30, "unit": "days"},
                    show_if={"when": ["after", "before"]},
                ),
                ConfigField(
                    "filter", "condition", _t("Only records where", "Nur Datensätze, bei denen"), advanced=True
                ),
                ConfigField(
                    "include_archived",
                    "boolean",
                    _t("Include archived spools", "Archivierte Spulen einbeziehen"),
                    default=False,
                    advanced=True,
                ),
                ConfigField(
                    "repeat_every",
                    "duration",
                    _t("Repeat every", "Wiederholen alle"),
                    help=_t("Empty: once per date.", "Leer: einmal pro Datum."),
                    advanced=True,
                ),
            ),
        ),
        # External.
        Block(
            "webhook.received",
            "webhook",
            _t("Webhook received", "Webhook empfangen"),
            _t(
                "Another system called one of this server's webhook URLs.",
                "Ein anderes System hat eine Webhook-URL dieses Servers aufgerufen.",
            ),
            "webhook",
            config=(
                ConfigField("webhook_id", "webhook", _t("Webhook", "Webhook"), required=True),
                ConfigField(
                    "spool_id",
                    "expression",
                    _t("Spool from the payload", "Spule aus den Daten"),
                    help=_t("Optional, e.g. webhook.body.spool_id.", "Optional, z. B. webhook.body.spool_id."),
                ),
            ),
            requires=("admin",),
        ),
        Block(
            "manual",
            "workflow",
            _t("Run by hand or by the API", "Manuell oder per API starten"),
            _t(
                "Started from the workflow list, a spool's or filament's menu, or POST /workflow/{id}/run.",
                "Gestartet aus der Workflow-Liste, dem Menü einer Spule oder eines Filaments oder per POST "
                "/workflow/{id}/run.",
            ),
            "hand",
            config=(
                ConfigField(
                    "entity",
                    "select",
                    _t("Runs on", "Wird ausgeführt für"),
                    default="none",
                    options=(
                        ("none", _t("Nothing in particular", "Nichts Bestimmtes")),
                        ("spool", _t("A spool", "Eine Spule")),
                        ("filament", _t("A filament", "Ein Filament")),
                        ("vendor", _t("A vendor", "Einen Hersteller")),
                    ),
                ),
            ),
        ),
        Block(
            "workflow.called",
            "workflow",
            _t("Called by another workflow", "Von einem anderen Workflow aufgerufen"),
            _t(
                "Runs when another workflow's “Run workflow” step calls it.",
                "Läuft, wenn ein anderer Workflow ihn aufruft.",
            ),
            "workflow",
        ),
    )
}

# Event-driven trigger types: those the dispatcher matches against captured events.
SCHEDULE_TRIGGERS: Final = ("schedule.time", "schedule.date_field")
DIRECT_TRIGGERS: Final = ("manual", "workflow.called")


# Condition operators by value type. "any" ones are offered for every type.

OPERATORS: Final[dict[str, tuple[T, tuple[str, ...], str]]] = {
    # operator: (label, types, operand count: "none", "one", "two", "list", "days")
    "eq": (_t("is", "ist gleich"), (ANY,), "one"),
    "ne": (_t("is not", "ist ungleich"), (ANY,), "one"),
    "empty": (_t("is empty", "ist leer"), (ANY,), "none"),
    "not_empty": (_t("is not empty", "ist nicht leer"), (ANY,), "none"),
    "exists": (_t("exists", "ist vorhanden"), (ANY,), "none"),
    "not_exists": (_t("does not exist", "ist nicht vorhanden"), (ANY,), "none"),
    "changed": (_t("has changed", "hat sich geändert"), (ANY,), "none"),
    "unchanged": (_t("has not changed", "hat sich nicht geändert"), (ANY,), "none"),
    "first_set": (_t("was set for the first time", "wurde erstmals gesetzt"), (ANY,), "none"),
    "cleared": (_t("was cleared", "wurde geleert"), (ANY,), "none"),
    "gt": (_t("is greater than", "ist größer als"), (NUMBER, INTEGER), "one"),
    "lt": (_t("is less than", "ist kleiner als"), (NUMBER, INTEGER), "one"),
    "ge": (_t("is at least", "ist größer oder gleich"), (NUMBER, INTEGER), "one"),
    "le": (_t("is at most", "ist kleiner oder gleich"), (NUMBER, INTEGER), "one"),
    "between": (_t("is between", "liegt zwischen"), (NUMBER, INTEGER, DATETIME), "two"),
    "outside": (_t("is outside", "liegt außerhalb"), (NUMBER, INTEGER, DATETIME), "two"),
    "crossed_below": (_t("fell below", "unterschreitet"), (NUMBER, INTEGER), "one"),
    "crossed_above": (_t("rose above", "überschreitet"), (NUMBER, INTEGER), "one"),
    "contains": (_t("contains", "enthält"), (TEXT, CHOICE, LIST), "one"),
    "not_contains": (_t("does not contain", "enthält nicht"), (TEXT, CHOICE, LIST), "one"),
    "starts_with": (_t("starts with", "beginnt mit"), (TEXT,), "one"),
    "ends_with": (_t("ends with", "endet mit"), (TEXT,), "one"),
    "in": (_t("is one of", "entspricht einem von"), (TEXT, CHOICE, NUMBER, INTEGER), "list"),
    "not_in": (_t("is none of", "entspricht keinem von"), (TEXT, CHOICE, NUMBER, INTEGER), "list"),
    "before": (_t("is before", "ist vor"), (DATETIME,), "one"),
    "after": (_t("is after", "ist nach"), (DATETIME,), "one"),
    "today": (_t("is today", "ist heute"), (DATETIME,), "none"),
    "past": (_t("is in the past", "liegt in der Vergangenheit"), (DATETIME,), "none"),
    "future": (_t("is in the future", "liegt in der Zukunft"), (DATETIME,), "none"),
    "older_than": (_t("is older than … days", "ist älter als … Tage"), (DATETIME,), "days"),
    "younger_than": (_t("is less than … days old", "ist jünger als … Tage"), (DATETIME,), "days"),
    "within_next": (_t("is within the next … days", "liegt innerhalb der nächsten … Tage"), (DATETIME,), "days"),
    "is_true": (_t("is true", "ist wahr"), (BOOLEAN,), "none"),
    "is_false": (_t("is false", "ist falsch"), (BOOLEAN,), "none"),
    "expression": (_t("formula is true", "Formel ist wahr"), (ANY,), "none"),
}


# Actions.

_ON_ERROR = ConfigField(
    "on_error",
    "select",
    _t("On error", "Bei einem Fehler"),
    default="stop",
    options=(
        ("stop", _t("Stop the workflow", "Workflow abbrechen")),
        ("continue", _t("Log it and continue", "Protokollieren und fortfahren")),
        ("else", _t("Run the alternative steps", "Alternative Schritte ausführen")),
    ),
    advanced=True,
)

_GUARD = ConfigField(
    "overwrite",
    "select",
    _t("Overwrite", "Überschreiben"),
    default="always",
    options=(
        ("always", _t("Always", "Immer überschreiben")),
        ("if_empty", _t("Only if empty", "Nur setzen, wenn leer")),
        ("if_set", _t("Only if it has a value", "Nur setzen, wenn ein Wert vorhanden ist")),
        ("if_different", _t("Only if different", "Nur setzen, wenn der Wert abweicht")),
    ),
    help=_t(
        "Checked at the moment of writing, so a change made in the meantime is respected.",
        "Wird erst beim Schreiben geprüft, eine zwischenzeitliche Änderung wird also berücksichtigt.",
    ),
)

_VALUE = ConfigField("value", "value", _t("Value", "Wert"), required=True)


def _set_field_action(entity: str, label: T, description: T, presets: tuple = ()) -> Block:
    return Block(
        f"{entity}.set_field",
        "custom_fields" if entity == "spool" else entity,
        label,
        description,
        "pencil-line",
        config=(
            ConfigField(
                "field", "field", _t("Field", "Feld"), required=True, filter={"entity": entity, "writable": True}
            ),
            _VALUE,
            _GUARD,
        ),
        outputs=(
            ("changed", BOOLEAN, _t("Changed", "Geändert")),
            ("old", ANY, _t("Old value", "Alter Wert")),
            ("new", ANY, _t("New value", "Neuer Wert")),
        ),
        presets=presets,
    )


def _tag_action(entity: str, label: T, description: T) -> Block:
    whose = _t("the spool", "der Spule") if entity == "spool" else _t("the filament", "des Filaments")
    return Block(
        f"{entity}.tag",
        "nfc",
        label,
        description,
        "nfc",
        config=(
            ConfigField(
                "mode",
                "select",
                _t("Action", "Aktion"),
                default="add",
                options=(
                    ("add", _t("Link a tag", "Tag verknüpfen")),
                    ("remove", _t("Unlink a tag", "Tag lösen")),
                    ("remove_all", _t("Unlink all tags", "Alle Tags lösen")),
                ),
            ),
            ConfigField(
                "uid",
                "template",
                _t("Tag UID", "Tag-UID"),
                show_if={"mode": ["add", "remove"]},
                help=_t(
                    "E.g. 04A2B3C4D5E6F7, or {{event.uid}} for the tag of an NFC trigger.",
                    "Z. B. 04A2B3C4D5E6F7, oder {{event.uid}} für den Tag eines NFC-Auslösers.",
                ),
            ),
            ConfigField(
                "on_conflict",
                "select",
                _t("If the tag belongs to something else", "Wenn der Tag schon zu etwas anderem gehört"),
                default="fail",
                options=(
                    ("fail", _t("Fail the step", "Schritt fehlschlagen lassen")),
                    ("move", _t(f"Move it to {whose['en']}", f"Zu {whose['de']} verschieben")),
                    ("skip", _t("Leave it where it is", "Dort lassen")),
                ),
                show_if={"mode": ["add"]},
            ),
        ),
        outputs=(
            ("changed", BOOLEAN, _t("Changed", "Geändert")),
            ("tags", LIST, _t("Tags afterwards", "Tags danach")),
        ),
    )


_SWITCH_HELP = _t(
    "The following steps then work on the new record instead of the one the run started with.",
    "Die folgenden Schritte arbeiten dann mit dem neuen Datensatz statt mit dem, mit dem der Lauf begann.",
)


def _delete_action(entity: str, label: T, description: T) -> Block:
    return Block(f"{entity}.delete", entity, label, description, "trash")


ACTIONS: Final[dict[str, Block]] = {
    b.type: b
    for b in (
        # Spools.
        _set_field_action(
            "spool",
            _t("Set field", "Feld setzen"),
            _t(
                "Set, copy or clear a field of the spool, also one of your own.",
                "Ein Feld der Spule setzen, kopieren oder leeren, auch ein eigenes.",
            ),
            presets=(
                (
                    "first_used",
                    _t("Set first used", "Erste Verwendung setzen"),
                    _t("Today, only if empty.", "Heute, nur wenn leer."),
                    {"field": "first_used", "value": {"mode": "today"}, "overwrite": "if_empty"},
                ),
                (
                    "last_used",
                    _t("Set last used", "Letzte Verwendung setzen"),
                    _t("Now.", "Jetzt."),
                    {"field": "last_used", "value": {"mode": "now"}, "overwrite": "always"},
                ),
                (
                    "clear",
                    _t("Clear field", "Feldwert leeren"),
                    _t("Remove the value of a field.", "Den Wert eines Felds entfernen."),
                    {"value": {"mode": "clear"}},
                ),
                (
                    "copy",
                    _t("Copy field", "Feldwert kopieren"),
                    _t("Copy the value of another field.", "Den Wert eines anderen Felds übernehmen."),
                    {"value": {"mode": "copy"}},
                ),
            ),
        ),
        Block(
            "spool.set_location",
            "spool",
            _t("Change location", "Lagerort ändern"),
            _t("Move the spool to a location.", "Die Spule an einen Lagerort verschieben."),
            "map-pin",
            config=(ConfigField("location", "template", _t("Location", "Lagerort"), required=True), _GUARD),
            outputs=(
                ("changed", BOOLEAN, _t("Changed", "Geändert")),
                ("old", TEXT, _t("Old location", "Alter Lagerort")),
            ),
        ),
        Block(
            "spool.note",
            "spool",
            _t("Note", "Notiz"),
            _t("Add to, extend or replace the spool's note.", "Die Notiz der Spule ergänzen, erweitern oder ersetzen."),
            "sticky-note",
            config=(
                ConfigField(
                    "mode",
                    "select",
                    _t("How", "Wie"),
                    default="append",
                    options=(
                        ("append", _t("Add a line at the end", "Zeile anhängen")),
                        ("prepend", _t("Add a line at the start", "Zeile voranstellen")),
                        ("replace", _t("Replace the note", "Notiz ersetzen")),
                        ("history", _t("Add a note to the history", "Notiz im Verlauf erfassen")),
                    ),
                ),
                ConfigField("text", "template_multiline", _t("Text", "Text"), required=True),
            ),
        ),
        Block(
            "spool.weight",
            "spool",
            _t("Update weight", "Gewicht aktualisieren"),
            _t(
                "Book consumption, a weighing or a correction through the same logic as everywhere else, so "
                "totals stay consistent.",
                "Verbrauch, Wiegen oder Korrektur über dieselbe Logik wie überall, damit alle Summen stimmen.",
            ),
            "scale",
            config=(
                ConfigField(
                    "mode",
                    "select",
                    _t("What", "Was"),
                    default="use",
                    options=(
                        ("use", _t("Consumption in grams", "Verbrauch in Gramm")),
                        ("measure", _t("Weighed gross weight (with spool)", "Gewogenes Bruttogewicht (mit Spule)")),
                        ("remaining", _t("Set remaining weight", "Restgewicht setzen")),
                    ),
                ),
                ConfigField(
                    "amount",
                    "expression",
                    _t("Grams", "Gramm"),
                    required=True,
                    help=_t(
                        "A number or a formula, e.g. webhook.body.weight.",
                        "Zahl oder Formel, z. B. webhook.body.weight.",
                    ),
                ),
            ),
            outputs=(("remaining_weight", NUMBER, _t("Remaining weight", "Restgewicht")),),
        ),
        Block(
            "spool.archive",
            "spool",
            _t("Archive or restore spool", "Spule archivieren oder wiederherstellen"),
            _t("Move the spool into the archive or out of it.", "Die Spule archivieren oder wiederherstellen."),
            "archive",
            config=(
                ConfigField(
                    "archived",
                    "select",
                    _t("Action", "Aktion"),
                    default="archive",
                    options=(("archive", _t("Archive", "Archivieren")), ("restore", _t("Restore", "Wiederherstellen"))),
                ),
            ),
        ),
        Block(
            "spool.load",
            "spool",
            _t("Find spool", "Spule ermitteln"),
            _t(
                "Make a spool the one the following steps work on, by its id or a tag (e.g. from a webhook).",
                "Eine Spule zur Spule der folgenden Schritte machen, über ihre ID oder einen Tag (z. B. aus einem "
                "Webhook).",
            ),
            "search",
            config=(
                ConfigField(
                    "by",
                    "select",
                    _t("By", "Über"),
                    default="id",
                    options=(("id", _t("Spool id", "Spulen-ID")), ("tag", _t("Tag UID", "Tag-UID"))),
                ),
                ConfigField("value", "expression", _t("Value", "Wert"), required=True),
            ),
            outputs=(("found", BOOLEAN, _t("Found", "Gefunden")), ("id", INTEGER, _t("Spool id", "Spulen-ID"))),
        ),
        Block(
            "spool.find",
            "spool",
            _t("Find spools", "Spulen ermitteln"),
            _t(
                "A list of spools matching conditions, for “For each” or a summary.",
                "Eine Liste passender Spulen, z. B. für „Für jedes“.",
            ),
            "list-filter",
            config=(
                ConfigField("filter", "condition", _t("Conditions", "Bedingungen")),
                ConfigField(
                    "include_archived", "boolean", _t("Include archived", "Archivierte einbeziehen"), default=False
                ),
                ConfigField("limit", "integer", _t("At most", "Höchstens"), default=500, advanced=True),
            ),
            outputs=(("spools", LIST, _t("Spools", "Spulen")), ("count", INTEGER, _t("Count", "Anzahl"))),
        ),
        Block(
            "spool.dry",
            "spool",
            _t("Record drying", "Trocknung erfassen"),
            _t(
                "Note that the spool was dried now, as the drying function of the app does.",
                "Festhalten, dass die Spule jetzt getrocknet wurde, wie die Trocknen-Funktion der App.",
            ),
            "flame",
        ),
        Block(
            "spool.create",
            "spool",
            _t("Create spool", "Spule anlegen"),
            _t(
                "Add a new spool of a filament, e.g. for an unknown NFC tag.",
                "Eine neue Spule eines Filaments anlegen, z. B. für einen unbekannten NFC-Tag.",
            ),
            "plus-circle",
            config=(
                ConfigField(
                    "filament_id",
                    "expression",
                    _t("Filament ID", "Filament-ID"),
                    required=True,
                    default="filament.id",
                    help=_t(
                        "filament.id is the filament of the run's spool.", "filament.id ist das Filament der Spule."
                    ),
                ),
                ConfigField(
                    "remaining_weight",
                    "expression",
                    _t("Remaining weight (g)", "Restgewicht (g)"),
                    help=_t("Empty: a full spool.", "Leer: eine volle Spule."),
                ),
                ConfigField("location", "template", _t("Location", "Lagerort")),
                ConfigField("lot_nr", "template", _t("Lot number", "Chargennummer"), advanced=True),
                ConfigField("comment", "template_multiline", _t("Note", "Notiz"), advanced=True),
                ConfigField(
                    "switch",
                    "boolean",
                    _t("Continue with the new spool", "Mit der neuen Spule weitermachen"),
                    default=True,
                    help=_SWITCH_HELP,
                ),
            ),
            outputs=(("id", INTEGER, _t("ID of the new spool", "ID der neuen Spule")),),
        ),
        Block(
            "spool.duplicate",
            "spool",
            _t("Duplicate spool", "Spule duplizieren"),
            _t(
                "Add full copies of the spool: same filament, location, price and own fields, no tags.",
                "Volle Kopien der Spule anlegen: gleiches Filament, Lagerort, Preis und eigene Felder, ohne Tags.",
            ),
            "copy",
            config=(
                ConfigField("count", "integer", _t("How many", "Wie viele"), default=1),
                ConfigField(
                    "switch",
                    "boolean",
                    _t("Continue with the (last) copy", "Mit der (letzten) Kopie weitermachen"),
                    default=False,
                    help=_SWITCH_HELP,
                ),
            ),
            outputs=(
                ("id", INTEGER, _t("ID of the (last) copy", "ID der (letzten) Kopie")),
                ("ids", LIST, _t("IDs of the copies", "IDs der Kopien")),
            ),
        ),
        _delete_action(
            "spool",
            _t("Delete spool", "Spule löschen"),
            _t(
                "Delete the spool for good, with its history. Archiving keeps it; prefer that.",
                "Die Spule endgültig löschen, samt Verlauf. Archivieren behält sie; besser das.",
            ),
        ),
        _tag_action(
            "spool",
            _t("Spool NFC tag", "NFC-Tag der Spule"),
            _t("Link a tag to the spool, or unlink one or all.", "Einen Tag mit der Spule verknüpfen oder Tags lösen."),
        ),
        # Filaments and vendors.
        _set_field_action(
            "filament",
            _t("Set filament field", "Filamentfeld setzen"),
            _t(
                "Changes the filament, and with it every spool of it.",
                "Ändert das Filament und damit alle seine Spulen.",
            ),
        ),
        Block(
            "filament.create",
            "filament",
            _t("Create filament", "Filament anlegen"),
            _t("Add a new filament.", "Ein neues Filament anlegen."),
            "plus-circle",
            config=(
                ConfigField("name", "template", _t("Name", "Name"), required=True),
                ConfigField(
                    "vendor_id",
                    "expression",
                    _t("Vendor ID", "Hersteller-ID"),
                    help=_t("E.g. vendor.id. Empty: no vendor.", "Z. B. vendor.id. Leer: kein Hersteller."),
                ),
                ConfigField("material", "template", _t("Material", "Material")),
                ConfigField(
                    "density", "expression", _t("Density (g/cm³)", "Dichte (g/cm³)"), required=True, default="1.24"
                ),
                ConfigField(
                    "diameter", "expression", _t("Diameter (mm)", "Durchmesser (mm)"), required=True, default="1.75"
                ),
                ConfigField("weight", "expression", _t("Net weight (g)", "Nettogewicht (g)")),
                ConfigField(
                    "spool_weight", "expression", _t("Empty spool weight (g)", "Leergewicht (g)"), advanced=True
                ),
                ConfigField("color_hex", "template", _t("Color (hex)", "Farbe (Hex)"), advanced=True),
                ConfigField("price", "expression", _t("Price", "Preis"), advanced=True),
                ConfigField("article_number", "template", _t("Article number", "Artikelnummer"), advanced=True),
                ConfigField("comment", "template_multiline", _t("Note", "Notiz"), advanced=True),
                ConfigField(
                    "switch",
                    "boolean",
                    _t("Continue with the new filament", "Mit dem neuen Filament weitermachen"),
                    default=False,
                    help=_SWITCH_HELP,
                ),
            ),
            outputs=(("id", INTEGER, _t("ID of the new filament", "ID des neuen Filaments")),),
        ),
        _delete_action(
            "filament",
            _t("Delete filament", "Filament löschen"),
            _t(
                "Delete the filament for good. Fails while it still has spools.",
                "Das Filament endgültig löschen. Schlägt fehl, solange es noch Spulen hat.",
            ),
        ),
        _tag_action(
            "filament",
            _t("Filament NFC tag", "NFC-Tag des Filaments"),
            _t(
                "Link a tag to the filament, or unlink one or all.",
                "Einen Tag mit dem Filament verknüpfen oder Tags lösen.",
            ),
        ),
        _set_field_action(
            "vendor",
            _t("Set vendor field", "Herstellerfeld setzen"),
            _t("Changes the vendor of all its filaments.", "Ändert den Hersteller aller seiner Filamente."),
        ),
        Block(
            "vendor.create",
            "vendor",
            _t("Create vendor", "Hersteller anlegen"),
            _t("Add a new vendor.", "Einen neuen Hersteller anlegen."),
            "plus-circle",
            config=(
                ConfigField("name", "template", _t("Name", "Name"), required=True),
                ConfigField("empty_spool_weight", "expression", _t("Empty spool weight (g)", "Leergewicht (g)")),
                ConfigField("comment", "template_multiline", _t("Note", "Notiz"), advanced=True),
                ConfigField(
                    "switch",
                    "boolean",
                    _t("Continue with the new vendor", "Mit dem neuen Hersteller weitermachen"),
                    default=False,
                    help=_SWITCH_HELP,
                ),
            ),
            outputs=(("id", INTEGER, _t("ID of the new vendor", "ID des neuen Herstellers")),),
        ),
        _delete_action(
            "vendor",
            _t("Delete vendor", "Hersteller löschen"),
            _t(
                "Delete the vendor for good. Its filaments stay, without a vendor.",
                "Den Hersteller endgültig löschen. Seine Filamente bleiben, ohne Hersteller.",
            ),
        ),
        # Notifications.
        Block(
            "notify",
            "notifications",
            _t("Send notification", "Benachrichtigung senden"),
            _t(
                "Shown in the web interface and the FiloQ app, and sent to the notification channels you choose "
                "(ntfy, Telegram, …).",
                "Erscheint in Weboberfläche und FiloQ-App und geht an die gewählten Benachrichtigungskanäle "
                "(ntfy, Telegram, …).",
            ),
            "bell",
            config=(
                ConfigField("title", "template", _t("Title", "Titel"), required=True),
                ConfigField("message", "template_multiline", _t("Message", "Nachricht"), required=True),
                ConfigField(
                    "severity",
                    "select",
                    _t("Importance", "Wichtigkeit"),
                    default="info",
                    options=(
                        ("info", _t("Info", "Info")),
                        ("warning", _t("Warning", "Warnung")),
                        ("error", _t("Error", "Fehler")),
                    ),
                ),
                ConfigField(
                    "channels",
                    "channels",
                    _t("Also send to", "Zusätzlich senden an"),
                    help=_t(
                        "Empty: the channels whose filter includes workflow notifications.",
                        "Leer: die Kanäle, deren Filter Workflow-Benachrichtigungen einschließt.",
                    ),
                ),
            ),
        ),
        # Network.
        Block(
            "http.request",
            "network",
            _t("Send HTTP request", "HTTP-Request senden"),
            _t(
                "Call an API or a webhook: Home Assistant, n8n, Node-RED, Discord, your own service. The answer "
                "is available to the next steps.",
                "Eine API oder einen Webhook aufrufen: Home Assistant, n8n, Node-RED, Discord, eigene Dienste. "
                "Die Antwort steht den nächsten Schritten zur Verfügung.",
            ),
            "globe",
            config=(
                ConfigField(
                    "method",
                    "select",
                    _t("Method", "Methode"),
                    default="POST",
                    options=tuple((m, _t(m, m)) for m in ("GET", "POST", "PUT", "PATCH", "DELETE")),
                ),
                ConfigField("url", "template", _t("URL", "URL"), required=True, default="https://"),
                ConfigField("query", "kv_list", _t("Query parameters", "Query-Parameter"), advanced=True),
                ConfigField("headers", "kv_list", _t("Headers", "Header"), advanced=True),
                ConfigField("credential_id", "credential", _t("Credentials", "Zugangsdaten")),
                ConfigField(
                    "content_type",
                    "select",
                    _t("Body format", "Format des Inhalts"),
                    default="application/json",
                    options=(
                        ("application/json", _t("JSON", "JSON")),
                        ("application/x-www-form-urlencoded", _t("Form", "Formular")),
                        ("text/plain", _t("Text", "Text")),
                        ("none", _t("No body", "Kein Inhalt")),
                    ),
                ),
                ConfigField(
                    "body", "json_template", _t("Body", "Inhalt"), show_if={"content_type": ["application/json"]}
                ),
                ConfigField(
                    "form",
                    "kv_list",
                    _t("Fields", "Felder"),
                    show_if={"content_type": ["application/x-www-form-urlencoded"]},
                ),
                ConfigField("text", "template_multiline", _t("Text", "Text"), show_if={"content_type": ["text/plain"]}),
                ConfigField(
                    "timeout", "integer", _t("Timeout (seconds)", "Timeout (Sekunden)"), default=10, advanced=True
                ),
                ConfigField(
                    "expected_status",
                    "text",
                    _t("Successful status codes", "Erfolgreiche Statuscodes"),
                    default="2xx",
                    help=_t("E.g. 2xx or 200,201,404.", "Z. B. 2xx oder 200,201,404."),
                    advanced=True,
                ),
                ConfigField("retries", "integer", _t("Retries", "Wiederholungen"), default=0, advanced=True),
                ConfigField(
                    "retry_delay",
                    "integer",
                    _t("Seconds between retries (doubles each time)", "Sekunden zwischen Versuchen (verdoppelt sich)"),
                    default=5,
                    advanced=True,
                ),
                ConfigField(
                    "retry_unsafe",
                    "boolean",
                    _t("Also retry POST and PATCH", "Auch POST und PATCH wiederholen"),
                    default=False,
                    help=_t(
                        "These may have done something even when the answer got lost. Only with an idempotency "
                        "key or a target that tolerates repeats.",
                        "Diese können etwas bewirkt haben, auch wenn die Antwort verloren ging. Nur mit "
                        "Idempotenzschlüssel oder einem Ziel, das Wiederholungen verträgt.",
                    ),
                    advanced=True,
                ),
                ConfigField(
                    "idempotency_key",
                    "boolean",
                    _t("Send an Idempotency-Key header", "Idempotency-Key-Header senden"),
                    default=False,
                    advanced=True,
                ),
                ConfigField(
                    "follow_redirects",
                    "boolean",
                    _t("Follow redirects (same host)", "Weiterleitungen folgen (gleicher Host)"),
                    default=False,
                    advanced=True,
                ),
                ConfigField(
                    "sample_response",
                    "http_response",
                    _t("Answer in the simulation", "Antwort in der Simulation"),
                    advanced=True,
                ),
            ),
            outputs=(
                ("ok", BOOLEAN, _t("Successful", "Erfolgreich")),
                ("status", INTEGER, _t("Status code", "Statuscode")),
                ("body", ANY, _t("Answer (JSON or text)", "Antwort (JSON oder Text)")),
                ("headers", OBJECT, _t("Answer headers", "Antwort-Header")),
                ("duration_ms", INTEGER, _t("Duration (ms)", "Dauer (ms)")),
            ),
            requires=("admin",),
        ),
        # Logic.
        Block(
            "logic.if",
            "logic",
            _t("If … then … else", "Wenn … dann … sonst"),
            _t("Run steps depending on conditions.", "Schritte abhängig von Bedingungen ausführen."),
            "split",
            container=True,
            config=(ConfigField("condition", "condition", _t("If", "Wenn"), required=True),),
        ),
        Block(
            "logic.set_variable",
            "variables",
            _t("Set variable", "Variable setzen"),
            _t(
                "Store a value for later steps as variables.<name>.",
                "Einen Wert für spätere Schritte als variables.<Name> speichern.",
            ),
            "variable",
            config=(
                ConfigField("name", "variable_name", _t("Name", "Name"), required=True),
                ConfigField(
                    "type",
                    "select",
                    _t("Type", "Typ"),
                    default="auto",
                    options=(
                        ("auto", _t("As calculated", "Wie berechnet")),
                        ("text", _t("Text", "Text")),
                        ("number", _t("Number", "Zahl")),
                        ("boolean", _t("Yes/no", "Ja/Nein")),
                        ("datetime", _t("Date", "Datum")),
                        ("list", _t("List", "Liste")),
                        ("object", _t("JSON object", "JSON-Objekt")),
                    ),
                ),
                ConfigField("value", "expression", _t("Formula", "Formel"), required=True),
            ),
            outputs=(("value", ANY, _t("Value", "Wert")),),
            presets=(
                (
                    "calculate",
                    _t("Calculate", "Berechnung durchführen"),
                    _t("E.g. remaining weight in percent.", "Z. B. Restgewicht in Prozent."),
                    {"type": "number", "value": "round(spool.remaining_weight / spool.initial_weight * 100, 1)"},
                ),
                (
                    "text",
                    _t("Compose text", "Text zusammensetzen"),
                    _t("Text with variables.", "Text mit Variablen."),
                    {"type": "text", "value": 'concat(filament.material, " ", filament.name)'},
                ),
                (
                    "date",
                    _t("Calculate date", "Datum berechnen"),
                    _t("E.g. today plus 30 days.", "Z. B. heute plus 30 Tage."),
                    {"type": "datetime", "value": 'add(today(), 30, "days")'},
                ),
            ),
        ),
        Block(
            "logic.for_each",
            "logic",
            _t("For each", "Für jedes"),
            _t(
                "Run steps for every item of a list, available as item.",
                "Schritte für jedes Element einer Liste ausführen, verfügbar als item.",
            ),
            "repeat",
            container=True,
            config=(
                ConfigField("list", "expression", _t("List", "Liste"), required=True, default="steps.find.spools"),
                ConfigField(
                    "as_spool",
                    "boolean",
                    _t("Items are spools: work on each", "Elemente sind Spulen: jeweils bearbeiten"),
                    default=True,
                    help=_t(
                        "The spool steps inside then change each item's spool.",
                        "Die Spulenschritte darin ändern dann die jeweilige Spule.",
                    ),
                ),
                ConfigField("max", "integer", _t("At most", "Höchstens"), default=500, advanced=True),
            ),
            outputs=(("count", INTEGER, _t("Items processed", "Bearbeitete Elemente")),),
        ),
        Block(
            "logic.repeat",
            "logic",
            _t("Repeat", "Wiederholen"),
            _t(
                "Run steps a number of times (at most 100), available as index.",
                "Schritte mehrmals ausführen (höchstens 100), Zähler als index.",
            ),
            "repeat-2",
            container=True,
            config=(ConfigField("times", "expression", _t("Times", "Anzahl"), required=True, default="3"),),
        ),
        Block(
            "logic.delay",
            "time",
            _t("Wait", "Warten"),
            _t(
                "Continue later. The run is stored and continues after a restart too. Only at the top level of a "
                "workflow.",
                "Später fortfahren. Der Lauf wird gespeichert und auch nach einem Neustart fortgesetzt. Nur auf "
                "oberster Ebene.",
            ),
            "hourglass",
            config=(
                ConfigField(
                    "duration",
                    "duration",
                    _t("Wait for", "Wartezeit"),
                    required=True,
                    default={"amount": 1, "unit": "hours"},
                ),
            ),
        ),
        Block(
            "workflow.run",
            "workflow",
            _t("Run workflow", "Workflow ausführen"),
            _t(
                "Run another workflow now, on the same spool.",
                "Einen anderen Workflow jetzt für dieselbe Spule ausführen.",
            ),
            "workflow",
            config=(ConfigField("workflow_id", "workflow", _t("Workflow", "Workflow"), required=True),),
            outputs=(("status", TEXT, _t("Result", "Ergebnis")),),
        ),
        Block(
            "workflow.stop",
            "workflow",
            _t("End workflow", "Workflow beenden"),
            _t("Stop here, as a success or with an error.", "Hier beenden, erfolgreich oder mit Fehler."),
            "square",
            config=(
                ConfigField(
                    "result",
                    "select",
                    _t("Result", "Ergebnis"),
                    default="success",
                    options=(("success", _t("Success", "Erfolgreich")), ("error", _t("Error", "Fehler"))),
                ),
                ConfigField("message", "template", _t("Message", "Meldung")),
            ),
        ),
        Block(
            "log",
            "logic",
            _t("Write to the run log", "Eintrag im Ausführungsprotokoll"),
            _t("Record a message in this run's log.", "Eine Meldung im Protokoll dieses Laufs festhalten."),
            "scroll-text",
            config=(ConfigField("message", "template_multiline", _t("Message", "Meldung"), required=True),),
        ),
    )
}

# Actions that change data: skipped in a simulation, counted as "changes" in the log.
WRITING_ACTIONS: Final = frozenset(
    {
        "spool.set_field",
        "spool.set_location",
        "spool.note",
        "spool.weight",
        "spool.archive",
        "filament.set_field",
        "vendor.set_field",
        "spool.dry",
        "spool.create",
        "spool.duplicate",
        "spool.delete",
        "spool.tag",
        "filament.create",
        "filament.delete",
        "filament.tag",
        "vendor.create",
        "vendor.delete",
    },
)

CATEGORIES: Final[dict[str, T]] = {
    "spool": _t("Spools", "Spulen"),
    "filament": _t("Filaments", "Filamente"),
    "vendor": _t("Vendors", "Hersteller"),
    "nfc": _t("NFC", "NFC"),
    "custom_fields": _t("Fields", "Felder"),
    "time": _t("Date and time", "Datum und Uhrzeit"),
    "variables": _t("Variables and calculations", "Variablen und Berechnungen"),
    "logic": _t("Logic", "Logik"),
    "notifications": _t("Notifications", "Benachrichtigungen"),
    "network": _t("Network and APIs", "Netzwerk und APIs"),
    "webhook": _t("Webhooks", "Webhooks"),
    "workflow": _t("Workflows", "Workflows"),
}


# Fields of the entities. Extra fields are added per server from their definitions.


@dataclass(frozen=True)
class EntityField:
    """A standard field of a spool, filament or vendor."""

    key: str
    type: str
    label: T
    writable: bool = False
    unit: str | None = None
    computed: bool = False
    nullable: bool = True


ENTITY_FIELDS: Final[dict[str, tuple[EntityField, ...]]] = {
    "spool": (
        EntityField("id", INTEGER, _t("ID", "ID"), nullable=False),
        EntityField("label", TEXT, _t("Name", "Spulenname"), computed=True),
        EntityField("filament_id", INTEGER, _t("Filament ID", "Filament-ID"), writable=True, nullable=False),
        EntityField(
            "remaining_weight", NUMBER, _t("Remaining weight", "Restgewicht"), writable=True, unit="g", computed=True
        ),
        EntityField(
            "used_weight", NUMBER, _t("Used weight", "Verbrauchtes Gewicht"), writable=True, unit="g", nullable=False
        ),
        EntityField("initial_weight", NUMBER, _t("Initial weight", "Ursprüngliches Gewicht"), writable=True, unit="g"),
        EntityField(
            "remaining_percent", NUMBER, _t("Remaining in percent", "Restgewicht in Prozent"), unit="%", computed=True
        ),
        EntityField("spool_weight", NUMBER, _t("Empty spool weight", "Leergewicht"), writable=True, unit="g"),
        EntityField("price", NUMBER, _t("Price", "Preis"), writable=True),
        EntityField("location", TEXT, _t("Location", "Lagerort"), writable=True),
        EntityField("lot_nr", TEXT, _t("Lot number", "Chargennummer"), writable=True),
        EntityField("comment", TEXT, _t("Note", "Notiz"), writable=True),
        EntityField("first_used", DATETIME, _t("First used", "Erste Verwendung"), writable=True),
        EntityField("last_used", DATETIME, _t("Last used", "Letzte Verwendung"), writable=True),
        EntityField("registered", DATETIME, _t("Created", "Erstellungsdatum"), nullable=False),
        EntityField("archived", BOOLEAN, _t("Archived", "Archiviert"), writable=True, nullable=False),
        EntityField("tag", TEXT, _t("NFC tag (first)", "NFC-Tag (erster)"), computed=True),
        EntityField("tags", LIST, _t("NFC tags", "NFC-Tags"), computed=True),
    ),
    "filament": (
        EntityField("id", INTEGER, _t("ID", "ID"), nullable=False),
        EntityField("name", TEXT, _t("Name", "Name"), writable=True),
        EntityField("material", TEXT, _t("Material", "Material"), writable=True),
        EntityField("vendor_id", INTEGER, _t("Vendor ID", "Hersteller-ID"), writable=True),
        EntityField("color_hex", TEXT, _t("Colour", "Farbe"), writable=True),
        EntityField("multi_color_hexes", TEXT, _t("Colours", "Farben"), writable=True),
        EntityField("diameter", NUMBER, _t("Diameter", "Durchmesser"), writable=True, unit="mm", nullable=False),
        EntityField("density", NUMBER, _t("Density", "Dichte"), writable=True, unit="g/cm³", nullable=False),
        EntityField("weight", NUMBER, _t("Net weight", "Nettogewicht"), writable=True, unit="g"),
        EntityField("spool_weight", NUMBER, _t("Empty spool weight", "Leergewicht"), writable=True, unit="g"),
        EntityField("price", NUMBER, _t("Price", "Preis"), writable=True),
        EntityField("article_number", TEXT, _t("Article number", "Artikelnummer"), writable=True),
        EntityField("comment", TEXT, _t("Note", "Notiz"), writable=True),
        EntityField(
            "settings_extruder_temp", INTEGER, _t("Nozzle temperature", "Düsentemperatur"), writable=True, unit="°C"
        ),
        EntityField("settings_bed_temp", INTEGER, _t("Bed temperature", "Betttemperatur"), writable=True, unit="°C"),
        EntityField("external_id", TEXT, _t("External ID", "Externe ID"), writable=True),
        EntityField("registered", DATETIME, _t("Created", "Erstellungsdatum"), nullable=False),
    ),
    "vendor": (
        EntityField("id", INTEGER, _t("ID", "ID"), nullable=False),
        EntityField("name", TEXT, _t("Name", "Name"), writable=True, nullable=False),
        EntityField("empty_spool_weight", NUMBER, _t("Empty spool weight", "Leergewicht"), writable=True, unit="g"),
        EntityField("comment", TEXT, _t("Note", "Notiz"), writable=True),
        EntityField("external_id", TEXT, _t("External ID", "Externe ID"), writable=True),
        EntityField("registered", DATETIME, _t("Created", "Erstellungsdatum"), nullable=False),
    ),
}


def entity_field(entity: str, key: str) -> EntityField | None:
    """Look up a standard field."""
    for f in ENTITY_FIELDS.get(entity, ()):
        if f.key == key:
            return f
    return None


EXTRA_TYPES: Final = {
    "text": TEXT,
    "integer": INTEGER,
    "integer_range": RANGE,
    "float": NUMBER,
    "float_range": RANGE,
    "datetime": DATETIME,
    "boolean": BOOLEAN,
    "choice": CHOICE,
}

# The variables every run has, besides those of its entity, the event and the steps.
GENERAL_VARIABLES: Final = (
    ("now", DATETIME, _t("Now", "Jetzt")),
    ("date", TEXT, _t("Today's date", "Heutiges Datum")),
    ("time", TEXT, _t("Current time", "Aktuelle Uhrzeit")),
    ("datetime", TEXT, _t("Date and time", "Datum und Uhrzeit")),
    ("timestamp", INTEGER, _t("Unix timestamp", "Unix-Zeitstempel")),
    ("timezone", TEXT, _t("Time zone", "Zeitzone")),
    ("workflow.id", INTEGER, _t("Workflow ID", "Workflow-ID")),
    ("workflow.name", TEXT, _t("Workflow name", "Workflow-Name")),
    ("workflow.execution_id", INTEGER, _t("Run ID", "Ausführungs-ID")),
    ("event.type", TEXT, _t("Event", "Ereignis")),
    ("event.timestamp", DATETIME, _t("Time of the event", "Zeitpunkt des Ereignisses")),
    ("event.source", TEXT, _t("Source of the event", "Quelle des Ereignisses")),
    ("event.field", TEXT, _t("Changed field", "Geändertes Feld")),
    ("event.old_value", ANY, _t("Old value", "Alter Wert")),
    ("event.new_value", ANY, _t("New value", "Neuer Wert")),
    ("event.uid", TEXT, _t("Tag UID", "Tag-UID")),
    ("event.reader", TEXT, _t("Reader", "Lesegerät")),
)


def catalog(lang: str, extra_fields: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Assemble the catalog in a language, with this server's extra fields."""
    lang = lang.split("-")[0] if lang else "en"

    def fields_of(entity: str) -> list[dict[str, Any]]:
        standard = [
            {
                "key": f.key,
                "path": f.key,
                "type": f.type,
                "label": tr(f.label, lang),
                "writable": f.writable,
                "unit": f.unit,
                "computed": f.computed,
                "extra": False,
            }
            for f in ENTITY_FIELDS[entity]
        ]
        extras = [
            {
                "key": f["key"],
                "path": f"extra.{f['key']}",
                "type": (LIST if f.get("multi_choice") else CHOICE)
                if f["field_type"] == "choice"
                else EXTRA_TYPES.get(f["field_type"], TEXT),
                "label": f["name"],
                "writable": True,
                "unit": f.get("unit"),
                "computed": False,
                "extra": True,
                "field_type": f["field_type"],
                "choices": f.get("choices"),
                "default_value": f.get("default_value"),
            }
            for f in sorted(extra_fields.get(entity, []), key=lambda f: (f.get("order", 0), f["name"]))
        ]
        return standard + extras

    return {
        "format_version": FORMAT_VERSION,
        "categories": [{"id": k, "label": tr(v, lang)} for k, v in CATEGORIES.items()],
        "triggers": [b.out(lang) for b in TRIGGERS.values()],
        "actions": [b.out(lang) for b in ACTIONS.values()],
        "operators": [
            {"id": op, "label": tr(label, lang), "types": list(types), "operands": operands}
            for op, (label, types, operands) in OPERATORS.items()
        ],
        "functions": [
            {"name": name, "signature": fn.signature, "description": fn.description, "category": fn.category}
            for name, fn in _functions().items()
        ],
        "fields": {entity: fields_of(entity) for entity in ENTITY_FIELDS},
        "variables": [{"path": p, "type": t, "label": tr(label, lang)} for p, t, label in GENERAL_VARIABLES],
        "units": [{"value": v, "label": tr(label, lang)} for v, label in UNITS],
        "limits": {
            "max_steps": MAX_STEPS,
            "max_depth": MAX_NESTING,
            "max_chain": MAX_CHAIN,
            "max_loop": MAX_LOOP,
        },
    }


def _functions() -> dict[str, Any]:
    from spoolman.workflows.expressions import FUNCTIONS  # noqa: PLC0415

    return FUNCTIONS


FORMAT_VERSION: Final = 1
MAX_STEPS: Final = 100
MAX_NESTING: Final = 4
MAX_CHAIN: Final = 5
MAX_LOOP: Final = 500
MAX_TRIGGERS: Final = 10
