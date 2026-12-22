"""The spool history: what is recorded, how it is classified and attributed."""

import csv
import io
from collections.abc import Awaitable, Callable

import httpx
import pytest

from tests.api.conftest import make_spool

Maker = Callable[..., Awaitable[httpx.AsyncClient]]


async def _history(api: httpx.AsyncClient, spool_id: int, **params: object) -> list[dict]:
    response = await api.get(f"/spool/{spool_id}/history", params={"order": "asc", **params})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_creation_is_recorded_and_tracking_start_is_known(api: httpx.AsyncClient):
    spool = await make_spool(api)
    events = await _history(api, spool["id"])
    assert [e["event_type"] for e in events] == ["created"]
    assert events[0]["category"] == "lifecycle"
    assert events[0]["weight_delta"] == 1000
    assert events[0]["source"] == "api"
    summary = (await api.get(f"/spool/{spool['id']}/history/summary")).json()
    assert summary["history_since"] is not None
    assert summary["complete"] is True


@pytest.mark.asyncio
async def test_printer_consumption_is_merged_and_attributed(as_key: Maker):
    printer = await as_key("Voron 2.4", "manage", user_agent="Moonraker/0.9")
    spool = await make_spool(printer)
    for weight in (1.5, 2.5, 6):
        assert (await printer.put(f"/spool/{spool['id']}/use", json={"use_weight": weight})).status_code == 200

    events = await _history(printer, spool["id"], category="consumption")
    assert len(events) == 1
    event = events[0]
    assert event["event_type"] == "consumed"
    assert event["consumed"] == pytest.approx(10)
    assert event["weight_delta"] == pytest.approx(-10)
    assert event["merged_count"] == 3
    assert event["source"] == "moonraker"
    assert event["actor_name"] == "Voron 2.4"
    assert event["printer"] == "Voron 2.4"
    assert event["remaining_weight"] == pytest.approx(990)
    # 25 for 1000 g
    assert event["cost"] == pytest.approx(0.25)
    assert event["currency"] == "EUR"


@pytest.mark.asyncio
async def test_explicit_headers_win_and_split_consumption(api: httpx.AsyncClient):
    spool = await make_spool(api)
    sid = spool["id"]
    await api.put(
        f"/spool/{sid}/use",
        json={"use_weight": 5},
        headers={"X-Spoolman-Printer": "MK4", "X-Spoolman-Job": "benchy.gcode"},
    )
    await api.put(f"/spool/{sid}/use", json={"use_weight": 5}, headers={"X-Spoolman-Printer": "XL"})
    await api.put(f"/spool/{sid}/use", json={"use_weight": 1}, headers={"X-Spoolman-Source": "FiloQ App"})
    events = await _history(api, sid, category="consumption")
    assert [(e.get("printer"), e.get("job"), e["source"]) for e in events] == [
        ("MK4", "benchy.gcode", "api"),
        ("XL", None, "api"),
        (None, None, "filoq-app"),
    ]


@pytest.mark.asyncio
async def test_weight_correction_is_not_consumption(api: httpx.AsyncClient):
    spool = await make_spool(api)
    sid = spool["id"]
    await api.patch(f"/spool/{sid}", json={"remaining_weight": 800})
    events = await _history(api, sid, event_type="weight_corrected")
    assert len(events) == 1
    assert events[0]["category"] == "correction"
    assert events[0]["weight_delta"] == pytest.approx(-200)
    assert "consumed" not in events[0]
    summary = (await api.get(f"/spool/{sid}/history/summary")).json()
    assert summary["consumed"] == 0
    assert summary["weight_change_by_category"]["correction"] == pytest.approx(-200)


@pytest.mark.asyncio
async def test_reason_header_classifies_a_patch(api: httpx.AsyncClient):
    spool = await make_spool(api)
    sid = spool["id"]
    await api.patch(
        f"/spool/{sid}",
        json={"remaining_weight": 950},
        headers={"X-Spoolman-Reason": "consumption", "X-Spoolman-Comment": "Manual print"},
    )
    (event,) = await _history(api, sid, event_type="weight_corrected")
    assert event["category"] == "consumption"
    assert event["consumed"] == pytest.approx(50)
    assert event["comment"] == "Manual print"


@pytest.mark.asyncio
async def test_scale_readings(api: httpx.AsyncClient):
    spool = await make_spool(api)  # 1000 g filament, 200 g empty spool
    sid = spool["id"]
    await api.put(f"/spool/{sid}/measure", json={"weight": 1100})  # 100 g less
    await api.put(f"/spool/{sid}/use", json={"use_weight": -20})  # gives 20 g back: a correction
    await api.put(f"/spool/{sid}/measure", json={"weight": 1300})  # more than full: refilled
    events = await _history(api, sid)
    kinds = [(e["event_type"], e["category"]) for e in events]
    assert kinds == [
        ("created", "lifecycle"),
        ("measured", "consumption"),
        ("consumed", "correction"),
        ("refilled", "refill"),
    ]
    assert events[1]["consumed"] == pytest.approx(100)
    assert events[1]["new_value"]["gross_weight"] == 1100


@pytest.mark.asyncio
async def test_master_data_location_drying_and_archive(api: httpx.AsyncClient):
    await api.post(
        "/field/spool/filoq_last_dried",
        json={"name": "Last dried", "field_type": "datetime"},
    )
    spool = await make_spool(api, location="Shelf A", price=30)
    sid = spool["id"]
    await api.patch(
        f"/spool/{sid}",
        json={
            "location": "Dry box",
            "price": 32.5,
            "lot_nr": "L1",
            "extra": {"filoq_last_dried": '"2026-12-01T10:00:00Z"'},
            "archived": True,
        },
    )
    events = {e["event_type"]: e for e in await _history(api, sid)}
    assert events["location_changed"]["old_value"] == "Shelf A"
    assert events["location_changed"]["new_value"] == "Dry box"
    assert events["location_changed"]["category"] == "movement"
    assert events["price_changed"]["new_value"] == 32.5
    assert events["field_changed"]["field"] == "lot_nr"
    assert events["dried"]["category"] == "drying"
    assert events["archived"]["category"] == "lifecycle"


@pytest.mark.asyncio
async def test_location_rename_is_recorded_per_spool(api: httpx.AsyncClient):
    first = await make_spool(api, location="Old shelf")
    second = await make_spool(api, location="Old shelf")
    response = await api.patch("/location/Old shelf", json={"name": "New shelf"})
    assert response.status_code == 200, response.text
    for spool in (first, second):
        (event,) = await _history(api, spool["id"], event_type="location_changed")
        assert event["new_value"] == "New shelf"


@pytest.mark.asyncio
async def test_tags_are_recorded(api: httpx.AsyncClient):
    spool = await make_spool(api)
    sid = spool["id"]
    assert (await api.post(f"/spool/{sid}/tag", json={"uid": "04A2B3C4D5E6F7"})).status_code == 201
    assert (await api.delete(f"/spool/{sid}/tag/04A2B3C4D5E6F7")).status_code == 204
    events = await _history(api, sid, category="tag")
    assert [e["event_type"] for e in events] == ["tag_linked", "tag_unlinked"]


@pytest.mark.asyncio
async def test_deleted_spool_keeps_its_history_under_a_label(api: httpx.AsyncClient):
    spool = await make_spool(api)
    sid = spool["id"]
    await api.put(f"/spool/{sid}/use", json={"use_weight": 10})
    assert (await api.delete(f"/spool/{sid}")).status_code == 200
    everything = (await api.get("/history", params={"order": "asc"})).json()
    assert [e["event_type"] for e in everything] == ["created", "consumed", "deleted"]
    assert all("spool_id" not in e for e in everything)
    assert all(e["spool_label"].startswith(f"#{sid} Prusament") for e in everything)
    # A new spool must not inherit the old history, even if SQLite hands out the same id.
    again = await make_spool(api)
    assert [e["event_type"] for e in await _history(api, again["id"])] == ["created"]


@pytest.mark.asyncio
async def test_existing_spool_is_named_in_the_history(api: httpx.AsyncClient):
    spool = await make_spool(api)
    sid = spool["id"]
    await api.put(f"/spool/{sid}/use", json={"use_weight": 10})
    everything = (await api.get("/history", params={"order": "asc"})).json()
    assert [e["event_type"] for e in everything] == ["created", "consumed"]
    assert all(e["spool_id"] == sid for e in everything)
    assert all(e["spool_label"].startswith(f"#{sid} Prusament") for e in everything)
    # The label follows the spool: a later rename shows on its earlier entries too.
    await api.patch(f"/filament/{spool['filament']['id']}", json={"name": "Renamed"})
    again = (await api.get("/history")).json()
    assert all("Renamed" in e["spool_label"] for e in again)
    rows = list(csv.DictReader(io.StringIO((await api.get("/history/export")).text)))
    assert all(r["spool_label"].startswith(f"#{sid} Prusament Renamed") for r in rows)


@pytest.mark.asyncio
async def test_web_session_is_the_web_source(as_user: Maker):
    client = await as_user("bob", "manage")
    spool = await make_spool(client)
    await client.put(f"/spool/{spool['id']}/use", json={"use_weight": 3})
    (event,) = await _history(client, spool["id"], category="consumption")
    assert event["source"] == "web"
    assert event["actor_name"] == "bob"
    assert event["actor_kind"] == "user"
    assert "printer" not in event


@pytest.mark.asyncio
async def test_etag_protects_against_lost_updates(api: httpx.AsyncClient):
    spool = await make_spool(api)
    sid = spool["id"]
    etag = (await api.get(f"/spool/{sid}")).headers["etag"]
    await api.put(f"/spool/{sid}/use", json={"use_weight": 1})
    stale = await api.patch(f"/spool/{sid}", json={"comment": "x"}, headers={"If-Match": etag})
    assert stale.status_code == 412
    fresh = (await api.get(f"/spool/{sid}")).headers["etag"]
    assert fresh != etag
    assert (await api.patch(f"/spool/{sid}", json={"comment": "x"}, headers={"If-Match": fresh})).status_code == 200
    # Without If-Match nothing changes for existing clients.
    assert (await api.patch(f"/spool/{sid}", json={"comment": "y"})).status_code == 200


@pytest.mark.asyncio
async def test_manual_entries_and_comment_edit(api: httpx.AsyncClient):
    spool = await make_spool(api)
    sid = spool["id"]
    created = await api.post(f"/spool/{sid}/history", json={"event_type": "dried", "comment": "4h at 50 °C"})
    assert created.status_code == 201
    assert created.json()["category"] == "drying"
    bad = await api.post(f"/spool/{sid}/history", json={"event_type": "consumed"})
    assert bad.status_code == 400
    event_id = created.json()["id"]
    edited = await api.patch(f"/history/{event_id}", json={"comment": "5h"})
    assert edited.json()["comment"] == "5h"


@pytest.mark.asyncio
async def test_pagination_and_filters(api: httpx.AsyncClient):
    spool = await make_spool(api)
    sid = spool["id"]
    for i in range(5):
        await api.patch(f"/spool/{sid}", json={"comment": f"c{i}"})
    page = await api.get(f"/spool/{sid}/history", params={"limit": 2, "offset": 1})
    assert page.headers["x-total-count"] == "6"
    assert len(page.json()) == 2
    assert page.json()[0]["new_value"] == "c3"
    only = await api.get(
        f"/spool/{sid}/history", params={"event_type": "created,field_changed", "category": "lifecycle"}
    )
    assert [e["event_type"] for e in only.json()] == ["created"]


@pytest.mark.asyncio
async def test_csv_export_escapes_formulas(api: httpx.AsyncClient):
    spool = await make_spool(api)
    sid = spool["id"]
    await api.patch(f"/spool/{sid}", json={"comment": '=HYPERLINK("http://evil")'})
    response = await api.get(f"/spool/{sid}/history/export", params={"delimiter": "semicolon", "bom": "true"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    text = response.text.removeprefix("﻿")
    rows = list(csv.DictReader(io.StringIO(text), delimiter=";"))
    assert [r["event_type"] for r in rows] == ["created", "field_changed"]
    assert rows[1]["new_value"].startswith("'=")


@pytest.mark.asyncio
async def test_history_permissions(as_key: Maker):
    reader = await as_key("Reader", "read")
    editor = await as_key("Editor", "edit")
    manager = await as_key("Manager", "manage")
    spool = await make_spool(manager)
    sid = spool["id"]
    assert (await reader.get(f"/spool/{sid}/history")).status_code == 200
    assert (await reader.post(f"/spool/{sid}/history", json={"event_type": "note"})).status_code == 403
    assert (await editor.post(f"/spool/{sid}/history", json={"event_type": "note"})).status_code == 201
