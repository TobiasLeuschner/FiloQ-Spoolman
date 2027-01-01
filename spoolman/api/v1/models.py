"""Pydantic data models for typing the FastAPI request/responses."""

import json
from datetime import datetime, timezone
from enum import Enum
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import BaseModel, Field, PlainSerializer

from spoolman.auth import apikey
from spoolman.auth.levels import parse_level
from spoolman.database import models
from spoolman.math import length_from_weight
from spoolman.settings import SettingDefinition, SettingType

if TYPE_CHECKING:
    # Only for typing: spoolman.database.search reaches spoolman.database.filament,
    # which imports this module, so importing it for real would be circular.
    from spoolman.database import search


def datetime_to_str(dt: datetime) -> str:
    """Convert a datetime object to a string."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")


SpoolmanDateTime = Annotated[datetime, PlainSerializer(datetime_to_str)]


def _sanitize_color_hex(value: str | None) -> str | None:
    """Normalize a color code read from the database.

    Older releases could store a value with a leading ``#`` (see #780). Strip it and
    drop anything that still isn't a valid 6 or 8 character code, so that one bad row
    doesn't make the whole filament list unserializable.
    """
    if not value:
        return None
    clr = value.upper().removeprefix("#")
    if len(clr) not in (6, 8) or any(c not in "0123456789ABCDEF" for c in clr):
        return None
    return clr


def _sanitize_multi_color_hexes(value: str | None) -> str | None:
    """Normalize a comma-separated list of color codes read from the database."""
    if not value:
        return None
    colors = [c for c in (_sanitize_color_hex(part) for part in value.split(",")) if c is not None]
    if len(colors) < 2:  # noqa: PLR2004
        return None
    return ",".join(colors)


def _extra_fields_description(entity: str) -> str:
    r"""Build the description for an entity's ``extra`` field.

    Every value in the ``extra`` map is a JSON-encoded string, regardless of the field's
    configured type. For example, an ``integer`` field returns ``"42"`` (not ``42``) and a
    ``text`` field returns ``"\"hello\""``. Consumers must JSON-decode each value to get the
    typed value. This keeps the map uniformly typed as ``dict[str, str]`` on the wire.
    """
    return (
        f"Extra fields for this {entity}. Every value is a JSON-encoded string, regardless of the field's "
        'configured type: e.g. an integer field returns "42" (not 42) and a text field returns "\\"hello\\"". '
        "Consumers must JSON-decode each value. Query the /fields endpoint for the type of each field."
    )


def extra_fields_request_description(entity: str) -> str:
    """Build the description for an entity's ``extra`` field on a create/update request.

    Values are JSON-encoded strings, exactly as in the response. An update merges per key —
    a field left out of the map keeps whatever it held — and a null value means "no value
    for this field": nothing is stored, so it clears a value that was previously set. There
    is no other way to remove one.
    """
    return (
        f"Extra fields for this {entity}. Every value is a JSON-encoded string matching the field's "
        'configured type, e.g. "42" for an integer field and "\\"hello\\"" for a text field. '
        "Patching this map merges per key: a field left out of it keeps whatever it held. Pass null "
        "instead of a string to store no value for the field, which is how a value that has already "
        "been set is cleared."
    )


class Message(BaseModel):
    message: str = Field()


class TagConflictMessage(Message):
    """A tag UID is already linked to something else.

    Subclasses Message so the `message` key is where it is in every other error body, and
    adds the holder's ID so a client can offer to move the tag here instead of making the
    user go and find it.

    At most one of `spool_id` and `filament_id` is set, naming whichever holds the tag. Both
    are null when the holder is not a row (see `models.Tag`), in which case `message` still
    says what; a client that cannot offer "move it here" without an id should fall back to
    reporting the message.
    """

    spool_id: int | None = Field(
        None,
        description="The spool the tag is already linked to, if it is a spool that holds it.",
        examples=[42],
    )
    filament_id: int | None = Field(
        None,
        description="The filament the tag is already linked to, if it is a filament that holds it.",
        examples=[7],
    )


class SettingResponse(BaseModel):
    value: str = Field(description="Setting value.")
    is_set: bool = Field(description="Whether the setting has been set. If false, 'value' contains the default value.")
    type: SettingType = Field(description="Setting type. This corresponds with JSON types.")


class SettingKV(BaseModel):
    key: str = Field(description="Setting key.")
    setting: SettingResponse = Field(description="Setting value.")

    @staticmethod
    def from_db(definition: SettingDefinition, set_value: str | None) -> "SettingKV":
        """Create a new Pydantic vendor object from a database vendor object."""
        return SettingKV(
            key=definition.key,
            setting=SettingResponse(
                value=set_value if set_value is not None else definition.default,
                is_set=set_value is not None,
                type=definition.type,
            ),
        )


class Vendor(BaseModel):
    id: int = Field(description="Unique internal ID of this vendor.")
    registered: SpoolmanDateTime = Field(description="When the vendor was registered in the database. UTC Timezone.")
    name: str = Field(max_length=64, description="Vendor name.", examples=["Polymaker"])
    comment: str | None = Field(
        None,
        max_length=1024,
        description="Free text comment about this vendor.",
        examples=[""],
    )
    empty_spool_weight: float | None = Field(
        None,
        ge=0,
        description="The empty spool weight, in grams.",
        examples=[140],
    )
    external_id: str | None = Field(
        None,
        max_length=256,
        description=(
            "Set if this vendor comes from an external database. This contains the ID in the external database."
        ),
        examples=["eSun"],
    )
    extra: dict[str, str] = Field(
        description=_extra_fields_description("vendor"),
    )

    @staticmethod
    def from_db(item: models.Vendor) -> "Vendor":
        """Create a new Pydantic vendor object from a database vendor object."""
        return Vendor(
            id=item.id,
            registered=item.registered,
            name=item.name,
            comment=item.comment,
            empty_spool_weight=item.empty_spool_weight,
            external_id=item.external_id,
            extra={field.key: field.value for field in item.extra},
        )


class MultiColorDirection(Enum):
    """Enum for multi-color direction."""

    COAXIAL = "coaxial"
    LONGITUDINAL = "longitudinal"


class Tag(BaseModel):
    """A physical NFC/RFID tag linked to a spool or a filament."""

    uid: str = Field(
        description=(
            "The tag's hardware UID, normalized to uppercase hexadecimal with separators "
            "stripped. Unique across everything tagged: one tag identifies exactly one spool or filament."
        ),
        examples=["04A2B3C4D5E6F7"],
    )
    format: str | None = Field(
        None,
        description=(
            "What kind of tag this is, e.g. openprinttag, ntag, bambu, tigertag. "
            "Informational, free-form, and not validated against a fixed list."
        ),
        examples=["ntag"],
    )
    added: SpoolmanDateTime = Field(description="When the tag was linked. UTC Timezone.")

    @staticmethod
    def from_db(item: models.Tag) -> "Tag":
        """Create a new Pydantic tag object from a database tag object."""
        return Tag(uid=item.uid, format=item.format, added=item.added)


class Location(BaseModel):
    name: str = Field(description="Name of the location.", examples=["Storage Shelf A"])
    extra: dict[str, str] = Field(
        description=_extra_fields_description("location"),
    )


class LocationRef(BaseModel):
    id: int = Field(
        description=(
            "Stable id of the location. It is kept when the location is renamed, so a printed label stays valid."
        ),
    )
    name: str = Field(description="Name of the location.", examples=["Storage Shelf A"])


class Filament(BaseModel):
    id: int = Field(description="Unique internal ID of this filament type.")
    registered: SpoolmanDateTime = Field(description="When the filament was registered in the database. UTC Timezone.")
    name: str | None = Field(
        None,
        max_length=64,
        description=(
            "Filament name, to distinguish this filament type among others from the same vendor."
            "Should contain its color for example."
        ),
        examples=["PolyTerra™ Charcoal Black"],
    )
    vendor: Vendor | None = Field(None, description="The vendor of this filament type.")
    material: str | None = Field(
        None,
        max_length=64,
        description="The material of this filament, e.g. PLA.",
        examples=["PLA"],
    )
    price: float | None = Field(
        None,
        ge=0,
        description="The price of this filament in the system configured currency.",
        examples=[20.0],
    )
    density: float = Field(gt=0, description="The density of this filament in g/cm3.", examples=[1.24])
    diameter: float = Field(gt=0, description="The diameter of this filament in mm.", examples=[1.75])
    weight: float | None = Field(
        None,
        gt=0,
        description="The weight of the filament in a full spool, in grams.",
        examples=[1000],
    )
    spool_weight: float | None = Field(None, ge=0, description="The empty spool weight, in grams.", examples=[140])
    article_number: str | None = Field(
        None,
        max_length=64,
        description="Vendor article number, e.g. EAN, QR code, etc.",
        examples=["PM70820"],
    )
    comment: str | None = Field(
        None,
        max_length=1024,
        description="Free text comment about this filament type.",
        examples=[""],
    )
    settings_extruder_temp: int | None = Field(
        None,
        ge=0,
        description="Overridden extruder temperature, in °C.",
        examples=[210],
    )
    settings_bed_temp: int | None = Field(
        None,
        ge=0,
        description="Overridden bed temperature, in °C.",
        examples=[60],
    )
    color_hex: str | None = Field(
        None,
        min_length=6,
        max_length=8,
        description=(
            "Hexadecimal color code of the filament, e.g. FF0000 for red. Supports alpha channel at the end. "
            "If it's a multi-color filament, the multi_color_hexes field is used instead."
        ),
        examples=["FF0000"],
    )
    multi_color_hexes: str | None = Field(
        None,
        min_length=6,
        description=(
            "Hexadecimal color code of the filament, e.g. FF0000 for red. Supports alpha channel at the end. "
            "Specifying multiple colors separated by commas. "
            "Also set the multi_color_direction field if you specify multiple colors."
        ),
        examples=["FF0000,00FF00,0000FF"],
    )
    multi_color_direction: MultiColorDirection | None = Field(
        None,
        description=("Type of multi-color filament. Only set if the multi_color_hexes field is set."),
        examples=["coaxial", "longitudinal"],
    )
    external_id: str | None = Field(
        None,
        max_length=256,
        description=(
            "Set if this filament comes from an external database. This contains the ID in the external database."
        ),
        examples=["polymaker_pla_polysonicblack_1000_175"],
    )
    extra: dict[str, str] = Field(
        description=_extra_fields_description("filament"),
    )
    tags: list[Tag] = Field(
        default_factory=list,
        description=(
            "NFC/RFID tags that identify this filament type itself, rather than one spool of it. "
            "A tag identifies exactly one spool or filament, so a tag listed here is on no spool. "
            "Empty if none are linked."
        ),
    )

    @staticmethod
    def from_db(item: models.Filament) -> "Filament":
        """Create a new Pydantic filament object from a database filament object."""
        return Filament(
            id=item.id,
            registered=item.registered,
            name=item.name,
            vendor=Vendor.from_db(item.vendor) if item.vendor is not None else None,
            material=item.material,
            price=item.price,
            density=item.density,
            diameter=item.diameter,
            weight=item.weight,
            spool_weight=item.spool_weight,
            article_number=item.article_number,
            comment=item.comment,
            settings_extruder_temp=item.settings_extruder_temp,
            settings_bed_temp=item.settings_bed_temp,
            color_hex=_sanitize_color_hex(item.color_hex),
            multi_color_hexes=_sanitize_multi_color_hexes(item.multi_color_hexes),
            multi_color_direction=(
                MultiColorDirection(item.multi_color_direction) if item.multi_color_direction is not None else None
            ),
            external_id=item.external_id,
            extra={field.key: field.value for field in item.extra},
            tags=[Tag.from_db(tag) for tag in item.tags],
        )


class Spool(BaseModel):
    id: int = Field(description="Unique internal ID of this spool of filament.")
    registered: SpoolmanDateTime = Field(description="When the spool was registered in the database. UTC Timezone.")
    first_used: SpoolmanDateTime | None = Field(
        None,
        description="First logged occurence of spool usage. UTC Timezone.",
    )
    last_used: SpoolmanDateTime | None = Field(
        None,
        description="Last logged occurence of spool usage. UTC Timezone.",
    )
    filament: Filament = Field(description="The filament type of this spool.")
    price: float | None = Field(
        None,
        ge=0,
        description="The price of this spool in the system configured currency.",
        examples=[20.0],
    )
    remaining_weight: float | None = Field(
        default=None,
        ge=0,
        description=(
            "Estimated remaining weight of filament on the spool in grams. "
            "Only set if the filament type has a weight set."
        ),
        examples=[500.6],
    )
    initial_weight: float | None = Field(
        default=None,
        ge=0,
        description=("The initial weight, in grams, of the filament on the spool (net weight)."),
        examples=[1246],
    )
    spool_weight: float | None = Field(
        default=None,
        ge=0,
        description=("Weight of an empty spool (tare weight)."),
        examples=[246],
    )
    used_weight: float = Field(
        ge=0,
        description="Consumed weight of filament from the spool in grams.",
        examples=[500.3],
    )
    remaining_length: float | None = Field(
        default=None,
        ge=0,
        description=(
            "Estimated remaining length of filament on the spool in millimeters."
            " Only set if the filament type has a weight set."
        ),
        examples=[5612.4],
    )
    used_length: float = Field(
        ge=0,
        description="Consumed length of filament from the spool in millimeters.",
        examples=[50.7],
    )
    location: str | None = Field(
        None,
        max_length=64,
        description="Where this spool can be found.",
        examples=["Shelf A"],
    )
    lot_nr: str | None = Field(
        None,
        max_length=64,
        description="Vendor manufacturing lot/batch number of the spool.",
        examples=["52342"],
    )
    comment: str | None = Field(
        None,
        max_length=1024,
        description="Free text comment about this specific spool.",
        examples=[""],
    )
    archived: bool = Field(description="Whether this spool is archived and should not be used anymore.")
    extra: dict[str, str] = Field(
        description=_extra_fields_description("spool"),
    )
    tags: list[Tag] = Field(
        default_factory=list,
        description=(
            "NFC/RFID tags linked to this spool. A spool can carry more than one tag, e.g. when a "
            "vendor tag has been copied onto a blank sticker. Empty if none are linked."
        ),
    )

    @staticmethod
    def from_db(item: models.Spool) -> "Spool":
        """Create a new Pydantic spool object from a database spool object."""
        filament = Filament.from_db(item.filament)

        remaining_weight: float | None = None
        remaining_length: float | None = None

        if item.initial_weight is not None:
            remaining_weight = max(item.initial_weight - item.used_weight, 0)
            remaining_length = length_from_weight(
                weight=remaining_weight,
                density=filament.density,
                diameter=filament.diameter,
            )
        elif filament.weight is not None:
            remaining_weight = max(filament.weight - item.used_weight, 0)
            remaining_length = length_from_weight(
                weight=remaining_weight,
                density=filament.density,
                diameter=filament.diameter,
            )

        used_length = length_from_weight(
            weight=item.used_weight,
            density=filament.density,
            diameter=filament.diameter,
        )

        return Spool(
            id=item.id,
            registered=item.registered,
            first_used=item.first_used,
            last_used=item.last_used,
            filament=filament,
            price=item.price,
            initial_weight=item.initial_weight,
            spool_weight=item.spool_weight,
            used_weight=item.used_weight,
            used_length=used_length,
            remaining_weight=remaining_weight,
            remaining_length=remaining_length,
            location=item.location,
            lot_nr=item.lot_nr,
            comment=item.comment,
            archived=item.archived if item.archived is not None else False,
            extra={field.key: field.value for field in item.extra},
            tags=[Tag.from_db(tag) for tag in item.tags],
        )


class SpoolGroupPreviewSpool(BaseModel):
    """One spool in a filament group's preview: just enough to draw a fill-level pip."""

    id: int = Field(description="Spool ID.", examples=[3])
    remaining_weight: float | None = Field(
        None,
        description="Remaining filament weight in grams, as on the spool. Null when the initial weight is unknown.",
        examples=[750.0],
    )
    initial_weight: float | None = Field(
        None,
        description="Initial filament weight in grams, falling back to the filament's weight. Null when unknown.",
        examples=[1000.0],
    )


class SpoolGroupPreviewFilament(BaseModel):
    """One filament in a vendor group's preview: just enough to draw a color swatch."""

    id: int = Field(description="Filament ID.", examples=[7])
    color_hex: str | None = Field(None, description="Hexadecimal color code of the filament.", examples=["FF0000"])
    multi_color_hexes: str | None = Field(
        None,
        description="Comma-separated color codes of a multi-color filament.",
        examples=["FF0000,00FF00"],
    )
    multi_color_direction: MultiColorDirection | None = Field(
        None,
        description="Type of multi-color filament. Only set if multi_color_hexes is set.",
        examples=["coaxial"],
    )


class SpoolGroup(BaseModel):
    """A group of spools with server-computed aggregates.

    Returned by the ``/spool/group`` endpoint. Spools are grouped by one axis
    (``group_by``); the aggregates are computed over the matching spools of each
    group so the client can paginate whole groups without fetching every spool.
    """

    group_by: str = Field(
        description="The field the spools are grouped by.",
        examples=["filament"],
    )
    key: str | None = Field(
        None,
        description=(
            "The group key. For group_by=filament/vendor this is the entity ID as a string; for "
            "material/location and extra fields it is the value. Null when the grouped "
            "field is unset (e.g. spools with no location or a filament with no vendor)."
        ),
        examples=["12"],
    )
    spool_count: int = Field(description="Number of matching spools in this group.", examples=[6])
    in_use_count: int = Field(
        description="Number of matching spools that have been used (used_weight > 0).",
        examples=[2],
    )
    total_remaining_weight: float | None = Field(
        None,
        description="Sum of remaining filament weight across the group's matching spools, in grams.",
        examples=[3120.0],
    )
    last_used: SpoolmanDateTime | None = Field(
        None,
        description="Most recent last_used across the group's matching spools. UTC Timezone.",
    )
    filament: Filament | None = Field(
        None,
        description="The filament, embedded for group_by=filament so the header needs no extra request.",
    )
    vendor: Vendor | None = Field(
        None,
        description="The vendor, embedded for group_by=vendor.",
    )
    filament_count: int | None = Field(
        None,
        description=(
            "Only for group_by=vendor: the number of distinct filaments in the group. With "
            "include_empty=true that is every matching filament of the manufacturer, including "
            "those with no spools; otherwise it is the number of distinct filaments among the "
            "matching spools."
        ),
        examples=[4],
    )
    spools: list[SpoolGroupPreviewSpool] | None = Field(
        None,
        description=(
            "Only with preview=true and group_by=filament: up to 5 of the group's matching spools, by "
            "ascending ID. They are exactly the spools counted in spool_count."
        ),
    )
    filaments: list[SpoolGroupPreviewFilament] | None = Field(
        None,
        description=(
            "Only with preview=true and group_by=vendor: up to 4 of the manufacturer's filaments that "
            "match the filament filters, by name then ID, whether or not they have matching spools."
        ),
    )


class SearchResultSpool(BaseModel):
    """A spool that matched a search, with which field matched."""

    spool: Spool = Field(description="The matching spool.")
    match_field: str = Field(
        description=(
            "Which field matched the query: a native field name (e.g. 'comment', 'location', "
            "'lot_nr'), 'id' for an exact spool-id match, or 'extra.<key>' for an extra field."
        ),
        examples=["comment"],
    )


class SearchResultFilamentSpool(BaseModel):
    """A spool of a filament that matched a search, in the fields needed to offer it as a shortcut."""

    id: int = Field(description="Unique internal ID of this spool of filament.")
    remaining_weight: float | None = Field(
        default=None,
        ge=0,
        description=(
            "Estimated remaining weight of filament on the spool in grams. "
            "Only set if the spool or its filament type has a weight set."
        ),
        examples=[500.6],
    )
    location: str | None = Field(
        None,
        max_length=64,
        description="Where this spool can be found.",
        examples=["Shelf A"],
    )
    archived: bool = Field(description="Whether this spool is archived and should not be used anymore.")

    @staticmethod
    def from_db(item: "search.FilamentSpool", filament_weight: float | None) -> "SearchResultFilamentSpool":
        """Create the compact spool object, deriving its weight the way `Spool.from_db` does."""
        remaining_weight: float | None = None
        if item.initial_weight is not None:
            remaining_weight = max(item.initial_weight - item.used_weight, 0)
        elif filament_weight is not None:
            remaining_weight = max(filament_weight - item.used_weight, 0)

        return SearchResultFilamentSpool(
            id=item.id,
            remaining_weight=remaining_weight,
            location=item.location,
            archived=item.archived,
        )


class SearchResultFilament(BaseModel):
    """A filament that matched a search, with which field matched."""

    filament: Filament = Field(description="The matching filament.")
    match_field: str = Field(
        description=(
            "Which field matched the query: a native field name (e.g. 'name', 'material', "
            "'article_number', 'comment'), 'color' for a color-similarity match, or 'extra.<key>'."
        ),
        examples=["color"],
    )
    spools: list[SearchResultFilamentSpool] | None = Field(
        default=None,
        description=(
            "The filament's first spools, oldest id first, so a filament hit can be followed "
            "straight to one of its spools. Only present if spools_per_filament was requested. "
            "Obeys allow_archived like the rest of the response."
        ),
    )
    spool_count: int | None = Field(
        default=None,
        description=(
            "How many spools this filament has in total, of which `spools` holds at most "
            "spools_per_filament. Only present if spools_per_filament was requested."
        ),
        examples=[3],
    )


class SearchResultVendor(BaseModel):
    """A vendor that matched a search, with which field matched."""

    vendor: Vendor = Field(description="The matching vendor.")
    match_field: str = Field(
        description="Which field matched the query: 'name', 'comment', or 'extra.<key>'.",
        examples=["name"],
    )


class SearchResults(BaseModel):
    """Categorized results of a cross-entity search."""

    spools: list[SearchResultSpool] = Field(description="Matching spools, best matches first.")
    filaments: list[SearchResultFilament] = Field(description="Matching filaments, best matches first.")
    vendors: list[SearchResultVendor] = Field(description="Matching vendors, best matches first.")
    is_color_query: bool = Field(
        description=(
            "Whether the query was recognized as a color (hex code or CSS color name), in which case "
            "the filament results include color-similarity matches and a threshold slider is relevant."
        ),
        examples=[False],
    )


class TagDecodedInfo(BaseModel):
    """A best-effort read of a scanned tag's own contents, for a format Spoolman can decode.

    Purely informational. Nothing here is applied to any spool automatically -- in particular
    `used_weight` is shown so a person can act on it, but a tag's self-reported usage is never
    trusted enough to silently overwrite tracked weight. Confirm it via a `measure` or `use`
    call on the matched spool if it should.

    Field names follow the rest of the API; they are part of a released endpoint, so renaming
    them later would be a breaking change.
    """

    material_class: str | None = Field(None, examples=["FFF"], description="FFF (filament) or SLA (resin).")
    material: str | None = Field(None, examples=["PLA"])
    name: str | None = Field(None, examples=["PLA Galaxy Black"])
    vendor_name: str | None = Field(None, examples=["Prusament"])
    article_number: str | None = Field(None, examples=["8435008400000"], description="Vendor GTIN, as text.")
    color_hex: str | None = Field(None, examples=["1122FF"])
    diameter: float | None = Field(None, examples=[1.75])
    density: float | None = Field(None, examples=[1.24])
    weight: float | None = Field(
        None,
        description="Nominal full net weight of the filament, in grams.",
        examples=[1000.0],
    )
    initial_weight: float | None = Field(
        None,
        description="Measured net weight on this roll, in grams, if the tag carries one.",
        examples=[998.5],
    )
    spool_weight: float | None = Field(
        None,
        description="Tare weight of the empty spool, in grams, if the tag carries one.",
        examples=[140.0],
    )
    used_weight: float | None = Field(
        None,
        description=(
            "Weight already used from this spool, per the tag. Informational only -- see the "
            "class docstring; this is never applied to the spool automatically."
        ),
        examples=[123.4],
    )
    extruder_temp: int | None = Field(None, description="Print temperature in °C.", examples=[215])
    bed_temp: int | None = Field(None, description="Bed temperature in °C.", examples=[60])
    instance_uuid: str | None = Field(
        None,
        description="Identifies this specific roll. Not the product, and not stored on the filament.",
    )


class TagScan(BaseModel):
    """One tag read reported by a reader-side agent.

    Scans are ephemeral: they are broadcast to the scan websockets and never stored. The
    match is resolved server-side and included, so an agent that ignores websockets
    entirely can use the scan endpoint as a one-shot lookup.
    """

    uid: str = Field(
        description="The scanned tag's UID, normalized to uppercase hexadecimal with separators stripped.",
        examples=["04A2B3C4D5E6F7"],
    )
    reader_id: str = Field(
        description=(
            "Which reader reported the scan. Either the id the agent sent, or one derived from its "
            "network address when it sent none."
        ),
        examples=["printer-voron"],
    )
    name: str | None = Field(
        None,
        description="Human-readable name for the reader, if it sent one.",
        examples=["Voron spool holder"],
    )
    format: str | None = Field(
        None,
        description="What kind of tag this is, if the agent could tell.",
        examples=["ntag"],
    )
    payload_b64: str | None = Field(
        None,
        description=(
            "The tag's raw contents, base64-encoded, if the agent read them. Carried through "
            "untouched into the broadcast. For a format Spoolman can decode (see `decoded`), it is "
            "also decoded server-side; that never changes what is broadcast here."
        ),
    )
    matched_spool_id: int | None = Field(
        None,
        description=(
            "The spool this tag is linked to, or null if it is not linked to a spool: either the tag "
            "is not known to Spoolman, or it identifies a filament (see matched_filament_id)."
        ),
        examples=[42],
    )
    spool: Spool | None = Field(
        None,
        description="The matched spool, so a client needs no follow-up request. Null unless a spool matched.",
    )
    matched_filament_id: int | None = Field(
        None,
        description=(
            "The filament this tag is linked to, or null if it is not linked to a filament. A tag "
            "linked to a spool leaves this null; that spool's filament is inside `spool`."
        ),
        examples=[7],
    )
    filament: Filament | None = Field(
        None,
        description="The matched filament, so a client needs no follow-up request. Null unless a filament matched.",
    )
    decoded: TagDecodedInfo | None = Field(
        None,
        description=(
            "The tag's own contents, decoded server-side, if `format` names a format Spoolman knows "
            "how to read and `payload_b64` parsed successfully. Null otherwise -- including for a "
            "recognized but unparseable payload, which is not reported as an error."
        ),
    )
    created: bool = Field(
        default=False,
        description=(
            "Whether this scan just created a new spool from decoded tag contents and linked the tag "
            "to it. Only possible when the request set `create: true` on an otherwise-unmatched, "
            "successfully decoded tag."
        ),
        examples=[False],
    )


class TagReader(BaseModel):
    """A reader that has reported a scan recently.

    The registry is in-memory and is not persisted: a reader reappears the moment it
    scans again, and the list is empty after a restart until one does.
    """

    reader_id: str = Field(description="The reader's id.", examples=["printer-voron"])
    name: str | None = Field(
        None,
        description="Human-readable name for the reader, if it has sent one.",
        examples=["Voron spool holder"],
    )
    last_seen: SpoolmanDateTime = Field(description="When this reader last reported a scan. UTC Timezone.")
    last_uid: str | None = Field(
        None,
        description=(
            "The last tag UID this reader reported, normalized. Lets a client offer what is "
            "already on the reader instead of waiting for another tap. Null if the reader has "
            "not scanned since the server started."
        ),
        examples=["04A2B3C4D5E6F7"],
    )


class Info(BaseModel):
    version: str = Field(examples=["0.7.0"])
    debug_mode: bool = Field(examples=[False])
    automatic_backups: bool = Field(examples=[True])
    data_dir: str = Field(examples=["/home/app/.local/share/spoolman"])
    logs_dir: str = Field(examples=["/home/app/.local/share/spoolman"])
    backups_dir: str = Field(examples=["/home/app/.local/share/spoolman/backups"])
    db_type: str = Field(examples=["sqlite"])
    external_db_name: str = Field(
        description="Display name for the external filament library, configurable via EXTERNAL_DB_NAME.",
        examples=["SpoolmanDB"],
    )
    git_commit: str | None = Field(None, examples=["a1b2c3d"])
    build_date: SpoolmanDateTime | None = Field(None, examples=["2021-01-01T00:00:00Z"])
    latest_version: str | None = Field(
        None,
        description=(
            "Latest Spoolman release on GitHub. Null until the server has checked, "
            "or if the check is disabled via SPOOLMAN_UPDATE_CHECK."
        ),
        examples=["0.28.0"],
    )
    update_available: bool = Field(
        default=False,
        description="True if latest_version is newer than the running version.",
        examples=[False],
    )
    features: list[str] | None = Field(
        None,
        description=(
            "FiloQ Spoolman: the names of the optional features this server supports. Absent on original "
            "Spoolman. See GET /capabilities for their versions."
        ),
        examples=[["spool_history", "statistics"]],
    )


class Capabilities(BaseModel):
    server: str = Field(description="The server implementation.", examples=["filoq-spoolman"])
    version: str = Field(description="The server version.", examples=["0.32.0"])
    api_version: str = Field(
        description="Version of this capability document. The major number changes only on incompatible changes.",
        examples=["1.0"],
    )
    features: dict[str, int] = Field(
        description=(
            "Supported features and the version of each feature's API. A feature that is absent is not supported."
        ),
        examples=[{"spool_history": 1, "statistics": 1}],
    )


class HealthCheck(BaseModel):
    status: str = Field(examples=["healthy"])


class BackupResponse(BaseModel):
    path: str = Field(
        description="Path to the created backup file.",
        examples=["/home/app/.local/share/spoolman/backups/spoolman.db"],
    )
    created: bool = Field(
        default=True,
        description=(
            "Whether this call wrote a new backup. False means an existing one was returned "
            "instead, either because the database has not changed since it was taken or because "
            "one was made very recently. Rotating discards the oldest restore point, so it is "
            "deliberately not done more often than necessary."
        ),
        examples=[True],
    )


class EventType(str, Enum):
    """Event types."""

    ADDED = "added"
    UPDATED = "updated"
    DELETED = "deleted"
    # Only ever emitted on the dedicated scan websockets (see TagScanEvent), never on the
    # entity ones, so no existing consumer can receive it.
    SCANNED = "scanned"


class Event(BaseModel):
    """Event."""

    type: EventType = Field(description="Event type.")
    resource: str = Field(description="Resource type.")
    date: SpoolmanDateTime = Field(description="When the event occured. UTC Timezone.")
    payload: BaseModel


class SpoolEvent(Event):
    """Event."""

    payload: Spool = Field(description="Updated spool.")
    resource: Literal["spool"] = Field(description="Resource type.")


class FilamentEvent(Event):
    """Event."""

    payload: Filament = Field(description="Updated filament.")
    resource: Literal["filament"] = Field(description="Resource type.")


class VendorEvent(Event):
    """Event."""

    payload: Vendor = Field(description="Updated vendor.")
    resource: Literal["vendor"] = Field(description="Resource type.")


class SettingEvent(Event):
    """Event."""

    payload: SettingKV = Field(description="Updated setting.")
    resource: Literal["setting"] = Field(description="Resource type.")


class TagScanEvent(Event):
    """A tag was scanned by a reader.

    Travels ONLY on the dedicated scan websockets, which are a separate subscription tree
    from the entity ones. It therefore never reaches the root /api/v1/ websocket, whose
    subscribers asked to hear about changes to data -- and a scan changes nothing.
    """

    payload: TagScan = Field(description="The scan.")
    resource: Literal["tag_scan"] = Field(description="Resource type.")


#
# Authentication.
#
# These describe the /auth endpoints. They are additive: nothing above changes shape,
# and none of this is reachable in a meaningful way unless SPOOLMAN_AUTH_ENABLED is set.
#

# Short enough to stay usable for a homelab instance, long enough that the lockout in
# spoolman/database/auth_user.py is the binding constraint rather than the search space.
MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 1024
MAX_USERNAME_LENGTH = 64
MAX_DISPLAY_NAME_LENGTH = 128


class AuthOidcConfig(BaseModel):
    """OIDC provider advertisement. Phase 3; always absent for now."""

    enabled: bool = Field(default=False, description="Whether an OIDC provider is configured.")
    name: str | None = Field(default=None, description="Display name for the sign-in button.")


class AuthConfig(BaseModel):
    """What a client needs to know before anyone has signed in."""

    enabled: bool = Field(description="Whether authentication is enforced on this instance.")
    setup_required: bool = Field(
        description="Whether this instance is unclaimed. When true, anyone may claim ownership.",
    )
    anonymous_read: bool = Field(description="Whether unauthenticated clients may read.")
    oidc: AuthOidcConfig = Field(default_factory=AuthOidcConfig, description="OIDC provider info.")
    mtls: bool = Field(default=False, description="Whether client certificates are accepted. Phase 5.")


class AuthUserInfo(BaseModel):
    """A user account, as shown to itself or an administrator."""

    id: int = Field(description="Unique internal ID of this user.")
    username: str = Field(description="Username, stored lowercased.")
    display_name: str | None = Field(default=None, description="Friendly name, if set.")
    level: str = Field(description="Permission level: read, edit or manage.", examples=["edit"])
    is_admin: bool = Field(description="Whether this user administers other users.")
    is_owner: bool = Field(description="Whether this user owns the instance.")
    is_active: bool = Field(default=True, description="Whether the account may sign in at all.")
    must_change_password: bool = Field(description="Whether a password change is required.")

    @staticmethod
    def from_db(user: models.AuthUser) -> "AuthUserInfo":
        """Create a Pydantic user object from a database user object."""
        return AuthUserInfo(
            id=user.id,
            username=user.username,
            display_name=user.display_name,
            level=user.level,
            is_admin=user.is_admin,
            is_owner=user.is_owner,
            is_active=user.is_active,
            must_change_password=user.must_change_password,
        )


class AuthSessionInfo(BaseModel):
    """The caller's current standing.

    Always answers rather than rejecting, so a signed-out client can tell "no session"
    apart from "server unreachable" without treating a 401 as an error.
    """

    authenticated: bool = Field(description="Whether a user is signed in.")
    anonymous: bool = Field(description="Whether access comes from the anonymous-read setting.")
    level: str = Field(description="Effective permission level. 'manage' when auth is disabled.")
    is_admin: bool = Field(description="Whether the caller administers other users.")
    is_owner: bool = Field(description="Whether the caller owns the instance.")
    can_edit_workflows: bool = Field(
        default=False,
        description=(
            "Whether the caller may create and change workflows: an administrator, or an API key an "
            "administrator allowed to."
        ),
    )
    can_edit_sensors: bool = Field(
        default=False,
        description=(
            "Whether the caller may set up sensor sources and assignments: an administrator, or an API key "
            "an administrator allowed to."
        ),
    )
    user: AuthUserInfo | None = Field(default=None, description="The signed-in user, if any.")


class LoginRequest(BaseModel):
    """Credentials for a sign-in attempt."""

    username: str = Field(min_length=1, max_length=MAX_USERNAME_LENGTH, description="Username.")
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH, description="Password.")
    remember: bool = Field(default=False, description="Whether the session should outlive the browser session.")


class SetupRequest(BaseModel):
    """The owner account to create when claiming an unclaimed instance."""

    username: str = Field(min_length=1, max_length=MAX_USERNAME_LENGTH, description="Username for the owner.")
    password: str = Field(
        min_length=MIN_PASSWORD_LENGTH,
        max_length=MAX_PASSWORD_LENGTH,
        description="Password for the owner.",
    )
    display_name: str | None = Field(default=None, max_length=MAX_DISPLAY_NAME_LENGTH, description="Friendly name.")


class PasswordChangeRequest(BaseModel):
    """A request to replace one's own password."""

    current_password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH, description="The current password.")
    new_password: str = Field(
        min_length=MIN_PASSWORD_LENGTH,
        max_length=MAX_PASSWORD_LENGTH,
        description="The new password.",
    )


#
# Authentication, phase 2: API keys, user administration and the audit log.
#

MAX_KEY_NAME_LENGTH = 64
MAX_AUDIT_EVENT_LENGTH = 64

# The longest an API key may be issued for. Mirrors
# spoolman.database.auth_api_key.MAX_EXPIRY_DAYS; validated here so a bad value is a 422
# from the schema rather than a database error.
MAX_KEY_EXPIRY_DAYS = 3650


class AuthApiKeyInfo(BaseModel):
    """An API key, as shown to its owner.

    Never carries the secret. The complete key exists in a readable form exactly once,
    in the response to the request that created it.
    """

    id: int = Field(description="Unique internal ID of this key.")
    name: str = Field(description="The label its owner gave it.")
    level: str = Field(description="Permission level the key was issued with.", examples=["edit"])
    effective_level: str = Field(
        description="What the key can actually do right now, after capping against its owner's level.",
        examples=["read"],
    )
    prefix: str = Field(description="The public half of the key, enough to recognise it in a log.")
    created: SpoolmanDateTime = Field(description="When the key was issued.")
    expires: SpoolmanDateTime | None = Field(default=None, description="When the key stops working, if ever.")
    last_used: SpoolmanDateTime | None = Field(
        default=None,
        description="When the key was last accepted. Updated at most once every few minutes.",
    )
    revoked: bool = Field(description="Whether the key has been withdrawn.")
    expired: bool = Field(description="Whether the key's expiry has passed.")
    edit_workflows: bool = Field(
        default=False,
        description=(
            "Whether the key may create and change workflows. Only takes effect while its owner is an "
            "administrator and the key has the manage level."
        ),
    )
    edit_sensors: bool = Field(
        default=False,
        description=(
            "Whether the key may set up sensor sources and assignments. Only takes effect while its owner is "
            "an administrator and the key has the manage level."
        ),
    )

    @staticmethod
    def from_db(key: models.AuthApiKey, owner_level: str) -> "AuthApiKeyInfo":
        """Create a Pydantic API key object from a database API key object."""
        return AuthApiKeyInfo(
            id=key.id,
            name=key.name,
            level=key.level,
            effective_level=str(apikey.effective_level(parse_level(key.level), parse_level(owner_level))),
            prefix=key.prefix,
            created=key.created,
            expires=key.expires,
            last_used=key.last_used,
            revoked=key.revoked,
            expired=key.expires is not None and key.expires <= datetime.utcnow(),
            edit_workflows=bool(key.edit_workflows),
            edit_sensors=bool(key.edit_sensors),
        )


class AuthApiKeyCreated(BaseModel):
    """A newly issued API key, including the secret."""

    key: str = Field(description="The complete key. Shown once and never again; store it now.")
    info: AuthApiKeyInfo = Field(description="The key's metadata, as it will appear in listings.")


class ApiKeyCreateRequest(BaseModel):
    """A request to issue an API key."""

    name: str = Field(min_length=1, max_length=MAX_KEY_NAME_LENGTH, description="A label, to tell keys apart.")
    level: str = Field(
        description="Permission level to issue at. May not exceed the creator's own level.",
        examples=["edit"],
    )
    expires_days: int | None = Field(
        default=None,
        ge=1,
        le=MAX_KEY_EXPIRY_DAYS,
        description="How many days the key should live for. Omit for a key that never expires.",
    )
    edit_workflows: bool = Field(
        default=False,
        description=(
            "Allow the key to create and change workflows, which API keys otherwise cannot. Only for "
            "administrators. The FiloQ app asks for this for the key it signs in with."
        ),
    )
    edit_sensors: bool = Field(
        default=False,
        description=(
            "Allow the key to set up sensor sources (with their credentials) and assignments, which API keys "
            "otherwise cannot. Only for administrators. The FiloQ app asks for this for the key it signs in with."
        ),
    )


class ApiKeyUpdateRequest(BaseModel):
    """A change to an existing API key. Fields left out stay as they are."""

    level: str | None = Field(
        default=None,
        description="New permission level. May not exceed the caller's own level. The key itself stays the same.",
        examples=["read"],
    )
    edit_workflows: bool | None = Field(
        default=None,
        description="Allow or stop the key creating and changing workflows. Allowing it is only for administrators.",
    )
    edit_sensors: bool | None = Field(
        default=None,
        description="Allow or stop the key setting up sensors. Allowing it is only for administrators.",
    )


class AuthUserCreateRequest(BaseModel):
    """An account for an administrator to create."""

    username: str = Field(min_length=1, max_length=MAX_USERNAME_LENGTH, description="Username, stored lowercased.")
    password: str | None = Field(
        default=None,
        min_length=MIN_PASSWORD_LENGTH,
        max_length=MAX_PASSWORD_LENGTH,
        description="Initial password. Omit to have one generated and returned once.",
    )
    display_name: str | None = Field(default=None, max_length=MAX_DISPLAY_NAME_LENGTH, description="Friendly name.")
    level: str = Field(default="read", description="Permission level to grant.", examples=["edit"])
    is_admin: bool = Field(default=False, description="Whether the account administers other users.")
    must_change_password: bool = Field(
        default=True,
        description="Whether the user must choose a new password at next sign-in.",
    )


class AuthUserUpdateRequest(BaseModel):
    """Changes to an existing account. Omitted fields are left alone."""

    display_name: str | None = Field(default=None, max_length=MAX_DISPLAY_NAME_LENGTH, description="Friendly name.")
    level: str | None = Field(default=None, description="Permission level to grant.", examples=["manage"])
    is_admin: bool | None = Field(default=None, description="Whether the account administers other users.")
    is_active: bool | None = Field(default=None, description="Whether the account may sign in at all.")


class AuthPasswordResetRequest(BaseModel):
    """An administrator's replacement of somebody else's password."""

    password: str | None = Field(
        default=None,
        min_length=MIN_PASSWORD_LENGTH,
        max_length=MAX_PASSWORD_LENGTH,
        description="The new password. Omit to have one generated and returned once.",
    )
    must_change_password: bool = Field(
        default=True,
        description="Whether the user must choose a new password at next sign-in.",
    )


class AuthUserCreated(BaseModel):
    """A newly created account, with its password if one was generated."""

    user: AuthUserInfo = Field(description="The account.")
    password: str | None = Field(
        default=None,
        description="The generated password, present only when the caller did not supply one. Shown once.",
    )


class AuthAuditEntry(BaseModel):
    """One line of the audit trail."""

    id: int = Field(description="Unique internal ID of this entry.")
    date: SpoolmanDateTime = Field(description="When it happened, in UTC.")
    event: str = Field(description="What happened.", examples=["login.success"])
    actor_user_id: int | None = Field(default=None, description="Which account acted, if it still exists.")
    actor_username: str | None = Field(default=None, description="That account's username, resolved for display.")
    actor_kind: str = Field(description="How the actor was authenticated.", examples=["user"])
    target: str | None = Field(default=None, description="What was acted on.")
    ip: str | None = Field(default=None, description="Where the request came from.")
    user_agent: str | None = Field(default=None, description="What the request identified itself as.")
    detail: dict | None = Field(default=None, description="Anything else worth keeping.")

    @staticmethod
    def from_db(entry: models.AuthAuditLog, actor_username: str | None = None) -> "AuthAuditEntry":
        """Create a Pydantic audit entry from a database audit entry."""
        detail = None
        if entry.detail:
            try:
                parsed = json.loads(entry.detail)
            except ValueError:
                # A row written by a future version, or corrupted. Showing the raw text
                # beats dropping the entry: the point of an audit log is that entries do
                # not silently vanish.
                parsed = {"raw": entry.detail}
            detail = parsed if isinstance(parsed, dict) else {"value": parsed}
        return AuthAuditEntry(
            id=entry.id,
            date=entry.date,
            event=entry.event,
            actor_user_id=entry.actor_user_id,
            actor_username=actor_username,
            actor_kind=entry.actor_kind,
            target=entry.target,
            ip=entry.ip,
            user_agent=entry.user_agent,
            detail=detail,
        )


class SpoolHistoryEvent(BaseModel):
    id: int = Field(description="Unique ID of the history entry.")
    date: SpoolmanDateTime = Field(description="When it happened. UTC Timezone.")
    date_end: SpoolmanDateTime | None = Field(
        None,
        description="For merged consumption reports: when the last report arrived. UTC Timezone.",
    )
    spool_id: int | None = Field(None, description="The spool. Null once the spool was deleted.")
    spool_label: str | None = Field(
        None,
        description="Name of the spool: id, vendor, filament name and material. Kept for a deleted spool.",
    )
    filament_id: int | None = Field(None, description="The spool's filament at the time.")
    event_type: str = Field(
        description=(
            "created, consumed, measured, weight_corrected, refilled, location_changed, filament_changed, "
            "price_changed, field_changed, extra_changed, archived, unarchived, deleted, tag_linked, tag_unlinked, "
            "dried or note."
        ),
        examples=["consumed"],
    )
    category: str = Field(
        description=(
            "consumption, correction, stocktake, refill, movement, master_data, lifecycle, tag, drying or note. "
            "Only consumption counts as filament used."
        ),
        examples=["consumption"],
    )
    field: str | None = Field(None, description="The attribute that changed, e.g. location or an extra field key.")
    old_value: Any = Field(None, description="The value before.")
    new_value: Any = Field(None, description="The value after.")
    weight_delta: float | None = Field(None, description="Change of the remaining filament weight, grams.")
    consumed: float | None = Field(None, description="Filament used, grams. Only for consumption.")
    cost: float | None = Field(None, description="Value of the filament used.")
    currency: str | None = Field(None, description="Currency of `cost`.")
    remaining_weight: float | None = Field(None, description="Remaining filament afterwards, grams.")
    location: str | None = Field(None, description="The spool's location at the time.")
    source: str = Field(
        description="Where the change came from: web, filoq-app, moonraker, octoprint, scale, stocktake, import, ...",
        examples=["moonraker"],
    )
    actor_kind: str | None = Field(None, description="user, apikey, anonymous or disabled (no sign-in).")
    actor_name: str | None = Field(None, description="The user, or the API key's name.")
    client: str | None = Field(None, description="The client's user agent.")
    printer: str | None = Field(None, description="The printer, when known.")
    job: str | None = Field(None, description="The print job, when known.")
    comment: str | None = Field(None, description="A comment.")
    batch_id: str | None = Field(None, description="Groups the entries of one import or bulk change.")
    merged_count: int = Field(1, description="How many consumption reports this entry holds.")

    @staticmethod
    def from_db(item: "Any") -> "SpoolHistoryEvent":  # noqa: ANN401
        """Create a new Pydantic object from a database object."""
        from spoolman.database.spool_event import decode  # noqa: PLC0415

        return SpoolHistoryEvent(
            id=item.id,
            date=item.date,
            date_end=item.date_end,
            spool_id=item.spool_id,
            spool_label=item.spool_label,
            filament_id=item.filament_id,
            event_type=item.event_type,
            category=item.category,
            field=item.field,
            old_value=decode(item.old_value),
            new_value=decode(item.new_value),
            weight_delta=item.weight_delta,
            consumed=item.consumed,
            cost=item.cost,
            currency=item.currency,
            remaining_weight=item.remaining_weight,
            location=item.location,
            source=item.source,
            actor_kind=item.actor_kind,
            actor_name=item.actor_name,
            client=item.client,
            printer=item.printer,
            job=item.job,
            comment=item.comment,
            batch_id=item.batch_id,
            merged_count=item.merged_count or 1,
        )


class WeightPoint(BaseModel):
    date: SpoolmanDateTime = Field(description="UTC Timezone.")
    remaining_weight: float = Field(description="Remaining filament, grams.")


class SpoolHistorySummary(BaseModel):
    spool_id: int
    history_since: SpoolmanDateTime | None = Field(
        None,
        description="When this server started recording history. Earlier changes are unknown.",
    )
    complete: bool = Field(
        description="True when the spool was created after history_since, so its history is complete.",
    )
    event_count: int
    first_event: SpoolmanDateTime | None = None
    last_event: SpoolmanDateTime | None = None
    consumed: float = Field(description="Recorded consumption, grams.")
    consumed_per_day: float | None = Field(
        None, description="Average recorded consumption per day since the first entry."
    )
    weight_change_by_category: dict[str, float] = Field(
        description="Net change of the remaining weight per category, grams.",
    )
    consumed_by_source: dict[str, float]
    consumed_by_printer: dict[str, float]
    consumed_cost: dict[str, float] = Field(description="Value of the recorded consumption per currency.")
    weight_series: list[WeightPoint] = Field(description="Remaining weight after each entry, at most 1000 points.")


class SpoolHistoryCreate(BaseModel):
    event_type: str = Field(description="dried or note.", examples=["dried"])
    date: datetime | None = Field(None, description="When it happened. Defaults to now.")
    comment: str | None = Field(None, max_length=1024)


class SpoolHistoryCommentUpdate(BaseModel):
    comment: str | None = Field(None, max_length=1024, description="The new comment. Null removes it.")


class NotificationDeliveryOut(BaseModel):
    id: int
    channel_id: int
    channel_name: str | None = None
    status: str = Field(description="pending, digest (waiting for the daily digest), sent, failed or skipped.")
    attempts: int
    next_attempt: SpoolmanDateTime | None = None
    last_error: str | None = Field(None, description="The last error, with credentials removed.")
    created: SpoolmanDateTime
    sent: SpoolmanDateTime | None = None


class NotificationOut(BaseModel):
    id: int
    created: SpoolmanDateTime
    event_type: str = Field(
        description=(
            "low_stock, spool_low, spool_empty, stocktake_due, drying_due, weight_deviation, update_available, "
            "backup_succeeded, backup_failed or integration_failed."
        ),
    )
    severity: str = Field(description="info, warning or error.")
    title: str = Field(description="Rendered in the notification_language setting.")
    message: str
    active: bool = Field(description="For conditions: whether it still holds.")
    resolved: SpoolmanDateTime | None = None
    entity_type: str | None = Field(None, description="spool, filament or location.")
    entity_id: int | None = None
    data: dict[str, Any] = Field(description="Message parameters, for clients that render their own text.")
    read: bool = Field(description="Whether the calling user has read it.")
    deliveries: list[NotificationDeliveryOut] | None = Field(
        None,
        description="Delivery status per channel. Only for administrators, and only when asked for.",
    )

    @staticmethod
    def from_db(item: "Any", *, read: bool) -> "NotificationOut":  # noqa: ANN401
        """Create a new Pydantic object from a database object."""
        try:
            data = json.loads(item.data) if item.data else {}
        except ValueError:
            data = {}
        return NotificationOut(
            id=item.id,
            created=item.created,
            event_type=item.event_type,
            severity=item.severity,
            title=item.title,
            message=item.message,
            active=item.active,
            resolved=item.resolved,
            entity_type=item.entity_type,
            entity_id=item.entity_id,
            data=data if isinstance(data, dict) else {},
            read=read,
        )


class NotificationEvent(Event):
    """Event."""

    resource: Literal["notification"] = Field(description="Resource type.")
    payload: NotificationOut = Field(description="The new notification.")


class NotificationSummary(BaseModel):
    unread: int = Field(description="Unread notifications of the calling user, muted events excluded.")
    active: int = Field(description="Conditions that hold now.")
    unread_by_severity: dict[str, int]


class NotificationProviderField(BaseModel):
    key: str
    kind: str = Field(description="text, url, number, select, list, password or boolean.")
    required: bool
    secret: bool = Field(description="Stored encrypted and never returned.")
    default: Any = None
    options: list[str] = Field(default_factory=list)


class NotificationProviderOut(BaseModel):
    name: str
    fields: list[NotificationProviderField]


class NotificationEventInfo(BaseModel):
    name: str
    severity: str
    condition: bool = Field(description="True for conditions, reported once until they clear.")
    enabled: bool = Field(description="Whether the event is switched on for this server.")


class NotificationChannelOut(BaseModel):
    id: int
    name: str
    provider: str
    enabled: bool
    config: dict[str, Any] = Field(description="The settings that are not secret.")
    secrets_set: list[str] = Field(description="Which secret fields have a value. The values are never returned.")
    secrets_readable: bool = Field(
        description="False when the stored secrets cannot be decrypted (the instance key changed): enter them again.",
    )
    events: list[str] | None = Field(None, description="Event types sent to this channel. Null for all.")
    min_severity: str
    mode: str = Field(description="instant or digest.")
    digest_hour: int
    created: SpoolmanDateTime
    last_success: SpoolmanDateTime | None = None
    last_error: str | None = None
    last_error_at: SpoolmanDateTime | None = None
    last_digest: SpoolmanDateTime | None = None


class NotificationChannelCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    provider: str
    enabled: bool = True
    config: dict[str, Any] = Field(default_factory=dict)
    secrets: dict[str, Any] = Field(default_factory=dict, description="Credentials. Never returned.")
    events: list[str] | None = None
    min_severity: str = "info"
    mode: str = "instant"
    digest_hour: int = Field(8, ge=0, le=23)


class NotificationChannelUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=64)
    enabled: bool | None = None
    config: dict[str, Any] | None = None
    secrets: dict[str, Any] | None = Field(
        None,
        description="Only the keys given change; a key set to null or empty is removed.",
    )
    events: list[str] | None = None
    min_severity: str | None = None
    mode: str | None = None
    digest_hour: int | None = Field(None, ge=0, le=23)


class NotificationTestResult(BaseModel):
    ok: bool
    error: str | None = Field(None, description="Why it failed, with credentials removed.")


class NotificationPreferences(BaseModel):
    muted_events: list[str] = Field(description="Event types the calling user does not want to see.")


class NotificationThresholdOut(BaseModel):
    id: int
    scope: str = Field(description="spool, filament or material.")
    scope_key: str = Field(description="The spool or filament id, or the material (lowercase).")
    low_weight: float = Field(description="Grams.")


class NotificationThresholdIn(BaseModel):
    scope: str = Field(description="spool, filament or material.")
    scope_key: str = Field(min_length=1, max_length=64)
    low_weight: float = Field(ge=0, le=100000, description="Grams.")


class NotificationEvaluateResult(BaseModel):
    created: int
    resolved: int
    active: int
