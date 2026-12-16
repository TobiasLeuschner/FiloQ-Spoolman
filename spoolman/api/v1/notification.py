"""Notification center endpoints. See spoolman.notifications.

Everyone who can read sees the notifications; whether one is read is kept per user (user 0
standing for everyone when sign-in is switched off). Channels send data to third parties with
stored credentials, so managing them is for administrators only.
"""

import asyncio
import json
from datetime import datetime
from typing import Annotated, Final

import sqlalchemy
from fastapi import APIRouter, Depends, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from spoolman import secretbox
from spoolman.api.v1.models import (
    Message,
    NotificationChannelCreate,
    NotificationChannelOut,
    NotificationChannelUpdate,
    NotificationDeliveryOut,
    NotificationEvaluateResult,
    NotificationEvent,
    NotificationEventInfo,
    NotificationOut,
    NotificationPreferences,
    NotificationProviderField,
    NotificationProviderOut,
    NotificationSummary,
    NotificationTestResult,
    NotificationThresholdIn,
    NotificationThresholdOut,
)
from spoolman.auth import audit
from spoolman.auth.dependencies import require_admin, require_level, ws_authenticated
from spoolman.auth.levels import Level
from spoolman.auth.principal import Principal, PrincipalKind
from spoolman.database import models
from spoolman.database.database import get_db_session
from spoolman.exceptions import ItemNotFoundError, PermissionDeniedError
from spoolman.notifications import engine, events, providers, thresholds, trigger
from spoolman.ws import notification_websocket_manager

router = APIRouter(prefix="/notification", tags=["notifications"])

# ruff: noqa: D103

MAX_LIMIT: Final = 500
EVERYONE: Final = 0


def _reader(principal: Principal) -> int | None:
    """Whose read status a request uses: a user, everyone (no sign-in), or nobody (anonymous)."""
    if principal.kind is PrincipalKind.DISABLED:
        return EVERYONE
    if principal.kind is PrincipalKind.ANONYMOUS:
        return None
    return principal.user_id


def _writer(principal: Principal) -> int:
    reader = _reader(principal)
    if reader is None:
        raise PermissionDeniedError("Sign in to keep track of what you have read.")
    return reader


async def _muted(db: AsyncSession, reader: int | None) -> list[str]:
    if reader is None:
        return []
    row = await db.get(models.NotificationPreference, reader)
    if row is None:
        return []
    try:
        value = json.loads(row.muted_events)
    except ValueError:
        return []
    return [str(v) for v in value] if isinstance(value, list) else []


def _read_join(reader: int | None) -> sqlalchemy.ColumnElement[bool]:
    return sqlalchemy.and_(
        models.NotificationRead.notification_id == models.Notification.id,
        models.NotificationRead.user_id == (reader if reader is not None else -1),
    )


# Listing and read status.


def _filters(
    event_type: str | None,
    severity: str | None,
    *,
    active_only: bool,
) -> list[sqlalchemy.ColumnElement[bool]]:
    """Turn the listing's filter parameters into conditions."""
    conditions: list[sqlalchemy.ColumnElement[bool]] = []
    if event_type:
        conditions.append(models.Notification.event_type.in_([e.strip() for e in event_type.split(",")]))
    if severity:
        conditions.append(models.Notification.severity.in_([s.strip() for s in severity.split(",")]))
    if active_only:
        conditions.append(models.Notification.active.is_(True))
    return conditions


def _translate(items: list[NotificationOut], lang: str) -> None:
    """Render the texts again in another language.

    Stored notifications keep the text they were created with; a known event type is rendered
    again from its parameters, anything else keeps its stored text.
    """
    language = lang.split("-")[0]
    for item in items:
        if item.event_type in events.EVENTS:
            item.title, item.message = events.render(item.event_type, item.data, language)


@router.get(
    "",
    name="Find notifications",
    description=(
        "Notifications, newest first, with whether the calling user has read them. The total is in the "
        "x-total-count header and the number of unread ones in x-unread-count. A websocket on the same path "
        "announces new notifications."
    ),
    response_model=list[NotificationOut],
    responses={299: {"model": NotificationEvent, "description": "Websocket message"}},
)
async def find(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_level(Level.READ))],
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    unread_only: bool = False,  # noqa: FBT001, FBT002
    active_only: bool = False,  # noqa: FBT001, FBT002
    event_type: Annotated[str | None, Query(description="Comma-separated event types.")] = None,
    severity: Annotated[str | None, Query(description="Comma-separated severities.")] = None,
    include_muted: bool = False,  # noqa: FBT001, FBT002
    include_deliveries: bool = False,  # noqa: FBT001, FBT002
    lang: Annotated[
        str | None,
        Query(
            pattern="^[a-z]{2}(-[A-Za-z]{2,4})?$",
            description=(
                "Render title and message in this language (en or de; others fall back to English) instead of "
                "the server's notification_language."
            ),
        ),
    ] = None,
) -> JSONResponse:
    reader = _reader(principal)
    conditions = _filters(event_type, severity, active_only=active_only)
    if not include_muted and (muted := await _muted(db, reader)):
        conditions.append(models.Notification.event_type.not_in(muted))
    base = sqlalchemy.select(models.Notification, models.NotificationRead.read_at).outerjoin(
        models.NotificationRead,
        _read_join(reader),
    )
    unread_condition = models.NotificationRead.read_at.is_(None)
    listed = [*conditions, unread_condition] if unread_only else conditions
    total = await db.scalar(sqlalchemy.select(sqlalchemy.func.count()).select_from(base.where(*listed).subquery()))
    unread = await db.scalar(
        sqlalchemy.select(sqlalchemy.func.count()).select_from(base.where(*conditions, unread_condition).subquery()),
    )
    rows = (
        await db.execute(base.where(*listed).order_by(models.Notification.id.desc()).limit(limit).offset(offset))
    ).all()
    items = [NotificationOut.from_db(n, read=read_at is not None) for n, read_at in rows]
    if lang:
        _translate(items, lang)
    if include_deliveries:
        if not (principal.is_admin or principal.kind is PrincipalKind.DISABLED):
            raise PermissionDeniedError("Delivery details are for administrators.")
        by_id = {item.id: item for item in items}
        for item in items:
            item.deliveries = []
        if by_id:
            deliveries = await db.execute(
                sqlalchemy.select(models.NotificationDelivery, models.NotificationChannel.name)
                .join(
                    models.NotificationChannel, models.NotificationChannel.id == models.NotificationDelivery.channel_id
                )
                .where(models.NotificationDelivery.notification_id.in_(list(by_id))),
            )
            for delivery, channel_name in deliveries.all():
                by_id[delivery.notification_id].deliveries.append(  # type: ignore[union-attr]
                    NotificationDeliveryOut(
                        id=delivery.id,
                        channel_id=delivery.channel_id,
                        channel_name=channel_name,
                        status=delivery.status,
                        attempts=delivery.attempts,
                        next_attempt=delivery.next_attempt,
                        last_error=delivery.last_error,
                        created=delivery.created,
                        sent=delivery.sent,
                    ),
                )
    return JSONResponse(
        content=jsonable_encoder(items, exclude_none=True),
        headers={"x-total-count": str(total or 0), "x-unread-count": str(unread or 0)},
    )


@router.websocket("", name="Listen to new notifications")
@ws_authenticated(Level.READ)
async def notify(websocket: WebSocket) -> None:
    notification_websocket_manager.connect((), websocket)
    try:
        while True:
            await asyncio.sleep(0.5)
            if await websocket.receive_text():
                await websocket.send_json({"status": "healthy"})
    except WebSocketDisconnect:
        notification_websocket_manager.disconnect((), websocket)


@router.get(
    "/summary",
    name="Get notification counts",
    description="Unread notifications of the calling user (muted events excluded) and active conditions.",
)
async def summary(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_level(Level.READ))],
) -> NotificationSummary:
    reader = _reader(principal)
    muted = await _muted(db, reader)
    conditions = [models.NotificationRead.read_at.is_(None)]
    if muted:
        conditions.append(models.Notification.event_type.not_in(muted))
    rows = await db.execute(
        sqlalchemy.select(models.Notification.severity, sqlalchemy.func.count(models.Notification.id))
        .outerjoin(models.NotificationRead, _read_join(reader))
        .where(*conditions)
        .group_by(models.Notification.severity),
    )
    by_severity = {severity: int(count) for severity, count in rows.all()}
    active_conditions = [models.Notification.active.is_(True)]
    if muted:
        active_conditions.append(models.Notification.event_type.not_in(muted))
    active = await db.scalar(sqlalchemy.select(sqlalchemy.func.count(models.Notification.id)).where(*active_conditions))
    return NotificationSummary(
        unread=sum(by_severity.values()), active=int(active or 0), unread_by_severity=by_severity
    )


async def _mark(db: AsyncSession, reader: int, ids: list[int] | None, *, read: bool) -> int:
    if read:
        query = sqlalchemy.select(models.Notification.id).outerjoin(models.NotificationRead, _read_join(reader))
        query = query.where(models.NotificationRead.read_at.is_(None))
        if ids is not None:
            query = query.where(models.Notification.id.in_(ids))
        unread_ids = list((await db.execute(query)).scalars())
        now = datetime.utcnow().replace(microsecond=0)
        db.add_all(models.NotificationRead(notification_id=i, user_id=reader, read_at=now) for i in unread_ids)
        await db.commit()
        return len(unread_ids)
    statement = sqlalchemy.delete(models.NotificationRead).where(models.NotificationRead.user_id == reader)
    if ids is not None:
        statement = statement.where(models.NotificationRead.notification_id.in_(ids))
    result = await db.execute(statement)
    await db.commit()
    return result.rowcount or 0


@router.post(
    "/read-all",
    name="Mark all notifications as read",
)
async def read_all(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_level(Level.READ, allow_anonymous=False))],
) -> Message:
    count = await _mark(db, _writer(principal), None, read=True)
    return Message(message=f"{count} marked as read.")


# Preferences, events, thresholds and providers. Static paths, so before /{notification_id}.


@router.get(
    "/preferences",
    name="Get my notification preferences",
)
async def get_preferences(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_level(Level.READ, allow_anonymous=False))],
) -> NotificationPreferences:
    return NotificationPreferences(muted_events=await _muted(db, _writer(principal)))


@router.put(
    "/preferences",
    name="Set my notification preferences",
    response_model=NotificationPreferences,
    responses={400: {"model": Message}},
)
async def set_preferences(  # noqa: ANN201
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_level(Level.READ, allow_anonymous=False))],
    body: NotificationPreferences,
):
    unknown = [e for e in body.muted_events if e not in events.CONFIGURABLE]
    if unknown:
        return JSONResponse(status_code=400, content={"message": f"Unknown event types: {', '.join(unknown)}."})
    reader = _writer(principal)
    row = await db.get(models.NotificationPreference, reader)
    value = json.dumps(sorted(set(body.muted_events)))
    now = datetime.utcnow().replace(microsecond=0)
    if row is None:
        db.add(models.NotificationPreference(user_id=reader, muted_events=value, updated=now))
    else:
        row.muted_events, row.updated = value, now
    await db.commit()
    return NotificationPreferences(muted_events=sorted(set(body.muted_events)))


@router.get(
    "/events",
    name="List notification events",
    description="Every event type, and whether it is switched on (setting notification_events).",
    dependencies=[Depends(require_level(Level.READ))],
)
async def list_events(db: Annotated[AsyncSession, Depends(get_db_session)]) -> list[NotificationEventInfo]:
    enabled = await engine.enabled_events(db)
    return [
        NotificationEventInfo(name=name, severity=e.severity, condition=e.condition, enabled=name in enabled)
        for name, e in events.EVENTS.items()
        if name in events.CONFIGURABLE
    ]


@router.post(
    "/evaluate",
    name="Check notification conditions now",
    description="Normally done every few minutes and after every spool change.",
    dependencies=[Depends(require_level(Level.MANAGE))],
)
async def evaluate(db: Annotated[AsyncSession, Depends(get_db_session)]) -> NotificationEvaluateResult:
    return NotificationEvaluateResult(**await engine.evaluate(db))


@router.get(
    "/thresholds",
    name="List nearly-empty thresholds",
    description=(
        "Thresholds for single spools, filaments and materials. A spool uses its own, else its filament's, else its "
        "material's, else the low_spool_threshold setting."
    ),
    dependencies=[Depends(require_level(Level.READ))],
)
async def list_thresholds(db: Annotated[AsyncSession, Depends(get_db_session)]) -> list[NotificationThresholdOut]:
    rows = await db.execute(sqlalchemy.select(models.NotificationThreshold).order_by(models.NotificationThreshold.id))
    return [
        NotificationThresholdOut(id=r.id, scope=r.scope, scope_key=r.scope_key, low_weight=r.low_weight)
        for r in rows.scalars()
    ]


@router.put(
    "/thresholds",
    name="Set a nearly-empty threshold",
    description="Creates or replaces the threshold of one spool, filament or material.",
    response_model=NotificationThresholdOut,
    responses={400: {"model": Message}},
    dependencies=[Depends(require_level(Level.EDIT))],
)
async def set_threshold(  # noqa: ANN201
    db: Annotated[AsyncSession, Depends(get_db_session)],
    body: NotificationThresholdIn,
):
    try:
        key = thresholds.normalise_key(body.scope, body.scope_key)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"message": str(exc)})
    row = (
        await db.execute(
            sqlalchemy.select(models.NotificationThreshold).where(
                models.NotificationThreshold.scope == body.scope,
                models.NotificationThreshold.scope_key == key,
            ),
        )
    ).scalar_one_or_none()
    if row is None:
        row = models.NotificationThreshold(scope=body.scope, scope_key=key, low_weight=body.low_weight)
        db.add(row)
    else:
        row.low_weight = body.low_weight
    await db.commit()
    trigger.request_evaluation()
    return NotificationThresholdOut(id=row.id, scope=row.scope, scope_key=row.scope_key, low_weight=row.low_weight)


@router.delete(
    "/thresholds/{threshold_id}",
    name="Delete a nearly-empty threshold",
    status_code=204,
    responses={404: {"model": Message}},
    dependencies=[Depends(require_level(Level.EDIT))],
)
async def delete_threshold(db: Annotated[AsyncSession, Depends(get_db_session)], threshold_id: int) -> Response:
    row = await db.get(models.NotificationThreshold, threshold_id)
    if row is None:
        raise ItemNotFoundError(f"No threshold with ID {threshold_id} found.")
    await db.delete(row)
    await db.commit()
    trigger.request_evaluation()
    return Response(status_code=204)


@router.get(
    "/providers",
    name="List notification providers",
    description="The channel types and their fields, so a client can draw the form.",
    dependencies=[Depends(require_admin())],
)
async def list_providers() -> list[NotificationProviderOut]:
    return [
        NotificationProviderOut(
            name=name,
            fields=[
                NotificationProviderField(
                    key=f.key,
                    kind=f.kind,
                    required=f.required,
                    secret=f.secret,
                    default=f.default,
                    options=list(f.options),
                )
                for f in cls.fields
            ],
        )
        for name, cls in providers.PROVIDERS.items()
    ]


# Channels (administrators).


def _channel_out(channel: models.NotificationChannel) -> NotificationChannelOut:
    try:
        secrets = secretbox.decrypt_json(engine.SECRET_PURPOSE, channel.secret)
        readable = True
    except secretbox.SecretUnavailableError:
        secrets, readable = {}, False
    try:
        listed = json.loads(channel.events) if channel.events else None
    except ValueError:
        listed = None
    return NotificationChannelOut(
        id=channel.id,
        name=channel.name,
        provider=channel.provider,
        enabled=channel.enabled,
        config=json.loads(channel.config or "{}"),
        secrets_set=sorted(k for k, v in secrets.items() if v not in (None, "")),
        secrets_readable=readable,
        events=listed,
        min_severity=channel.min_severity,
        mode=channel.mode,
        digest_hour=channel.digest_hour,
        created=channel.created,
        last_success=channel.last_success,
        last_error=channel.last_error,
        last_error_at=channel.last_error_at,
        last_digest=channel.last_digest,
    )


def _check_common(events_list: list[str] | None, min_severity: str | None, mode: str | None) -> None:
    if events_list is not None:
        unknown = [e for e in events_list if e not in events.CONFIGURABLE]
        if unknown:
            raise ValueError(f"Unknown event types: {', '.join(unknown)}.")
    if min_severity is not None and min_severity not in events.SEVERITIES:
        raise ValueError(f"min_severity must be one of: {', '.join(events.SEVERITIES)}.")
    if mode is not None and mode not in engine.MODES:
        raise ValueError(f"mode must be one of: {', '.join(engine.MODES)}.")


async def _channel(db: AsyncSession, channel_id: int) -> models.NotificationChannel:
    channel = await db.get(models.NotificationChannel, channel_id)
    if channel is None:
        raise ItemNotFoundError(f"No notification channel with ID {channel_id} found.")
    return channel


@router.get(
    "/channels",
    name="List notification channels",
    dependencies=[Depends(require_admin())],
)
async def list_channels(db: Annotated[AsyncSession, Depends(get_db_session)]) -> list[NotificationChannelOut]:
    rows = await db.execute(sqlalchemy.select(models.NotificationChannel).order_by(models.NotificationChannel.id))
    return [_channel_out(c) for c in rows.scalars()]


@router.post(
    "/channels",
    name="Add a notification channel",
    status_code=201,
    response_model=NotificationChannelOut,
    responses={400: {"model": Message}},
)
async def create_channel(  # noqa: ANN201
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_admin())],
    body: NotificationChannelCreate,
):
    try:
        provider = providers.get(body.provider)
        _check_common(body.events, body.min_severity, body.mode)
        secrets = {k: v for k, v in body.secrets.items() if k in provider.secret_keys() and v not in (None, "")}
        config = provider.validate(body.config, secrets)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"message": str(exc)})
    channel = models.NotificationChannel(
        name=body.name,
        provider=body.provider,
        enabled=body.enabled,
        config=json.dumps(config),
        secret=secretbox.encrypt_json(engine.SECRET_PURPOSE, secrets) if secrets else None,
        events=json.dumps(body.events) if body.events is not None else None,
        min_severity=body.min_severity,
        mode=body.mode,
        digest_hour=body.digest_hour,
        created=datetime.utcnow().replace(microsecond=0),
    )
    db.add(channel)
    await db.commit()
    await audit.record(
        request,
        audit.AuditEvent.NOTIFICATION_CHANNEL_CREATED,
        principal=principal,
        target=f"{channel.name} ({channel.provider})",
    )
    return JSONResponse(status_code=201, content=jsonable_encoder(_channel_out(channel)))


@router.get(
    "/channels/{channel_id}",
    name="Get a notification channel",
    responses={404: {"model": Message}},
    dependencies=[Depends(require_admin())],
)
async def get_channel(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    channel_id: int,
) -> NotificationChannelOut:
    return _channel_out(await _channel(db, channel_id))


@router.patch(
    "/channels/{channel_id}",
    name="Change a notification channel",
    description="Secrets not given keep their stored value.",
    response_model=NotificationChannelOut,
    responses={400: {"model": Message}, 404: {"model": Message}},
)
async def update_channel(  # noqa: ANN201
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_admin())],
    channel_id: int,
    body: NotificationChannelUpdate,
):
    channel = await _channel(db, channel_id)
    patch = body.model_dump(exclude_unset=True)
    try:
        provider = providers.get(channel.provider)
        _check_common(patch.get("events"), patch.get("min_severity"), patch.get("mode"))
        allowed = provider.secret_keys()
        secret_patch = {k: v for k, v in (patch.get("secrets") or {}).items() if k in allowed}
        merged = secretbox.merge_secrets(engine.SECRET_PURPOSE, channel.secret, secret_patch)
        secrets = secretbox.decrypt_json(engine.SECRET_PURPOSE, merged)
        config = {**json.loads(channel.config or "{}"), **(patch.get("config") or {})}
        config = provider.validate(config, secrets)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"message": str(exc)})
    channel.config = json.dumps(config)
    channel.secret = merged
    for key in ("name", "enabled", "min_severity", "mode", "digest_hour"):
        if key in patch and patch[key] is not None:
            setattr(channel, key, patch[key])
    if "events" in patch:
        channel.events = json.dumps(patch["events"]) if patch["events"] is not None else None
    await db.commit()
    await audit.record(
        request,
        audit.AuditEvent.NOTIFICATION_CHANNEL_UPDATED,
        principal=principal,
        target=f"{channel.name} ({channel.provider})",
        detail={"changed": sorted(k for k in patch if k != "secrets") + (["secrets"] if secret_patch else [])},
    )
    return _channel_out(channel)


@router.delete(
    "/channels/{channel_id}",
    name="Delete a notification channel",
    status_code=204,
    responses={404: {"model": Message}},
)
async def delete_channel(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_admin())],
    channel_id: int,
) -> Response:
    channel = await _channel(db, channel_id)
    target = f"{channel.name} ({channel.provider})"
    await db.execute(
        sqlalchemy.delete(models.NotificationDelivery).where(models.NotificationDelivery.channel_id == channel_id),
    )
    await db.delete(channel)
    await db.commit()
    await audit.record(request, audit.AuditEvent.NOTIFICATION_CHANNEL_DELETED, principal=principal, target=target)
    return Response(status_code=204)


@router.post(
    "/channels/{channel_id}/test",
    name="Send a test notification",
    description="Sends a test message through the channel now and reports whether it arrived.",
    responses={404: {"model": Message}},
    dependencies=[Depends(require_admin())],
)
async def test_channel(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    channel_id: int,
) -> NotificationTestResult:
    channel = await _channel(db, channel_id)
    now = datetime.utcnow().replace(microsecond=0)
    try:
        await engine.send_test(channel, db)
    except providers.DeliveryError as exc:
        channel.last_error, channel.last_error_at = str(exc)[:500], now
        await db.commit()
        return NotificationTestResult(ok=False, error=str(exc))
    channel.last_success = now
    await db.commit()
    return NotificationTestResult(ok=True)


# One notification. Parameter paths last.


@router.post(
    "/{notification_id}/read",
    name="Mark a notification as read",
    responses={404: {"model": Message}},
)
async def mark_read(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_level(Level.READ, allow_anonymous=False))],
    notification_id: int,
) -> Message:
    if await db.get(models.Notification, notification_id) is None:
        raise ItemNotFoundError(f"No notification with ID {notification_id} found.")
    await _mark(db, _writer(principal), [notification_id], read=True)
    return Message(message="Success!")


@router.post(
    "/{notification_id}/unread",
    name="Mark a notification as unread",
    responses={404: {"model": Message}},
)
async def mark_unread(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(require_level(Level.READ, allow_anonymous=False))],
    notification_id: int,
) -> Message:
    if await db.get(models.Notification, notification_id) is None:
        raise ItemNotFoundError(f"No notification with ID {notification_id} found.")
    await _mark(db, _writer(principal), [notification_id], read=False)
    return Message(message="Success!")


@router.delete(
    "/{notification_id}",
    name="Delete a notification",
    description="Removes it for everyone. A condition that still holds is reported again.",
    status_code=204,
    responses={404: {"model": Message}},
    dependencies=[Depends(require_level(Level.MANAGE))],
)
async def delete_notification(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    notification_id: int,
) -> Response:
    notification = await db.get(models.Notification, notification_id)
    if notification is None:
        raise ItemNotFoundError(f"No notification with ID {notification_id} found.")
    await db.execute(
        sqlalchemy.delete(models.NotificationRead).where(models.NotificationRead.notification_id == notification_id),
    )
    await db.execute(
        sqlalchemy.delete(models.NotificationDelivery).where(
            models.NotificationDelivery.notification_id == notification_id,
        ),
    )
    await db.delete(notification)
    await db.commit()
    return Response(status_code=204)
