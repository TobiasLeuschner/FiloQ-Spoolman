"""Inventory, consumption, cost and stock statistics."""

import csv
import io
from datetime import datetime

import httpx
import pytest
import sqlalchemy

from spoolman.database import models


async def _db_execute(statement: sqlalchemy.Executable) -> None:
    from spoolman.database.database import get_db_session  # noqa: PLC0415

    generator = get_db_session()
    db = await anext(generator)
    try:
        await db.execute(statement)
        await db.commit()
    finally:
        await generator.aclose()


async def _set_dates(spool_id: int, when: datetime, category: str = "consumption") -> None:
    await _db_execute(
        sqlalchemy.update(models.SpoolEvent)
        .where(models.SpoolEvent.spool_id == spool_id, models.SpoolEvent.category == category)
        .values(date=when, date_end=None),
    )


async def _history_since(when: datetime) -> None:
    await _db_execute(
        sqlalchemy.update(models.Setting)
        .where(models.Setting.key == "spool_history_since")
        .values(value=f'"{when.isoformat()}Z"'),
    )


async def _filament(api: httpx.AsyncClient, material: str, vendor: str = "Acme", **extra: object) -> dict:
    vendor_obj = (await api.post("/vendor", json={"name": vendor})).json()
    body = {
        "name": f"{material} basic",
        "vendor_id": vendor_obj["id"],
        "material": material,
        "density": 1.24,
        "diameter": 1.75,
        "weight": 1000,
        "price": 20,
        **extra,
    }
    return (await api.post("/filament", json=body)).json()


async def _spool(api: httpx.AsyncClient, filament: dict, **body: object) -> dict:
    return (await api.post("/spool", json={"filament_id": filament["id"], **body})).json()


@pytest.mark.asyncio
async def test_inventory_key_figures(api: httpx.AsyncClient):
    pla = await _filament(api, "PLA", color_hex="FF0000")
    await _spool(api, pla)  # full, unused, 20 for 1000 g
    await _spool(api, pla, used_weight=950, price=30)  # 50 g left: nearly empty, worth 1.5
    await _spool(api, pla, used_weight=1000, archived=True)  # used up, archived
    await _spool(api, pla, used_weight=1000)  # used up, active
    data = (await api.get("/stats/inventory")).json()
    assert data["active_spools"] == 3
    assert data["archived_spools"] == 1
    assert data["remaining_weight"] == pytest.approx(1050)
    assert data["initial_weight"] == pytest.approx(3000)
    assert data["stock_value"] == {"EUR": pytest.approx(21.5)}
    assert data["purchase_cost"] == {"EUR": pytest.approx(90)}
    assert data["average_price_per_kg"]["EUR"] == pytest.approx(22.5)
    assert data["nearly_empty_spools"] == 1
    assert data["empty_spools"] == 2
    assert data["unused_spools"] == 1
    assert data["data_quality"]["spools_without_price"] == 0
    assert data["data_quality"]["history_since"] is not None

    only_red = (await api.get("/stats/inventory", params={"color": "#ff0000", "material": "pla"})).json()
    assert only_red["active_spools"] == 3
    none = (await api.get("/stats/inventory", params={"material": "PETG"})).json()
    assert none["active_spools"] == 0


@pytest.mark.asyncio
async def test_consumption_by_month_and_material(api: httpx.AsyncClient):
    await _history_since(datetime(2025, 1, 1))  # noqa: DTZ001
    pla = await _filament(api, "PLA")
    petg = await _filament(api, "PETG", vendor="Other")
    a = await _spool(api, pla)
    b = await _spool(api, petg)
    await api.put(f"/spool/{a['id']}/use", json={"use_weight": 100})
    await _set_dates(a["id"], datetime(2026, 1, 10, 12))  # noqa: DTZ001
    await api.put(f"/spool/{b['id']}/use", json={"use_weight": 300})
    await _set_dates(b["id"], datetime(2026, 2, 5, 12))  # noqa: DTZ001
    # A correction must not show up as consumption.
    await api.patch(f"/spool/{a['id']}", json={"remaining_weight": 500})

    params = {
        "date_from": "2026-01-01T00:00:00Z",
        "date_to": "2026-03-01T00:00:00Z",
        "granularity": "month",
        "group_by": "material",
    }
    data = (await api.get("/stats/consumption", params=params)).json()
    assert data["consumed"] == pytest.approx(400)
    assert data["cost"] == {"EUR": pytest.approx(8)}
    assert [(p["period"], p["consumed"]) for p in data["series"]] == [("2026-01", 100), ("2026-02", 300)]
    groups = {g["label"]: g for g in data["groups"]}
    assert groups["PETG"]["share"] == pytest.approx(0.75)
    assert groups["PLA"]["consumed"] == pytest.approx(100)
    assert data["series"][1]["groups"] == {"petg": 300}
    assert data["top_filaments"][0]["filament_id"] == petg["id"]
    assert data["data_quality"]["partial"] is False
    assert data["average_per_day"] == pytest.approx(400 / 59)

    by_vendor = (await api.get("/stats/consumption", params={**params, "group_by": "vendor"})).json()
    assert {g["label"] for g in by_vendor["groups"]} == {"Acme", "Other"}


@pytest.mark.asyncio
async def test_least_used_leaves_out_the_most_used(api: httpx.AsyncClient):
    pla = await _filament(api, "PLA")
    petg = await _filament(api, "PETG")
    abs_ = await _filament(api, "ABS")
    used = await _spool(api, pla)
    await _spool(api, petg)
    await _spool(api, abs_)
    await api.put(f"/spool/{used['id']}/use", json={"use_weight": 5})

    data = (await api.get("/stats/consumption")).json()
    assert [f["filament_id"] for f in data["top_filaments"]] == [pla["id"]]
    least = [f["filament_id"] for f in data["least_used_filaments"]]
    assert sorted(least) == sorted([petg["id"], abs_["id"]])


@pytest.mark.asyncio
async def test_amounts_in_different_currencies_are_not_added(api: httpx.AsyncClient):
    pla = await _filament(api, "PLA")
    spool = await _spool(api, pla)
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 100})
    await api.post("/setting/currency", json='"USD"')
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 50}, headers={"X-Spoolman-Printer": "other"})
    data = (await api.get("/stats/consumption")).json()
    assert data["cost"] == {"EUR": pytest.approx(2), "USD": pytest.approx(1)}


@pytest.mark.asyncio
async def test_periods_follow_the_time_zone(api: httpx.AsyncClient):
    await _history_since(datetime(2025, 1, 1))  # noqa: DTZ001
    spool = await _spool(api, await _filament(api, "PLA"))
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 10})
    await _set_dates(spool["id"], datetime(2026, 3, 31, 22, 30))  # noqa: DTZ001 - 00:30 on 1 April in Berlin
    params = {"date_from": "2026-03-01T00:00:00Z", "date_to": "2026-05-01T00:00:00Z", "granularity": "month"}
    utc = (await api.get("/stats/consumption", params=params)).json()
    local_bounds = {"date_from": "2026-03-01T00:00:00+01:00", "date_to": "2026-05-01T00:00:00+02:00"}
    berlin = (await api.get("/stats/consumption", params={**params, **local_bounds, "tz": "Europe/Berlin"})).json()
    assert [p["consumed"] for p in utc["series"]] == [10, 0]
    assert [p["consumed"] for p in berlin["series"]] == [0, 10]
    assert (await api.get("/stats/consumption", params={"tz": "Mars/Olympus"})).status_code == 400


@pytest.mark.asyncio
async def test_compare_and_partial_history(api: httpx.AsyncClient):
    await _history_since(datetime(2026, 1, 15))  # noqa: DTZ001
    spool = await _spool(api, await _filament(api, "PLA"))
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 40})
    await _set_dates(spool["id"], datetime(2026, 1, 20))  # noqa: DTZ001
    data = (
        await api.get(
            "/stats/consumption",
            params={"date_from": "2026-02-01T00:00:00Z", "date_to": "2026-03-01T00:00:00Z", "compare": "true"},
        )
    ).json()
    assert data["consumed"] == 0
    assert data["previous"]["consumed"] == pytest.approx(40)
    assert data["previous"]["partial"] is True
    assert data["data_quality"]["partial"] is False


@pytest.mark.asyncio
async def test_average_counts_consumption_from_before_the_history(api: httpx.AsyncClient):
    # Imported or dated back: consumption older than the start of the history still counts, and
    # the average must not be taken over the few days since the history started.
    await _history_since(datetime(2026, 2, 27))  # noqa: DTZ001
    spool = await _spool(api, await _filament(api, "PLA"))
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 290})
    await _set_dates(spool["id"], datetime(2026, 2, 1))  # noqa: DTZ001
    params = {"date_from": "2026-01-30T00:00:00Z", "date_to": "2026-03-01T00:00:00Z"}
    data = (await api.get("/stats/consumption", params=params)).json()
    assert data["average_per_day"] == pytest.approx(290 / 28)  # from the earliest event, 1 February
    assert data["data_quality"]["history_since"].startswith("2026-02-27")


@pytest.mark.asyncio
async def test_stock_is_worked_back_from_now(api: httpx.AsyncClient):
    await _history_since(datetime(2026, 1, 2))  # noqa: DTZ001
    spool = await _spool(api, await _filament(api, "PLA"))
    await _set_dates(spool["id"], datetime(2026, 1, 5), "lifecycle")  # noqa: DTZ001
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 200})
    await _set_dates(spool["id"], datetime(2026, 2, 10))  # noqa: DTZ001
    data = (
        await api.get(
            "/stats/stock",
            params={"date_from": "2025-12-01T00:00:00Z", "date_to": "2026-03-01T00:00:00Z", "granularity": "month"},
        )
    ).json()
    points = {p["period"]: p for p in data["series"]}
    assert points["2025-12"]["remaining_weight"] is None  # before the history: unknown, not zero
    assert points["2026-01"]["remaining_weight"] == pytest.approx(1000)
    assert points["2026-02"]["remaining_weight"] == pytest.approx(800)
    assert points["2026-02"]["value"] == {"EUR": pytest.approx(16)}


@pytest.mark.asyncio
async def test_export_groups_as_csv(api: httpx.AsyncClient):
    pla = await _filament(api, "PLA", vendor="=cmd|' /C calc'!A0")
    spool = await _spool(api, pla)
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 5})
    response = await api.get(
        "/stats/export", params={"report": "groups", "group_by": "vendor", "delimiter": "semicolon"}
    )
    assert response.status_code == 200
    rows = list(csv.reader(io.StringIO(response.text), delimiter=";"))
    assert rows[0] == ["vendor", "label", "consumed", "share", "cost", "unvalued"]
    assert rows[1][1].startswith("'=")
    assert (await api.get("/stats/export", params={"report": "groups"})).status_code == 400
    for report in ("consumption", "stock", "spool-values", "inventory"):
        assert (await api.get("/stats/export", params={"report": report})).status_code == 200


@pytest.mark.asyncio
async def test_many_spools_stay_fast(api: httpx.AsyncClient):
    """A few thousand spools: the statistics read plain columns, not ORM objects."""
    import time  # noqa: PLC0415

    pla = await _filament(api, "PLA")
    rows = [
        {
            "registered": datetime(2026, 1, 1),  # noqa: DTZ001
            "filament_id": pla["id"],
            "used_weight": i % 1000,
            "location": f"Shelf {i % 20}",
        }
        for i in range(3000)
    ]
    await _db_execute(sqlalchemy.insert(models.Spool).values(rows))
    started = time.perf_counter()
    inventory = (await api.get("/stats/inventory")).json()
    consumption = (await api.get("/stats/consumption", params={"group_by": "location"})).json()
    elapsed = time.perf_counter() - started
    assert inventory["active_spools"] == 3000
    assert consumption["consumed"] == 0
    assert elapsed < 5
