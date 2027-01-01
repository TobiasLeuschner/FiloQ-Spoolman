"""Integration tests: every gated route refuses a caller with no credentials.

This is the load-bearing test of the suite. ``spoolman.auth.coverage`` already proves at
import time that no route was left without a gate, but that is a static check on the
route table -- it says a dependency is attached, not that the dependency actually
rejects anybody. This file exercises the real thing over HTTP: every gated HTTP route,
each of which must answer 401 to a request carrying nothing.

The table below is written out rather than derived, so that adding a route forces a
deliberate decision about whether it is public. ``test_route_table_matches_openapi``
is the guard that keeps the table honest: it fails the moment the served schema and this
list disagree, in either direction.

Websocket routes are gated by a different mechanism and are covered in test_websocket.py.
"""

import httpx
import pytest

from .conftest import (
    API_URL,
    INVALID_CREDENTIALS,
    SESSION_COOKIE,
    TIMEOUT,
    assert_code,
)

# Every gated HTTP route, as (method, request path, documented level).
#
# Path parameters are filled with values that need not exist: a permission gate is a
# route dependency and is solved before the handler's own parameters, so an unauthorised
# caller never gets far enough to produce a 404 or a 422.
GATED_ROUTES: list[tuple[str, str, str]] = [
    # -- read -------------------------------------------------------------------
    ("GET", "/info", "read"),
    ("GET", "/filament", "read"),
    ("GET", "/filament/1", "read"),
    ("GET", "/spool", "read"),
    ("GET", "/spool/1", "read"),
    ("GET", "/spool/group", "read"),
    ("GET", "/vendor", "read"),
    ("GET", "/vendor/1", "read"),
    ("GET", "/search", "read"),
    ("GET", "/material", "read"),
    ("GET", "/article-number", "read"),
    ("GET", "/lot-number", "read"),
    ("GET", "/location", "read"),
    ("GET", "/external/filament", "read"),
    ("GET", "/external/filament/search", "read"),
    ("GET", "/external/material", "read"),
    ("GET", "/field/spool", "read"),
    ("GET", "/field/spool/some_field/values", "read"),
    # A read-level route even though the payload is settings: reading them is how the
    # client learns the currency and the extra-field definitions.
    ("GET", "/setting/", "read"),
    ("GET", "/setting/currency", "read"),
    # Added by FiloQ Spoolman: a location's extra fields, and the NFC readers it has
    # heard from.
    ("GET", "/location/somewhere", "read"),
    ("GET", "/tag/reader", "read"),
    # Location ids: the numbers printed on location labels, and looking one up.
    ("GET", "/location-id", "read"),
    ("GET", "/location-id/1", "read"),
    # Stocktakes: looking at them, their due dates and their CSV report is browsing.
    ("GET", "/stocktake", "read"),
    ("GET", "/stocktake/due", "read"),
    ("GET", "/stocktake/1", "read"),
    ("GET", "/stocktake/1/export.csv", "read"),
    # Changing one's own password needs a real signed-in user, not merely read rights,
    # but the level recorded on the gate is read.
    ("POST", "/auth/password", "read"),
    # The API key routes sit at read for the same reason: their gate is require_user,
    # which is require_level(read) plus a refusal of anonymous callers and of API keys.
    # A key that could mint a key would be unrevocable in practice.
    ("GET", "/auth/apikey", "read"),
    ("POST", "/auth/apikey", "read"),
    ("PATCH", "/auth/apikey/1", "read"),
    ("POST", "/auth/apikey/1/revoke", "read"),
    ("DELETE", "/auth/apikey/1", "read"),
    # FiloQ Spoolman extensions. The feature list, the backup status (so a client can
    # tell a restore is running), spool history, statistics and one's own
    # notifications are browsing, and so is marking one's own notifications read.
    ("GET", "/capabilities", "read"),
    ("GET", "/backups/status", "read"),
    ("GET", "/history", "read"),
    ("GET", "/history/export", "read"),
    ("GET", "/spool/1/history", "read"),
    ("GET", "/spool/1/history/export", "read"),
    ("GET", "/spool/1/history/summary", "read"),
    ("GET", "/stats/consumption", "read"),
    ("GET", "/stats/export", "read"),
    ("GET", "/stats/inventory", "read"),
    ("GET", "/stats/spool-values", "read"),
    ("GET", "/stats/stock", "read"),
    ("GET", "/notification", "read"),
    ("GET", "/notification/events", "read"),
    ("GET", "/notification/preferences", "read"),
    ("GET", "/notification/summary", "read"),
    ("GET", "/notification/thresholds", "read"),
    ("PUT", "/notification/preferences", "read"),
    ("POST", "/notification/read-all", "read"),
    ("POST", "/notification/1/read", "read"),
    ("POST", "/notification/1/unread", "read"),
    # -- edit -------------------------------------------------------------------
    ("PATCH", "/filament/1", "edit"),
    ("PATCH", "/spool/1", "edit"),
    ("PATCH", "/vendor/1", "edit"),
    ("PATCH", "/location/somewhere", "edit"),
    ("PUT", "/spool/1/use", "edit"),
    ("PUT", "/spool/1/measure", "edit"),
    # Added by FiloQ Spoolman. Linking a tag changes an existing record, like any edit.
    # A reader reporting a scan sits at edit too: it moves every open browser to the
    # tagged spool, which a read-only key should not be able to do to other people.
    ("PATCH", "/spool/field/location", "edit"),
    ("POST", "/spool/1/tag", "edit"),
    ("DELETE", "/spool/1/tag/04A1B2C3", "edit"),
    ("POST", "/filament/1/tag", "edit"),
    ("DELETE", "/filament/1/tag/04A1B2C3", "edit"),
    ("POST", "/tag/scan", "edit"),
    # Counting and finishing a stocktake: finishing changes spools (archives, moves,
    # stores weights), the same as editing them does.
    ("POST", "/stocktake", "edit"),
    ("POST", "/stocktake/1/count", "edit"),
    ("PATCH", "/stocktake/1/item/1", "edit"),
    ("DELETE", "/stocktake/1/item/1/count", "edit"),
    ("POST", "/stocktake/1/finish", "edit"),
    ("POST", "/stocktake/1/cancel", "edit"),
    # FiloQ Spoolman extensions: correcting or adding a history event, changing the
    # low-stock thresholds and bulk edits change existing records. Bulk deletes check
    # for manage inside the handler.
    ("POST", "/spool/1/history", "edit"),
    ("PATCH", "/history/1", "edit"),
    ("PUT", "/notification/thresholds", "edit"),
    ("DELETE", "/notification/thresholds/1", "edit"),
    ("POST", "/bulk/spool", "edit"),
    ("POST", "/bulk/filament", "edit"),
    # -- manage -----------------------------------------------------------------
    ("POST", "/filament", "manage"),
    ("POST", "/spool", "manage"),
    ("POST", "/vendor", "manage"),
    ("DELETE", "/filament/1", "manage"),
    ("DELETE", "/spool/1", "manage"),
    ("DELETE", "/vendor/1", "manage"),
    # Deleting a stocktake erases history, so it sits with the other deletions.
    ("DELETE", "/stocktake/1", "manage"),
    ("POST", "/setting/currency", "manage"),
    ("POST", "/field/spool/some_field", "manage"),
    ("DELETE", "/field/spool/some_field", "manage"),
    ("POST", "/backup", "manage"),
    # The export routes are manage rather than read on purpose: they hand over the whole
    # database in one response, which is a different thing from browsing it.
    ("GET", "/export/spools?fmt=json", "manage"),
    ("GET", "/export/filaments?fmt=json", "manage"),
    ("GET", "/export/vendors?fmt=json", "manage"),
    # User administration and the audit log are recorded as manage, which is what their
    # gate enforces; require_admin adds the administrator check on top of it. An
    # unauthenticated caller is refused by the level gate first, which is what this file
    # asserts -- the admin half is covered in test_users.py and test_audit.py.
    ("GET", "/auth/user", "manage"),
    ("POST", "/auth/user", "manage"),
    ("GET", "/auth/user/1", "manage"),
    ("PATCH", "/auth/user/1", "manage"),
    ("DELETE", "/auth/user/1", "manage"),
    ("POST", "/auth/user/1/password", "manage"),
    ("POST", "/auth/user/1/revoke-sessions", "manage"),
    # The audit log holds addresses, user agents and the list of accounts, so serving it
    # at read would hand an anonymous browser a map of the instance's users.
    ("GET", "/auth/audit", "manage"),
    ("GET", "/auth/audit/events", "manage"),
    # Migrating from another instance overwrites settings and fills every table, and it
    # makes the server fetch a URL of the caller's choosing: administrators only.
    ("POST", "/migration/preview", "manage"),
    ("POST", "/migration/run", "manage"),
    # FiloQ Spoolman extensions. Notification channels hold webhook tokens and make the
    # server send requests; imports fill and revert whole batches; the location export
    # hands over a table. Backups are recorded as manage, which the level gate enforces;
    # require_admin adds the administrator check, covered in the backend tests.
    ("GET", "/export/locations?fmt=json", "manage"),
    ("DELETE", "/notification/1", "manage"),
    ("GET", "/notification/channels", "manage"),
    ("POST", "/notification/channels", "manage"),
    ("GET", "/notification/channels/1", "manage"),
    ("PATCH", "/notification/channels/1", "manage"),
    ("DELETE", "/notification/channels/1", "manage"),
    ("POST", "/notification/channels/1/test", "manage"),
    ("GET", "/notification/providers", "manage"),
    ("POST", "/notification/evaluate", "manage"),
    ("GET", "/import/targets", "manage"),
    ("GET", "/import/template", "manage"),
    ("POST", "/import/preview", "manage"),
    ("POST", "/import", "manage"),
    ("GET", "/import/batches", "manage"),
    ("GET", "/import/batches/1", "manage"),
    ("POST", "/import/batches/1/revert", "manage"),
    ("GET", "/backups", "manage"),
    ("POST", "/backups", "manage"),
    ("GET", "/backups/config", "manage"),
    ("PUT", "/backups/config", "manage"),
    ("POST", "/backups/upload", "manage"),
    ("DELETE", "/backups/1", "manage"),
    ("GET", "/backups/1/download", "manage"),
    ("POST", "/backups/1/inspect", "manage"),
    ("POST", "/backups/1/restore", "manage"),
    ("GET", "/backups/remote/local", "manage"),
    ("POST", "/backups/remote/local/fetch", "manage"),
    ("POST", "/backups/targets/local/test", "manage"),
    # Workflows. Reading them and their runs is read; running one by hand and reporting a
    # device event is edit; everything that creates, changes or deletes them, their
    # credentials and webhooks is for administrators (manage plus the admin check), and so
    # are validating and simulating, which read credentials and send test requests.
    ("GET", "/workflow", "read"),
    ("GET", "/workflow/catalog", "read"),
    ("GET", "/workflow/manual", "read"),
    ("GET", "/workflow/executions", "read"),
    ("GET", "/workflow/executions/1", "read"),
    ("GET", "/workflow/templates", "read"),
    ("GET", "/workflow/1", "read"),
    ("POST", "/workflow/schedule-preview", "read"),
    ("POST", "/workflow/device-event", "edit"),
    ("POST", "/workflow/1/run", "edit"),
    ("POST", "/workflow", "manage"),
    ("PUT", "/workflow/1", "manage"),
    ("DELETE", "/workflow/1", "manage"),
    ("POST", "/workflow/1/enabled", "manage"),
    ("POST", "/workflow/1/duplicate", "manage"),
    ("POST", "/workflow/validate", "manage"),
    ("POST", "/workflow/simulate", "manage"),
    ("POST", "/workflow/http-test", "manage"),
    ("POST", "/workflow/executions/1/cancel", "manage"),
    ("DELETE", "/workflow/executions/1", "manage"),
    ("DELETE", "/workflow/executions", "manage"),
    ("POST", "/workflow/templates", "manage"),
    ("DELETE", "/workflow/templates/custom-1", "manage"),
    ("POST", "/workflow/templates/custom-1/use", "manage"),
    ("GET", "/workflow/export", "manage"),
    ("POST", "/workflow/import", "manage"),
    ("GET", "/workflow/credentials", "manage"),
    ("POST", "/workflow/credentials", "manage"),
    ("PATCH", "/workflow/credentials/1", "manage"),
    ("DELETE", "/workflow/credentials/1", "manage"),
    ("GET", "/workflow/webhooks", "manage"),
    ("POST", "/workflow/webhooks", "manage"),
    ("PATCH", "/workflow/webhooks/1", "manage"),
    ("DELETE", "/workflow/webhooks/1", "manage"),
    ("POST", "/workflow/webhooks/1/rotate", "manage"),
    # Sensors: their values and history are browsing; reading them now is managing.
    # The setup records the level manage: an administrator, or a key allowed to.
    ("GET", "/sensor/bindings", "read"),
    ("GET", "/sensor/history", "read"),
    ("POST", "/sensor/read", "manage"),
    ("GET", "/sensor/sources", "manage"),
    ("POST", "/sensor/sources", "manage"),
    ("POST", "/sensor/sources/test", "manage"),
    ("GET", "/sensor/sources/1", "manage"),
    ("PATCH", "/sensor/sources/1", "manage"),
    ("DELETE", "/sensor/sources/1", "manage"),
    ("POST", "/sensor/sources/1/test", "manage"),
    ("GET", "/sensor/sources/1/entities", "manage"),
    ("POST", "/sensor/bindings", "manage"),
    ("PATCH", "/sensor/bindings/1", "manage"),
    ("DELETE", "/sensor/bindings/1", "manage"),
    ("POST", "/sensor/import", "manage"),
]

# The routes that must stay reachable with no credentials, mirroring PUBLIC_ROUTES in
# spoolman/api/v1/router.py. /health has to answer before anyone can possibly be signed
# in; the auth endpoints are how a credential is obtained, so gating them is circular.
PUBLIC_ROUTES: list[tuple[str, str]] = [
    ("GET", "/health"),
    ("GET", "/auth/config"),
    ("GET", "/auth/session"),
    ("POST", "/auth/setup"),
    ("POST", "/auth/login"),
    ("POST", "/auth/logout"),
    # Incoming webhooks: other systems call them with the webhook's own token instead of an
    # account, which the handler checks itself (401 for a wrong token, 404 for an unknown
    # or switched-off webhook).
    ("POST", "/workflow/hook/{slug}"),
]


def _strip_query(path: str) -> str:
    return path.split("?", 1)[0]


def _template(path: str) -> str:
    """Turn a concrete request path back into its OpenAPI template form."""
    replacements = {
        "/filament/1": "/filament/{filament_id}",
        "/filament/1/tag": "/filament/{filament_id}/tag",
        "/filament/1/tag/04A1B2C3": "/filament/{filament_id}/tag/{uid}",
        "/spool/1/tag": "/spool/{spool_id}/tag",
        "/spool/1/tag/04A1B2C3": "/spool/{spool_id}/tag/{uid}",
        "/spool/field/location": "/spool/field/{field}",
        "/spool/1/use": "/spool/{spool_id}/use",
        "/spool/1/measure": "/spool/{spool_id}/measure",
        "/spool/group": "/spool/group",
        "/spool/1": "/spool/{spool_id}",
        "/vendor/1": "/vendor/{vendor_id}",
        "/setting/currency": "/setting/{key}",
        "/location/somewhere": "/location/{location}",
        "/location-id/1": "/location-id/{location_id}",
        "/field/spool/some_field/values": "/field/{entity_type}/{key}/values",
        "/field/spool/some_field": "/field/{entity_type}/{key}",
        "/field/spool": "/field/{entity_type}",
        "/auth/apikey/1/revoke": "/auth/apikey/{key_id}/revoke",
        "/auth/apikey/1": "/auth/apikey/{key_id}",
        "/auth/user/1/revoke-sessions": "/auth/user/{user_id}/revoke-sessions",
        "/auth/user/1/password": "/auth/user/{user_id}/password",
        "/auth/user/1": "/auth/user/{user_id}",
        "/stocktake/1": "/stocktake/{stocktake_id}",
        "/stocktake/1/export.csv": "/stocktake/{stocktake_id}/export.csv",
        "/stocktake/1/count": "/stocktake/{stocktake_id}/count",
        "/stocktake/1/item/1": "/stocktake/{stocktake_id}/item/{item_id}",
        "/stocktake/1/item/1/count": "/stocktake/{stocktake_id}/item/{item_id}/count",
        "/stocktake/1/finish": "/stocktake/{stocktake_id}/finish",
        "/stocktake/1/cancel": "/stocktake/{stocktake_id}/cancel",
        "/spool/1/history": "/spool/{spool_id}/history",
        "/spool/1/history/export": "/spool/{spool_id}/history/export",
        "/spool/1/history/summary": "/spool/{spool_id}/history/summary",
        "/history/1": "/history/{event_id}",
        "/notification/1": "/notification/{notification_id}",
        "/notification/1/read": "/notification/{notification_id}/read",
        "/notification/1/unread": "/notification/{notification_id}/unread",
        "/notification/thresholds/1": "/notification/thresholds/{threshold_id}",
        "/notification/channels/1": "/notification/channels/{channel_id}",
        "/notification/channels/1/test": "/notification/channels/{channel_id}/test",
        "/import/batches/1": "/import/batches/{batch_id}",
        "/import/batches/1/revert": "/import/batches/{batch_id}/revert",
        "/backups/1": "/backups/{backup_id}",
        "/backups/1/download": "/backups/{backup_id}/download",
        "/backups/1/inspect": "/backups/{backup_id}/inspect",
        "/backups/1/restore": "/backups/{backup_id}/restore",
        "/backups/remote/local": "/backups/remote/{name}",
        "/backups/remote/local/fetch": "/backups/remote/{name}/fetch",
        "/backups/targets/local/test": "/backups/targets/{name}/test",
        "/workflow/1": "/workflow/{workflow_id}",
        "/workflow/1/run": "/workflow/{workflow_id}/run",
        "/workflow/1/enabled": "/workflow/{workflow_id}/enabled",
        "/workflow/1/duplicate": "/workflow/{workflow_id}/duplicate",
        "/workflow/executions/1": "/workflow/executions/{execution_id}",
        "/workflow/executions/1/cancel": "/workflow/executions/{execution_id}/cancel",
        "/workflow/templates/custom-1": "/workflow/templates/{template_id}",
        "/workflow/templates/custom-1/use": "/workflow/templates/{template_id}/use",
        "/workflow/credentials/1": "/workflow/credentials/{credential_id}",
        "/workflow/webhooks/1": "/workflow/webhooks/{webhook_id}",
        "/workflow/webhooks/1/rotate": "/workflow/webhooks/{webhook_id}/rotate",
        "/sensor/sources/1": "/sensor/sources/{source_id}",
        "/sensor/sources/1/test": "/sensor/sources/{source_id}/test",
        "/sensor/sources/1/entities": "/sensor/sources/{source_id}/entities",
        "/sensor/bindings/1": "/sensor/bindings/{binding_id}",
    }
    return replacements.get(path, path)


@pytest.mark.parametrize(
    ("method", "path"),
    [(method, path) for method, path, _ in GATED_ROUTES],
    ids=[f"{method} {path}" for method, path, _ in GATED_ROUTES],
)
def test_gated_route_requires_credentials(anonymous: httpx.Client, method: str, path: str) -> None:
    """A request with no credentials is refused with 401, before any handler runs."""
    result = anonymous.request(method, path, json={} if method in {"POST", "PATCH", "PUT"} else None)
    assert_code(result, 401)
    # The body shape is the same models.Message every other error in this API uses, not
    # FastAPI's default {"detail": ...}. Clients branch on it.
    assert result.json() == {"message": "Authentication required."}


def test_every_gated_route_is_listed() -> None:
    """Guard the count, so a route added without a test entry is noticed.

    Phase 1 gated 40 HTTP routes. Phase 2 added thirteen: four for API keys, seven for
    user administration, two for the audit log. FiloQ Spoolman adds ten: location
    lookup, the reader list, the spool field rename, linking and unlinking NFC tags on
    spools and filaments, and reporting a scan, plus two for migrating from another
    instance, eleven for stocktakes, and two for location ids. The ecosystem extensions
    add 56: capabilities, spool history, statistics, notifications and their channels
    and thresholds, CSV import, bulk edits, the location export and backups. Workflows
    add 35, sensors 15.
    """
    assert len(GATED_ROUTES) == 183


@pytest.mark.parametrize(
    ("method", "path"),
    PUBLIC_ROUTES,
    ids=[f"{method} {path}" for method, path in PUBLIC_ROUTES],
)
def test_public_route_is_reachable(
    setup_response: httpx.Response,  # noqa: ARG001
    anonymous: httpx.Client,
    method: str,
    path: str,
) -> None:
    """A public route answers on its own terms rather than with a permission error.

    Each of these does its own checking, so 'reachable' means 'anything but 401 or 403'.
    The instance is claimed first, which pins the answers: /auth/setup is a conflict
    rather than a fresh claim, and a bogus /auth/login is a credential failure.
    """
    if path == "/auth/setup":
        body = {"username": "impostor", "password": "another-long-password"}
    elif path == "/auth/login":
        body = {"username": "nobody-at-all", "password": "not-the-password"}
    else:
        body = {}

    result = anonymous.request(method, path, json=body if method == "POST" else None)
    assert result.status_code not in {401, 403} or (
        # A wrong password is a 401 from the credential check itself, not from a gate --
        # which is the point: the route was reached.
        path == "/auth/login" and result.json()["message"] == INVALID_CREDENTIALS
    ), f"{method} {path} answered {result.status_code}: {result.text}"


def test_health_is_the_only_public_non_auth_route() -> None:
    """Nothing outside /health, /auth/* and the token-checked webhook may be public."""
    for _, path in PUBLIC_ROUTES:
        assert path in {"/health", "/workflow/hook/{slug}"} or path.startswith("/auth/")


def test_route_table_matches_openapi() -> None:
    """The tables above must describe exactly the routes the server serves.

    Fetched from the live server rather than imported, since the tester runs in its own
    container with no access to the Spoolman source. A route added or removed on either
    side fails here, which is what stops this file from silently going stale.
    """
    schema = httpx.get(f"{API_URL}/openapi.json", timeout=TIMEOUT)
    assert_code(schema, 200)

    served = {
        (method.upper(), path)
        for path, operations in schema.json()["paths"].items()
        for method in operations
        if method.upper() != "HEAD"
    }
    expected = {(method, _template(_strip_query(path))) for method, path, _ in GATED_ROUTES}
    expected |= set(PUBLIC_ROUTES)

    assert served == expected, (
        f"Routes served but not in the table: {sorted(served - expected)}. "
        f"Routes in the table but not served: {sorted(expected - served)}."
    )


def test_session_endpoint_reports_signed_out(anonymous: httpx.Client) -> None:
    """GET /auth/session answers for a signed-out caller instead of rejecting them.

    A client needs to tell 'no session' apart from 'server unreachable', so this one
    endpoint must never 401.
    """
    result = anonymous.get("/auth/session")
    assert_code(result, 200)
    info = result.json()
    assert info["authenticated"] is False
    assert info["anonymous"] is False
    assert info["user"] is None


def test_logout_without_a_session_succeeds(anonymous: httpx.Client) -> None:
    """Signing out is idempotent, so a client can always clear its cookies."""
    result = anonymous.post("/auth/logout")
    assert_code(result, 200)


def test_garbage_session_cookie_is_refused(anonymous: httpx.Client) -> None:
    """A made-up session token is not a credential."""
    result = anonymous.get("/spool", headers={"Cookie": f"{SESSION_COOKIE}=not-a-real-token"})
    assert_code(result, 401)
