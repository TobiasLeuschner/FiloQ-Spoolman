"""Integration tests for the stable ids of locations."""

import uuid
from collections.abc import Callable, Iterator
from typing import Any
from urllib.parse import quote

import httpx
import pytest

from ..conftest import URL, assert_httpx_code, assert_httpx_success


def _ids() -> dict[str, int]:
    result = httpx.get(f"{URL}/api/v1/location-id")
    assert_httpx_success(result)
    return {ref["name"]: ref["id"] for ref in result.json()}


def _by_id(location_id: int) -> httpx.Response:
    return httpx.get(f"{URL}/api/v1/location-id/{location_id}")


def _rename(current: str, new: str) -> None:
    assert_httpx_success(httpx.patch(f"{URL}/api/v1/location/{quote(current, safe='')}", json={"name": new}))


@pytest.fixture
def spool_at(random_filament: dict[str, Any]) -> Iterator[Callable[[str], int]]:
    """Add spools at given locations, deleted afterwards."""
    spool_ids: list[int] = []

    def _make(location: str) -> int:
        result = httpx.post(f"{URL}/api/v1/spool", json={"filament_id": random_filament["id"], "location": location})
        assert_httpx_success(result)
        spool_ids.append(result.json()["id"])
        return spool_ids[-1]

    yield _make
    for spool_id in spool_ids:
        httpx.delete(f"{URL}/api/v1/spool/{spool_id}").raise_for_status()


def test_every_location_gets_an_id(spool_at: Callable[[str], int]):
    name = f"Shelf {uuid.uuid4().hex[:8]}"
    spool_at(name)

    ids = _ids()
    assert name in ids
    # Listing again hands out no new number.
    assert _ids()[name] == ids[name]

    result = _by_id(ids[name])
    assert_httpx_success(result)
    assert result.json() == {"id": ids[name], "name": name}


def test_rename_keeps_the_id(spool_at: Callable[[str], int]):
    name = f"Shelf {uuid.uuid4().hex[:8]}"
    renamed = f"{name} renamed"
    spool_at(name)
    location_id = _ids()[name]

    _rename(name, renamed)

    ids = _ids()
    assert name not in ids
    assert ids[renamed] == location_id
    assert _by_id(location_id).json()["name"] == renamed


def test_merge_keeps_both_ids(spool_at: Callable[[str], int]):
    source = f"Shelf {uuid.uuid4().hex[:8]}"
    target = f"Shelf {uuid.uuid4().hex[:8]}"
    spool_at(source)
    spool_at(target)
    ids = _ids()

    _rename(source, target)

    # The labels of both locations still open the merged one, listed under its lowest id.
    assert _ids()[target] == min(ids[source], ids[target])
    assert source not in _ids()
    for location_id in (ids[source], ids[target]):
        assert _by_id(location_id).json()["name"] == target

    # The full list, as a copy of this instance reads it, holds both.
    result = httpx.get(f"{URL}/api/v1/location-id", params={"all": "true"})
    assert_httpx_success(result)
    every = {(ref["id"], ref["name"]) for ref in result.json()}
    assert {(ids[source], target), (ids[target], target)} <= every


def test_extra_field_rename_keeps_the_id(spool_at: Callable[[str], int]):
    # The generic spool-field rename moves a location too, and must take its id along.
    name = f"Shelf {uuid.uuid4().hex[:8]}"
    spool_at(name)
    location_id = _ids()[name]

    result = httpx.patch(f"{URL}/api/v1/spool/field/location", json={"value": name, "new_value": f"{name}-x"})
    assert_httpx_success(result)

    assert _by_id(location_id).json()["name"] == f"{name}-x"


def test_unknown_id_is_404():
    assert_httpx_code(_by_id(2_000_000_000), 404)
