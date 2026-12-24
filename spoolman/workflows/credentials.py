"""Saved credentials for HTTP steps.

Stored encrypted with spoolman.secretbox (its own key purpose), never returned by the API and
never part of a workflow definition, an export or a log: a step refers to them by id. Each set
is bound to host names; a step whose URL points at any other host is refused, so changing a URL
or importing a template cannot send a token to a stranger.

Kinds:

``basic``   ``{"username", "password"}`` -> ``Authorization: Basic ...``
``bearer``  ``{"token"}`` -> ``Authorization: Bearer ...``
``api_key`` ``{"key"}``, config ``{"header": "X-API-Key"}`` or ``{"query": "api_key"}``
``headers`` ``{"headers": {"Name": "value", ...}}``, any headers
"""

from __future__ import annotations

import base64
import json
from typing import Any, Final

from spoolman import secretbox
from spoolman.database import models

SECRET_PURPOSE: Final = "workflow-credential"  # noqa: S105
KINDS: Final = ("basic", "bearer", "api_key", "headers")
SECRET_KEYS: Final = {
    "basic": ("username", "password"),
    "bearer": ("token",),
    "api_key": ("key",),
    "headers": ("headers",),
}


class CredentialError(ValueError):
    """Credentials cannot be used for a request."""


def hosts(row: models.WorkflowCredential) -> list[str]:
    """Return the hosts a set of credentials may be sent to."""
    try:
        value = json.loads(row.allowed_hosts or "[]")
    except ValueError:
        return []
    return [str(h).lower() for h in value] if isinstance(value, list) else []


def normalize_hosts(value: Any) -> list[str]:  # noqa: ANN401
    """Clean a list of host names entered by a person."""
    if isinstance(value, str):
        value = value.replace(";", ",").split(",")
    if not isinstance(value, list):
        raise CredentialError("Enter the host names these credentials are for.")
    cleaned = []
    for item in value:
        host = str(item).strip().lower()
        if "://" in host:
            host = host.split("://", 1)[1]
        host = host.split("/", 1)[0].split("@")[-1]
        if host.startswith("[") and "]" in host:
            host = host[1 : host.index("]")]
        elif host.count(":") == 1:
            host = host.split(":", 1)[0]
        if host:
            cleaned.append(host)
    if not cleaned:
        raise CredentialError("Enter at least one host name these credentials are for.")
    return sorted(set(cleaned))


def validate(kind: str, config: dict[str, Any], secrets: dict[str, Any]) -> dict[str, Any]:
    """Check a set of credentials. Returns the config to store."""
    if kind not in KINDS:
        raise CredentialError(f"Unknown kind {kind!r}; use one of {', '.join(KINDS)}.")
    if kind == "api_key":
        header, query = config.get("header"), config.get("query")
        if not header and not query:
            config = {"header": "X-API-Key"}
        elif header and query:
            raise CredentialError("Send the key either as a header or as a query parameter.")
        else:
            config = {"header": str(header)} if header else {"query": str(query)}
    else:
        config = {}
    if kind == "headers" and "headers" in secrets and not isinstance(secrets["headers"], dict):
        raise CredentialError("Headers must be an object of names and values.")
    return config


def decrypt(row: models.WorkflowCredential) -> dict[str, Any]:
    """Return the secret values. Raises CredentialError when they cannot be read with this key."""
    try:
        return secretbox.decrypt_json(SECRET_PURPOSE, row.secret)
    except secretbox.SecretUnavailableError as exc:
        raise CredentialError(
            f"The credentials {row.name!r} cannot be read with this server's key; enter them again."
        ) from exc


def apply(row: models.WorkflowCredential, host: str) -> tuple[dict[str, str], list[tuple[str, str]], tuple[str, ...]]:
    """Headers and query parameters for a request to a host, and the secret values to mask."""
    allowed = hosts(row)
    if host.lower() not in allowed:
        raise CredentialError(f"The credentials {row.name!r} may only be sent to {', '.join(allowed)}, not to {host}.")
    secrets = decrypt(row)
    config = json.loads(row.config or "{}")
    headers: dict[str, str] = {}
    params: list[tuple[str, str]] = []
    if row.kind == "basic":
        token = base64.b64encode(f"{secrets.get('username', '')}:{secrets.get('password', '')}".encode()).decode()
        headers["Authorization"] = f"Basic {token}"
    elif row.kind == "bearer":
        headers["Authorization"] = f"Bearer {secrets.get('token', '')}"
    elif row.kind == "api_key":
        if config.get("query"):
            params.append((config["query"], str(secrets.get("key", ""))))
        else:
            headers[config.get("header") or "X-API-Key"] = str(secrets.get("key", ""))
    elif row.kind == "headers":
        headers.update({str(k): str(v) for k, v in (secrets.get("headers") or {}).items()})
    values = tuple(str(v) for v in _flatten(secrets) if v)
    return headers, params, values


def _flatten(value: Any) -> list[Any]:  # noqa: ANN401
    if isinstance(value, dict):
        return [x for v in value.values() for x in _flatten(v)]
    return [value]
