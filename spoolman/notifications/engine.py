"""Creating, deduplicating and delivering notifications.

Conditions (a spool running low, a stocktake due) are found by :func:`evaluate`, which runs
every few minutes and shortly after any spool change. A condition is reported once, stays
``active`` while it holds and is resolved when it clears; only after that can it be reported
again. Events (a backup, a weight that cannot be right) are reported by :func:`emit` when they
happen.

Every notification is shown in the web client and the app. For each enabled channel whose
event filter and minimum severity it passes, a delivery is queued: sent by
:func:`deliver_due` for instant channels, collected into a daily digest for digest channels.
Failed deliveries are retried with growing pauses; a failure the remote side reports as final
(a wrong token, say) is not retried. A channel that gives up is reported as a failed
integration on the other channels.

The first evaluation after the feature is installed does not send anything out: it would
otherwise announce every spool that has been nearly empty for months. Those conditions are
recorded and shown in the web client only.
"""

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import sqlalchemy
from sqlalchemy.ext.asyncio import AsyncSession

from spoolman import env, secretbox, update_check
from spoolman.database import models, spool_event
from spoolman.database import setting as db_setting
from spoolman.notifications import events, providers, thresholds, trigger

logger = logging.getLogger(__name__)

SECRET_PURPOSE: Final = "notification-channel"  # noqa: S105 - a key-derivation label, not a secret

PENDING: Final = "pending"
DIGEST: Final = "digest"
SENT: Final = "sent"
FAILED: Final = "failed"
SKIPPED: Final = "skipped"

INSTANT: Final = "instant"
DIGEST_MODE: Final = "digest"
MODES: Final = (INSTANT, DIGEST_MODE)

# Pauses before the 2nd, 3rd, ... attempt. After the last one the delivery has failed.
RETRY_DELAYS: Final = (
    timedelta(minutes=1),
    timedelta(minutes=5),
    timedelta(minutes=30),
    timedelta(hours=2),
    timedelta(hours=6),
)
MAX_ATTEMPTS: Final = len(RETRY_DELAYS) + 1
DELIVERY_BATCH: Final = 50
EVALUATE_EVERY: Final = timedelta(minutes=5)
EMPTY_WEIGHT: Final = 0.05
# A used-up spool counts while it is active, or archived but used this recently: auto-archiving
# must not swallow the message, and spools emptied long ago must not all be announced at once.
RECENTLY_USED: Final = timedelta(days=7)

DRYING_FIELD: Final = "filoq_last_dried"
MIN_STOCK_FIELD: Final = "filoq_min_stock"
DEFAULT_DRYING_WEEKS: Final = {"PETG": 8, "TPU": 8, "PA": 4, "PC": 8, "PVA": 4}
DRYING_ALIASES: Final = {"PA": ("NYLON", "PAHT")}

_last_evaluation: datetime | None = None


def _now() -> datetime:
    return datetime.utcnow().replace(microsecond=0)


async def _session():  # noqa: ANN202
    from spoolman.database.database import get_db_session  # noqa: PLC0415

    return get_db_session()


# Settings.


async def language(db: AsyncSession) -> str:
    """Return the language of rendered notification texts."""
    value = await db_setting.get_value(db, "notification_language")
    return value if value in events.LANGUAGES else "en"


async def enabled_events(db: AsyncSession) -> set[str]:
    """Return the event types that are switched on."""
    value = await db_setting.get_value(db, "notification_events")
    switches = value if isinstance(value, dict) else {}
    return {name for name in events.EVENTS if switches.get(name, True) is not False}


async def time_zone(db: AsyncSession) -> ZoneInfo | timezone:
    """Return the zone digests are scheduled in."""
    value = await db_setting.get_value(db, "notification_time_zone")
    try:
        return ZoneInfo(value) if isinstance(value, str) and value else timezone.utc
    except (ZoneInfoNotFoundError, ValueError):
        return timezone.utc


async def _number(db: AsyncSession, key: str, default: float) -> float:
    value = await db_setting.get_value(db, key)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default


# Creating notifications.


def _decode_list(value: str | None) -> list[str] | None:
    if not value:
        return None
    try:
        decoded = json.loads(value)
    except ValueError:
        return None
    return [str(v) for v in decoded] if isinstance(decoded, list) else None


def channel_wants(channel: models.NotificationChannel, event_type: str, severity: str) -> bool:
    """Check a channel's switch, event filter and minimum severity."""
    if not channel.enabled or event_type == events.TEST:
        return False
    wanted = _decode_list(channel.events)
    if wanted is not None and event_type not in wanted:
        return False
    return events.severity_at_least(severity, channel.min_severity)


async def create(
    db: AsyncSession,
    event_type: str,
    data: dict[str, Any],
    *,
    dedup_key: str,
    entity_type: str | None = None,
    entity_id: int | None = None,
    deliver: bool = True,
    exclude_channel: int | None = None,
) -> models.Notification | None:
    """Add a notification and queue its deliveries. Does not commit. None if the event is off."""
    if event_type not in await enabled_events(db):
        return None
    event = events.EVENTS[event_type]
    title, message = events.render(event_type, data, await language(db))
    now = _now()
    notification = models.Notification(
        created=now,
        event_type=event_type,
        severity=event.severity,
        title=title,
        message=message,
        dedup_key=dedup_key[:256],
        active=event.condition,
        entity_type=entity_type,
        entity_id=entity_id,
        data=json.dumps(data, default=str),
    )
    db.add(notification)
    await db.flush()
    if deliver:
        channels = (await db.execute(sqlalchemy.select(models.NotificationChannel))).scalars().all()
        for channel in channels:
            if channel.id == exclude_channel or not channel_wants(channel, event_type, event.severity):
                continue
            digest = channel.mode == DIGEST_MODE
            db.add(
                models.NotificationDelivery(
                    notification_id=notification.id,
                    channel_id=channel.id,
                    status=DIGEST if digest else PENDING,
                    attempts=0,
                    next_attempt=None if digest else now,
                    created=now,
                ),
            )
    return notification


async def announce(notification: models.Notification) -> None:
    """Tell websocket listeners about a new notification. Never raises."""
    try:
        from spoolman.api.v1.models import EventType, NotificationEvent, NotificationOut  # noqa: PLC0415
        from spoolman.ws import notification_websocket_manager  # noqa: PLC0415

        await notification_websocket_manager.send(
            (),
            NotificationEvent(
                type=EventType.ADDED,
                resource="notification",
                date=datetime.now(tz=timezone.utc),
                payload=NotificationOut.from_db(notification, read=False),
            ),
        )
    except Exception:
        logger.exception("Failed to announce a notification.")


async def emit(
    event_type: str,
    data: dict[str, Any],
    *,
    dedup_key: str | None = None,
    dedup_window: timedelta | None = None,
    entity_type: str | None = None,
    entity_id: int | None = None,
    exclude_channel: int | None = None,
) -> None:
    """Report an event from anywhere, in a session of its own. Never raises.

    With a dedup_key and a dedup_window, an identical event reported within the window is
    dropped, so a backup failing every hour is not reported every hour.
    """
    try:
        generator = await _session()
        db = await anext(generator)
        try:
            key = dedup_key or f"{event_type}:{_now().isoformat()}"
            if dedup_key and dedup_window:
                recent = await db.scalar(
                    sqlalchemy.select(sqlalchemy.func.count(models.Notification.id)).where(
                        models.Notification.dedup_key == key,
                        models.Notification.created >= _now() - dedup_window,
                    ),
                )
                if recent:
                    return
            notification = await create(
                db,
                event_type,
                data,
                dedup_key=key,
                entity_type=entity_type,
                entity_id=entity_id,
                exclude_channel=exclude_channel,
            )
            await db.commit()
        finally:
            await generator.aclose()
        if notification is not None:
            await announce(notification)
    except Exception:
        logger.exception("Failed to record a %s notification.", event_type)


# Conditions.


Condition = tuple[str, dict[str, Any], str | None, int | None]


def _filament_name(vendor: str | None, name: str | None, material: str | None) -> str:
    return " ".join(p for p in (vendor, name, material) if p) or "?"


def drying_key(material: str | None, keys: list[str]) -> str | None:
    """Match a material to a drying interval key, the way the FiloQ app does.

    The first word of the material (letters and digits) is compared with the key: equal, or the
    key followed only by digits ("PA" covers "PA12" but "PC" not "PCTG"). Nylon and PAHT are PA.
    """
    import re  # noqa: PLC0415

    if not material:
        return None
    match = re.search(r"[A-Za-z0-9]+", material.upper())
    if match is None:
        return None
    token = match.group(0)
    for key in keys:
        upper = key.upper()
        if token == upper or token in DRYING_ALIASES.get(upper, ()):
            return key
        if token.startswith(upper) and token[len(upper) :].isdigit():
            return key
    return None


def _decode_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        decoded = json.loads(value)
    except ValueError:
        decoded = value
    if not isinstance(decoded, str):
        return None
    try:
        moment = datetime.fromisoformat(decoded.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment.astimezone(timezone.utc).replace(tzinfo=None) if moment.tzinfo else moment


async def _spool_conditions(db: AsyncSession, now: datetime) -> dict[str, Condition]:  # noqa: C901, PLR0912
    """Find nearly empty, used-up and drying-due spools, and filaments below their minimum stock."""
    limits = await thresholds.load(db)
    drying = await db_setting.get_value(db, "drying_intervals")
    drying_weeks = drying if isinstance(drying, dict) and drying else DEFAULT_DRYING_WEEKS
    drying_keys = [k for k, v in drying_weeks.items() if isinstance(v, (int, float)) and v > 0]

    rows = await db.execute(
        sqlalchemy.select(
            models.Spool.id,
            models.Spool.archived,
            models.Spool.used_weight,
            models.Spool.initial_weight,
            models.Spool.first_used,
            models.Spool.last_used,
            models.Filament.id,
            models.Filament.name,
            models.Filament.material,
            models.Filament.weight,
            models.Vendor.name,
        )
        .join(models.Filament, models.Filament.id == models.Spool.filament_id)
        .outerjoin(models.Vendor, models.Vendor.id == models.Filament.vendor_id),
    )
    dried = dict(
        (
            await db.execute(
                sqlalchemy.select(models.SpoolField.spool_id, models.SpoolField.value).where(
                    models.SpoolField.key == DRYING_FIELD,
                ),
            )
        ).all(),
    )
    dried_events = dict(
        (
            await db.execute(
                sqlalchemy.select(models.SpoolEvent.spool_id, sqlalchemy.func.max(models.SpoolEvent.date))
                .where(models.SpoolEvent.event_type == spool_event.DRIED)
                .group_by(models.SpoolEvent.spool_id),
            )
        ).all(),
    )

    conditions: dict[str, Condition] = {}
    stock: dict[int, float] = {}
    names: dict[int, str] = {}
    for sid, archived, used, initial, first_used, last_used, fid, fname, material, fweight, vendor in rows.all():
        full = initial if initial is not None else fweight
        if full is None:
            continue
        remaining = max(full - (used or 0.0), 0.0)
        label = _filament_name(vendor, fname, material)
        names[fid] = label
        if not archived:
            stock[fid] = stock.get(fid, 0.0) + remaining
        recently_used = last_used is not None and now - last_used <= RECENTLY_USED
        if remaining < EMPTY_WEIGHT:
            if not archived or recently_used:
                data = {"spool_id": sid, "filament": label}
                conditions[f"spool_empty:{sid}"] = (events.SPOOL_EMPTY, data, "spool", sid)
            continue
        if archived:
            continue
        limit = limits.for_spool(sid, fid, material)
        if remaining < limit:
            data = {"spool_id": sid, "filament": label, "remaining": remaining, "threshold": limit}
            conditions[f"spool_low:{sid}"] = (events.SPOOL_LOW, data, "spool", sid)
        key = drying_key(material, drying_keys)
        if key is not None:
            base = _decode_date(dried.get(sid)) or dried_events.get(sid) or first_used
            if base is not None:
                due = base + timedelta(weeks=float(drying_weeks[key]))
                if due <= now:
                    data = {"spool_id": sid, "filament": label, "due": due.date().isoformat()}
                    conditions[f"drying:{sid}"] = (events.DRYING_DUE, data, "spool", sid)

    minimums = (
        await db.execute(
            sqlalchemy.select(models.FilamentField.filament_id, models.FilamentField.value).where(
                models.FilamentField.key == MIN_STOCK_FIELD,
            ),
        )
    ).all()
    for fid, raw in minimums:
        try:
            minimum = float(json.loads(raw))
        except (TypeError, ValueError):
            continue
        if minimum <= 0 or fid not in names:
            continue
        have = stock.get(fid, 0.0)
        if have < minimum:
            data = {"filament_id": fid, "filament": names[fid], "stock": have, "minimum": minimum}
            conditions[f"low_stock:{fid}"] = (events.LOW_STOCK, data, "filament", fid)
    return conditions


async def collect_conditions(db: AsyncSession, now: datetime | None = None) -> dict[str, Condition]:
    """Find every condition that holds now."""
    from spoolman.database import stocktake  # noqa: PLC0415

    now = now or _now()
    conditions = await _spool_conditions(db, now)
    for location in await stocktake.due(db, now):
        if location.due:
            last = location.last_stocktake.date().isoformat() if location.last_stocktake else "-"
            data = {"location": location.location or "-", "last": last, "interval": location.interval_days}
            conditions[f"stocktake:{location.location}"] = (events.STOCKTAKE_DUE, data, "location", None)
    if update_check.is_update_available() and update_check.latest_version:
        version = update_check.latest_version
        data = {"version": version, "current": env.get_version()}
        conditions[f"update:{version}"] = (events.UPDATE_AVAILABLE, data, None, None)
    return conditions


async def evaluate(db: AsyncSession) -> dict[str, int]:
    """Report new conditions and resolve the ones that cleared. Commits."""
    global _last_evaluation  # noqa: PLW0603
    now = _now()
    conditions = await collect_conditions(db, now)
    condition_types = [name for name, e in events.EVENTS.items() if e.condition]
    active = (
        (
            await db.execute(
                sqlalchemy.select(models.Notification).where(
                    models.Notification.active.is_(True),
                    models.Notification.event_type.in_(condition_types),
                ),
            )
        )
        .scalars()
        .all()
    )
    active_keys = {n.dedup_key for n in active}
    resolved = 0
    for notification in active:
        if notification.dedup_key not in conditions:
            notification.active = False
            notification.resolved = now
            resolved += 1

    baseline_done = await db_setting.get_value(db, "notifications_baseline_done") is True
    created: list[models.Notification] = []
    for key, (event_type, data, entity_type, entity_id) in conditions.items():
        if key in active_keys:
            continue
        notification = await create(
            db,
            event_type,
            data,
            dedup_key=key,
            entity_type=entity_type,
            entity_id=entity_id,
            deliver=baseline_done,
        )
        if notification is not None:
            created.append(notification)
    if not baseline_done:
        await _set_setting(db, "notifications_baseline_done", value=True)
    await db.commit()
    _last_evaluation = now
    for notification in created:
        await announce(notification)
    return {"created": len(created), "resolved": resolved, "active": len(active) - resolved + len(created)}


async def _set_setting(db: AsyncSession, key: str, *, value: Any) -> None:  # noqa: ANN401
    row = await db.get(models.Setting, key)
    encoded = json.dumps(value)
    if row is None:
        db.add(models.Setting(key=key, value=encoded, last_updated=_now()))
    else:
        row.value = encoded
        row.last_updated = _now()


async def note_weight_reading(
    db: AsyncSession,
    spool: models.Spool,
    *,
    detail_key: str,
    params: dict[str, Any],
) -> None:
    """Report a scale reading that cannot be right, in the caller's transaction."""
    label = spool_event.spool_label(spool)
    lang = await language(db)
    detail = _DEVIATION_TEXT[detail_key][lang if lang in _DEVIATION_TEXT[detail_key] else "en"].format(**params)
    data = {"spool_id": spool.id, "filament": label, "detail": detail, "reason": detail_key, **params}
    notification = await create(
        db,
        events.WEIGHT_DEVIATION,
        data,
        dedup_key=f"weight:{spool.id}:{_now().isoformat()}",
        entity_type="spool",
        entity_id=spool.id,
    )
    if notification is not None:
        trigger.request_evaluation()


_DEVIATION_TEXT: Final = {
    "heavier": {
        "en": "the scale read {difference} g more than expected ({measured} g instead of {expected} g).",
        "de": "die Waage zeigte {difference} g mehr als erwartet ({measured} g statt {expected} g).",
    },
    "below_tare": {
        "en": "the scale read {measured} g, less than the empty spool ({tare} g).",
        "de": "die Waage zeigte {measured} g, weniger als die leere Spule ({tare} g).",
    },
}


# Delivery.


def _link(base_url: str | None, notification: models.Notification) -> str | None:
    if not base_url:
        return None
    base = base_url.rstrip("/")
    if notification.entity_type == "spool" and notification.entity_id is not None:
        return f"{base}/?sel=spool:{notification.entity_id}"
    if notification.entity_type == "filament" and notification.entity_id is not None:
        return f"{base}/?sel=filament:{notification.entity_id}"
    return f"{base}/notifications"


def message_for(notification: models.Notification, base_url: str | None) -> providers.Message:
    """Build the outgoing message of a notification."""
    try:
        data = json.loads(notification.data) if notification.data else {}
    except ValueError:
        data = {}
    return providers.Message(
        title=notification.title,
        body=notification.message,
        severity=notification.severity,
        event_type=notification.event_type,
        created=notification.created,
        notification_id=notification.id,
        link=_link(base_url, notification),
        data=data,
    )


async def send_to_channel(channel: models.NotificationChannel, message: providers.Message) -> None:
    """Send a message through a channel. Raises DeliveryError."""
    try:
        provider = providers.get(channel.provider)
    except ValueError as exc:
        raise providers.DeliveryError(str(exc), permanent=True) from None
    try:
        secrets = secretbox.decrypt_json(SECRET_PURPOSE, channel.secret)
    except secretbox.SecretUnavailableError:
        raise providers.DeliveryError(
            "The stored credentials cannot be read (the instance secret key changed). Enter them again.",
            permanent=True,
        ) from None
    config = json.loads(channel.config or "{}")
    await provider().send(message, config, secrets)


def _retry_at(attempts: int, now: datetime) -> datetime | None:
    if attempts >= MAX_ATTEMPTS:
        return None
    return now + RETRY_DELAYS[attempts - 1]


async def deliver_due(db: AsyncSession) -> int:
    """Send the instant deliveries that are due. Commits. Returns how many were attempted."""
    now = _now()
    rows = (
        await db.execute(
            sqlalchemy.select(models.NotificationDelivery, models.NotificationChannel, models.Notification)
            .join(models.NotificationChannel, models.NotificationChannel.id == models.NotificationDelivery.channel_id)
            .join(models.Notification, models.Notification.id == models.NotificationDelivery.notification_id)
            .where(
                models.NotificationDelivery.status == PENDING,
                models.NotificationDelivery.next_attempt <= now,
            )
            .order_by(models.NotificationDelivery.id)
            .limit(DELIVERY_BATCH),
        )
    ).all()
    base_url = await db_setting.get_value(db, "base_url")
    failures: list[tuple[models.NotificationChannel, str]] = []
    for delivery, channel, notification in rows:
        if not channel.enabled:
            delivery.status = SKIPPED
            continue
        delivery.attempts += 1
        try:
            await send_to_channel(channel, message_for(notification, base_url if isinstance(base_url, str) else None))
        except providers.DeliveryError as exc:
            error = str(exc)[:500]
            delivery.last_error = error
            channel.last_error, channel.last_error_at = error, _now()
            retry = None if exc.permanent else _retry_at(delivery.attempts, _now())
            if retry is None:
                delivery.status = FAILED
                delivery.next_attempt = None
                failures.append((channel, error))
            else:
                delivery.next_attempt = retry
            logger.warning("Notification channel %s (%s): %s", channel.id, channel.provider, error)
        else:
            delivery.status = SENT
            delivery.sent = _now()
            delivery.last_error = None
            channel.last_success = _now()
    await db.commit()
    for channel, error in failures:
        await emit(
            events.INTEGRATION_FAILED,
            {"integration": f"{channel.name} ({channel.provider})", "error": error, "channel_id": channel.id},
            dedup_key=f"integration:channel:{channel.id}",
            dedup_window=timedelta(hours=24),
            exclude_channel=channel.id,
        )
    return len(rows)


async def send_digests(db: AsyncSession, now: datetime | None = None) -> int:
    """Send the daily digest of every digest channel whose hour has come. Commits."""
    now = now or _now()
    zone = await time_zone(db)
    local_now = now.replace(tzinfo=timezone.utc).astimezone(zone)
    lang = await language(db)
    base_url = await db_setting.get_value(db, "base_url")
    channels = (
        (
            await db.execute(
                sqlalchemy.select(models.NotificationChannel).where(
                    models.NotificationChannel.mode == DIGEST_MODE,
                    models.NotificationChannel.enabled.is_(True),
                ),
            )
        )
        .scalars()
        .all()
    )
    sent = 0
    for channel in channels:
        last_local = channel.last_digest.replace(tzinfo=timezone.utc).astimezone(zone) if channel.last_digest else None
        if local_now.hour < channel.digest_hour or (last_local is not None and last_local.date() == local_now.date()):
            continue
        rows = (
            await db.execute(
                sqlalchemy.select(models.NotificationDelivery, models.Notification)
                .join(models.Notification, models.Notification.id == models.NotificationDelivery.notification_id)
                .where(
                    models.NotificationDelivery.channel_id == channel.id,
                    models.NotificationDelivery.status == DIGEST,
                )
                .order_by(models.Notification.created),
            )
        ).all()
        if not rows:
            channel.last_digest = now
            continue
        title = (
            f"FiloQ Spoolman: {len(rows)} Benachrichtigungen"
            if lang == "de"
            else f"FiloQ Spoolman: {len(rows)} notifications"
        )
        body = "\n".join(f"• {n.title}: {n.message}" for _, n in rows)
        message = providers.Message(
            title=title,
            body=body[:8000],
            severity=max((n.severity for _, n in rows), key=lambda s: events.SEVERITIES.index(s)),
            event_type="digest",
            created=now,
            link=f"{base_url.rstrip('/')}/notifications" if isinstance(base_url, str) and base_url else None,
            data={"count": len(rows), "notification_ids": [n.id for _, n in rows]},
        )
        try:
            await send_to_channel(channel, message)
        except providers.DeliveryError as exc:
            error = str(exc)[:500]
            channel.last_error, channel.last_error_at = error, now
            for delivery, _ in rows:
                delivery.attempts += 1
                delivery.last_error = error
                if exc.permanent or delivery.attempts >= MAX_ATTEMPTS:
                    delivery.status = FAILED
        else:
            for delivery, _ in rows:
                delivery.status, delivery.sent, delivery.attempts = SENT, now, delivery.attempts + 1
            channel.last_digest, channel.last_success = now, now
            sent += 1
    await db.commit()
    return sent


async def send_test(channel: models.NotificationChannel, db: AsyncSession) -> None:
    """Send a test message through a channel. Raises DeliveryError."""
    lang = await language(db)
    stamp = datetime.now(tz=await time_zone(db)).strftime("%Y-%m-%d %H:%M")
    title, body = events.render(events.TEST, {"time": stamp}, lang)
    base_url = await db_setting.get_value(db, "base_url")
    message = providers.Message(
        title=title,
        body=body,
        severity=events.INFO,
        event_type=events.TEST,
        created=_now(),
        link=base_url.rstrip("/") if isinstance(base_url, str) and base_url else None,
    )
    await send_to_channel(channel, message)


async def prune(db: AsyncSession) -> int:
    """Delete notifications older than the retention that no longer hold. Commits."""
    days = await _number(db, "notification_retention_days", 90)
    if days <= 0:
        return 0
    cutoff = _now() - timedelta(days=days)
    old = sqlalchemy.select(models.Notification.id).where(
        models.Notification.active.is_(False),
        models.Notification.created < cutoff,
    )
    # SQLite does not enforce the cascades, so the children go explicitly.
    await db.execute(sqlalchemy.delete(models.NotificationRead).where(models.NotificationRead.notification_id.in_(old)))
    await db.execute(
        sqlalchemy.delete(models.NotificationDelivery).where(models.NotificationDelivery.notification_id.in_(old)),
    )
    result = await db.execute(
        sqlalchemy.delete(models.Notification).where(
            models.Notification.active.is_(False),
            models.Notification.created < cutoff,
        ),
    )
    await db.commit()
    return result.rowcount or 0


# Scheduling.


async def _with_session(work, *args: Any) -> Any:  # noqa: ANN001, ANN401
    generator = await _session()
    db = await anext(generator)
    try:
        return await work(db, *args)
    finally:
        await generator.aclose()


async def tick() -> None:
    """Evaluate when asked to or when it is time, then deliver. Runs every few seconds."""
    from spoolman import maintenance  # noqa: PLC0415

    if maintenance.active():
        return
    try:
        requested = trigger.take()
        if requested or _last_evaluation is None or _now() - _last_evaluation >= EVALUATE_EVERY:
            await _with_session(evaluate)
        await _with_session(deliver_due)
    except Exception:
        logger.exception("Notification run failed.")


async def hourly() -> None:
    """Send digests."""
    try:
        await _with_session(send_digests)
    except Exception:
        logger.exception("Sending notification digests failed.")


async def daily() -> None:
    """Apply the retention."""
    try:
        removed = await _with_session(prune)
        if removed:
            logger.info("Pruned %d old notifications.", removed)
    except Exception:
        logger.exception("Pruning notifications failed.")
