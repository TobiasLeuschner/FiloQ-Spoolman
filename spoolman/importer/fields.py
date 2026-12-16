"""What can be imported, and which column goes where.

Every target has a key (the name the exports use, so an export can be imported again
unchanged) and the column names it is recognised by, in English and German.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Final

from spoolman.extra_field_registry import ExtraField

ENTITIES: Final = ("vendor", "filament", "spool", "location")

# Kinds: text, weight (grams), number, money, integer, date, boolean, color, colors, enum, tags, id.


@dataclass(frozen=True)
class Target:
    """One importable value."""

    key: str
    kind: str
    label: str
    aliases: tuple[str, ...] = ()
    max_length: int | None = None
    options: tuple[str, ...] = ()
    extra: ExtraField | None = field(default=None, compare=False)


_VENDOR: Final = (
    Target("id", "id", "ID", ("vendor id", "hersteller id")),
    Target("name", "text", "Name", ("vendor", "manufacturer", "brand", "hersteller", "marke"), 64),
    Target("comment", "text", "Comment", ("kommentar", "notiz", "note", "notes", "bemerkung"), 1024),
    Target("empty_spool_weight", "weight", "Empty spool weight", ("leergewicht", "spulengewicht", "tara"), None),
    Target("external_id", "text", "External ID", ("externe id",), 256),
)

_FILAMENT_OWN: Final = (
    Target("name", "text", "Name", ("filament", "filament name", "produkt", "product", "bezeichnung"), 64),
    Target("material", "text", "Material", ("material", "type", "typ", "werkstoff"), 64),
    Target("price", "money", "Price", ("preis", "kosten", "cost"), None),
    Target("density", "number", "Density", ("dichte",)),
    Target("diameter", "number", "Diameter", ("durchmesser",)),
    Target("weight", "weight", "Net weight", ("nettogewicht", "net weight", "filament weight", "füllgewicht")),
    Target("spool_weight", "weight", "Empty spool weight", ("leergewicht", "spulengewicht", "tara")),
    Target("article_number", "text", "Article number", ("artikelnummer", "sku", "art nr", "artnr"), 64),
    Target("comment", "text", "Comment", ("kommentar", "notiz", "note", "notes", "bemerkung"), 1024),
    Target(
        "settings_extruder_temp", "integer", "Extruder temperature", ("düsentemperatur", "nozzle temp", "extruder temp")
    ),
    Target("settings_bed_temp", "integer", "Bed temperature", ("betttemperatur", "bed temp")),
    Target("color_hex", "color", "Colour", ("color", "colour", "farbe", "farbcode", "hex")),
    Target("multi_color_hexes", "colors", "Colours", ("colors", "colours", "farben"), 128),
    Target(
        "multi_color_direction",
        "enum",
        "Colour direction",
        ("farbrichtung",),
        options=("coaxial", "longitudinal"),
    ),
    Target("external_id", "text", "External ID", ("externe id",), 256),
)

_FILAMENT: Final = (
    Target("id", "id", "ID", ("filament id",)),
    *_FILAMENT_OWN,
    Target("vendor.id", "id", "Vendor ID", ("vendor_id", "hersteller id")),
    Target("vendor.name", "text", "Vendor", ("vendor", "manufacturer", "brand", "hersteller", "marke"), 64),
    Target("tags", "tags", "NFC tags", ("tag", "nfc", "rfid", "nfc uid", "tag uid", "uid")),
)

_SHARED_WITH_SPOOL: Final = frozenset(
    {
        "name",
        "material",
        "density",
        "diameter",
        "article_number",
        "settings_extruder_temp",
        "settings_bed_temp",
        "color_hex",
        "multi_color_hexes",
        "multi_color_direction",
    },
)

_SPOOL: Final = (
    Target("id", "id", "ID", ("spool id", "spulen id", "spule id", "spule")),
    Target("filament.id", "id", "Filament ID", ("filament_id",)),
    # A spool's own price, weights and comment take the plain names ("Preis", "Kommentar"); the
    # filament's are only recognised by their full key (filament.price), as the export writes them.
    *(
        Target(
            f"filament.{t.key}",
            t.kind,
            f"Filament: {t.label}",
            t.aliases if t.key in _SHARED_WITH_SPOOL else (),
            t.max_length,
            t.options,
        )
        for t in _FILAMENT_OWN
    ),
    Target("filament.vendor.name", "text", "Vendor", ("vendor", "manufacturer", "brand", "hersteller", "marke"), 64),
    Target("initial_weight", "weight", "Initial weight", ("anfangsgewicht", "initial", "füllgewicht spule")),
    Target("remaining_weight", "weight", "Remaining weight", ("restgewicht", "rest", "remaining", "verbleibend")),
    Target("used_weight", "weight", "Used weight", ("verbraucht", "used", "verbrauch")),
    Target("spool_weight", "weight", "Spool weight", ("leergewicht spule", "spool tare")),
    Target("price", "money", "Price", ("preis", "kaufpreis", "kosten", "cost", "purchase price")),
    Target("location", "text", "Location", ("lagerort", "ort", "standort", "lager", "storage"), 64),
    Target("lot_nr", "text", "Lot number", ("lot", "charge", "chargennummer", "batch", "lot nr"), 64),
    Target("comment", "text", "Comment", ("kommentar", "notiz", "note", "notes", "bemerkung"), 1024),
    Target("registered", "date", "Purchase date", ("kaufdatum", "gekauft", "purchased", "purchase date", "erfasst")),
    Target("first_used", "date", "First used", ("erste nutzung", "erstmals benutzt", "angebrochen")),
    Target("last_used", "date", "Last used", ("letzte nutzung", "zuletzt benutzt")),
    Target("archived", "boolean", "Archived", ("archiviert", "archiv")),
    Target("tags", "tags", "NFC tags", ("tag", "nfc", "rfid", "nfc uid", "tag uid", "uid")),
)

_LOCATION: Final = (Target("name", "text", "Name", ("location", "lagerort", "ort", "standort", "lager"), 64),)

_BASE: Final = {"vendor": _VENDOR, "filament": _FILAMENT, "spool": _SPOOL, "location": _LOCATION}


def targets(entity: str, extra_fields: list[ExtraField]) -> list[Target]:
    """Every target of an entity, its extra fields included."""
    return [
        *_BASE[entity],
        *(Target(f"extra.{e.key}", "extra", e.name, (e.key, e.name), extra=e) for e in extra_fields),
    ]


def normalise(name: str) -> str:
    """Fold a column name for comparison: case, accents, spaces, dashes and underscores."""
    folded = unicodedata.normalize("NFKD", name.casefold())
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    return re.sub(r"[\s_\-./()\[\]:]+", " ", folded).strip()


def auto_map(headers: list[str], available: list[Target]) -> dict[str, str]:
    """Map each column to a target by its name. Each target is used at most once.

    Exact keys win over aliases, so `filament.name` in an export maps to the filament's name
    and not to the spool's comment because both are called "name" somewhere.
    """
    by_key = {normalise(t.key): t.key for t in available}
    by_label = {normalise(t.label): t.key for t in available}
    by_alias: dict[str, str] = {}
    for t in available:
        for alias in t.aliases:
            by_alias.setdefault(normalise(alias), t.key)
    mapping: dict[str, str] = {}
    used: set[str] = set()
    for lookup in (by_key, by_label, by_alias):
        for header in headers:
            if header in mapping or not header:
                continue
            key = lookup.get(normalise(header))
            if key is not None and key not in used:
                mapping[header] = key
                used.add(key)
    return mapping
