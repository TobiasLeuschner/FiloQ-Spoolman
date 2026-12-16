"""Safe retries of write requests with an ``Idempotency-Key`` header.

A phone that loses its connection while booking 23 g does not know whether the server got the
request. Sending it again must not book 46 g. A client that sends ``Idempotency-Key: <random>``
with a write gets the stored answer to the first request when it repeats it, and the write runs
once. Without the header nothing changes, so existing clients keep their behaviour.

Rules, documented for clients in documentation/API.md:

* Keys are scoped to the credential: one user's key never matches another user's.
* The same key with a different body or endpoint is refused with 422.
* A duplicate that arrives while the first is still running gets 409 and may retry.
* Keys are kept for 24 hours.
* Failed requests (an exception, or any 5xx) are not stored, so they can be retried.

The key is reserved, and committed, before the work starts. The unique index on
(scope, key) makes the reservation atomic on every supported database, so two concurrent
duplicates cannot both run.
"""

import datetime
import hashlib
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Final

import sqlalchemy
from fastapi.encoders import jsonable_encoder
from scheduler.asyncio.scheduler import Scheduler
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from spoolman import context
from spoolman.auth.principal import PrincipalKind
from spoolman.database import models

logger = logging.getLogger(__name__)

HEADER: Final = "idempotency-key"
REPLAY_HEADER: Final = "Idempotent-Replayed"
MAX_KEY_LENGTH: Final = 128
RETENTION: Final = datetime.timedelta(hours=24)


def _now() -> datetime.datetime:
    return datetime.datetime.utcnow().replace(microsecond=0)


def _scope() -> str:
    principal = context.current().principal
    if principal is None:
        return "anonymous"
    if principal.kind is PrincipalKind.APIKEY:
        return f"apikey:{principal.api_key_id}"
    if principal.kind is PrincipalKind.USER:
        return f"user:{principal.user_id}"
    # Authentication switched off: everyone is the same caller.
    return str(principal.kind)


def _hash(body: Any) -> str:  # noqa: ANN401
    encoded = json.dumps(jsonable_encoder(body), sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _message(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"message": message})


async def run(  # noqa: PLR0911
    request: Request,
    db: AsyncSession,
    body: Any,  # noqa: ANN401
    handler: Callable[[], Awaitable[Any]],
    *,
    status_code: int = 200,
) -> Any:  # noqa: ANN401
    """Run a write handler at most once per idempotency key.

    Uses the request's own session: on SQLite a second session would wait for the write lock
    the request's session holds, and a reservation committed with the request's session is
    what a concurrent duplicate sees on the other databases.

    Args:
        request: The request, for the header and the endpoint.
        db: The request's database session.
        body: The parsed request body, compared between repeats.
        handler: Does the work. Returns a response or a model to encode.
        status_code: The status of a successful non-Response result.

    Returns:
        The handler's result, or the stored answer of an earlier run.

    """
    key = request.headers.get(HEADER)
    if key is None:
        return await handler()
    key = key.strip()
    if not key or len(key) > MAX_KEY_LENGTH or not key.isprintable():
        return _message(400, f"Idempotency-Key must be 1 to {MAX_KEY_LENGTH} printable characters.")

    scope = _scope()
    endpoint = f"{request.method} {request.url.path}"[:256]
    request_hash = _hash(body)

    # A key older than the retention window is forgotten, even before the sweep removed it.
    await db.execute(
        sqlalchemy.delete(models.IdempotencyRecord).where(
            models.IdempotencyRecord.scope == scope,
            models.IdempotencyRecord.key == key,
            models.IdempotencyRecord.created < _now() - RETENTION,
        ),
    )
    record = models.IdempotencyRecord(
        scope=scope,
        key=key,
        endpoint=endpoint,
        request_hash=request_hash,
        created=_now(),
    )
    db.add(record)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        existing = (
            await db.execute(
                sqlalchemy.select(models.IdempotencyRecord).where(
                    models.IdempotencyRecord.scope == scope,
                    models.IdempotencyRecord.key == key,
                ),
            )
        ).scalar_one_or_none()
        if existing is None:
            return _message(409, "A request with this Idempotency-Key is being processed. Retry shortly.")
        if existing.endpoint != endpoint or existing.request_hash != request_hash:
            return _message(422, "This Idempotency-Key was already used for a different request.")
        if existing.status_code is None:
            return _message(409, "A request with this Idempotency-Key is being processed. Retry shortly.")
        return Response(
            content=existing.response or "",
            status_code=existing.status_code,
            media_type="application/json",
            headers={REPLAY_HEADER: "true"},
        )
    record_id = record.id

    try:
        result = await handler()
    except BaseException:
        await _forget(db, record_id)
        raise

    if isinstance(result, Response):
        status = result.status_code
        content = bytes(result.body).decode() if hasattr(result, "body") else ""
        response = result
    else:
        status = status_code
        encoded = jsonable_encoder(result, exclude_none=True)
        content = json.dumps(encoded)
        response = JSONResponse(status_code=status, content=encoded)

    if status >= 500:  # noqa: PLR2004
        await _forget(db, record_id)
        return response
    await db.execute(
        sqlalchemy.update(models.IdempotencyRecord)
        .where(models.IdempotencyRecord.id == record_id)
        .values(status_code=status, response=content),
    )
    await db.commit()
    return response


async def _forget(db: AsyncSession, record_id: int) -> None:
    """Drop a reservation so that the request can be retried."""
    try:
        await db.rollback()
        await db.execute(sqlalchemy.delete(models.IdempotencyRecord).where(models.IdempotencyRecord.id == record_id))
        await db.commit()
    except Exception:
        logger.exception("Failed to release an idempotency key.")


async def _session():  # noqa: ANN202
    # Imported here: the database module needs a configured database, this one does not.
    from spoolman.database.database import get_db_session  # noqa: PLC0415

    return get_db_session()


async def _prune() -> None:
    generator = await _session()
    db = await anext(generator)
    try:
        await db.execute(
            sqlalchemy.delete(models.IdempotencyRecord).where(models.IdempotencyRecord.created < _now() - RETENTION),
        )
        await db.commit()
    finally:
        await generator.aclose()


def schedule_tasks(scheduler: Scheduler) -> None:
    """Remove expired keys every hour."""
    scheduler.hourly(datetime.time(minute=17, second=0), _prune)  # type: ignore[arg-type]
