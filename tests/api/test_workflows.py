"""Workflows: definitions, the engine, the NFC core case, schedules, webhooks and permissions.

The dispatcher normally runs from the scheduler; the tests call dispatcher.run_now(), which
processes everything pending and waits for it.
"""

import json
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import pytest

from tests.api.conftest import make_spool

pytestmark = pytest.mark.asyncio


async def _process() -> None:
    from spoolman.workflows import dispatcher  # noqa: PLC0415

    await dispatcher.run_now()


async def _db_run(work: Any, *args: Any) -> Any:  # noqa: ANN401
    from spoolman.workflows import dispatcher  # noqa: PLC0415

    return await dispatcher.with_session(work, *args)


def _trigger(kind: str, **config: Any) -> dict[str, Any]:  # noqa: ANN401
    return {"id": "t1", "type": kind, "config": config}


def _set(sid: str, field: str, mode: str = "now", overwrite: str = "if_empty", **extra: Any) -> dict[str, Any]:  # noqa: ANN401
    return {
        "id": sid,
        "type": "spool.set_field",
        "config": {"field": field, "value": {"mode": mode}, "overwrite": overwrite},
        **extra,
    }


async def _workflow(
    api: httpx.AsyncClient,
    triggers: list,
    actions: list,
    *,
    enabled: bool = True,
    **more: Any,  # noqa: ANN401
) -> dict:
    body = {
        "name": more.pop("name", "Test"),
        "enabled": enabled,
        "definition": {"triggers": triggers, "actions": actions, **more},
    }
    response = await api.post("/workflow", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def _opened_field(api: httpx.AsyncClient) -> None:
    response = await api.post("/field/spool/opened_at", json={"name": "Opened at", "field_type": "datetime"})
    assert response.status_code == 200, response.text


def _extra(spool: dict, key: str) -> Any:  # noqa: ANN401
    raw = (spool.get("extra") or {}).get(key)
    return json.loads(raw) if raw is not None else None


async def _runs(api: httpx.AsyncClient, workflow_id: int) -> list[dict]:
    return (await api.get("/workflow/executions", params={"workflow_id": workflow_id})).json()


# The core case: an NFC tag added to a spool sets its first use and its "opened at".


async def _core_workflow(api: httpx.AsyncClient) -> dict:
    await _opened_field(api)
    return await _workflow(
        api,
        [_trigger("spool.tag_added")],
        [_set("a1", "first_used", on_error="continue"), _set("a2", "extra.opened_at")],
    )


@pytest.mark.parametrize(
    ("first_used", "opened"),
    [(False, False), (True, False), (False, True), (True, True)],
    ids=["both-empty", "first-used-set", "opened-set", "both-set"],
)
async def test_tag_added_sets_empty_dates_only(api: httpx.AsyncClient, first_used: bool, opened: bool) -> None:  # noqa: FBT001
    workflow = await _core_workflow(api)
    earlier = "2025-01-02T03:04:05Z"
    spool = await make_spool(api)
    patch: dict[str, Any] = {}
    if first_used:
        patch["first_used"] = earlier
    if opened:
        patch["extra"] = {"opened_at": json.dumps(earlier)}
    if patch:
        assert (await api.patch(f"/spool/{spool['id']}", json=patch)).status_code == 200
    await _process()

    response = await api.post(f"/spool/{spool['id']}/tag", json={"uid": "04A1B2C3D4E5F6"})
    assert response.status_code in (200, 201), response.text
    await _process()

    after = (await api.get(f"/spool/{spool['id']}")).json()
    now = datetime.now(tz=timezone.utc)
    if first_used:
        assert after["first_used"].startswith("2025-01-02T03:04:05")
    else:
        assert abs(datetime.fromisoformat(after["first_used"].replace("Z", "+00:00")) - now) < timedelta(minutes=1)
    if opened:
        assert _extra(after, "opened_at") == earlier
    else:
        assert abs(datetime.fromisoformat(_extra(after, "opened_at").replace("Z", "+00:00")) - now) < timedelta(
            minutes=1
        )

    runs = await _runs(api, workflow["id"])
    assert len(runs) == 1
    assert runs[0]["status"] == "success"
    detail = (await api.get(f"/workflow/executions/{runs[0]['id']}")).json()
    statuses = [s["status"] for s in detail["steps"] if s.get("type") == "spool.set_field"]
    assert statuses == ["skipped" if first_used else "ok", "skipped" if opened else "ok"]


async def test_second_tag_changes_nothing_and_runs_once_per_link(api: httpx.AsyncClient) -> None:
    workflow = await _core_workflow(api)
    spool = await make_spool(api)
    await api.post(f"/spool/{spool['id']}/tag", json={"uid": "04A1B2C3D4E5F6"})
    await _process()
    first = (await api.get(f"/spool/{spool['id']}")).json()
    await api.post(f"/spool/{spool['id']}/tag", json={"uid": "04A1B2C3D4E5F7"})
    await _process()
    second = (await api.get(f"/spool/{spool['id']}")).json()
    assert first["first_used"] == second["first_used"]
    assert _extra(first, "opened_at") == _extra(second, "opened_at")
    # Processing again must not run anything twice.
    await _process()
    assert len(await _runs(api, workflow["id"])) == 2


async def test_first_tag_only(api: httpx.AsyncClient) -> None:
    workflow = await _workflow(
        api, [_trigger("spool.tag_added", first_only=True)], [{"id": "a1", "type": "log", "config": {"message": "hi"}}]
    )
    spool = await make_spool(api)
    await api.post(f"/spool/{spool['id']}/tag", json={"uid": "04A1B2C3D4E5F6"})
    await api.post(f"/spool/{spool['id']}/tag", json={"uid": "04A1B2C3D4E5F7"})
    await _process()
    assert len(await _runs(api, workflow["id"])) == 1


async def test_tag_removed_and_moved(api: httpx.AsyncClient) -> None:
    removed = await _workflow(
        api, [_trigger("spool.tag_removed")], [{"id": "a1", "type": "log", "config": {"message": "x"}}], name="r"
    )
    moved = await _workflow(
        api, [_trigger("spool.tag_moved")], [{"id": "a1", "type": "log", "config": {"message": "x"}}], name="m"
    )
    one = await make_spool(api)
    two = await make_spool(api)
    await api.post(f"/spool/{one['id']}/tag", json={"uid": "04A1B2C3D4E5F6"})
    await _process()
    assert (await api.delete(f"/spool/{one['id']}/tag/04A1B2C3D4E5F6")).status_code in (200, 204)
    await api.post(f"/spool/{two['id']}/tag", json={"uid": "04A1B2C3D4E5F6"})
    await _process()
    assert len(await _runs(api, removed["id"])) == 1
    moved_runs = await _runs(api, moved["id"])
    assert len(moved_runs) == 1
    assert moved_runs[0]["entity_id"] == two["id"]


# Never retroactive, never twice, never in a loop.


async def test_events_before_switching_on_are_ignored(api: httpx.AsyncClient) -> None:
    workflow = await _workflow(api, [_trigger("spool.tag_added")], [_set("a1", "first_used")], enabled=False)
    spool = await make_spool(api)
    await api.post(f"/spool/{spool['id']}/tag", json={"uid": "04A1B2C3D4E5F6"})
    await _process()
    assert (await api.post(f"/workflow/{workflow['id']}/enabled", json={"enabled": True})).status_code == 200
    await _process()
    assert await _runs(api, workflow["id"]) == []
    assert (await api.get(f"/spool/{spool['id']}")).json().get("first_used") is None


async def test_a_workflow_does_not_react_to_its_own_change(api: httpx.AsyncClient) -> None:
    await _opened_field(api)
    workflow = await _workflow(
        api,
        [_trigger("spool.updated")],
        [{"id": "a1", "type": "spool.note", "config": {"mode": "append", "text": "x"}}],
        options={"react_to_workflows": True},
    )
    spool = await make_spool(api)
    await api.patch(f"/spool/{spool['id']}", json={"location": "Shelf"})
    for _ in range(3):
        await _process()
    runs = await _runs(api, workflow["id"])
    done = [r for r in runs if r["status"] == "success"]
    assert len(done) == 1
    assert (await api.get(f"/spool/{spool['id']}")).json()["comment"] == "x"
    assert any("Loop prevented" in (r["summary"] or "") for r in runs if r["status"] == "skipped")


async def test_workflows_ignore_workflow_changes_by_default(api: httpx.AsyncClient) -> None:
    first = await _workflow(
        api,
        [_trigger("spool.location_changed")],
        [{"id": "a1", "type": "spool.note", "config": {"mode": "append", "text": "moved"}}],
        name="a",
    )
    second = await _workflow(
        api, [_trigger("spool.note_changed")], [{"id": "a1", "type": "log", "config": {"message": "x"}}], name="b"
    )
    spool = await make_spool(api)
    await api.patch(f"/spool/{spool['id']}", json={"location": "Shelf"})
    for _ in range(2):
        await _process()
    assert len(await _runs(api, first["id"])) == 1
    assert await _runs(api, second["id"]) == []


async def test_an_unchanged_save_is_no_event(api: httpx.AsyncClient) -> None:
    workflow = await _workflow(
        api, [_trigger("spool.location_changed")], [{"id": "a1", "type": "log", "config": {"message": "x"}}]
    )
    spool = await make_spool(api, location="Shelf")
    await _process()
    await api.patch(f"/spool/{spool['id']}", json={"location": "Shelf"})
    await _process()
    assert await _runs(api, workflow["id"]) == []


# Conditions, else branches, values.


async def test_conditions_and_else(api: httpx.AsyncClient) -> None:
    workflow = await _workflow(
        api,
        [_trigger("spool.location_changed")],
        [{"id": "a1", "type": "spool.note", "config": {"mode": "replace", "text": "dry box"}}],
        conditions={"type": "compare", "left": "spool.location", "op": "eq", "right": {"value": "Dry box"}},
        else_actions=[
            {"id": "b1", "type": "spool.note", "config": {"mode": "replace", "text": "elsewhere: {{spool.location}}"}}
        ],
    )
    spool = await make_spool(api)
    await api.patch(f"/spool/{spool['id']}", json={"location": "Shelf"})
    await _process()
    assert (await api.get(f"/spool/{spool['id']}")).json()["comment"] == "elsewhere: Shelf"
    await api.patch(f"/spool/{spool['id']}", json={"location": "Dry box"})
    await _process()
    assert (await api.get(f"/spool/{spool['id']}")).json()["comment"] == "dry box"
    assert len(await _runs(api, workflow["id"])) == 2


async def test_threshold_fires_once_when_crossed(api: httpx.AsyncClient) -> None:
    workflow = await _workflow(
        api,
        [_trigger("spool.threshold", quantity="remaining_weight", direction="below", threshold=100)],
        [{"id": "a1", "type": "log", "config": {"message": "{{spool.remaining_weight}}"}}],
    )
    spool = await make_spool(api, remaining_weight=120)
    await _process()
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 30})
    await _process()
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 10})
    await _process()
    assert len(await _runs(api, workflow["id"])) == 1


async def test_set_variable_calculation_and_offset(api: httpx.AsyncClient) -> None:
    await _opened_field(api)
    await api.post("/field/spool/best_before", json={"name": "Best before", "field_type": "datetime"})
    await _workflow(
        api,
        [_trigger("spool.location_changed")],
        [
            {
                "id": "a1",
                "type": "spool.set_field",
                "config": {
                    "field": "extra.opened_at",
                    "value": {"mode": "fixed", "value": "2026-01-31T10:00:00Z"},
                    "overwrite": "always",
                },
            },
            {
                "id": "a2",
                "type": "spool.set_field",
                "config": {
                    "field": "extra.best_before",
                    "value": {
                        "mode": "copy",
                        "path": "spool.extra.opened_at",
                        "offset": {"amount": 1, "unit": "months"},
                    },
                    "overwrite": "always",
                },
            },
            {
                "id": "a3",
                "type": "logic.set_variable",
                "config": {"name": "half", "value": "spool.remaining_weight / 2", "type": "number"},
            },
            {"id": "a4", "type": "spool.note", "config": {"mode": "replace", "text": "half={{variables.half}}"}},
        ],
    )
    spool = await make_spool(api, remaining_weight=500)
    await api.patch(f"/spool/{spool['id']}", json={"location": "Shelf"})
    await _process()
    after = (await api.get(f"/spool/{spool['id']}")).json()
    assert _extra(after, "best_before").startswith("2026-02-28T10:00:00")
    assert after["comment"] == "half=250"


# Dynamic fields.


async def test_deleted_field_is_reported_and_fails_clearly(api: httpx.AsyncClient) -> None:
    workflow = await _core_workflow(api)
    assert (await api.delete("/field/spool/opened_at")).status_code == 200
    current = (await api.get(f"/workflow/{workflow['id']}")).json()
    check = (
        await api.post("/workflow/validate", json={"definition": current["definition"], "workflow_id": workflow["id"]})
    ).json()
    assert not check["valid"]
    assert any(i["code"] == "field_deleted" and i["step_id"] == "a2" for i in check["issues"])
    spool = await make_spool(api)
    await api.post(f"/spool/{spool['id']}/tag", json={"uid": "04A1B2C3D4E5F6"})
    await _process()
    runs = await _runs(api, workflow["id"])
    assert runs[0]["status"] == "failed"
    assert "opened_at" in runs[0]["error"]


async def test_enabling_with_errors_is_refused(api: httpx.AsyncClient) -> None:
    response = await api.post(
        "/workflow",
        json={
            "name": "x",
            "enabled": True,
            "definition": {"triggers": [_trigger("spool.tag_added")], "actions": [_set("a1", "extra.missing")]},
        },
    )
    assert response.status_code == 400
    assert response.json()["issues"]
    saved = await _workflow(api, [_trigger("spool.tag_added")], [_set("a1", "extra.missing")], enabled=False)
    assert saved["issues"]


async def test_catalog_lists_own_fields(api: httpx.AsyncClient) -> None:
    await _opened_field(api)
    catalog = (await api.get("/workflow/catalog", params={"lang": "de"})).json()
    paths = {f["path"]: f for f in catalog["fields"]["spool"]}
    assert paths["extra.opened_at"]["type"] == "datetime"
    assert any(t["type"] == "spool.tag_added" for t in catalog["triggers"])
    assert catalog["triggers"][0]["label"]


# Simulation.


async def test_simulation_changes_nothing(api: httpx.AsyncClient) -> None:
    await _opened_field(api)
    spool = await make_spool(api)
    definition = {
        "triggers": [_trigger("spool.tag_added")],
        "actions": [_set("a1", "first_used"), _set("a2", "extra.opened_at")],
    }
    result = (
        await api.post("/workflow/simulate", json={"definition": definition, "inputs": {"spool_id": spool["id"]}})
    ).json()
    assert result["status"] == "success", result
    assert len(result["changes"]) == 2
    after = (await api.get(f"/spool/{spool['id']}")).json()
    assert after.get("first_used") is None
    assert _extra(after, "opened_at") is None


async def test_simulation_with_entered_values(api: httpx.AsyncClient) -> None:
    await _opened_field(api)
    spool = await make_spool(api)
    definition = {"triggers": [_trigger("spool.tag_added")], "actions": [_set("a1", "first_used")]}
    inputs = {"spool_id": spool["id"], "spool": {"first_used": "2025-01-01T00:00:00Z"}}
    result = (await api.post("/workflow/simulate", json={"definition": definition, "inputs": inputs})).json()
    assert result["changes"] == []
    assert any(e["status"] == "skipped" for e in result["log"])


# Delays and schedules.


async def test_trigger_delay_waits_and_survives(api: httpx.AsyncClient) -> None:
    from spoolman.database import models  # noqa: PLC0415

    workflow = await _workflow(
        api,
        [{"id": "t1", "type": "spool.tag_added", "config": {"delay": {"amount": 30, "unit": "days"}}}],
        [{"id": "a1", "type": "spool.note", "config": {"mode": "replace", "text": "reminder"}}],
    )
    spool = await make_spool(api)
    await api.post(f"/spool/{spool['id']}/tag", json={"uid": "04A1B2C3D4E5F6"})
    await _process()
    runs = await _runs(api, workflow["id"])
    assert runs[0]["status"] == "scheduled"
    assert runs[0]["resume_at"] is not None

    async def due(db: Any) -> None:  # noqa: ANN401
        row = await db.get(models.WorkflowExecution, runs[0]["id"])
        row.resume_at = datetime.utcnow() - timedelta(minutes=1)
        await db.commit()

    await _db_run(due)
    await _process()
    assert (await _runs(api, workflow["id"]))[0]["status"] == "success"
    assert (await api.get(f"/spool/{spool['id']}")).json()["comment"] == "reminder"


async def test_delay_step_continues_later(api: httpx.AsyncClient) -> None:
    from spoolman.database import models  # noqa: PLC0415

    workflow = await _workflow(
        api,
        [_trigger("spool.location_changed")],
        [
            {
                "id": "a1",
                "type": "logic.set_variable",
                "config": {"name": "where", "value": "spool.location", "type": "text"},
            },
            {"id": "a2", "type": "logic.delay", "config": {"duration": {"amount": 1, "unit": "hours"}}},
            {"id": "a3", "type": "spool.note", "config": {"mode": "replace", "text": "was {{variables.where}}"}},
        ],
    )
    spool = await make_spool(api)
    await api.patch(f"/spool/{spool['id']}", json={"location": "Shelf"})
    await _process()
    run = (await _runs(api, workflow["id"]))[0]
    assert run["status"] == "scheduled"
    assert (await api.get(f"/spool/{spool['id']}")).json().get("comment") in (None, "")

    async def due(db: Any) -> None:  # noqa: ANN401
        row = await db.get(models.WorkflowExecution, run["id"])
        row.resume_at = datetime.utcnow() - timedelta(minutes=1)
        await db.commit()

    await _db_run(due)
    await _process()
    assert (await api.get(f"/spool/{spool['id']}")).json()["comment"] == "was Shelf"


async def test_date_field_reminder(api: httpx.AsyncClient) -> None:
    from spoolman.database import models  # noqa: PLC0415
    from spoolman.workflows import schedule  # noqa: PLC0415

    await _opened_field(api)
    workflow = await _workflow(
        api,
        [
            _trigger(
                "schedule.date_field",
                entity="spool",
                field="extra.opened_at",
                when="after",
                offset={"amount": 30, "unit": "days"},
            )
        ],
        [{"id": "a1", "type": "spool.note", "config": {"mode": "replace", "text": "dry me"}}],
    )
    long_ago = (datetime.now(tz=timezone.utc) - timedelta(days=31)).strftime("%Y-%m-%dT%H:%M:%SZ")
    recent = (datetime.now(tz=timezone.utc) - timedelta(days=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    old = await make_spool(api, extra={"opened_at": json.dumps(long_ago)})
    new = await make_spool(api, extra={"opened_at": json.dumps(recent)})

    # Switched on today: a date that became due before that is not made up.
    schedule._last_date_scan = None  # noqa: SLF001
    await _process()
    assert await _runs(api, workflow["id"]) == []

    async def since(db: Any) -> None:  # noqa: ANN401
        row = await db.get(models.Workflow, workflow["id"])
        row.enabled_since = datetime.utcnow() - timedelta(days=60)
        await db.commit()

    await _db_run(since)
    schedule._last_date_scan = None  # noqa: SLF001
    await _process()
    schedule._last_date_scan = None  # noqa: SLF001
    await _process()
    runs = await _runs(api, workflow["id"])
    assert [r["entity_id"] for r in runs] == [old["id"]]
    assert (await api.get(f"/spool/{old['id']}")).json()["comment"] == "dry me"
    assert (await api.get(f"/spool/{new['id']}")).json().get("comment") in (None, "")


def test_last_moment_rules() -> None:
    from zoneinfo import ZoneInfo  # noqa: PLC0415

    from spoolman.workflows.schedule import last_moment  # noqa: PLC0415

    berlin = ZoneInfo("Europe/Berlin")
    now = datetime(2026, 3, 31, 7, 0, tzinfo=timezone.utc)  # 09:00 in Berlin, summer time
    anchor = datetime(2026, 1, 1, tzinfo=timezone.utc)
    daily = last_moment({"repeat": "daily", "time": "08:00"}, now, berlin, anchor)
    assert daily == datetime(2026, 3, 31, 6, 0, tzinfo=timezone.utc)
    monthly = last_moment({"repeat": "monthly", "time": "10:00", "day_of_month": 0}, now, berlin, anchor)
    assert monthly == datetime(2026, 2, 28, 9, 0, tzinfo=timezone.utc)
    weekly = last_moment({"repeat": "weekly", "time": "08:00", "weekdays": [0]}, now, berlin, anchor)  # Mondays
    assert weekly == datetime(2026, 3, 30, 6, 0, tzinfo=timezone.utc)
    assert last_moment({"repeat": "once", "time": "08:00", "date": "2026-04-01"}, now, berlin, anchor) is None


# Manual runs, webhooks, HTTP.


async def test_manual_run_for_spools(api: httpx.AsyncClient) -> None:
    workflow = await _workflow(
        api,
        [_trigger("manual", entity="spool")],
        [{"id": "a1", "type": "spool.set_location", "config": {"location": "Dry box", "overwrite": "always"}}],
    )
    one = await make_spool(api)
    two = await make_spool(api)
    response = await api.post(
        f"/workflow/{workflow['id']}/run", json={"entity_type": "spool", "entity_ids": [one["id"], two["id"]]}
    )
    assert response.status_code == 200, response.text
    assert [r["status"] for r in response.json()] == ["success", "success"]
    for spool in (one, two):
        assert (await api.get(f"/spool/{spool['id']}")).json()["location"] == "Dry box"
    listed = (await api.get("/workflow/manual", params={"entity_type": "spool"})).json()
    assert [w["id"] for w in listed] == [workflow["id"]]


async def test_webhook_sets_weight(api: httpx.AsyncClient) -> None:
    hook = (await api.post("/workflow/webhooks", json={"name": "Scale"})).json()
    assert hook["token"]
    workflow = await _workflow(
        api,
        [_trigger("webhook.received", webhook_id=hook["id"], spool_id="webhook.body.spool")],
        [{"id": "a1", "type": "spool.weight", "config": {"mode": "remaining", "amount": "webhook.body.grams"}}],
    )
    spool = await make_spool(api)
    bad = await api.post(
        f"/workflow/hook/{hook['slug']}", json={"spool": spool["id"], "grams": 321}, headers={"X-Webhook-Token": "nope"}
    )
    assert bad.status_code == 401
    good = await api.post(
        f"/workflow/hook/{hook['slug']}",
        json={"spool": spool["id"], "grams": 321},
        headers={"X-Webhook-Token": hook["token"]},
    )
    assert good.status_code == 202
    await _process()
    assert (await _runs(api, workflow["id"]))[0]["status"] == "success"
    assert (await api.get(f"/spool/{spool['id']}")).json()["remaining_weight"] == pytest.approx(321)
    listed = (await api.get("/workflow/webhooks")).json()
    assert listed[0]["token"] is None
    assert listed[0]["sample"]["body"]["grams"] == 321


async def test_http_request_with_credentials(api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from spoolman.workflows import http as wf_http  # noqa: PLC0415

    sent: list[wf_http.Request] = []

    async def fake_send(request: wf_http.Request) -> wf_http.Response:
        sent.append(request)
        return wf_http.Response(
            status=201, headers={}, body={"ok": True, "id": 7}, text='{"ok": true, "id": 7}', duration_ms=3
        )

    monkeypatch.setattr(wf_http, "send", fake_send)
    credential = await api.post(
        "/workflow/credentials",
        json={
            "name": "Shop",
            "kind": "bearer",
            "secrets": {"token": "s3cret-token"},
            "allowed_hosts": ["shop.example.com"],
        },
    )
    assert credential.status_code == 201, credential.text
    listed = (await api.get("/workflow/credentials")).json()
    assert listed[0]["secrets_set"] == ["token"]
    assert "s3cret" not in json.dumps(listed)
    workflow = await _workflow(
        api,
        [_trigger("spool.location_changed")],
        [
            {
                "id": "h1",
                "type": "http.request",
                "config": {
                    "method": "POST",
                    "url": "https://shop.example.com/api/spools/{{spool.id}}",
                    "credential_id": credential.json()["id"],
                    "body": {"location": "{{spool.location}}", "weight": "{{spool.remaining_weight}}"},
                },
            },
            {"id": "a2", "type": "spool.note", "config": {"mode": "replace", "text": "remote {{steps.h1.body.id}}"}},
        ],
    )
    spool = await make_spool(api, remaining_weight=800)
    await api.patch(f"/spool/{spool['id']}", json={"location": "Shelf"})
    await _process()
    assert len(sent) == 1
    assert sent[0].headers["Authorization"] == "Bearer s3cret-token"
    assert json.loads(sent[0].content) == {"location": "Shelf", "weight": 800}
    assert (await api.get(f"/spool/{spool['id']}")).json()["comment"] == "remote 7"
    run = (await _runs(api, workflow["id"]))[0]
    detail = (await api.get(f"/workflow/executions/{run['id']}")).json()
    assert "s3cret" not in json.dumps(detail)


async def test_credentials_only_for_their_hosts(api: httpx.AsyncClient) -> None:
    credential = (
        await api.post(
            "/workflow/credentials",
            json={
                "name": "Shop",
                "kind": "bearer",
                "secrets": {"token": "t0ken-123"},
                "allowed_hosts": ["shop.example.com"],
            },
        )
    ).json()
    definition = {
        "triggers": [_trigger("manual")],
        "actions": [
            {
                "id": "h1",
                "type": "http.request",
                "config": {"method": "GET", "url": "https://evil.example.org/", "credential_id": credential["id"]},
            }
        ],
    }
    check = (await api.post("/workflow/validate", json={"definition": definition})).json()
    assert any(i["code"] == "credential_host" for i in check["issues"])


async def test_issues_in_german(api: httpx.AsyncClient) -> None:
    definition = {
        "triggers": [],
        "actions": [{"id": "a1", "type": "spool.set_field", "config": {"value": {"mode": "now"}}}],
    }
    english = (await api.post("/workflow/validate", json={"definition": definition})).json()["issues"]
    german = (await api.post("/workflow/validate", params={"lang": "de"}, json={"definition": definition})).json()[
        "issues"
    ]
    by_code = {i["code"]: i["message"] for i in german}
    assert {i["code"] for i in english} == set(by_code)
    assert by_code["trigger_missing"] == "Füge einen Auslöser hinzu: Was soll diesen Workflow starten?"
    assert by_code["config_missing"] == "Feld fehlt."
    header = (
        await api.post(
            "/workflow/validate", headers={"Accept-Language": "de-DE,de;q=0.9"}, json={"definition": definition}
        )
    ).json()["issues"]
    assert {i["message"] for i in header} == set(by_code.values())


# Editing.


async def test_revision_conflict(api: httpx.AsyncClient) -> None:
    workflow = await _workflow(api, [_trigger("manual")], [])
    first = await api.put(f"/workflow/{workflow['id']}", json={"revision": workflow["revision"], "name": "A"})
    assert first.status_code == 200
    second = await api.put(f"/workflow/{workflow['id']}", json={"revision": workflow["revision"], "name": "B"})
    assert second.status_code == 409
    assert second.json()["current"]["name"] == "A"


async def test_export_and_import(api: httpx.AsyncClient) -> None:
    caller = await _workflow(api, [_trigger("manual")], [], name="Called")
    await _workflow(
        api,
        [_trigger("manual")],
        [{"id": "a1", "type": "workflow.run", "config": {"workflow_id": caller["id"]}}],
        name="Caller",
        enabled=False,
    )
    document = (await api.get("/workflow/export")).json()
    imported = await api.post("/workflow/import", json={"document": document})
    assert imported.status_code == 201, imported.text
    new = imported.json()
    assert all(not w["enabled"] for w in new)
    new_ids = {w["name"]: w["id"] for w in new}
    caller_copy = next(w for w in new if w["name"] == "Caller")
    assert caller_copy["definition"]["actions"][0]["config"]["workflow_id"] == new_ids["Called"]


async def test_templates(api: httpx.AsyncClient) -> None:
    await _opened_field(api)
    listed = (await api.get("/workflow/templates", params={"lang": "de"})).json()
    template = next(t for t in listed if t["id"] == "nfc_first_used_and_opened")
    assert template["parameters"][0]["kind"] == "field"
    missing = await api.post("/workflow/templates/nfc_first_used_and_opened/use", json={"params": {}})
    assert missing.status_code == 400
    used = (
        await api.post(
            "/workflow/templates/nfc_first_used_and_opened/use", json={"params": {"date_field": "extra.opened_at"}}
        )
    ).json()
    assert used["valid"], used["issues"]
    assert used["definition"]["actions"][1]["config"]["field"] == "extra.opened_at"
    for item in listed:
        if not item["parameters"]:
            check = (await api.post("/workflow/validate", json={"definition": item["definition"]})).json()
            assert check["valid"], (item["id"], check["issues"])


async def test_tag_scan_trigger(api: httpx.AsyncClient) -> None:
    scanned = await _workflow(
        api,
        [_trigger("tag.scanned")],
        [
            {
                "id": "a1",
                "type": "spool.set_field",
                "config": {"field": "last_used", "value": {"mode": "now"}, "overwrite": "always"},
            }
        ],
        name="s",
    )
    unknown = await _workflow(
        api, [_trigger("tag.unknown")], [{"id": "a1", "type": "log", "config": {"message": "{{event.uid}}"}}], name="u"
    )
    spool = await make_spool(api)
    await api.post(f"/spool/{spool['id']}/tag", json={"uid": "04A1B2C3D4E5F6"})
    await api.post("/tag/scan", json={"uid": "04A1B2C3D4E5F6", "reader_id": "desk"})
    await api.post("/tag/scan", json={"uid": "04FFFFFFFFFFFF", "reader_id": "desk"})
    await _process()
    assert len(await _runs(api, scanned["id"])) == 1
    assert len(await _runs(api, unknown["id"])) == 1
    assert (await api.get(f"/spool/{spool['id']}")).json().get("last_used") is not None


async def test_device_event_tag_written(api: httpx.AsyncClient) -> None:
    workflow = await _workflow(api, [_trigger("tag.written")], [_set("a1", "first_used")])
    spool = await make_spool(api)
    response = await api.post(
        "/workflow/device-event",
        json={"kind": "tag.written", "uid": "04A1B2C3D4E5F6", "spool_id": spool["id"], "device": "phone"},
    )
    assert response.status_code == 202
    await _process()
    assert (await _runs(api, workflow["id"]))[0]["status"] == "success"


# Permissions.


async def test_only_admins_edit_workflows(as_user: Any) -> None:  # noqa: ANN401
    admin = await as_user("admin", "manage", admin=True)
    manager = await as_user("bob", "manage")
    editor = await as_user("carol", "edit")
    reader = await as_user("dave", "read")
    body = {"name": "x", "definition": {"triggers": [_trigger("manual")], "actions": []}, "enabled": True}
    assert (await manager.post("/workflow", json=body)).status_code == 403
    created = await admin.post("/workflow", json=body)
    assert created.status_code == 201, created.text
    workflow_id = created.json()["id"]
    assert (await reader.get("/workflow")).status_code == 200
    assert (await reader.get("/workflow/executions")).status_code == 200
    assert (await reader.post(f"/workflow/{workflow_id}/run", json={})).status_code == 403
    assert (await editor.post(f"/workflow/{workflow_id}/run", json={})).status_code == 200
    assert (await editor.put(f"/workflow/{workflow_id}", json={"revision": 1, "name": "y"})).status_code == 403
    assert (await manager.get("/workflow/credentials")).status_code == 403
    assert (await manager.post("/workflow/webhooks", json={"name": "x"})).status_code == 403


def test_hook_is_the_only_public_workflow_route() -> None:
    from spoolman.api.v1.router import PUBLIC_ROUTES  # noqa: PLC0415

    assert {r for r in PUBLIC_ROUTES if r[1].startswith("/workflow")} == {("POST", "/workflow/hook/{slug}")}


async def test_capabilities(api: httpx.AsyncClient) -> None:
    features = (await api.get("/capabilities")).json()["features"]
    assert features["workflows"] == 1


# More building blocks.


async def test_for_each_found_spool(api: httpx.AsyncClient) -> None:
    workflow = await _workflow(
        api,
        [_trigger("manual")],
        [
            {
                "id": "f1",
                "type": "spool.find",
                "config": {
                    "filter": {"type": "compare", "left": "spool.location", "op": "eq", "right": {"value": "Box"}}
                },
            },
            {
                "id": "l1",
                "type": "logic.for_each",
                "config": {"list": "steps.f1.spools", "as_spool": True},
                "steps": [
                    {"id": "n1", "type": "spool.note", "config": {"mode": "replace", "text": "#{{index}} in box"}}
                ],
            },
        ],
    )
    one = await make_spool(api, location="Box")
    two = await make_spool(api, location="Shelf")
    three = await make_spool(api, location="Box")
    runs = (await api.post(f"/workflow/{workflow['id']}/run", json={})).json()
    assert runs[0]["status"] == "success", runs
    assert (await api.get(f"/spool/{one['id']}")).json()["comment"] == "#0 in box"
    assert (await api.get(f"/spool/{three['id']}")).json()["comment"] == "#1 in box"
    assert (await api.get(f"/spool/{two['id']}")).json().get("comment") in (None, "")


async def test_workflow_calls_another(api: httpx.AsyncClient) -> None:
    called = await _workflow(
        api,
        [_trigger("workflow.called")],
        [{"id": "c1", "type": "spool.note", "config": {"mode": "replace", "text": "called by {{event.caller}}"}}],
        name="Child",
    )
    parent = await _workflow(
        api,
        [_trigger("spool.location_changed")],
        [{"id": "p1", "type": "workflow.run", "config": {"workflow_id": called["id"]}}],
        name="Parent",
    )
    spool = await make_spool(api)
    await api.patch(f"/spool/{spool['id']}", json={"location": "Shelf"})
    await _process()
    assert (await api.get(f"/spool/{spool['id']}")).json()["comment"] == "called by Parent"
    assert (await _runs(api, parent["id"]))[0]["status"] == "success"
    assert (await _runs(api, called["id"]))[0]["status"] == "success"


async def test_filament_field_changed(api: httpx.AsyncClient) -> None:
    workflow = await _workflow(
        api,
        [_trigger("filament.field_changed", field="price", change="any")],
        [{"id": "a1", "type": "log", "config": {"message": "{{event.old_value}} -> {{event.new_value}}"}}],
    )
    spool = await make_spool(api)
    await api.patch(f"/filament/{spool['filament']['id']}", json={"price": 25.5})
    await api.patch(f"/filament/{spool['filament']['id']}", json={"name": "Other name"})
    await _process()
    runs = await _runs(api, workflow["id"])
    assert len(runs) == 1
    detail = (await api.get(f"/workflow/executions/{runs[0]['id']}")).json()
    assert any("25.5" in (s.get("message") or "") for s in detail["steps"]), [s["message"] for s in detail["steps"]]


async def test_spool_deleted(api: httpx.AsyncClient) -> None:
    workflow = await _workflow(
        api, [_trigger("spool.deleted")], [{"id": "a1", "type": "log", "config": {"message": "gone: {{spool.id}}"}}]
    )
    spool = await make_spool(api)
    assert (await api.delete(f"/spool/{spool['id']}")).status_code == 200
    await _process()
    runs = await _runs(api, workflow["id"])
    assert len(runs) == 1
    assert runs[0]["status"] == "success", runs


async def test_error_handling_modes(api: httpx.AsyncClient) -> None:
    failing = {"id": "x1", "type": "spool.weight", "config": {"mode": "use", "amount": "'not a number'"}}
    cont = await _workflow(
        api,
        [_trigger("manual")],
        [{**failing, "on_error": "continue"}, {"id": "l1", "type": "log", "config": {"message": "after"}}],
        name="c",
    )
    alt = await _workflow(
        api,
        [_trigger("manual", entity="spool")],
        [
            {
                **failing,
                "on_error": "else",
                "error_steps": [{"id": "e1", "type": "spool.note", "config": {"mode": "replace", "text": "fallback"}}],
            }
        ],
        name="e",
    )
    stop = await _workflow(
        api, [_trigger("manual")], [failing, {"id": "l1", "type": "log", "config": {"message": "never"}}], name="s"
    )
    spool = await make_spool(api)
    assert (await api.post(f"/workflow/{cont['id']}/run", json={})).json()[0]["status"] == "partial"
    result = (
        await api.post(f"/workflow/{alt['id']}/run", json={"entity_type": "spool", "entity_ids": [spool["id"]]})
    ).json()
    assert result[0]["status"] == "partial"
    assert (await api.get(f"/spool/{spool['id']}")).json()["comment"] == "fallback"
    stopped = (await api.post(f"/workflow/{stop['id']}/run", json={})).json()[0]
    assert stopped["status"] == "failed"
    detail = (await api.get(f"/workflow/executions/{stopped['id']}")).json()
    assert not any(s.get("message") == "never" for s in detail["steps"])


async def test_notify_creates_a_notification(api: httpx.AsyncClient) -> None:
    workflow = await _workflow(
        api,
        [_trigger("manual", entity="spool")],
        [
            {
                "id": "n1",
                "type": "notify",
                "config": {
                    "title": "Check {{spool.id}}",
                    "message": "Weight {{spool.remaining_weight}} g",
                    "severity": "warning",
                },
            }
        ],
    )
    spool = await make_spool(api, remaining_weight=300)
    await api.post(f"/workflow/{workflow['id']}/run", json={"entity_type": "spool", "entity_ids": [spool["id"]]})
    notifications = (await api.get("/notification")).json()
    mine = [n for n in notifications if n["event_type"] == "workflow"]
    assert mine[0]["title"] == f"Check {spool['id']}"
    assert mine[0]["severity"] == "warning"
    assert mine[0]["message"] == "Weight 300 g"


async def test_interrupted_runs_are_not_repeated(api: httpx.AsyncClient) -> None:
    from spoolman.database import models  # noqa: PLC0415
    from spoolman.workflows import dispatcher  # noqa: PLC0415

    workflow = await _workflow(api, [_trigger("manual")], [])

    async def running(db: Any) -> int:  # noqa: ANN401
        row = await db.get(models.Workflow, workflow["id"])
        record = await dispatcher.record_run(
            db,
            row,
            dedup_key="x",
            trigger_type="manual",
            trigger_id=None,
            event_vars={},
            source="manual",
            entity_type=None,
            entity_id=None,
            status="running",
        )
        return record.id

    await _db_run(running)
    await _db_run(dispatcher.interrupted)
    run = (await _runs(api, workflow["id"]))[0]
    assert run["status"] == "cancelled"
    assert "not repeated" in run["error"]


async def test_disabled_workflow_does_nothing(api: httpx.AsyncClient) -> None:
    workflow = await _workflow(api, [_trigger("spool.tag_added")], [_set("a1", "first_used")])
    await api.post(f"/workflow/{workflow['id']}/enabled", json={"enabled": False})
    spool = await make_spool(api)
    await api.post(f"/spool/{spool['id']}/tag", json={"uid": "04A1B2C3D4E5F6"})
    await _process()
    assert await _runs(api, workflow["id"]) == []


# Actions for tags, drying, creating and deleting.


async def _run_manual(api: httpx.AsyncClient, actions: list, spool_id: int, entity: str = "spool") -> dict:
    workflow = await _workflow(api, [_trigger("manual", entity=entity)], actions)
    response = await api.post(f"/workflow/{workflow['id']}/run", json={"entity_type": entity, "entity_ids": [spool_id]})
    assert response.status_code == 200, response.text
    run = response.json()[0]
    detail = (await api.get(f"/workflow/executions/{run['id']}")).json() if run.get("id") else run
    return {**run, "log": detail.get("log", [])}


def _step(sid: str, kind: str, **config: Any) -> dict[str, Any]:  # noqa: ANN401
    return {"id": sid, "type": kind, "config": config}


async def test_link_move_and_unlink_spool_tags(api: httpx.AsyncClient) -> None:
    one = await make_spool(api)
    two = await make_spool(api)
    run = await _run_manual(api, [_step("a1", "spool.tag", mode="add", uid="04:aa:bb:cc:dd:ee:01")], one["id"])
    assert run["status"] == "success", run
    assert (await api.get(f"/spool/{one['id']}")).json()["tags"][0]["uid"] == "04AABBCCDDEE01"

    # Taken by spool one: fails, is skipped, or is moved, as configured.
    run = await _run_manual(api, [_step("a1", "spool.tag", mode="add", uid="04AABBCCDDEE01")], two["id"])
    assert run["status"] == "failed", run
    run = await _run_manual(
        api, [_step("a1", "spool.tag", mode="add", uid="04AABBCCDDEE01", on_conflict="skip")], two["id"]
    )
    assert run["status"] == "success", run
    assert (await api.get(f"/spool/{two['id']}")).json().get("tags") in (None, [])
    run = await _run_manual(
        api, [_step("a1", "spool.tag", mode="add", uid="04AABBCCDDEE01", on_conflict="move")], two["id"]
    )
    assert run["status"] == "success", run
    assert [t["uid"] for t in (await api.get(f"/spool/{two['id']}")).json()["tags"]] == ["04AABBCCDDEE01"]
    assert (await api.get(f"/spool/{one['id']}")).json().get("tags") in (None, [])

    await api.post(f"/spool/{two['id']}/tag", json={"uid": "04AABBCCDDEE02"})
    run = await _run_manual(api, [_step("a1", "spool.tag", mode="remove", uid="04AABBCCDDEE02")], two["id"])
    assert run["status"] == "success", run
    assert [t["uid"] for t in (await api.get(f"/spool/{two['id']}")).json()["tags"]] == ["04AABBCCDDEE01"]
    run = await _run_manual(api, [_step("a1", "spool.tag", mode="remove_all")], two["id"])
    assert run["status"] == "success", run
    assert (await api.get(f"/spool/{two['id']}")).json().get("tags") in (None, [])


async def test_filament_tag_and_change_of_filament(api: httpx.AsyncClient) -> None:
    spool = await make_spool(api)
    other = await make_spool(api)
    run = await _run_manual(
        api,
        [
            _step("a1", "filament.tag", mode="add", uid="04AABBCCDDEE10"),
            {
                "id": "a2",
                "type": "spool.set_field",
                "config": {
                    "field": "filament_id",
                    "value": {"mode": "fixed", "value": other["filament"]["id"]},
                    "overwrite": "always",
                },
            },
        ],
        spool["id"],
    )
    assert run["status"] == "success", run
    filament = (await api.get(f"/filament/{spool['filament']['id']}")).json()
    assert [t["uid"] for t in filament["tags"]] == ["04AABBCCDDEE10"]
    assert (await api.get(f"/spool/{spool['id']}")).json()["filament"]["id"] == other["filament"]["id"]


async def test_dry_records_the_drying(api: httpx.AsyncClient) -> None:
    spool = await make_spool(api)
    run = await _run_manual(api, [_step("a1", "spool.dry")], spool["id"])
    assert run["status"] == "success", run
    history = (await api.get(f"/spool/{spool['id']}/history")).json()
    items = history["items"] if isinstance(history, dict) else history
    assert any(e["event_type"] == "dried" for e in items), items


async def test_create_duplicate_and_delete(api: httpx.AsyncClient) -> None:
    spool = await make_spool(api, location="Shelf", price=20)
    run = await _run_manual(
        api,
        [
            _step("a1", "spool.duplicate", count=2),
            _step("a2", "spool.create", filament_id="filament.id", location="Box {{spool.id}}", switch=True),
            _step("a3", "spool.set_location", location="New {{spool.id}}", overwrite="always"),
            _step("a4", "vendor.create", name="Made by a workflow", switch=False),
            _step(
                "a5",
                "filament.create",
                name="WF PLA",
                vendor_id="steps.a4.id",
                material="PLA",
                density="1.24",
                diameter="1.75",
                switch=True,
            ),
            _step("a6", "filament.delete"),
        ],
        spool["id"],
    )
    assert run["status"] == "success", run
    spools = (await api.get("/spool", params={"filament.id": spool["filament"]["id"]})).json()
    copies = [s for s in spools if s["id"] != spool["id"]]
    assert len(copies) == 3
    assert sum(1 for s in copies if s.get("location") == "Shelf" and s.get("price") == 20) == 2
    created = max(copies, key=lambda s: s["id"])
    assert created["location"] == f"New {created['id']}"
    vendors = (await api.get("/vendor", params={"name": "Made by a workflow"})).json()
    assert len(vendors) == 1
    assert (await api.get("/filament", params={"name": "WF PLA"})).json() == []

    run = await _run_manual(api, [_step("a1", "spool.delete")], created["id"])
    assert run["status"] == "success", run
    assert (await api.get(f"/spool/{created['id']}")).status_code == 404
    # A filament with spools is not deleted.
    run = await _run_manual(api, [_step("a1", "filament.delete")], spool["id"])
    assert run["status"] == "failed", run
    assert (await api.get(f"/filament/{spool['filament']['id']}")).status_code == 200
    run = await _run_manual(api, [_step("a1", "vendor.delete")], vendors[0]["id"], entity="vendor")
    assert run["status"] == "success", run


async def test_simulation_of_the_new_actions_changes_nothing(api: httpx.AsyncClient) -> None:
    spool = await make_spool(api)
    definition = {
        "triggers": [_trigger("manual", entity="spool")],
        "actions": [
            _step("a1", "spool.tag", mode="add", uid="04AABBCCDDEE20"),
            _step("a2", "spool.dry"),
            _step("a3", "spool.duplicate", count=1, switch=True),
            _step("a4", "spool.tag", mode="add", uid="04AABBCCDDEE21"),
            _step("a5", "spool.create", filament_id="filament.id", switch=True),
            _step("a6", "spool.delete"),
            _step("a7", "vendor.create", name="Simulated"),
            _step("a8", "filament.create", name="Simulated", vendor_id="steps.a7.id", density=1.24, diameter=1.75),
        ],
    }
    result = (
        await api.post("/workflow/simulate", json={"definition": definition, "inputs": {"spool_id": spool["id"]}})
    ).json()
    assert result["status"] == "success", result
    assert len(result["changes"]) >= 6
    assert (await api.get(f"/spool/{spool['id']}")).json().get("tags") in (None, [])
    assert len((await api.get("/spool", params={"filament.id": spool["filament"]["id"]})).json()) == 1
    assert (await api.get("/vendor", params={"name": "Simulated"})).json() == []


async def test_new_actions_are_checked(api: httpx.AsyncClient) -> None:
    definition = {
        "triggers": [_trigger("manual", entity="spool")],
        "actions": [
            _step("a1", "spool.tag", mode="add", uid=""),
            _step("a2", "filament.create", name="", density="1.24", diameter="1.75"),
            _step("a3", "spool.create", filament_id="nonsense +"),
        ],
    }
    issues = (await api.post("/workflow/validate", json={"definition": definition})).json()["issues"]
    where = {i["path"] for i in issues}
    assert "actions[0].config.uid" in where, issues
    assert "actions[1].config.name" in where, issues
    assert "actions[2].config.filament_id" in where, issues


async def test_dry_sets_the_apps_drying_field(api: httpx.AsyncClient) -> None:
    response = await api.post("/field/spool/filoq_last_dried", json={"name": "Last dried", "field_type": "datetime"})
    assert response.status_code == 200, response.text
    spool = await make_spool(api)
    run = await _run_manual(api, [_step("a1", "spool.dry")], spool["id"])
    assert run["status"] == "success", run
    dried = _extra((await api.get(f"/spool/{spool['id']}")).json(), "filoq_last_dried")
    assert abs(datetime.fromisoformat(dried.replace("Z", "+00:00")) - datetime.now(tz=timezone.utc)) < timedelta(
        minutes=1
    )
