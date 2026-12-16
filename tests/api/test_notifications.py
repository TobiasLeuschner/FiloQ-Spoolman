"""The notification center: conditions, read status, channels, delivery and permissions."""

import hashlib
import hmac
import json
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

import httpx
import pytest
import sqlalchemy

from tests.api.conftest import make_spool

Maker = Callable[..., Awaitable[httpx.AsyncClient]]


class Outbox:
    """Stands in for spoolman.outbound.request and records what would have been sent."""

    def __init__(self) -> None:
        """Start with an empty outbox that answers 200."""
        self.calls: list[dict] = []
        self.status = 200
        self.error: Exception | None = None

    async def request(self, method: str, url: str, *, timeout: float = 10, **kwargs: object) -> httpx.Response:  # noqa: ARG002
        """Record the request instead of sending it."""
        from spoolman import outbound  # noqa: PLC0415

        outbound.validate_url(url)
        self.calls.append({"method": method, "url": url, **kwargs})
        if self.error is not None:
            raise self.error
        return httpx.Response(self.status, request=httpx.Request(method, url))


@pytest.fixture
def outbox(monkeypatch: pytest.MonkeyPatch) -> Outbox:
    from spoolman import outbound  # noqa: PLC0415

    box = Outbox()
    monkeypatch.setattr(outbound, "request", box.request)
    return box


async def _run(work: Callable, *args: object) -> object:
    from spoolman.notifications import engine  # noqa: PLC0415

    return await engine._with_session(work, *args)  # noqa: SLF001


async def _deliver() -> int:
    from spoolman.notifications import engine  # noqa: PLC0415

    return await _run(engine.deliver_due)  # type: ignore[return-value]


async def _deliveries() -> list:
    from spoolman.database import models  # noqa: PLC0415

    async def load(db):  # noqa: ANN001, ANN202
        return (await db.execute(sqlalchemy.select(models.NotificationDelivery))).scalars().all()

    return await _run(load)  # type: ignore[return-value]


async def _set(api: httpx.AsyncClient, key: str, value: object) -> None:
    response = await api.post(f"/setting/{key}", json=json.dumps(value))
    assert response.status_code == 200, response.text


async def _webhook(api: httpx.AsyncClient, **extra: object) -> dict:
    body = {
        "name": "Hook",
        "provider": "webhook",
        "config": {"url": "https://hooks.example.com/filoq"},
        "secrets": {"authorization": "Bearer s3cr3t-token-value", "signing_secret": "sign-me-please"},
        **extra,
    }
    response = await api.post("/notification/channels", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def _evaluate(api: httpx.AsyncClient) -> dict:
    response = await api.post("/notification/evaluate")
    assert response.status_code == 200, response.text
    return response.json()


# Conditions.


@pytest.mark.asyncio
async def test_low_spool_is_reported_once_and_resolved(api: httpx.AsyncClient):
    spool = await make_spool(api)
    assert (await _evaluate(api))["created"] == 0
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 950})

    result = await _evaluate(api)
    assert result["created"] == 1
    assert (await _evaluate(api))["created"] == 0, "a condition is reported once while it holds"

    response = await api.get("/notification")
    assert response.headers["x-total-count"] == "1"
    assert response.headers["x-unread-count"] == "1"
    item = response.json()[0]
    assert item["event_type"] == "spool_low"
    assert item["entity_type"] == "spool"
    assert item["entity_id"] == spool["id"]
    assert item["active"] is True
    assert item["read"] is False
    assert item["data"]["remaining"] == pytest.approx(50)
    assert "Galaxy Black" in item["message"]

    # A correction back up clears it.
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": -500})
    assert (await _evaluate(api))["resolved"] == 1
    assert (await api.get("/notification", params={"active_only": True})).json() == []
    resolved = (await api.get("/notification")).json()[0]
    assert resolved["active"] is False
    assert resolved["resolved"] is not None


@pytest.mark.asyncio
async def test_empty_spool_and_minimum_stock(api: httpx.AsyncClient):
    await api.post("/field/filament/filoq_min_stock", json={"name": "Minimum stock", "field_type": "float"})
    spool = await make_spool(api)
    response = await api.patch(f"/filament/{spool['filament']['id']}", json={"extra": {"filoq_min_stock": "1500"}})
    assert response.status_code == 200, response.text
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 1000})
    await _evaluate(api)
    types = sorted(n["event_type"] for n in (await api.get("/notification")).json())
    assert types == ["low_stock", "spool_empty"]


@pytest.mark.asyncio
async def test_drying_is_due_after_the_interval(api: httpx.AsyncClient):
    await api.post("/field/spool/filoq_last_dried", json={"name": "Last dried", "field_type": "datetime"})
    spool = await make_spool(api)
    await _set(api, "drying_intervals", {"PLA": 2})
    dried = (datetime.utcnow() - timedelta(weeks=3)).isoformat() + "Z"
    response = await api.patch(f"/spool/{spool['id']}", json={"extra": {"filoq_last_dried": json.dumps(dried)}})
    assert response.status_code == 200, response.text
    await _evaluate(api)
    items = (await api.get("/notification")).json()
    assert [n["event_type"] for n in items] == ["drying_due"]

    # Drying it again (the app writes the field) clears the condition.
    now = datetime.utcnow().isoformat() + "Z"
    await api.patch(f"/spool/{spool['id']}", json={"extra": {"filoq_last_dried": json.dumps(now)}})
    assert (await _evaluate(api))["resolved"] == 1


@pytest.mark.asyncio
async def test_thresholds_resolve_spool_then_filament_then_material(api: httpx.AsyncClient):
    spool = await make_spool(api)
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 300})  # 700 g left

    bad = await api.put("/notification/thresholds", json={"scope": "printer", "scope_key": "x", "low_weight": 1})
    assert bad.status_code == 400
    response = await api.put(
        "/notification/thresholds", json={"scope": "material", "scope_key": "PLA", "low_weight": 800}
    )
    assert response.status_code == 200, response.text
    assert response.json()["scope_key"] == "pla"
    await _evaluate(api)
    assert [n["event_type"] for n in (await api.get("/notification")).json()] == ["spool_low"]
    inventory = (await api.get("/stats/inventory")).json()
    assert inventory["nearly_empty_spools"] == 1

    # The spool's own threshold wins over the material's.
    own = await api.put(
        "/notification/thresholds",
        json={"scope": "spool", "scope_key": str(spool["id"]), "low_weight": 100},
    )
    assert (await _evaluate(api))["resolved"] == 1
    assert (await api.get("/stats/inventory")).json()["nearly_empty_spools"] == 0
    listed = (await api.get("/notification/thresholds")).json()
    assert {t["scope"] for t in listed} == {"material", "spool"}
    assert (await api.delete(f"/notification/thresholds/{own.json()['id']}")).status_code == 204
    assert (await api.delete(f"/notification/thresholds/{own.json()['id']}")).status_code == 404


@pytest.mark.asyncio
async def test_event_switch_turns_an_event_off(api: httpx.AsyncClient):
    spool = await make_spool(api)
    await _set(api, "notification_events", {"spool_low": False})
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 950})
    assert (await _evaluate(api))["created"] == 0
    listed = {e["name"]: e for e in (await api.get("/notification/events")).json()}
    assert listed["spool_low"]["enabled"] is False
    assert listed["spool_empty"]["enabled"] is True
    assert "test" not in listed


@pytest.mark.asyncio
async def test_implausible_scale_reading_is_reported(api: httpx.AsyncClient):
    spool = await make_spool(api)
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 300})  # 900 g gross expected
    response = await api.put(f"/spool/{spool['id']}/measure", json={"weight": 1000})
    assert response.status_code == 200, response.text
    items = (await api.get("/notification")).json()
    assert [n["event_type"] for n in items] == ["weight_deviation"]
    assert items[0]["data"]["reason"] == "heavier"
    assert items[0]["data"]["difference"] == pytest.approx(100)

    # A plausible reading is not.
    await api.put(f"/spool/{spool['id']}/measure", json={"weight": 990})
    assert len((await api.get("/notification")).json()) == 1


@pytest.mark.asyncio
async def test_german_texts(api: httpx.AsyncClient):
    spool = await make_spool(api)
    await _set(api, "notification_language", "de")
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 1000})
    await _evaluate(api)
    item = (await api.get("/notification")).json()[0]
    assert item["title"].startswith("Spule")
    assert item["message"].endswith("ist leer.")


@pytest.mark.asyncio
async def test_texts_in_the_readers_language(api: httpx.AsyncClient):
    spool = await make_spool(api)
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 1000})
    await _evaluate(api)
    stored = (await api.get("/notification")).json()[0]
    assert stored["title"].startswith("Spool")
    german = (await api.get("/notification", params={"lang": "de-DE"})).json()[0]
    assert german["title"].startswith("Spule")
    assert german["message"].endswith("ist leer.")
    # Unknown languages fall back to English; malformed ones are refused.
    assert (await api.get("/notification", params={"lang": "fr"})).json()[0]["title"] == stored["title"]
    assert (await api.get("/notification", params={"lang": "../x"})).status_code == 422


# Read status and preferences.


@pytest.mark.asyncio
async def test_read_status_is_per_user(as_user: Maker):
    admin = await as_user("admin", "manage", admin=True)
    reader = await as_user("reader", "read")
    spool = await make_spool(admin)
    await admin.put(f"/spool/{spool['id']}/use", json={"use_weight": 1000})
    await _evaluate(admin)
    item = (await reader.get("/notification")).json()[0]

    assert (await reader.post(f"/notification/{item['id']}/read")).status_code == 200
    assert (await reader.get("/notification/summary")).json()["unread"] == 0
    assert (await admin.get("/notification/summary")).json()["unread"] == 1
    assert (await reader.get("/notification", params={"unread_only": True})).json() == []

    assert (await reader.post(f"/notification/{item['id']}/unread")).status_code == 200
    assert (await reader.get("/notification/summary")).json()["unread"] == 1
    assert (await admin.post("/notification/read-all")).status_code == 200
    assert (await admin.get("/notification/summary")).json()["unread"] == 0
    assert (await reader.post("/notification/999/read")).status_code == 404

    # Deleting is for managers.
    assert (await reader.delete(f"/notification/{item['id']}")).status_code == 403
    assert (await admin.delete(f"/notification/{item['id']}")).status_code == 204


@pytest.mark.asyncio
async def test_muted_events_are_hidden_for_that_user_only(as_user: Maker):
    admin = await as_user("admin", "manage", admin=True)
    reader = await as_user("reader", "read")
    spool = await make_spool(admin)
    await admin.put(f"/spool/{spool['id']}/use", json={"use_weight": 1000})
    await _evaluate(admin)

    assert (await reader.put("/notification/preferences", json={"muted_events": ["nope"]})).status_code == 400
    response = await reader.put("/notification/preferences", json={"muted_events": ["spool_empty"]})
    assert response.status_code == 200
    assert (await reader.get("/notification/preferences")).json() == {"muted_events": ["spool_empty"]}
    assert (await reader.get("/notification")).json() == []
    assert len((await reader.get("/notification", params={"include_muted": True})).json()) == 1
    assert (await reader.get("/notification/summary")).json()["unread"] == 0
    assert len((await admin.get("/notification")).json()) == 1


# Channels.


@pytest.mark.asyncio
async def test_channel_secrets_are_encrypted_and_never_returned(api: httpx.AsyncClient):
    from spoolman.database import models  # noqa: PLC0415

    channel = await _webhook(api)
    assert channel["secrets_set"] == ["authorization", "signing_secret"]
    assert channel["secrets_readable"] is True
    for response in (
        await api.get("/notification/channels"),
        await api.get(f"/notification/channels/{channel['id']}"),
        await api.patch(f"/notification/channels/{channel['id']}", json={"name": "Renamed"}),
    ):
        assert response.status_code == 200
        assert "s3cr3t" not in response.text
        assert "sign-me" not in response.text

    async def stored(db):  # noqa: ANN001, ANN202
        return await db.get(models.NotificationChannel, channel["id"])

    row = await _run(stored)
    assert row.secret.startswith("fq1:")
    assert "s3cr3t" not in row.secret
    assert "s3cr3t" not in row.config

    # Omitted secrets are kept; an empty value removes one.
    patched = await api.patch(f"/notification/channels/{channel['id']}", json={"secrets": {"signing_secret": ""}})
    assert patched.json()["secrets_set"] == ["authorization"]
    # The settings endpoint, which anyone may read, holds none of it.
    assert "s3cr3t" not in (await api.get("/setting/")).text


@pytest.mark.asyncio
async def test_channel_validation(api: httpx.AsyncClient):
    async def create(**body: object) -> httpx.Response:
        return await api.post("/notification/channels", json={"name": "x", **body})

    assert (await create(provider="pigeon")).status_code == 400
    assert (await create(provider="webhook", config={})).status_code == 400
    assert (await create(provider="webhook", config={"url": "ftp://example.com/"})).status_code == 400
    # Cloud metadata and loopback are refused (SSRF).
    assert (await create(provider="webhook", config={"url": "http://169.254.169.254/latest"})).status_code == 400
    assert (await create(provider="webhook", config={"url": "http://127.0.0.1:8000/"})).status_code == 400
    assert (await create(provider="webhook", config={"url": "https://user:pw@example.com/"})).status_code == 400
    assert (await create(provider="ntfy", config={"topic": "a/b"})).status_code == 400
    assert (await create(provider="discord", secrets={"webhook_url": "https://example.com/x"})).status_code == 400
    assert (
        await create(provider="webhook", config={"url": "https://example.com/"}, events=["nope"])
    ).status_code == 400
    assert (await create(provider="webhook", config={"url": "https://example.com/"}, mode="hourly")).status_code == 400
    # A LAN address is fine: self-hosted services live there.
    ok = await create(provider="gotify", config={"server_url": "http://192.168.1.20:8080"}, secrets={"app_token": "t"})
    assert ok.status_code == 201, ok.text
    # Unknown config keys are dropped.
    ok = await create(provider="webhook", config={"url": "https://example.com/", "evil": "1"})
    assert "evil" not in ok.json()["config"]


@pytest.mark.asyncio
async def test_providers_are_listed_with_their_fields(api: httpx.AsyncClient):
    listed = {p["name"]: p for p in (await api.get("/notification/providers")).json()}
    assert set(listed) == {"webhook", "ntfy", "gotify", "discord", "telegram", "email", "home_assistant"}
    telegram = {f["key"]: f for f in listed["telegram"]["fields"]}
    assert telegram["bot_token"]["secret"] is True
    assert telegram["chat_id"]["secret"] is False


@pytest.mark.asyncio
async def test_channels_are_for_administrators(as_user: Maker, as_key: Maker):
    admin = await as_user("admin", "manage", admin=True)
    manager = await as_user("manager", "manage")
    key = await as_key("Voron", "manage")
    channel = await _webhook(admin)
    for client in (manager, key):
        assert (await client.get("/notification/channels")).status_code == 403
        assert (await client.get("/notification/providers")).status_code == 403
        assert (await client.post(f"/notification/channels/{channel['id']}/test")).status_code == 403
        assert (await client.delete(f"/notification/channels/{channel['id']}")).status_code == 403
        assert (
            await client.patch(
                f"/notification/channels/{channel['id']}", json={"config": {"url": "https://evil.test/"}}
            )
        ).status_code == 403
        assert (await client.get("/notification", params={"include_deliveries": True})).status_code == 403
    # Thresholds need edit, reading needs read.
    reader = await as_user("reader", "read")
    assert (await reader.get("/notification")).status_code == 200
    assert (await reader.get("/notification/thresholds")).status_code == 200
    put = await reader.put("/notification/thresholds", json={"scope": "material", "scope_key": "pla", "low_weight": 1})
    assert put.status_code == 403
    assert (await reader.post("/notification/evaluate")).status_code == 403

    audit = (await admin.get("/auth/audit")).json()
    assert "notification_channel.created" in {e["event"] for e in audit}


@pytest.mark.asyncio
async def test_baseline_is_not_delivered_but_later_conditions_are(api: httpx.AsyncClient, outbox: Outbox):
    first = await make_spool(api)
    await api.put(f"/spool/{first['id']}/use", json={"use_weight": 1000})
    channel = await _webhook(api)

    # The first run after an upgrade records what already holds, without sending it anywhere.
    assert (await _evaluate(api))["created"] == 1
    assert await _deliveries() == []
    assert await _deliver() == 0

    second = await make_spool(api)
    await api.put(f"/spool/{second['id']}/use", json={"use_weight": 950})
    await _evaluate(api)
    assert await _deliver() == 1
    assert len(outbox.calls) == 1
    call = outbox.calls[0]
    assert call["url"] == "https://hooks.example.com/filoq"
    payload = json.loads(call["content"])
    assert payload["event"] == "spool_low"
    assert payload["data"]["spool_id"] == second["id"]
    assert call["headers"]["Authorization"] == "Bearer s3cr3t-token-value"
    expected = hmac.new(b"sign-me-please", call["content"], hashlib.sha256).hexdigest()
    assert call["headers"]["X-FiloQ-Signature"] == f"sha256={expected}"
    assert [d.status for d in await _deliveries()] == ["sent"]

    details = (await api.get("/notification", params={"include_deliveries": True})).json()
    delivered = next(n for n in details if n["entity_id"] == second["id"])
    assert delivered["deliveries"][0]["status"] == "sent"
    assert delivered["deliveries"][0]["channel_id"] == channel["id"]
    assert (await api.get(f"/notification/channels/{channel['id']}")).json()["last_success"] is not None


@pytest.mark.asyncio
async def test_temporary_failures_are_retried_with_backoff(api: httpx.AsyncClient, outbox: Outbox):
    await _evaluate(api)  # baseline
    await _webhook(api)
    spool = await make_spool(api)
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 1000})
    await _evaluate(api)

    outbox.status = 503
    assert await _deliver() == 1
    (delivery,) = await _deliveries()
    assert delivery.status == "pending"
    assert delivery.attempts == 1
    assert delivery.next_attempt > datetime.utcnow() + timedelta(seconds=30)
    assert "503" in delivery.last_error
    # Not due yet.
    assert await _deliver() == 0


@pytest.mark.asyncio
async def test_permanent_failure_is_reported_without_leaking_credentials(api: httpx.AsyncClient, outbox: Outbox):
    await _evaluate(api)  # baseline
    channel = await _webhook(api)
    spool = await make_spool(api)
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 1000})
    await _evaluate(api)

    outbox.status = 401
    await _deliver()
    (delivery,) = await _deliveries()
    assert delivery.status == "failed"
    items = (await api.get("/notification")).json()
    failed = [n for n in items if n["event_type"] == "integration_failed"]
    assert len(failed) == 1
    assert "Hook" in failed[0]["title"]
    assert "401" in failed[0]["message"]
    # The failure is not sent to the channel that failed.
    assert len(await _deliveries()) == 1
    shown = await api.get(f"/notification/channels/{channel['id']}")
    assert "401" in shown.json()["last_error"]

    # A second failure within a day is not reported again.
    spool2 = await make_spool(api)
    await api.put(f"/spool/{spool2['id']}/use", json={"use_weight": 1000})
    await _evaluate(api)
    await _deliver()
    items = (await api.get("/notification")).json()
    assert len([n for n in items if n["event_type"] == "integration_failed"]) == 1


@pytest.mark.asyncio
async def test_channel_test_redacts_tokens(api: httpx.AsyncClient, outbox: Outbox):
    token = "123456789:AAEhBP0av28XyzTokenTokenToken12345"
    response = await api.post(
        "/notification/channels",
        json={"name": "TG", "provider": "telegram", "config": {"chat_id": "42"}, "secrets": {"bot_token": token}},
    )
    assert response.status_code == 201, response.text
    channel = response.json()

    ok = await api.post(f"/notification/channels/{channel['id']}/test")
    assert ok.json()["ok"] is True
    assert token in outbox.calls[0]["url"]
    assert outbox.calls[0]["json"]["chat_id"] == "42"

    outbox.error = httpx.ConnectError(f"Cannot connect to https://api.telegram.org/bot{token}/sendMessage")
    failed = await api.post(f"/notification/channels/{channel['id']}/test")
    body = failed.json()
    assert body["ok"] is False
    assert token not in failed.text
    assert "AAEhBP0" not in failed.text
    assert "ConnectError" in body["error"]
    assert token not in (await api.get(f"/notification/channels/{channel['id']}")).text


@pytest.mark.asyncio
async def test_digest_collects_notifications(api: httpx.AsyncClient, outbox: Outbox):
    from spoolman.notifications import engine  # noqa: PLC0415

    await _evaluate(api)  # baseline
    await _webhook(api, mode="digest", digest_hour=0)
    for _ in range(2):
        spool = await make_spool(api)
        await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 1000})
    await _evaluate(api)
    assert await _deliver() == 0, "digest deliveries wait"
    assert {d.status for d in await _deliveries()} == {"digest"}

    assert await _run(engine.send_digests) == 1
    assert len(outbox.calls) == 1
    payload = json.loads(outbox.calls[0]["content"])
    assert payload["event"] == "digest"
    assert payload["data"]["count"] == 2
    assert {d.status for d in await _deliveries()} == {"sent"}
    # Once a day.
    assert await _run(engine.send_digests) == 0


@pytest.mark.asyncio
async def test_disabled_and_filtered_channels_get_nothing(api: httpx.AsyncClient):
    await _evaluate(api)  # baseline
    await _webhook(api, enabled=False)
    await _webhook(api, events=["stocktake_due"])
    await _webhook(api, min_severity="error")
    spool = await make_spool(api)
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 950})  # spool_low is a warning
    await _evaluate(api)
    assert await _deliveries() == []


@pytest.mark.asyncio
async def test_deleting_a_channel_removes_its_deliveries(api: httpx.AsyncClient):
    await _evaluate(api)
    channel = await _webhook(api)
    spool = await make_spool(api)
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 1000})
    await _evaluate(api)
    assert len(await _deliveries()) == 1
    assert (await api.delete(f"/notification/channels/{channel['id']}")).status_code == 204
    assert await _deliveries() == []
    assert (await api.get(f"/notification/channels/{channel['id']}")).status_code == 404


@pytest.mark.asyncio
async def test_prune_keeps_active_conditions(api: httpx.AsyncClient):
    from spoolman.database import models  # noqa: PLC0415
    from spoolman.notifications import engine  # noqa: PLC0415

    spool = await make_spool(api)
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 1000})
    await _evaluate(api)
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": -1000})
    await api.put(f"/spool/{spool['id']}/measure", json={"weight": 1500})  # weight deviation, an event
    await _evaluate(api)

    async def age(db):  # noqa: ANN001, ANN202
        await db.execute(sqlalchemy.update(models.Notification).values(created=datetime.utcnow() - timedelta(days=200)))
        await db.commit()

    await _run(age)
    await _run(engine.prune)
    remaining = (await api.get("/notification")).json()
    # Everything is inactive by now (resolved condition, one-off event).
    assert remaining == [] or all(n["active"] for n in remaining)


@pytest.mark.asyncio
async def test_capabilities_announce_notifications(api: httpx.AsyncClient):
    features = (await api.get("/capabilities")).json()["features"]
    assert features["notifications"] == 1
    assert features["notification_channels"] == 1


def test_drying_key_matches_the_app():
    from spoolman.notifications.engine import drying_key  # noqa: PLC0415

    keys = ["PLA", "PETG", "PA", "PC", "TPU"]
    assert drying_key("PETG", keys) == "PETG"
    assert drying_key("petg hf", keys) == "PETG"
    assert drying_key("PA12-CF", keys) == "PA"
    assert drying_key("Nylon", keys) == "PA"
    assert drying_key("PAHT-CF", keys) == "PA"
    assert drying_key("PCTG", keys) is None
    assert drying_key("PC", keys) == "PC"
    assert drying_key(None, keys) is None
