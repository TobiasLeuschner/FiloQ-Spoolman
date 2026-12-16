"""CSV exports neutralise text that a spreadsheet would run as a formula (CWE-1236)."""

import csv
import io

import httpx
import pytest

from tests.api.conftest import make_spool

FORMULA = '=HYPERLINK("https://evil.example","click")'


@pytest.mark.asyncio
async def test_stocktake_export_escapes_notes_and_locations(api: httpx.AsyncClient):
    spool = await make_spool(api, location="+Shelf")
    stocktake = (await api.post("/stocktake", json={"locations": ["+Shelf"]})).json()
    counted = await api.post(f"/stocktake/{stocktake['id']}/count", json={"spool_id": spool["id"], "note": FORMULA})
    assert counted.status_code == 200, counted.text

    response = await api.get(f"/stocktake/{stocktake['id']}/export.csv")
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert rows[0]["note"] == "'" + FORMULA
    assert rows[0]["expected_location"] == "'+Shelf"
    assert rows[0]["spool_id"] == str(spool["id"])  # numbers stay numbers
