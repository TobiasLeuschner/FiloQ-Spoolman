"""Capabilities, idempotency keys and change attribution."""

from collections.abc import Awaitable, Callable

import httpx
import pytest

from tests.api.conftest import make_spool


@pytest.mark.asyncio
async def test_capabilities_and_info_list_the_same_features(api: httpx.AsyncClient):
    caps = (await api.get("/capabilities")).json()
    info = (await api.get("/info")).json()
    assert caps["server"] == "filoq-spoolman"
    assert caps["api_version"].startswith("1.")
    assert sorted(caps["features"]) == info["features"]
    assert caps["features"]["idempotency_keys"] >= 1


@pytest.mark.asyncio
async def test_repeated_use_with_idempotency_key_books_once(api: httpx.AsyncClient):
    spool = await make_spool(api)
    headers = {"Idempotency-Key": "print-42-final"}
    first = await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 10}, headers=headers)
    second = await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 10}, headers=headers)
    assert first.status_code == second.status_code == 200
    assert second.headers.get("Idempotent-Replayed") == "true"
    assert first.json()["used_weight"] == second.json()["used_weight"] == 10
    current = (await api.get(f"/spool/{spool['id']}")).json()
    assert current["used_weight"] == 10


@pytest.mark.asyncio
async def test_idempotency_key_reused_for_other_body_is_refused(api: httpx.AsyncClient):
    spool = await make_spool(api)
    headers = {"Idempotency-Key": "k1"}
    assert (await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 10}, headers=headers)).status_code == 200
    again = await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 11}, headers=headers)
    assert again.status_code == 422


@pytest.mark.asyncio
async def test_failed_request_does_not_burn_the_key(api: httpx.AsyncClient):
    headers = {"Idempotency-Key": "k2"}
    missing = await api.put("/spool/9999/use", json={"use_weight": 10}, headers=headers)
    assert missing.status_code == 404
    spool = await make_spool(api)
    # Different path, so a different request: allowed, because the failed one was forgotten.
    ok = await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 10}, headers=headers)
    assert ok.status_code == 200


@pytest.mark.asyncio
async def test_without_key_nothing_changes(api: httpx.AsyncClient):
    spool = await make_spool(api)
    for _ in range(2):
        assert (await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 5})).status_code == 200
    assert (await api.get(f"/spool/{spool['id']}")).json()["used_weight"] == 10


@pytest.mark.asyncio
async def test_keys_are_scoped_per_credential(as_key: Callable[..., Awaitable[httpx.AsyncClient]]):
    printer_a = await as_key("Printer A", "manage")
    printer_b = await as_key("Printer B", "manage")
    spool = await make_spool(printer_a)
    headers = {"Idempotency-Key": "same"}
    await printer_a.put(f"/spool/{spool['id']}/use", json={"use_weight": 1}, headers=headers)
    response = await printer_b.put(f"/spool/{spool['id']}/use", json={"use_weight": 1}, headers=headers)
    assert "Idempotent-Replayed" not in response.headers
    assert response.json()["used_weight"] == 2
