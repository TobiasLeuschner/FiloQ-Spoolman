"""CSV import (preview, import, revert), exports of a selection, and bulk changes."""

import base64
import csv
import io
from collections.abc import Awaitable, Callable

import httpx
import pytest

from tests.api.conftest import make_spool

Maker = Callable[..., Awaitable[httpx.AsyncClient]]


def _body(text: str, entity: str = "spool", encoding: str = "utf-8", **options: object) -> dict:
    return {
        "entity": entity,
        "content": base64.b64encode(text.encode(encoding)).decode(),
        "filename": "test.csv",
        **options,
    }


async def _import(api: httpx.AsyncClient, text: str, **options: object) -> httpx.Response:
    return await api.post("/import", json=_body(text, **options))


GERMAN = (
    "Hersteller;Filament;Material;Farbe;Restgewicht;Preis;Lagerort;Kaufdatum;Kommentar;NFC\n"
    "Prusament;Galaxy Black;PLA;#222222;750,5;25,90 €;Regal A;31.12.2025;erste;04:A2:B3:C4\n"
    "Prusament;Galaxy Black;PLA;222222;1.000;24,90;Regal A;01.01.2026;zweite;\n"
    "Extrudr;NX2 Weiß;PETG;FFFFFF;1 kg;29;Regal B;02.01.2026;;\n"
)


@pytest.mark.asyncio
async def test_german_spreadsheet_is_previewed_then_imported(api: httpx.AsyncClient):
    preview = await api.post("/import/preview", json=_body(GERMAN, encoding="windows-1252"))
    assert preview.status_code == 200, preview.text
    report = preview.json()
    assert report["delimiter"] == ";"
    assert report["number_format"] == "de"
    assert report["mapping"]["Hersteller"] == "filament.vendor.name"
    assert report["mapping"]["Restgewicht"] == "remaining_weight"
    assert report["summary"]["create"] == 3
    assert report["references_created"] == {"vendor": 2, "filament": 2}
    assert report["applied"] is False
    # Nothing was written by the preview.
    assert (await api.get("/spool")).json() == []
    assert (await api.get("/vendor")).json() == []

    response = await _import(api, GERMAN, encoding="windows-1252")
    assert response.status_code == 200, response.text
    assert response.json()["applied"] is True
    spools = sorted((await api.get("/spool")).json(), key=lambda s: s["id"])
    assert len(spools) == 3
    first, second, third = spools
    assert first["remaining_weight"] == pytest.approx(750.5)
    assert first["price"] == pytest.approx(25.9)
    assert first["location"] == "Regal A"
    assert first["registered"].startswith("2025-12-31")
    assert first["filament"]["vendor"]["name"] == "Prusament"
    assert first["filament"]["color_hex"] == "222222"
    assert first["filament"]["density"] == pytest.approx(1.24)
    assert [t["uid"] for t in first.get("tags", [])] == ["04A2B3C4"]
    assert second["filament"]["id"] == first["filament"]["id"], "the same filament is reused"
    assert second["remaining_weight"] == pytest.approx(1000)
    assert third["filament"]["material"] == "PETG"
    assert third["filament"]["name"] == "NX2 Weiß"
    assert third["remaining_weight"] == pytest.approx(1000)

    history = (await api.get(f"/spool/{first['id']}/history")).json()
    assert history[-1]["source"] == "import"
    assert history[-1]["batch_id"]


@pytest.mark.asyncio
async def test_invalid_lines_stop_the_import_unless_skipped(api: httpx.AsyncClient):
    text = (
        "filament.name,filament.material,remaining_weight,price,first_used\n"
        "Galaxy,PLA,500,10,2026-01-01\n"
        "Galaxy,PLA,lots,10,2026-01-01\n"
        "Galaxy,PLA,500,-3,not a date\n"
    )
    response = await _import(api, text)
    assert response.status_code == 422, response.text
    report = response.json()
    assert report["applied"] is False
    errors = {r["line"]: r["errors"] for r in report["rows"] if r["action"] == "error"}
    assert set(errors) == {3, 4}
    assert "remaining_weight" in errors[3][0]
    assert len(errors[4]) == 2
    assert (await api.get("/spool")).json() == []

    response = await _import(api, text, skip_invalid=True)
    assert response.status_code == 200
    assert response.json()["summary"] == {"create": 1, "update": 0, "unchanged": 0, "skip": 0, "error": 2}
    assert len((await api.get("/spool")).json()) == 1


@pytest.mark.asyncio
async def test_update_existing_by_id_and_skip_mode(api: httpx.AsyncClient):
    spool = await make_spool(api, location="Old")
    text = f"id,location,price,used_weight\n{spool['id']},New,30,100\n"
    skipped = await _import(api, text, on_existing="skip")
    assert skipped.json()["summary"]["skip"] == 1
    assert (await api.get(f"/spool/{spool['id']}")).json()["location"] == "Old"

    report = (await _import(api, text)).json()
    assert report["summary"]["update"] == 1
    row = report["rows"][0]
    assert row["changes"]["location"] == ["Old", "New"]
    assert row["changes"]["used_weight"] == [0, 100]
    updated = (await api.get(f"/spool/{spool['id']}")).json()
    assert updated["location"] == "New"
    assert updated["used_weight"] == 100

    # Importing the same file again changes nothing.
    again = (await _import(api, text)).json()
    assert again["summary"]["unchanged"] == 1
    assert again["applied"] is False

    missing = await _import(api, "id,location\n9999,X\n")
    assert missing.status_code == 422
    assert "9999" in missing.json()["rows"][0]["errors"][0]


@pytest.mark.asyncio
async def test_export_can_be_imported_again(api: httpx.AsyncClient):
    await api.post("/field/spool/note", json={"name": "Note", "field_type": "text"})
    spool = await make_spool(api, location="=cmd", extra={"note": '"=1+1"'})
    exported = await api.get("/export/spools", params={"fmt": "csv", "delimiter": "semicolon", "bom": True})
    assert exported.status_code == 200
    text = exported.text
    assert text.startswith("﻿")
    assert ";'=cmd;" in text or ";'=cmd\r" in text or "'=cmd" in text

    # Change the spool, then restore it from the export.
    await api.patch(f"/spool/{spool['id']}", json={"location": "Elsewhere", "extra": {"note": '"changed"'}})
    response = await api.post("/import", json=_body(text.lstrip("﻿"), on_existing="update"))
    assert response.status_code == 200, response.text
    restored = (await api.get(f"/spool/{spool['id']}")).json()
    assert restored["location"] == "=cmd", "the protective quote is removed again"
    assert restored["extra"]["note"] == '"=1+1"'


@pytest.mark.asyncio
async def test_revert_undoes_an_import(api: httpx.AsyncClient):
    existing = await make_spool(api, location="Shelf")
    text = (
        "id,location,filament.name,filament.material,filament.vendor.name\n"
        f"{existing['id']},Moved,,,\n"
        ",,New One,PETG,NewCo\n"
    )
    report = (await _import(api, text)).json()
    assert report["applied"] is True
    batch_id = report["batch_id"]
    assert len((await api.get("/spool")).json()) == 2

    batch = (await api.get(f"/import/batches/{batch_id}")).json()
    assert batch["status"] == "applied"
    assert {(i["entity"], i["action"]) for i in batch["items"]} == {
        ("spool", "updated"),
        ("spool", "created"),
        ("filament", "created"),
        ("vendor", "created"),
    }

    reverted = await api.post(f"/import/batches/{batch_id}/revert")
    assert reverted.status_code == 200, reverted.text
    assert reverted.json()["status"] == "reverted"
    spools = (await api.get("/spool")).json()
    assert [s["id"] for s in spools] == [existing["id"]]
    assert spools[0]["location"] == "Shelf"
    assert [v["name"] for v in (await api.get("/vendor")).json()] == ["Prusament"]
    assert len((await api.get("/filament")).json()) == 1
    assert (await api.post(f"/import/batches/{batch_id}/revert")).status_code == 409


@pytest.mark.asyncio
async def test_revert_is_refused_after_later_changes(api: httpx.AsyncClient):
    spool = await make_spool(api)
    report = (await _import(api, f"id,location\n{spool['id']},Imported\n")).json()
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 5})
    response = await api.post(f"/import/batches/{report['batch_id']}/revert")
    assert response.status_code == 409
    assert "changed since" in response.json()["conflicts"][0]
    assert (await api.get(f"/spool/{spool['id']}")).json()["location"] == "Imported"


@pytest.mark.asyncio
async def test_vendors_filaments_and_locations(api: httpx.AsyncClient):
    await api.post("/field/location/shelf_temp", json={"name": "Temperature", "field_type": "float"})
    await api.post("/field/filament/drying", json={"name": "Drying", "field_type": "integer_range"})
    vendors = await _import(api, "Name,Leergewicht,Kommentar\nPolymaker,140 g,Shanghai\n", entity="vendor")
    assert vendors.status_code == 200, vendors.text
    vendor = (await api.get("/vendor")).json()[0]
    assert vendor["empty_spool_weight"] == 140
    assert vendor["comment"] == "Shanghai"

    filaments = await _import(
        api,
        "vendor,name,material,density,diameter,price,weight,drying,tags\nPolymaker,PolyTerra,PLA,1.31,1.75,19.99,1000,50-60,AABBCCDD\n",
        entity="filament",
    )
    assert filaments.status_code == 200, filaments.text
    filament = (await api.get("/filament")).json()[0]
    assert filament["vendor"]["id"] == vendor["id"]
    assert filament["density"] == pytest.approx(1.31)
    assert filament["extra"]["drying"] == "[50, 60]"

    locations = await _import(api, "Lagerort;Temperature\nRegal A;21,5\n", entity="location")
    assert locations.status_code == 200, locations.text
    assert (await api.get("/location/Regal A")).status_code in (200, 404)
    exported = (await api.get("/export/locations")).text
    assert "Regal A" in exported
    assert "21.5" in exported


@pytest.mark.asyncio
async def test_mapping_and_bad_files(api: httpx.AsyncClient):
    mapped = await api.post(
        "/import/preview",
        json=_body("A,B\nGalaxy,PLA\n", mapping={"A": "filament.name", "B": "filament.material"}),
    )
    assert mapped.status_code == 200
    assert mapped.json()["summary"]["create"] == 1
    bad = [
        _body("A\nx\n", mapping={"A": "nonsense"}),
        _body("A\nx\n", mapping={"Z": "location"}),
        _body("Unrelated\nx\n"),
        _body("", entity="spool"),
        {**_body("x"), "content": "not base64!"},
        _body("a,a\n1,2\n"),
    ]
    for body in bad:
        response = await api.post("/import/preview", json=body)
        assert response.status_code == 400, (body, response.text)
    targets = (await api.get("/import/targets", params={"entity": "spool"})).json()
    assert "remaining_weight" in {t["key"] for t in targets}
    template = await api.get("/import/template", params={"entity": "spool", "delimiter": "semicolon"})
    assert template.text.splitlines()[0].startswith("id;filament.id;")


@pytest.mark.asyncio
async def test_duplicate_lines_and_tag_conflicts(api: httpx.AsyncClient):
    spool = await make_spool(api)
    await api.post(f"/spool/{spool['id']}/tag", json={"uid": "01020304"})
    text = "filament.name,filament.material,tags\nA,PLA,0A0B0C0D\nA,PLA,0A0B0C0D\n"
    report = (await api.post("/import/preview", json=_body(text))).json()
    assert [r["action"] for r in report["rows"]] == ["create", "error"]
    # A tag already on a spool finds that spool.
    found = (await api.post("/import/preview", json=_body("tags,location\n01:02:03:04,Here\n"))).json()
    assert found["rows"][0]["action"] == "update"
    assert found["rows"][0]["entity_id"] == spool["id"]


@pytest.mark.asyncio
async def test_import_needs_manage_and_is_audited(as_user: Maker):
    editor = await as_user("editor", "edit")
    admin = await as_user("admin", "manage", admin=True)
    assert (await editor.post("/import/preview", json=_body("location\nx\n"))).status_code == 403
    assert (await editor.get("/import/batches")).status_code == 403
    vendor_csv = "name\nACME\n"
    assert (await admin.post("/import", json=_body(vendor_csv, entity="vendor"))).status_code == 200
    events = {e["event"] for e in (await admin.get("/auth/audit")).json()}
    assert "import.executed" in events
    batches = await admin.get("/import/batches")
    assert batches.headers["x-total-count"] == "1"
    assert batches.json()[0]["actor_name"] == "admin"


# Exports.


@pytest.mark.asyncio
async def test_export_selected_spools(api: httpx.AsyncClient):
    first = await make_spool(api, location="A")
    second = (await api.post("/spool", json={"filament_id": first["filament"]["id"], "location": "B"})).json()
    await api.post("/spool", json={"filament_id": first["filament"]["id"], "location": "B"})
    response = await api.get("/export/spools", params={"fmt": "csv", "ids": f"{first['id']},{second['id']}"})
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert [int(r["id"]) for r in rows] == [first["id"], second["id"]]
    filtered = await api.get("/export/spools", params={"fmt": "csv", "location": "B"})
    assert len(list(csv.DictReader(io.StringIO(filtered.text)))) == 2
    assert (await api.get("/export/spools", params={"fmt": "csv", "ids": "1;DROP"})).status_code == 422


# Bulk changes.


@pytest.mark.asyncio
async def test_bulk_spool_update_with_dry_run(api: httpx.AsyncClient):
    first = await make_spool(api, location="A", price=10)
    second = (await api.post("/spool", json={"filament_id": first["filament"]["id"], "location": "B"})).json()
    body = {"ids": [first["id"], second["id"]], "action": "update", "data": {"location": "Dry box", "price": 12}}

    dry = await api.post("/bulk/spool", json={**body, "dry_run": True})
    assert dry.status_code == 200
    result = dry.json()
    assert result["applied"] is False
    assert result["changed"] == 2
    assert result["items"][0]["changes"]["location"] == ["A", "Dry box"]
    assert (await api.get(f"/spool/{first['id']}")).json()["location"] == "A"

    done = await api.post("/bulk/spool", json=body)
    assert done.status_code == 200
    assert done.json()["applied"] is True
    batch = done.json()["batch_id"]
    for spool_id in (first["id"], second["id"]):
        spool = (await api.get(f"/spool/{spool_id}")).json()
        assert spool["location"] == "Dry box"
        assert spool["price"] == 12
    events = (await api.get("/history", params={"batch_id": batch})).json()
    assert {e["spool_id"] for e in events} == {first["id"], second["id"]}
    assert {e["source"] for e in events} == {"bulk"}


@pytest.mark.asyncio
async def test_bulk_is_all_or_nothing(api: httpx.AsyncClient):
    spool = await make_spool(api, location="A")
    response = await api.post("/bulk/spool", json={"ids": [spool["id"], 9999], "action": "archive"})
    assert response.status_code == 409
    assert response.json()["missing"] == [9999]
    assert (await api.get(f"/spool/{spool['id']}")).json().get("archived") in (False, None)

    archived = await api.post("/bulk/spool", json={"ids": [spool["id"]], "action": "archive"})
    assert archived.json()["applied"] is True
    assert (await api.get(f"/spool/{spool['id']}")).json()["archived"] is True
    restored = await api.post("/bulk/spool", json={"ids": [spool["id"]], "action": "unarchive"})
    assert restored.json()["applied"] is True

    bad = await api.post("/bulk/spool", json={"ids": [spool["id"]], "action": "update", "data": {"weight": 1}})
    assert bad.status_code == 422
    unknown = await api.post(
        "/bulk/spool",
        json={"ids": [spool["id"]], "action": "update", "data": {"extra": {"nope": '"x"'}}},
    )
    assert unknown.status_code == 400


@pytest.mark.asyncio
async def test_bulk_filaments_and_delete(api: httpx.AsyncClient):
    spool = await make_spool(api)
    filament_id = spool["filament"]["id"]
    spare = (await api.post("/filament", json={"name": "Spare", "density": 1.24, "diameter": 1.75})).json()
    updated = await api.post(
        "/bulk/filament",
        json={"ids": [filament_id, spare["id"]], "action": "update", "data": {"price": 30, "material": "PLA+"}},
    )
    assert updated.json()["applied"] is True
    assert (await api.get(f"/filament/{spare['id']}")).json()["material"] == "PLA+"

    refused = await api.post("/bulk/filament", json={"ids": [filament_id, spare["id"]], "action": "delete"})
    assert refused.status_code == 409
    assert refused.json()["failed"][0]["id"] == filament_id
    assert (await api.get(f"/filament/{spare['id']}")).status_code == 200

    deleted = await api.post("/bulk/spool", json={"ids": [spool["id"]], "action": "delete"})
    assert deleted.json()["applied"] is True
    assert (await api.get(f"/spool/{spool['id']}")).status_code == 404
    gone = await api.post("/bulk/filament", json={"ids": [filament_id, spare["id"]], "action": "delete"})
    assert gone.json()["applied"] is True


@pytest.mark.asyncio
async def test_bulk_permissions(as_user: Maker):
    admin = await as_user("admin", "manage", admin=True)
    editor = await as_user("editor", "edit")
    reader = await as_user("reader", "read")
    spool = await make_spool(admin)
    body = {"ids": [spool["id"]], "action": "update", "data": {"location": "X"}}
    assert (await reader.post("/bulk/spool", json=body)).status_code == 403
    assert (await editor.post("/bulk/spool", json=body)).status_code == 200
    assert (await editor.post("/bulk/spool", json={"ids": [spool["id"]], "action": "delete"})).status_code == 403
