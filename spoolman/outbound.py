"""Requests the server makes to addresses an administrator configured.

Webhooks, notification services and backup targets make the server send requests to URLs
that are typed into the web client. That is a server-side request forgery surface: whoever
can configure a URL can make the server talk to something only it can reach. Configuring is
admin-only, which is the main control; this module adds the rest:

* Only ``http`` and ``https``, and no credentials in the URL (they belong in secret fields,
  which are encrypted and never echoed back).
* Link-local addresses are always refused. That range holds the cloud metadata services
  (169.254.169.254, fd00:ec2::254), which hand out credentials to anyone who asks.
* Loopback is refused unless ``SPOOLMAN_OUTBOUND_ALLOW_LOOPBACK`` is set, so the server cannot
  be pointed at its own admin interfaces or at other services bound to localhost.
* Private LAN addresses are allowed on purpose: ntfy, Gotify, Home Assistant and NAS WebDAV
  servers are on the LAN in nearly every FiloQ installation.
* Redirects are not followed (a redirect would bypass the address check), timeouts are short,
  and the remote body is never returned to the client, only a status and a redacted error.

The address check resolves the host when the request is made. A host whose DNS answer changes
between the check and the connection (DNS rebinding) is not fully covered; the remaining risk
is limited to an administrator's own configuration and is documented.
"""

import asyncio
import ipaddress
import os
import re
import socket
from collections.abc import Iterable
from typing import Final
from urllib.parse import urlsplit

import httpx

DEFAULT_TIMEOUT: Final = 10.0
USER_AGENT: Final = "FiloQ-Spoolman"
MAX_URL_LENGTH: Final = 2048
# Shorter values are not replaced: "abc" would mangle ordinary words in the error text.
MIN_REDACTED_LENGTH: Final = 4

_TELEGRAM_TOKEN = re.compile(r"bot\d+:[A-Za-z0-9_-]+")
_DISCORD_WEBHOOK = re.compile(r"(/api/webhooks/\d+/)[A-Za-z0-9_.-]+")
_URL_USERINFO = re.compile(r"(https?://)[^/@\s]+@")


class OutboundURLError(ValueError):
    """A configured URL is not allowed."""


def _allow_loopback() -> bool:
    return os.getenv("SPOOLMAN_OUTBOUND_ALLOW_LOOPBACK", "FALSE").upper() in ("TRUE", "1", "YES")


def validate_url(url: str) -> str:
    """Check the form of a configured URL. Does not resolve the host; see :func:`check_host`."""
    if not isinstance(url, str) or not url.strip():
        raise OutboundURLError("A URL is required.")
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise OutboundURLError("Only http and https URLs are allowed.")
    if not parts.hostname:
        raise OutboundURLError("The URL has no host.")
    if parts.username or parts.password:
        raise OutboundURLError("Do not put credentials into the URL; use the credential fields instead.")
    if len(url) > MAX_URL_LENGTH:
        raise OutboundURLError("The URL is too long.")
    # A literal address can be judged now, so the mistake shows when the URL is entered.
    try:
        literal = ipaddress.ip_address(parts.hostname)
    except ValueError:
        literal = None
    if literal is not None and not _address_allowed(str(literal)):
        raise OutboundURLError(f"The address {parts.hostname} is not allowed.")
    return url


_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_HOSTNAME = re.compile(rf"^(?=.{{1,253}}$){_LABEL}(?:\.{_LABEL})*\.?$")


def validate_host(host: str) -> str:
    """Check a configured host name or address for a non-HTTP service (FTP).

    The same rules as :func:`validate_url` for the host part: a literal address that must not
    be contacted is refused now; a name is resolved and checked when it is used.
    """
    host = host.strip() if isinstance(host, str) else ""
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if not host:
        raise OutboundURLError("A host is required.")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is None and not _HOSTNAME.match(host):
        raise OutboundURLError("Enter a host name or an IP address, without a scheme or a path.")
    if literal is not None and not _address_allowed(str(literal)):
        raise OutboundURLError(f"The address {host} is not allowed.")
    return host


def _address_allowed(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        return False
    if str(ip) == "fd00:ec2::254":  # AWS metadata over IPv6
        return False
    return not (ip.is_loopback and not _allow_loopback())


async def check_host(url: str) -> None:
    """Resolve the URL's host and refuse addresses that must not be contacted."""
    await check_hostname(urlsplit(url).hostname or "")


async def check_hostname(host: str) -> None:
    """Resolve a host name and refuse addresses that must not be contacted (also for SMTP)."""
    if not host:
        raise OutboundURLError("A host is required.")
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise OutboundURLError(f"The host {host} cannot be resolved.") from exc
    addresses = {info[4][0] for info in infos}
    if not addresses:
        raise OutboundURLError(f"The host {host} cannot be resolved.")
    for address in addresses:
        if not _address_allowed(address):
            raise OutboundURLError(f"The host {host} resolves to an address that is not allowed.")


async def request(
    method: str,
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    **kwargs: object,
) -> httpx.Response:
    """Make one request to a configured URL, after checking it."""
    url = validate_url(url)
    await check_host(url)
    headers = dict(kwargs.pop("headers", None) or {})  # type: ignore[call-overload]
    headers.setdefault("User-Agent", USER_AGENT)
    async with httpx.AsyncClient(follow_redirects=False, timeout=timeout, trust_env=False) as client:
        return await client.request(method, url, headers=headers, **kwargs)  # type: ignore[arg-type]


def redact(text: str, secrets: Iterable[str | None] = ()) -> str:
    """Remove credentials from an error text before it is logged, stored or shown.

    Known token shapes are replaced even when they are not in ``secrets``, because exception
    texts of HTTP libraries contain the URL, and some services put the token into the URL
    (Telegram's bot API, Discord's webhooks).
    """
    for value in secrets:
        if value and len(value) >= MIN_REDACTED_LENGTH:
            text = text.replace(value, "***")
    text = _TELEGRAM_TOKEN.sub("bot***", text)
    text = _DISCORD_WEBHOOK.sub(r"\1***", text)
    text = _URL_USERINFO.sub(r"\1***@", text)
    return text[:500]
