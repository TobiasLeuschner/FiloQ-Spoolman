"""The API stays compatible with original Spoolman and with earlier FiloQ Spoolman releases.

Clients written for them (Moonraker, OctoPrint, Home Assistant, the FiloQ app, scripts) must keep
working. Compared against two recorded OpenAPI documents:

* ``openapi_spoolman_reference.json``: original Spoolman 0.27, the version the FiloQ app is built
  against.
* ``openapi_filoq_spoolman_0.31.1.json``: FiloQ Spoolman before the ecosystem extensions.

Every endpoint and method of those must still exist; no query parameter or body field may be
removed or become required; no response field may disappear. Additions are fine.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from spoolman.api.v1.router import app

FIXTURES = Path(__file__).parent / "fixtures"


def _schema(doc: dict[str, Any], schema: dict[str, Any] | None) -> dict[str, Any]:
    while isinstance(schema, dict) and "$ref" in schema:
        schema = doc["components"]["schemas"][schema["$ref"].split("/")[-1]]
    schema = schema or {}
    if schema.get("type") == "array":
        return _schema(doc, schema.get("items"))
    return schema


def _body(doc: dict[str, Any], op: dict[str, Any]) -> dict[str, Any]:
    content = op.get("requestBody", {}).get("content", {}).get("application/json")
    return _schema(doc, content["schema"]) if content else {}


def _response(doc: dict[str, Any], op: dict[str, Any]) -> dict[str, Any]:
    for status in ("200", "201"):
        content = op.get("responses", {}).get(status, {}).get("content", {}).get("application/json")
        if content:
            return _schema(doc, content["schema"])
    return {}


def _query(op: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {p["name"]: p for p in op.get("parameters", []) if p["in"] == "query"}


def incompatibilities(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """List what a client of ``old`` would find broken in ``new``."""
    found = []
    for path, operations in old["paths"].items():
        for method, op in operations.items():
            label = f"{method.upper()} {path}"
            new_op = new["paths"].get(path, {}).get(method)
            if new_op is None:
                found.append(f"{label}: gone")
                continue
            old_query, new_query = _query(op), _query(new_op)
            found += [f"{label}: query parameter {q} gone" for q in old_query.keys() - new_query.keys()]
            found += [
                f"{label}: query parameter {q} became required"
                for q, p in new_query.items()
                if p.get("required") and not old_query.get(q, {}).get("required")
            ]
            old_body, new_body = _body(old, op), _body(new, new_op)
            found += [
                f"{label}: body field {f} gone"
                for f in set(old_body.get("properties", {})) - set(new_body.get("properties", {}))
            ]
            found += [
                f"{label}: body field {f} became required"
                for f in set(new_body.get("required", [])) - set(old_body.get("required", []))
            ]
            old_out, new_out = _response(old, op), _response(new, new_op)
            found += [
                f"{label}: response field {f} gone"
                for f in set(old_out.get("properties", {})) - set(new_out.get("properties", {}))
            ]
    return found


@pytest.mark.parametrize("reference", ["openapi_spoolman_reference.json", "openapi_filoq_spoolman_0.31.1.json"])
def test_nothing_a_client_relies_on_is_removed_or_tightened(reference: str):
    old = json.loads((FIXTURES / reference).read_text())
    assert incompatibilities(old, app.openapi()) == []


def test_the_check_notices_a_removal():
    old = json.loads((FIXTURES / "openapi_spoolman_reference.json").read_text())
    new = json.loads(json.dumps(old))
    del new["paths"]["/spool/{spool_id}/use"]
    spool = new["components"]["schemas"]["Spool"]
    del spool["properties"]["remaining_weight"]
    found = incompatibilities(old, new)
    assert "PUT /spool/{spool_id}/use: gone" in found
    assert any("response field remaining_weight gone" in f for f in found)
