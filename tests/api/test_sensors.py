"""Sensors read by the server: sources, assignments, the run, the history and permissions."""

import json
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

import httpx
import pytest
import sqlalchemy

from tests.api.conftest import make_spool

Maker = Callable[..., Awaitable[httpx.AsyncClient]]

HA = "http://homeassistant.local:8123"
TOKEN = "ha-long-lived-token-0123456789"


class FakeNet:
    """Stands in for spoolman.outbound.request: Home Assistant and a Node-RED endpoint."""

    def __init__(self) -> None:
        """Start with a box at 45 % / 21.3 °C."""
        self.calls: list[dict] = []
        self.states: dict[str, dict] = {
            "sensor.box_humidity": {
                "state": "45.04",
                "attributes": {"unit_of_measurement": "%", "device_class": "humidity", "friendly_name": "Box humidity"},
            },
            "sensor.box_temperature": {
                "state": "70.3",
                "attributes": {"unit_of_measurement": "°F", "device_class": "temperature", "friendly_name": "Box temp"},
            },
            "sensor.power": {"state": "12", "attributes": {"unit_of_measurement": "W"}},
        }
        self.nodered: object = {"payload": {"humidity": "38,5", "temperature": 22}}
        self.down = False

    async def request(self, method: str, url: str, *, timeout: float = 10, **kwargs: object) -> httpx.Response:  # noqa: ARG002, PLR0911
        """Answer like the real services would."""
        from spoolman import outbound  # noqa: PLC0415

        outbound.validate_url(url)
        headers = kwargs.get("headers") or {}
        self.calls.append({"method": method, "url": url, "headers": headers})
        request = httpx.Request(method, url)
        if self.down:
            raise httpx.ConnectError("connection refused", request=request)
        if url.startswith(HA):
            if headers.get("Authorization") != f"Bearer {TOKEN}":  # type: ignore[union-attr]
                return httpx.Response(401, request=request)
            path = url[len(HA) :]
            if path == "/api/":
                return httpx.Response(200, json={"message": "API running."}, request=request)
            if path == "/api/states":
                states = [{"entity_id": k, **v} for k, v in self.states.items()]
                return httpx.Response(200, json=states, request=request)
            entity = path.removeprefix("/api/states/")
            if entity in self.states:
                return httpx.Response(200, json={"entity_id": entity, **self.states[entity]}, request=request)
            return httpx.Response(404, request=request)
        if url == "http://nodered.local:1880/filoq/box":
            if headers.get("X-Api-Key") != "nr-key":  # type: ignore[union-attr]
                return httpx.Response(403, request=request)
            return httpx.Response(200, json=self.nodered, request=request)
        return httpx.Response(200, text="ok", request=request)


@pytest.fixture
def net(monkeypatch: pytest.MonkeyPatch) -> FakeNet:
    from spoolman import outbound  # noqa: PLC0415

    fake = FakeNet()
    monkeypatch.setattr(outbound, "request", fake.request)
    return fake


async def _ha(api: httpx.AsyncClient, **extra: object) -> dict:
    response = await api.post(
        "/sensor/sources",
        json={"name": "Home", "kind": "home_assistant", "url": HA, "token": TOKEN, **extra},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _bind(api: httpx.AsyncClient, **body: object) -> dict:
    response = await api.post("/sensor/bindings", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def _read(api: httpx.AsyncClient) -> dict:
    response = await api.post("/sensor/read")
    assert response.status_code == 200, response.text
    return response.json()


async def _spool(api: httpx.AsyncClient, spool_id: int) -> dict:
    return (await api.get(f"/spool/{spool_id}")).json()


async def _run_at(now: datetime) -> object:
    from spoolman.sensors import engine  # noqa: PLC0415

    return await engine._with_session(lambda db: engine.run(db, now=now))  # noqa: SLF001


# Sources.


@pytest.mark.asyncio
async def test_token_is_encrypted_and_never_returned(api: httpx.AsyncClient, net: FakeNet):  # noqa: ARG001
    source = await _ha(api)
    assert source["token_set"] is True
    assert source["secrets_readable"] is True
    assert TOKEN not in json.dumps(source)
    assert TOKEN not in (await api.get("/sensor/sources")).text

    from spoolman.database import models  # noqa: PLC0415
    from spoolman.sensors import engine  # noqa: PLC0415

    async def stored(db):  # noqa: ANN001, ANN202
        return (await db.execute(sqlalchemy.select(models.SensorSource.secret))).scalar_one()

    raw = await engine._with_session(stored)  # noqa: SLF001
    assert TOKEN not in raw

    # Changing the URL keeps the token.
    changed = await api.patch(f"/sensor/sources/{source['id']}", json={"url": "http://homeassistant.local:8123/"})
    assert changed.status_code == 200, changed.text
    assert changed.json()["token_set"] is True


@pytest.mark.asyncio
async def test_connection_test_and_entities(api: httpx.AsyncClient, net: FakeNet):
    assert (
        await api.post("/sensor/sources/test", json={"name": "x", "kind": "home_assistant", "url": HA, "token": "bad"})
    ).json() == {"ok": False, "error": "unauthorized: 401", "kind": "unauthorized"}
    source = await _ha(api)
    assert (await api.post(f"/sensor/sources/{source['id']}/test")).json()["ok"] is True

    entities = (await api.get(f"/sensor/sources/{source['id']}/entities")).json()
    assert [(e["entity_id"], e["metric"]) for e in entities] == [
        ("sensor.box_humidity", "humidity"),
        ("sensor.box_temperature", "temperature"),
    ]

    net.down = True
    failed = (await api.post(f"/sensor/sources/{source['id']}/test")).json()
    assert failed["ok"] is False
    assert failed["kind"] == "unreachable"
    assert (await api.get("/sensor/sources")).json()[0]["last_error"].startswith("unreachable")


@pytest.mark.asyncio
async def test_source_validation(api: httpx.AsyncClient):
    no_token = await api.post("/sensor/sources", json={"name": "H", "kind": "home_assistant", "url": HA})
    assert no_token.status_code == 400
    metadata = await api.post(
        "/sensor/sources",
        json={"name": "H", "kind": "http", "url": "http://169.254.169.254/latest/meta-data"},
    )
    assert metadata.status_code == 400
    bad_header = await api.post(
        "/sensor/sources",
        json={"name": "H", "kind": "http", "url": "http://nodered.local:1880", "headers": {"X Bad": "1"}},
    )
    assert bad_header.status_code == 400


# Assignments and the run.


@pytest.mark.asyncio
async def test_location_binding_writes_spools_and_location_without_history(api: httpx.AsyncClient, net: FakeNet):  # noqa: ARG001
    shelf = await make_spool(api, location="Dry box")
    other = await make_spool(api, location="Dry box")
    archived = await make_spool(api, location="Dry box", archived=True)
    elsewhere = await make_spool(api, location="Shelf")
    source = await _ha(api)
    binding = await _bind(
        api,
        source_id=source["id"],
        location="Dry box",
        humidity={"entity": "sensor.box_humidity"},
        temperature={"entity": "sensor.box_temperature"},
    )
    assert binding["location"] == "Dry box"
    assert binding["location_id"] is not None

    result = await _read(api)
    assert result["spools_written"] == 2
    assert result["locations_written"] == 1
    read = result["bindings"][0]
    assert read["last_humidity"] == 45.0
    assert read["last_temperature"] == 21.3  # 70.3 °F
    assert read["too_humid"] is True  # above the general 40 %
    assert read["last_error"] is None

    for spool in (shelf, other):
        extra = (await _spool(api, spool["id"]))["extra"]
        assert json.loads(extra["filoq_humidity"]) == 45.0
        assert json.loads(extra["filoq_temperature"]) == 21.3
        assert json.loads(extra["filoq_climate_at"]).endswith("Z")
    assert "filoq_humidity" not in (await _spool(api, archived["id"]))["extra"]
    assert "filoq_humidity" not in (await _spool(api, elsewhere["id"]))["extra"]

    location = (await api.get("/location/Dry box")).json()
    assert json.loads(location["extra"]["filoq_humidity"]) == 45.0

    # The fields were created, for spools and for locations.
    assert "filoq_humidity" in {f["key"] for f in (await api.get("/field/spool")).json()}
    assert "filoq_temperature" in {f["key"] for f in (await api.get("/field/location")).json()}

    # A climate value is not a change of the spool: its history stays as it was.
    history = (await api.get(f"/spool/{shelf['id']}/history")).json()
    assert all("filoq_" not in json.dumps(e) for e in history)


@pytest.mark.asyncio
async def test_values_are_rewritten_only_when_changed_or_old(api: httpx.AsyncClient, net: FakeNet):
    spool = await make_spool(api, location="Dry box")
    source = await _ha(api)
    await _bind(api, source_id=source["id"], location="Dry box", humidity={"entity": "sensor.box_humidity"})
    start = datetime(2027, 1, 1, 12, 0)  # noqa: DTZ001 - the server keeps naive UTC
    await _run_at(start)
    first = (await _spool(api, spool["id"]))["extra"]["filoq_climate_at"]

    net.states["sensor.box_humidity"]["state"] = "45.6"  # less than 1 % off
    await _run_at(start + timedelta(minutes=5))
    assert (await _spool(api, spool["id"]))["extra"]["filoq_climate_at"] == first

    net.states["sensor.box_humidity"]["state"] = "47"
    await _run_at(start + timedelta(minutes=10))
    extra = (await _spool(api, spool["id"]))["extra"]
    assert json.loads(extra["filoq_humidity"]) == 47.0
    assert extra["filoq_climate_at"] != first

    net.states["sensor.box_humidity"]["state"] = "47.2"
    await _run_at(start + timedelta(hours=7))  # unchanged, but six hours old
    assert json.loads((await _spool(api, spool["id"]))["extra"]["filoq_climate_at"]) == "2027-01-01T19:00:00Z"


@pytest.mark.asyncio
async def test_spool_binding_wins_per_value(api: httpx.AsyncClient, net: FakeNet):  # noqa: ARG001
    in_box = await make_spool(api, location="Dry box")
    neighbour = await make_spool(api, location="Dry box")
    ha = await _ha(api)
    nodered = (
        await api.post(
            "/sensor/sources",
            json={
                "name": "Node-RED",
                "kind": "http",
                "url": "http://nodered.local:1880",
                "headers": {"X-Api-Key": "nr-key"},
            },
        )
    ).json()
    assert "nr-key" not in json.dumps(nodered)
    assert nodered["header_names"] == ["X-Api-Key"]
    await _bind(
        api,
        source_id=ha["id"],
        location="Dry box",
        humidity={"entity": "sensor.box_humidity"},
        temperature={"entity": "sensor.box_temperature"},
    )
    # Its own dry box: humidity from Node-RED; temperature still from the room.
    await _bind(
        api,
        source_id=nodered["id"],
        spool_id=in_box["id"],
        humidity={"entity": "/filoq/box", "path": "payload.humidity"},
    )
    await _read(api)
    own = (await _spool(api, in_box["id"]))["extra"]
    assert json.loads(own["filoq_humidity"]) == 38.5
    assert json.loads(own["filoq_temperature"]) == 21.3
    assert json.loads((await _spool(api, neighbour["id"]))["extra"]["filoq_humidity"]) == 45.0

    # One assignment per spool.
    again = await api.post(
        "/sensor/bindings",
        json={"source_id": ha["id"], "spool_id": in_box["id"], "humidity": {"entity": "sensor.box_humidity"}},
    )
    assert again.status_code == 409


@pytest.mark.asyncio
async def test_errors_are_kept_per_value_and_keep_the_last_value(api: httpx.AsyncClient, net: FakeNet):
    await make_spool(api, location="Dry box")
    source = await _ha(api)
    await _bind(
        api,
        source_id=source["id"],
        location="Dry box",
        humidity={"entity": "sensor.box_humidity"},
        temperature={"entity": "sensor.box_temperature"},
    )
    await _read(api)
    net.states["sensor.box_humidity"]["state"] = "unavailable"
    read = (await _read(api))["bindings"][0]
    assert read["last_humidity"] == 45.0
    assert read["last_temperature"] == 21.3
    assert read["last_error"].startswith("humidity: no_value")

    del net.states["sensor.box_temperature"]
    read = (await _read(api))["bindings"][0]
    assert "temperature: not_found" in read["last_error"]


@pytest.mark.asyncio
async def test_binding_validation(api: httpx.AsyncClient, net: FakeNet):  # noqa: ARG001
    spool = await make_spool(api, location="Dry box")
    source = await _ha(api)
    cases = [
        {"source_id": source["id"], "location": "Dry box"},  # no sensor
        {"source_id": source["id"], "humidity": {"entity": "sensor.a"}},  # no target
        {"source_id": source["id"], "location": "Dry box", "spool_id": spool["id"], "humidity": {"entity": "sensor.a"}},
        {"source_id": source["id"], "location": "Dry box", "humidity": {"entity": "../services/x"}},
        {"source_id": source["id"], "spool_id": 9999, "humidity": {"entity": "sensor.a"}},
        {"source_id": 9999, "location": "Dry box", "humidity": {"entity": "sensor.a"}},
    ]
    for body in cases:
        assert (await api.post("/sensor/bindings", json=body)).status_code == 400, body


@pytest.mark.asyncio
async def test_binding_survives_a_rename(api: httpx.AsyncClient, net: FakeNet):  # noqa: ARG001
    spool = await make_spool(api, location="Dry box")
    source = await _ha(api)
    binding = await _bind(api, source_id=source["id"], location="Dry box", humidity={"entity": "sensor.box_humidity"})
    renamed = await api.patch("/location/Dry box", json={"name": "Dry box 1"})
    assert renamed.status_code == 200, renamed.text
    read = (await _read(api))["bindings"][0]
    assert read["id"] == binding["id"]
    assert read["location"] == "Dry box 1"
    assert json.loads((await _spool(api, spool["id"]))["extra"]["filoq_humidity"]) == 45.0


@pytest.mark.asyncio
async def test_deleting_a_spool_or_source_removes_its_bindings(api: httpx.AsyncClient, net: FakeNet):  # noqa: ARG001
    spool = await make_spool(api, location="Dry box")
    source = await _ha(api)
    await _bind(api, source_id=source["id"], spool_id=spool["id"], humidity={"entity": "sensor.box_humidity"})
    await _bind(api, source_id=source["id"], location="Dry box", humidity={"entity": "sensor.box_humidity"})
    await _read(api)
    assert (await api.delete(f"/spool/{spool['id']}")).status_code == 200
    assert [b["location"] for b in (await api.get("/sensor/bindings")).json()] == ["Dry box"]
    assert (await api.delete(f"/sensor/sources/{source['id']}")).status_code == 204
    assert (await api.get("/sensor/bindings")).json() == []


# History.


@pytest.mark.asyncio
async def test_history_of_a_location_and_a_spool(api: httpx.AsyncClient, net: FakeNet):
    spool = await make_spool(api, location="Dry box")
    source = await _ha(api)
    binding = await _bind(
        api,
        source_id=source["id"],
        location="Dry box",
        humidity={"entity": "sensor.box_humidity"},
        max_humidity=50,
    )
    now = datetime.utcnow().replace(microsecond=0)
    # 50, not 60 minutes: a point at exactly one hour falls out of the one-hour window once the
    # request comes a second later.
    for minutes, humidity in ((50, "41"), (30, "43"), (2, "44"), (0, "45")):
        net.states["sensor.box_humidity"]["state"] = humidity
        await _run_at(now - timedelta(minutes=minutes))

    by_location = (await api.get("/sensor/history", params={"location_id": binding["location_id"]})).json()
    assert by_location["binding_id"] == binding["id"]
    assert by_location["limit"] == 50
    # Two minutes apart is closer than the history step: that point is not kept.
    assert [p["humidity"] for p in by_location["points"]] == [41.0, 43.0, 44.0]
    by_spool = (await api.get("/sensor/history", params={"spool_id": spool["id"]})).json()
    assert by_spool["points"] == by_location["points"]
    short = (await api.get("/sensor/history", params={"location_id": binding["location_id"], "hours": 1})).json()
    assert len(short["points"]) == 3

    none = await make_spool(api, location="Shelf")
    assert (await api.get("/sensor/history", params={"spool_id": none["id"]})).json()["points"] == []
    assert (await api.get("/sensor/history")).status_code == 400


@pytest.mark.asyncio
async def test_history_is_averaged_and_pruned(api: httpx.AsyncClient, net: FakeNet):  # noqa: ARG001
    from spoolman.database import models  # noqa: PLC0415
    from spoolman.sensors import engine  # noqa: PLC0415

    await make_spool(api, location="Dry box")
    source = await _ha(api)
    binding = await _bind(api, source_id=source["id"], location="Dry box", humidity={"entity": "sensor.box_humidity"})
    now = datetime.utcnow().replace(microsecond=0)

    async def fill(db):  # noqa: ANN001, ANN202
        db.add_all(
            [
                models.SensorReading(
                    binding_id=binding["id"],
                    at=now - timedelta(minutes=5 * i),
                    humidity=40 + i % 2,
                    temperature=None,
                )
                for i in range(2000)
            ],
        )
        db.add(
            models.SensorReading(binding_id=binding["id"], at=now - timedelta(days=200), humidity=1, temperature=None)
        )
        await db.commit()

    await engine._with_session(fill)  # noqa: SLF001
    week = (await api.get("/sensor/history", params={"binding_id": binding["id"], "hours": 24 * 7})).json()
    assert len(week["points"]) <= 500
    assert all(40 <= p["humidity"] <= 41 for p in week["points"])
    removed = await engine._with_session(engine.prune)  # noqa: SLF001
    assert removed == 1


# The app's setup, taken over.


@pytest.mark.asyncio
async def test_import_from_the_app(api: httpx.AsyncClient, net: FakeNet):  # noqa: ARG001
    spool = await make_spool(api, location="Dry box")
    body = {
        "sources": [
            {"key": "a", "name": "Home", "kind": "home_assistant", "url": HA, "token": TOKEN},
            {
                "key": "b",
                "name": "Node-RED",
                "kind": "http",
                "url": "http://nodered.local:1880",
                "headers": {"X-Api-Key": "nr-key"},
            },
        ],
        "bindings": [
            {"source": "a", "location": "Dry box", "humidity": {"entity": "sensor.box_humidity"}, "max_humidity": 35},
            {"source": "b", "spool_id": spool["id"], "humidity": {"entity": "/filoq/box", "path": "payload.humidity"}},
            {"source": "a", "spool_id": 9999, "humidity": {"entity": "sensor.box_humidity"}},
            {"source": "zzz", "location": "Shelf", "humidity": {"entity": "sensor.box_humidity"}},
        ],
        "humidity_limit": 45,
    }
    result = (await api.post("/sensor/import", json=body)).json()
    assert result["sources_created"] == 2
    assert result["bindings_created"] == 2
    assert len(result["skipped"]) == 2
    # Again: nothing doubles.
    again = (await api.post("/sensor/import", json=body)).json()
    assert again["sources_created"] == 0
    assert again["sources_reused"] == 2
    assert again["bindings_updated"] == 2
    assert len((await api.get("/sensor/sources")).json()) == 2
    bindings = (await api.get("/sensor/bindings")).json()
    assert len(bindings) == 2
    assert next(b for b in bindings if b["location"] == "Dry box")["limit"] == 35
    assert next(b for b in bindings if b["spool_id"] == spool["id"])["limit"] == 45


# Permissions and the capability.


@pytest.mark.asyncio
async def test_setup_is_for_administrators(as_user: Maker, as_key: Maker, net: FakeNet):  # noqa: ARG001
    admin = await as_user("admin", "manage", admin=True)
    await make_spool(admin, location="Dry box")
    source = await _ha(admin)
    binding = await _bind(admin, source_id=source["id"], location="Dry box", humidity={"entity": "sensor.box_humidity"})
    manager = await as_user("manager", "manage")
    key = await as_key("Script", "manage")
    for client in (manager, key):
        assert (await client.get("/sensor/sources")).status_code == 403
        assert (await client.post(f"/sensor/sources/{source['id']}/test")).status_code == 403
        assert (await client.get(f"/sensor/sources/{source['id']}/entities")).status_code == 403
        assert (
            await client.post(
                "/sensor/bindings",
                json={"source_id": source["id"], "location": "Shelf", "humidity": {"entity": "sensor.x"}},
            )
        ).status_code == 403
        assert (
            await client.patch(f"/sensor/bindings/{binding['id']}", json={"humidity": {"entity": "sensor.x"}})
        ).status_code == 403
        assert (await client.post("/sensor/import", json={"sources": [], "bindings": []})).status_code == 403
    reader = await as_user("reader", "read")
    assert (await reader.get("/sensor/bindings")).status_code == 200
    assert (await reader.get("/sensor/history", params={"binding_id": binding["id"]})).status_code == 200
    assert (await reader.post("/sensor/read")).status_code == 403
    assert (await manager.post("/sensor/read")).status_code == 200

    audit = {e["event"] for e in (await admin.get("/auth/audit")).json()}
    assert "sensor_source.created" in audit


@pytest.mark.asyncio
async def test_an_administrators_key_may_be_allowed_the_setup(as_user: Maker, net: FakeNet):  # noqa: ARG001
    from tests.api.conftest import _client  # noqa: PLC0415

    admin = await as_user("admin", "manage", admin=True)
    manager = await as_user("manager", "manage")
    await make_spool(admin, location="Dry box")
    refused = await manager.post("/auth/apikey", json={"name": "FiloQ App", "level": "manage", "edit_sensors": True})
    assert refused.status_code == 403

    created = await admin.post("/auth/apikey", json={"name": "FiloQ App", "level": "manage", "edit_sensors": True})
    assert created.status_code == 201, created.text
    assert created.json()["info"]["edit_sensors"] is True
    async with _client(headers={"X-Api-Key": created.json()["key"]}) as app:
        assert (await app.get("/auth/session")).json()["can_edit_sensors"] is True
        source = await _ha(app)
        assert source["token_set"] is True
        await _bind(app, source_id=source["id"], location="Dry box", humidity={"entity": "sensor.box_humidity"})
        assert (await app.get(f"/sensor/sources/{source['id']}/entities")).status_code == 200
        # Only sensors: other administrator routes stay behind a session.
        assert (await app.get("/auth/audit")).status_code == 403
        assert (await app.get("/workflow/credentials")).status_code == 403

    plain = await admin.post("/auth/apikey", json={"name": "Script", "level": "manage"})
    key_id = plain.json()["info"]["id"]
    async with _client(headers={"X-Api-Key": plain.json()["key"]}) as script:
        assert (await script.get("/sensor/sources")).status_code == 403
        assert (await script.get("/auth/session")).json()["can_edit_sensors"] is False
        changed = await admin.patch(f"/auth/apikey/{key_id}", json={"edit_sensors": True})
        assert changed.status_code == 200, changed.text
        assert (await script.get("/sensor/sources")).status_code == 200


@pytest.mark.asyncio
async def test_capability_is_listed(api: httpx.AsyncClient):
    features = (await api.get("/capabilities")).json()["features"]
    assert features["sensors"] == 1
