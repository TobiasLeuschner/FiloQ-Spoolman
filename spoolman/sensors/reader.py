"""Reading one value from Home Assistant or from an HTTP/JSON endpoint.

The same rules as the FiloQ app's sensor reader (lib/features/sensors/sensor_reader.dart), so a
setup moved from the app to the server reads the same numbers:

* Home Assistant: ``GET <url>/api/states/<entity>`` with a long-lived token. The state must be a
  number (``unavailable`` and ``unknown`` count as no value); a unit of ``°F`` is converted.
* HTTP: the path is relative to the source's URL, or a full URL. The answer is JSON or a plain
  number; the JSON path (``payload.humidity``, ``sensors[0].value``) says where the number is.
  Numbers may be strings, with a decimal comma too. Optional headers, e.g. an API key.

Temperatures are returned in °C, every value rounded to one decimal. All requests go through
spoolman.outbound, so the address checks of webhooks and notification services apply.
"""

import json
import math
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

import httpx

from spoolman import outbound

HOME_ASSISTANT: Final = "home_assistant"
HTTP: Final = "http"
KINDS: Final = (HOME_ASSISTANT, HTTP)

HUMIDITY: Final = "humidity"
TEMPERATURE: Final = "temperature"
METRICS: Final = (HUMIDITY, TEMPERATURE)

TIMEOUT: Final = 10.0
# An answer larger than this is not a sensor value; a Home Assistant state list can be big, though.
MAX_BODY: Final = 8 * 1024 * 1024


class ErrorKind(StrEnum):
    """Why a sensor gave no value. The web client translates these."""

    UNREACHABLE = "unreachable"
    UNAUTHORIZED = "unauthorized"
    NOT_FOUND = "not_found"
    NO_VALUE = "no_value"
    SERVER = "server"
    NOT_ALLOWED = "not_allowed"
    SECRET_UNAVAILABLE = "secret_unavailable"  # noqa: S105 - a reason, not a secret


class SensorError(Exception):
    """A value could not be read. ``detail`` never contains a token."""

    def __init__(self, kind: ErrorKind, detail: str | None = None) -> None:
        """Keep why and, without credentials, what."""
        super().__init__(f"{kind}: {detail}" if detail else str(kind))
        self.kind = kind
        self.detail = detail

    def describe(self) -> str:
        """Short text for the database and the API: the kind, then the detail."""
        return str(self)[:500]


@dataclass(frozen=True)
class Source:
    """A source as the reader needs it: kind, URL and the decrypted credentials."""

    kind: str
    url: str
    token: str | None = None
    headers: dict[str, str] | None = None


@dataclass(frozen=True)
class Ref:
    """One value of a source: a Home Assistant entity, or an HTTP path with a JSON path."""

    entity: str
    path: str | None = None
    fahrenheit: bool = False

    def as_json(self) -> dict[str, Any]:
        """Return the stored form."""
        out: dict[str, Any] = {"entity": self.entity}
        if self.path:
            out["path"] = self.path
        if self.fahrenheit:
            out["fahrenheit"] = True
        return out

    @classmethod
    def parse(cls, value: object) -> "Ref | None":
        """Read the stored or sent form. None for nothing (or an empty entity)."""
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                return None
        if not isinstance(value, dict):
            return None
        entity = value.get("entity")
        if not isinstance(entity, str) or not entity.strip():
            return None
        path = value.get("path")
        return cls(
            entity=entity.strip(),
            path=path.strip() if isinstance(path, str) and path.strip() else None,
            fahrenheit=value.get("fahrenheit") is True,
        )


@dataclass(frozen=True)
class HaEntity:
    """A Home Assistant entity offered when assigning a sensor."""

    entity_id: str
    name: str
    state: str
    unit: str | None
    device_class: str | None

    @property
    def metric(self) -> str | None:
        """Humidity or temperature, from the device class or else the unit."""
        if self.device_class in METRICS:
            return self.device_class
        if self.unit == "%":
            return HUMIDITY
        if self.unit in ("°C", "°F"):
            return TEMPERATURE
        return None


def _strip_slash(url: str) -> str:
    return url.strip().rstrip("/")


def resolve_http_url(base: str, path: str) -> str:
    """Return ``path`` relative to ``base``, or ``path`` itself when it is a full URL."""
    p = path.strip()
    if p.startswith(("http://", "https://")):
        return p
    b = base.strip()
    if not p:
        return b
    b = _strip_slash(b)
    return f"{b}{p}" if p.startswith("/") else f"{b}/{p}"


_INDEX: Final = re.compile(r"\[(\d+)\]")


def extract_number(body: str, path: str | None) -> float | None:
    """Return the number at ``path`` in ``body`` (JSON), or the body itself when path is empty.

    Paths: ``a.b``, ``a.b[0].c`` or ``a.b.0.c``. Numbers may be strings, with a decimal comma.
    """
    value: Any
    try:
        value = json.loads(body)
    except ValueError:
        value = body.strip()
    for segment in (s.strip() for s in _INDEX.sub(r".\1", path or "").split(".")):
        if not segment:
            continue
        if isinstance(value, dict):
            value = value.get(segment)
        elif isinstance(value, list):
            index = int(segment) if segment.isdigit() else -1
            value = value[index] if 0 <= index < len(value) else None
        else:
            return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.strip().replace(",", "."))
        except ValueError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None


def normalize(value: float, metric: str, *, fahrenheit: bool) -> float:
    """Convert °F to °C for temperatures and round to one decimal."""
    if metric == TEMPERATURE and fahrenheit:
        value = (value - 32) * 5 / 9
    return round(value, 1)


class Reader:
    """Reads values, caching the answers per URL for the reader's lifetime.

    A JSON endpoint holding both values, or a Home Assistant entity used by two bindings, is
    fetched once a run. A failed request is cached too: it is tried again in the next run, not
    within this one.
    """

    def __init__(self) -> None:
        """Start with an empty cache."""
        self._cache: dict[tuple[str, str], str | SensorError] = {}

    async def read(self, source: Source, ref: Ref, metric: str) -> float:
        """Return one value in % (humidity) or °C (temperature)."""
        if source.kind == HOME_ASSISTANT:
            body = await self._get(_ha_url(source, f"/api/states/{ref.entity}"), _ha_headers(source))
            try:
                state = json.loads(body)
            except ValueError:
                raise SensorError(ErrorKind.NO_VALUE, "not JSON") from None
            if not isinstance(state, dict):
                raise SensorError(ErrorKind.NO_VALUE, "not a state")
            raw = state.get("state")
            try:
                value = float(str(raw).strip())
            except ValueError:
                raise SensorError(ErrorKind.NO_VALUE, str(raw)[:64]) from None
            if math.isnan(value):
                raise SensorError(ErrorKind.NO_VALUE, "NaN")
            attributes = state.get("attributes") if isinstance(state.get("attributes"), dict) else {}
            return normalize(value, metric, fahrenheit=attributes.get("unit_of_measurement") == "°F")
        body = await self._get(resolve_http_url(source.url, ref.entity), source.headers or {})
        number = extract_number(body, ref.path)
        if number is None:
            raise SensorError(ErrorKind.NO_VALUE, ref.path or "body")
        return normalize(number, metric, fahrenheit=ref.fahrenheit)

    async def test(self, source: Source) -> None:
        """Check the connection: Home Assistant's ``/api/`` (checks the token), else the URL."""
        if source.kind == HOME_ASSISTANT:
            await self._get(_ha_url(source, "/api/"), _ha_headers(source), cache=False)
        else:
            await self._get(resolve_http_url(source.url, ""), source.headers or {}, cache=False)

    async def ha_entities(self, source: Source) -> list[HaEntity]:
        """Return the humidity and temperature sensors of a Home Assistant instance, by name."""
        body = await self._get(_ha_url(source, "/api/states"), _ha_headers(source), cache=False)
        try:
            states = json.loads(body)
        except ValueError:
            raise SensorError(ErrorKind.NO_VALUE, "not JSON") from None
        out: list[HaEntity] = []
        for item in states if isinstance(states, list) else []:
            if not isinstance(item, dict):
                continue
            attributes = item.get("attributes") if isinstance(item.get("attributes"), dict) else {}
            entity_id = str(item.get("entity_id", ""))
            unit, device_class = attributes.get("unit_of_measurement"), attributes.get("device_class")
            entity = HaEntity(
                entity_id=entity_id,
                name=str(attributes.get("friendly_name") or entity_id),
                state=str(item.get("state", "")),
                unit=unit if isinstance(unit, str) else None,
                device_class=device_class if isinstance(device_class, str) else None,
            )
            if entity_id.startswith("sensor.") and entity.metric is not None:
                out.append(entity)
        return sorted(out, key=lambda e: e.name.casefold())

    async def _get(self, url: str, headers: dict[str, str], *, cache: bool = True) -> str:
        key = (url, json.dumps(headers, sort_keys=True))
        if cache and key in self._cache:
            hit = self._cache[key]
            if isinstance(hit, SensorError):
                raise hit
            return hit
        try:
            body = await _fetch(url, headers)
        except SensorError as exc:
            if cache:
                self._cache[key] = exc
            raise
        if cache:
            self._cache[key] = body
        return body


async def _fetch(url: str, headers: dict[str, str]) -> str:
    secrets = [v for v in headers.values() if v]
    try:
        response = await outbound.request("GET", url, headers=headers, timeout=TIMEOUT)
    except outbound.OutboundURLError as exc:
        raise SensorError(ErrorKind.NOT_ALLOWED, outbound.redact(str(exc), secrets)) from None
    except httpx.HTTPError as exc:
        raise SensorError(ErrorKind.UNREACHABLE, outbound.redact(f"{type(exc).__name__}: {exc}", secrets)) from None
    code = response.status_code
    if code in (401, 403):
        raise SensorError(ErrorKind.UNAUTHORIZED, str(code))
    if code == 404:  # noqa: PLR2004
        raise SensorError(ErrorKind.NOT_FOUND, outbound.redact(url, secrets))
    if not 200 <= code < 300:  # noqa: PLR2004
        raise SensorError(ErrorKind.SERVER, str(code))
    if len(response.content) > MAX_BODY:
        raise SensorError(ErrorKind.NO_VALUE, "answer too large")
    return response.text


def _ha_url(source: Source, path: str) -> str:
    return f"{_strip_slash(source.url)}{path}"


def _ha_headers(source: Source) -> dict[str, str]:
    return {"Authorization": f"Bearer {source.token or ''}"}
