"""Settings that can be changed by the user.

All settings are JSON encoded and stored in the database.
"""

import json
from dataclasses import dataclass
from enum import Enum


class SettingType(Enum):
    """The type of a setting."""

    BOOLEAN = "boolean"
    NUMBER = "number"
    STRING = "string"
    ARRAY = "array"
    OBJECT = "object"


@dataclass
class SettingDefinition:
    """A setting that can be changed by the user."""

    key: str
    type: SettingType
    default: str

    def validate_type(self, value: str) -> None:  # noqa: C901
        """Validate that the value has the correct type."""
        obj = json.loads(value)
        if self.type == SettingType.BOOLEAN:
            if not isinstance(obj, bool):
                raise ValueError(f"Setting {self.key} must be a boolean.")
        elif self.type == SettingType.NUMBER:
            if not isinstance(obj, (int, float)):
                raise ValueError(f"Setting {self.key} must be a number.")
        elif self.type == SettingType.STRING:
            if not isinstance(obj, str):
                raise ValueError(f"Setting {self.key} must be a string.")
        elif self.type == SettingType.ARRAY:
            if not isinstance(obj, list):
                raise ValueError(f"Setting {self.key} must be an array.")
        elif self.type == SettingType.OBJECT:  # noqa: SIM102
            if not isinstance(obj, dict):
                raise ValueError(f"Setting {self.key} must be an object.")


SETTINGS: dict[str, SettingDefinition] = {}


def register_setting(key: str, typ: SettingType, default: str) -> None:
    """Register a setting."""
    SETTINGS[key] = SettingDefinition(key, typ, default)


def parse_setting(key: str) -> SettingDefinition:
    """Parse a setting key."""
    if key not in SETTINGS:
        raise ValueError(f"Setting {key} does not exist.")
    return SETTINGS[key]


register_setting("currency", SettingType.STRING, json.dumps("EUR"))
register_setting("round_prices", SettingType.BOOLEAN, json.dumps(obj=False))
# Archive a spool when consumption, a weighing or a weight correction takes it to 0 g. See
# spoolman.database.spool._archive_if_emptied for what does and does not count.
register_setting("auto_archive_empty_spools", SettingType.BOOLEAN, json.dumps(obj=False))
# With auto_archive_empty_spools on: archive a spool already when it falls below this many grams,
# and write off what is left on it (a "written_off" history entry takes it to 0 g). 0: only at 0 g.
register_setting("auto_archive_below_weight", SettingType.NUMBER, json.dumps(0))
register_setting("print_presets", SettingType.ARRAY, json.dumps([]))
register_setting("label_designs", SettingType.ARRAY, json.dumps([]))
# The id of the label design the labels page opens on and "Add & print label" prints with. Kept
# apart from label_designs so choosing it never rewrites a design. "": none chosen.
register_setting("label_default_design", SettingType.STRING, json.dumps(""))

register_setting("extra_fields_vendor", SettingType.ARRAY, json.dumps([]))
register_setting("extra_fields_filament", SettingType.ARRAY, json.dumps([]))
register_setting("extra_fields_spool", SettingType.ARRAY, json.dumps([]))
register_setting("extra_fields_location", SettingType.ARRAY, json.dumps([]))
# Extra fields whose values are copied to each other: entity type to a list of links. See
# spoolman.extra_field_links.
register_setting("extra_field_links", SettingType.OBJECT, json.dumps({}))
register_setting("base_url", SettingType.STRING, json.dumps(""))

register_setting("locations", SettingType.ARRAY, json.dumps([]))
register_setting("locations_spoolorders", SettingType.OBJECT, json.dumps({}))

# The dashboard groups spools by a field the user picks (location, lot_nr, material, or a spool
# extra field), so its layout is stored per field rather than per location like the two settings
# above. dashboard_groups maps a field key to its ordered group keys ("" being the unset group);
# dashboard_spoolorders maps a field key to a group key to its ordered spool ids.
register_setting("dashboard_groups", SettingType.OBJECT, json.dumps({}))
register_setting("dashboard_spoolorders", SettingType.OBJECT, json.dumps({}))

# Never store a secret in a setting. Settings are readable through GET /setting/ and
# every write is broadcast to all websocket subscribers, so anything put here is public
# to every client that can read the API. Deployment secrets belong in environment
# variables; see spoolman/env.py.
register_setting("auth_anonymous_read", SettingType.BOOLEAN, json.dumps(obj=False))

# How many days of audit log to keep. Zero keeps everything. A setting rather than an
# environment variable because retention is a policy an administrator revises, not a
# deployment parameter, and changing it should not need a restart. Not a secret: it says
# nothing about what is in the log.
register_setting("auth_audit_retention_days", SettingType.NUMBER, json.dumps(90))

# Stocktakes (see spoolman.database.stocktake). The tolerance is how far a weighed spool may be
# off from what the database expects, in grams, before it is reported as a deviation; it is
# copied onto each stocktake when it starts. The interval is how many days may pass between two
# stocktakes of a location before one is due, zero turning the reminder off. Locations can
# override it in stocktake_location_intervals, a map of location name to days.
register_setting("stocktake_weight_tolerance", SettingType.NUMBER, json.dumps(20))
register_setting("stocktake_interval_days", SettingType.NUMBER, json.dumps(0))
register_setting("stocktake_location_intervals", SettingType.OBJECT, json.dumps({}))

# When the spool history started recording (written by the migration that created it). Earlier
# changes were not recorded; clients use this to say from when on a spool's history is complete.
# Read-only in practice: nothing in the server reads it back for a decision.
register_setting("spool_history_since", SettingType.STRING, json.dumps(""))

# A spool with less filament than this, in grams, is "nearly empty": counted as such by the
# statistics and reported by the notifications. Individual spools, filaments and materials can
# have their own threshold (notification_threshold table, spoolman.notifications.thresholds).
register_setting("low_spool_threshold", SettingType.NUMBER, json.dumps(100))

# Notifications (spoolman.notifications). No credentials here: channels and their secrets live in
# the notification_channel table, encrypted. notification_events maps an event type to false to
# switch it off; absent means on. drying_intervals maps a material to weeks between dryings, the
# same rule the FiloQ app uses; empty means the app's defaults. weight_deviation_tolerance is how
# far, in grams, a scale reading may be above the expected weight before it is reported.
register_setting("notification_language", SettingType.STRING, json.dumps("en"))
register_setting("notification_events", SettingType.OBJECT, json.dumps({}))
register_setting("notification_time_zone", SettingType.STRING, json.dumps("UTC"))
register_setting("notification_retention_days", SettingType.NUMBER, json.dumps(90))
register_setting("drying_intervals", SettingType.OBJECT, json.dumps({}))
register_setting("weight_deviation_tolerance", SettingType.NUMBER, json.dumps(20))
# Set by the server after its first evaluation, which records the conditions that already hold
# without sending them to any channel.
register_setting("notifications_baseline_done", SettingType.BOOLEAN, json.dumps(obj=False))

# Workflows (spoolman.workflows): how many days the run history is kept; 0 keeps it forever.
register_setting("workflow_execution_retention_days", SettingType.NUMBER, json.dumps(30))

# Saved column mappings of the CSV import, by name: {"name": {"entity": ..., "mapping": {...},
# "options": {...}}}. No credentials.
register_setting("import_templates", SettingType.OBJECT, json.dumps({}))

# Sensors (spoolman.sensors): how often the server reads them, the humidity above which a
# place counts as too humid (a binding may set its own), and how long the climate history is kept.
register_setting("sensor_interval_minutes", SettingType.NUMBER, json.dumps(5))
register_setting("sensor_humidity_limit", SettingType.NUMBER, json.dumps(40))
register_setting("sensor_history_days", SettingType.NUMBER, json.dumps(90))
