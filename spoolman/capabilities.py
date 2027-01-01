"""What this server can do, for clients that talk to several kinds of Spoolman.

The FiloQ app connects to original Spoolman, to older FiloQ Spoolman releases and to this one.
Probing endpoint by endpoint works but costs a request per feature and cannot tell a feature's
version. ``GET /api/v1/capabilities`` answers it in one request:

* ``server`` names the implementation, so a client can tell FiloQ Spoolman apart from a fork
  that happens to share a version number.
* ``api_version`` is the version of the capability document itself. Its major number changes
  only if the document's shape changes incompatibly.
* ``features`` maps a feature name to the version of that feature's API. A feature's version
  goes up when its endpoints gain something a client may want to detect; an incompatible
  change gets a new feature name instead, so an old client never misreads a new server.

A feature that is absent is not supported. Original Spoolman and FiloQ Spoolman before 0.32
have no ``/capabilities`` at all (404); clients fall back to probing there.

The same feature names are listed in ``/info``'s ``features``, for clients that already read
``/info`` and want to avoid a second request.
"""

from typing import Final

SERVER_NAME: Final = "filoq-spoolman"
CAPABILITIES_API_VERSION: Final = "1.0"

# Feature name -> feature API version. Add a feature here in the same commit as its endpoints.
FEATURES: Final[dict[str, int]] = {
    # FiloQ additions that predate this document, listed so one request answers everything.
    "auth": 1,
    "tags": 1,
    "search": 1,
    "spool_groups": 1,
    "location_extra_fields": 1,
    "location_ids": 1,
    "stocktake": 1,
    # Spool history: /spool/{id}/history, /history. Version 1 also has the spool ETag/If-Match.
    "spool_history": 1,
    "spool_etag": 1,
    # Statistics: /stats/inventory, /stats/consumption (consumption and costs), /stats/stock,
    # /stats/spool-values, /stats/export.
    "statistics": 1,
    "cost_statistics": 1,
    # Notification center: /notification (list, read status, websocket), /notification/summary,
    # /notification/preferences, /notification/thresholds; channels for administrators.
    "notifications": 1,
    "notification_channels": 1,
    # CSV import with preview, journal and revert: /import. Bulk changes: /bulk/spool,
    # /bulk/filament. Exports take ids and a delimiter: /export/spools?ids=1,2&delimiter=semicolon.
    "csv_import": 1,
    "bulk_edit": 1,
    "export_selection": 1,
    # Backups and restore (administrators): /backups. Version 1 is the .fqbak format 1.
    "backups": 1,
    # Auto-archiving below a weight, writing off the rest: the auto_archive_below_weight setting
    # and the written_off history entry.
    "write_off_remainder": 1,
    # Workflows: /workflow (definitions, catalog, validate, simulate, run, executions, templates,
    # export/import, websocket); administrators: credentials, webhooks. /workflow/device-event
    # takes tag.written from the app. Incoming webhooks: POST /workflow/hook/{slug}.
    "workflows": 1,
    "workflow_webhooks": 1,
    "workflow_http": 1,
    "workflow_schedules": 1,
    # Sensors read by the server: /sensor (sources, bindings to a location or a spool, read now,
    # climate history, import of the app's setup). The values go to the FiloQ app's extra fields
    # filoq_humidity, filoq_temperature and filoq_climate_at. A client that sees this feature
    # leaves reading sensors to the server.
    "sensors": 1,
    # Request conventions.
    "idempotency_keys": 1,
    "change_source_headers": 1,
}


def feature_list() -> list[str]:
    """Return the supported feature names, sorted."""
    return sorted(FEATURES)
