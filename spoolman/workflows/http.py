"""HTTP requests of workflow steps.

The same rules as every other request the server makes to a configured address
(spoolman.outbound): http and https only, no link-local or metadata addresses, loopback only
when allowed, LAN addresses allowed because Home Assistant, n8n and Node-RED live there. On top:

* The URL is checked after the variables are filled in, so a value from a webhook payload cannot
  point a request somewhere forbidden.
* Redirects are not followed unless the step asks for it, and then only to the same host and
  each hop is checked again; credentials are never sent to another host.
* The answer is read up to :data:`MAX_RESPONSE` bytes, the whole request is bounded by its
  timeout, and TLS certificates are always verified.
* Credentials are bound to the hosts they were saved for (spoolman.workflows.credentials).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Final
from urllib.parse import urljoin, urlsplit

import httpx

from spoolman import outbound

MAX_RESPONSE: Final = 256 * 1024
MAX_REDIRECTS: Final = 3
LOGGED_BODY: Final = 4096
SENSITIVE_HEADERS: Final = frozenset(
    {"authorization", "proxy-authorization", "cookie", "set-cookie", "x-api-key", "api-key"}
)
RESPONSE_HEADERS: Final = ("content-type", "content-length", "location", "retry-after", "etag", "x-request-id")


class RequestError(Exception):
    """The request could not be made or failed on the network."""


@dataclass
class Request:
    """A request, with everything filled in."""

    method: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    params: list[tuple[str, str]] = field(default_factory=list)
    content: bytes | None = None
    timeout: float = 10.0
    follow_redirects: bool = False
    secret_headers: frozenset[str] = frozenset()
    """Headers that came from credentials: masked in logs, dropped on another host."""
    secrets: tuple[str, ...] = ()


@dataclass
class Response:
    """What came back."""

    status: int
    headers: dict[str, str]
    body: Any
    text: str
    duration_ms: int
    truncated: bool = False
    url: str = ""


def masked_headers(request: Request) -> dict[str, str]:
    """Return the request headers with credentials masked, for logs and previews."""
    return {
        key: ("***" if key.lower() in SENSITIVE_HEADERS or key.lower() in request.secret_headers else value)
        for key, value in request.headers.items()
    }


def _parse(text: str, content_type: str) -> Any:  # noqa: ANN401
    if "json" in content_type or text[:1] in ("{", "["):
        try:
            return json.loads(text)
        except ValueError:
            return text
    return text


async def _one(
    client: httpx.AsyncClient, request: Request, url: str, deadline: float
) -> tuple[httpx.Response, bytes, bool]:
    remaining = max(0.5, deadline - time.monotonic())
    req = client.build_request(
        request.method,
        url,
        headers=request.headers,
        params=request.params or None,
        content=request.content,
        timeout=httpx.Timeout(remaining),
    )
    response = await client.send(req, stream=True)
    try:
        chunks: list[bytes] = []
        size = 0
        truncated = False
        async for chunk in response.aiter_bytes():
            size += len(chunk)
            if size > MAX_RESPONSE:
                chunks.append(chunk[: MAX_RESPONSE - (size - len(chunk))])
                truncated = True
                break
            chunks.append(chunk)
            if time.monotonic() > deadline:
                raise RequestError("The request took too long.")
        return response, b"".join(chunks), truncated
    finally:
        await response.aclose()


async def send(request: Request) -> Response:
    """Make a request under the rules above. Raises RequestError or outbound.OutboundURLError."""
    url = outbound.validate_url(request.url)
    original_host = (urlsplit(url).hostname or "").lower()
    started = time.monotonic()
    deadline = started + request.timeout
    headers = {"User-Agent": outbound.USER_AGENT, **request.headers}
    request = Request(**{**request.__dict__, "headers": headers})
    try:
        async with httpx.AsyncClient(follow_redirects=False, trust_env=False, verify=True) as client:
            for hop in range(MAX_REDIRECTS + 1):
                await outbound.check_host(url)
                response, raw, truncated = await _one(client, request, url, deadline)
                if response.is_redirect and request.follow_redirects and hop < MAX_REDIRECTS:
                    target = urljoin(url, response.headers.get("location", ""))
                    target = outbound.validate_url(target)
                    if (urlsplit(target).hostname or "").lower() != original_host:
                        raise RequestError(f"Redirected to another host ({urlsplit(target).hostname}); not followed.")
                    url = target
                    if response.status_code == 303:  # noqa: PLR2004
                        request = Request(**{**request.__dict__, "method": "GET", "content": None})
                    continue
                break
    except httpx.TimeoutException as exc:
        raise RequestError("The request timed out.") from exc
    except httpx.HTTPError as exc:
        raise RequestError(outbound.redact(f"{type(exc).__name__}: {exc}", request.secrets)) from exc
    text = raw.decode(response.encoding or "utf-8", errors="replace")
    content_type = response.headers.get("content-type", "")
    return Response(
        status=response.status_code,
        headers={k: v for k, v in response.headers.items() if k.lower() in RESPONSE_HEADERS},
        body=_parse(text, content_type),
        text=text,
        duration_ms=int((time.monotonic() - started) * 1000),
        truncated=truncated,
        url=url,
    )


def status_ok(status: int, expected: str | None) -> bool:
    """Whether a status matches the expected codes (``2xx``, ``200,404``)."""
    spec = (expected or "2xx").replace(" ", "")
    for part in spec.split(","):
        if not part:
            continue
        if part.endswith("xx") and part[0].isdigit():
            if status // 100 == int(part[0]):
                return True
        elif part.isdigit() and int(part) == status:
            return True
    return False


IDEMPOTENT: Final = frozenset({"GET", "PUT", "DELETE", "HEAD", "OPTIONS"})
