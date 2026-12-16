"""Notification channels: where a notification goes besides the web client.

Each provider declares its fields, so the web client can draw a form without knowing the
provider, and splits them into plain configuration (shown again) and secrets (encrypted at
rest, never returned). Adding a provider means adding a class here and to PROVIDERS; nothing
else in the server needs to know about it. Native push (APNs, FCM) would be one more provider
that the FiloQ app registers a device token with; see documentation/NOTIFICATIONS.md.

Every request goes through spoolman.outbound (address checks, no redirects, timeouts), and
every error text is redacted before it is stored or logged.
"""

import asyncio
import hashlib
import hmac
import json
import re
import smtplib
import ssl
from dataclasses import dataclass, field
from datetime import datetime
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Any, ClassVar, Final
from urllib.parse import quote, urlsplit

import httpx

from spoolman import outbound
from spoolman.notifications import events

TIMEOUT: Final = 10.0
HTTP_OK_MAX: Final = 299
# A 4xx other than these means the configuration is wrong; retrying will not help.
RETRYABLE_4XX: Final = (408, 425, 429)


class DeliveryError(Exception):
    """A message could not be delivered."""

    def __init__(self, message: str, *, permanent: bool = False) -> None:
        """Describe the failure; permanent ones are not retried."""
        super().__init__(message)
        self.permanent = permanent


@dataclass(frozen=True)
class FieldSpec:
    """One input of a provider's form."""

    key: str
    kind: str  # text, url, number, select, list, password, boolean
    required: bool = False
    secret: bool = False
    default: Any = None
    options: tuple[str, ...] = ()


@dataclass
class Message:
    """What is sent."""

    title: str
    body: str
    severity: str
    event_type: str
    created: datetime
    notification_id: int | None = None
    link: str | None = None
    data: dict[str, Any] = field(default_factory=dict)

    def as_json(self) -> dict[str, Any]:
        """Serialise for JSON-based providers."""
        return {
            "source": "filoq-spoolman",
            "notification_id": self.notification_id,
            "event": self.event_type,
            "severity": self.severity,
            "title": self.title,
            "message": self.body,
            "created": self.created.isoformat() + "Z",
            "link": self.link,
            "data": self.data,
        }


class Provider:
    """Base of all providers."""

    name: ClassVar[str]
    fields: ClassVar[tuple[FieldSpec, ...]]

    @classmethod
    def secret_keys(cls) -> set[str]:
        """Return the keys stored encrypted."""
        return {f.key for f in cls.fields if f.secret}

    @classmethod
    def validate(cls, config: dict[str, Any], secrets: dict[str, Any]) -> dict[str, Any]:  # noqa: C901, PLR0912
        """Check and normalise the configuration; return the cleaned plain part."""
        cleaned: dict[str, Any] = {}
        for spec in cls.fields:
            source = secrets if spec.secret else config
            value = source.get(spec.key, spec.default)
            if value in (None, "") and spec.required:
                raise ValueError(f"'{spec.key}' is required.")
            if value in (None, ""):
                continue
            if spec.kind == "url":
                outbound.validate_url(str(value))
            elif spec.kind == "select" and value not in spec.options:
                raise ValueError(f"'{spec.key}' must be one of: {', '.join(spec.options)}.")
            elif spec.kind == "number":
                try:
                    value = int(value)
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"'{spec.key}' must be a number.") from exc
            elif spec.kind == "list":
                if isinstance(value, str):
                    value = [v.strip() for v in re.split(r"[,;\s]+", value) if v.strip()]
                if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                    raise ValueError(f"'{spec.key}' must be a list.")
            elif spec.kind == "boolean":
                value = bool(value)
            elif not isinstance(value, str) or len(value) > 2048:  # noqa: PLR2004
                raise ValueError(f"'{spec.key}' must be a text of at most 2048 characters.")
            if not spec.secret:
                cleaned[spec.key] = value
        cls.check(cleaned, secrets)
        return cleaned

    @classmethod
    def check(cls, config: dict[str, Any], secrets: dict[str, Any]) -> None:
        """Provider-specific checks. Raise ValueError."""

    async def send(self, message: Message, config: dict[str, Any], secrets: dict[str, Any]) -> None:
        """Deliver one message. Raise DeliveryError."""
        raise NotImplementedError


async def _http(
    method: str,
    url: str,
    secrets: dict[str, Any],
    **kwargs: Any,  # noqa: ANN401
) -> httpx.Response:
    """Make a request and turn failures into redacted DeliveryErrors."""
    hidden = [str(v) for v in secrets.values() if isinstance(v, str)]
    try:
        response = await outbound.request(method, url, timeout=TIMEOUT, **kwargs)
    except outbound.OutboundURLError as exc:
        raise DeliveryError(outbound.redact(str(exc), hidden), permanent=True) from None
    except httpx.HTTPError as exc:
        raise DeliveryError(outbound.redact(f"{type(exc).__name__}: {exc}", hidden)) from None
    if response.status_code > HTTP_OK_MAX:
        permanent = response.status_code < 500 and response.status_code not in RETRYABLE_4XX  # noqa: PLR2004
        if 300 <= response.status_code < 400:  # noqa: PLR2004
            detail = "The server answered with a redirect, which is not followed. Use the final URL."
            permanent = True
        else:
            detail = f"The server answered with HTTP {response.status_code}."
        raise DeliveryError(detail, permanent=permanent)
    return response


class Webhook(Provider):
    """A JSON POST to any URL, optionally signed with HMAC-SHA256."""

    name = "webhook"
    fields = (
        FieldSpec("url", "url", required=True),
        FieldSpec("method", "select", default="POST", options=("POST", "PUT")),
        FieldSpec("authorization", "password", secret=True),
        FieldSpec("signing_secret", "password", secret=True),
    )

    async def send(self, message: Message, config: dict[str, Any], secrets: dict[str, Any]) -> None:
        """Post the message as JSON."""
        body = json.dumps(message.as_json(), separators=(",", ":")).encode()
        headers = {"Content-Type": "application/json"}
        if secrets.get("authorization"):
            headers["Authorization"] = secrets["authorization"]
        if secrets.get("signing_secret"):
            digest = hmac.new(secrets["signing_secret"].encode(), body, hashlib.sha256).hexdigest()
            headers["X-FiloQ-Signature"] = f"sha256={digest}"
        await _http(config.get("method", "POST"), config["url"], secrets, content=body, headers=headers)


class Ntfy(Provider):
    """ntfy (https://ntfy.sh or self-hosted)."""

    name = "ntfy"
    fields = (
        FieldSpec("server_url", "url", required=True, default="https://ntfy.sh"),
        FieldSpec("topic", "text", required=True),
        FieldSpec("token", "password", secret=True),
        FieldSpec("username", "text"),
        FieldSpec("password", "password", secret=True),
    )
    PRIORITY: ClassVar[dict[str, str]] = {events.INFO: "default", events.WARNING: "high", events.ERROR: "urgent"}

    @classmethod
    def check(cls, config: dict[str, Any], secrets: dict[str, Any]) -> None:
        """Topics are plain names."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", config.get("topic", "")):
            raise ValueError("The topic may only contain letters, digits, - and _ (at most 64).")
        if config.get("username") and not secrets.get("password"):
            raise ValueError("A password is required with a username.")

    async def send(self, message: Message, config: dict[str, Any], secrets: dict[str, Any]) -> None:
        """Publish to the topic."""
        url = config["server_url"].rstrip("/") + "/" + config["topic"]
        headers = {
            # HTTP headers are latin-1; ntfy reads RFC 2047 encoded words for anything else.
            "Title": _rfc2047(message.title),
            "Priority": self.PRIORITY.get(message.severity, "default"),
            "Tags": message.event_type,
        }
        if message.link:
            headers["Click"] = message.link
        auth = None
        if secrets.get("token"):
            headers["Authorization"] = f"Bearer {secrets['token']}"
        elif config.get("username"):
            auth = (config["username"], secrets.get("password", ""))
        await _http("POST", url, secrets, content=message.body.encode(), headers=headers, auth=auth)


def _rfc2047(text: str) -> str:
    try:
        text.encode("latin-1")
    except UnicodeEncodeError:
        from email.header import Header  # noqa: PLC0415

        return Header(text, "utf-8").encode()
    return text.replace("\r", " ").replace("\n", " ")


class Gotify(Provider):
    """Gotify."""

    name = "gotify"
    fields = (
        FieldSpec("server_url", "url", required=True),
        FieldSpec("app_token", "password", required=True, secret=True),
    )
    PRIORITY: ClassVar[dict[str, int]] = {events.INFO: 4, events.WARNING: 6, events.ERROR: 8}

    async def send(self, message: Message, config: dict[str, Any], secrets: dict[str, Any]) -> None:
        """Post a message with the application token."""
        url = config["server_url"].rstrip("/") + "/message"
        payload = {
            "title": message.title,
            "message": message.body,
            "priority": self.PRIORITY.get(message.severity, 4),
            "extras": {"client::notification": {"click": {"url": message.link}}} if message.link else {},
        }
        await _http("POST", url, secrets, json=payload, headers={"X-Gotify-Key": secrets["app_token"]})


class Discord(Provider):
    """A Discord channel webhook."""

    name = "discord"
    fields = (FieldSpec("webhook_url", "url", required=True, secret=True),)
    HOSTS: ClassVar[tuple[str, ...]] = ("discord.com", "discordapp.com", "ptb.discord.com", "canary.discord.com")
    COLORS: ClassVar[dict[str, int]] = {events.INFO: 0x3B82F6, events.WARNING: 0xF59E0B, events.ERROR: 0xEF4444}

    @classmethod
    def check(cls, config: dict[str, Any], secrets: dict[str, Any]) -> None:  # noqa: ARG003
        """Only Discord's own webhook URLs: the URL is a secret, and nothing else should get it."""
        url = secrets.get("webhook_url", "")
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.hostname not in cls.HOSTS or not parts.path.startswith("/api/webhooks/"):
            raise ValueError("Use the webhook URL Discord shows (https://discord.com/api/webhooks/...).")

    async def send(self, message: Message, config: dict[str, Any], secrets: dict[str, Any]) -> None:  # noqa: ARG002
        """Post an embed."""
        embed: dict[str, Any] = {
            "title": message.title[:256],
            "description": message.body[:4000],
            "color": self.COLORS.get(message.severity, 0x3B82F6),
            "timestamp": message.created.isoformat() + "Z",
        }
        if message.link:
            embed["url"] = message.link
        # allowed_mentions: a vendor named "@everyone" must not ping a whole server.
        payload = {"username": "FiloQ Spoolman", "embeds": [embed], "allowed_mentions": {"parse": []}}
        await _http("POST", secrets["webhook_url"], secrets, json=payload)


class Telegram(Provider):
    """A Telegram bot writing to a chat."""

    name = "telegram"
    fields = (
        FieldSpec("bot_token", "password", required=True, secret=True),
        FieldSpec("chat_id", "text", required=True),
        FieldSpec("api_url", "url", default="https://api.telegram.org"),
    )

    @classmethod
    def check(cls, config: dict[str, Any], secrets: dict[str, Any]) -> None:
        """Bot tokens and chat ids have known shapes."""
        if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{20,}", secrets.get("bot_token", "")):
            raise ValueError("The bot token looks like 123456:ABC-DEF..., as BotFather shows it.")
        if not re.fullmatch(r"-?\d{1,20}|@[A-Za-z0-9_]{4,64}", config.get("chat_id", "")):
            raise ValueError("The chat id is a number or @channelname.")

    async def send(self, message: Message, config: dict[str, Any], secrets: dict[str, Any]) -> None:
        """Send a plain-text message (no parse mode, so names cannot inject markup)."""
        base = config.get("api_url", "https://api.telegram.org").rstrip("/")
        url = f"{base}/bot{quote(secrets['bot_token'], safe=':')}/sendMessage"
        text = f"{message.title}\n\n{message.body}"
        if message.link:
            text += f"\n{message.link}"
        payload = {"chat_id": config["chat_id"], "text": text[:4096], "disable_web_page_preview": True}
        await _http("POST", url, secrets, json=payload)


class Email(Provider):
    """Email over SMTP."""

    name = "email"
    fields = (
        FieldSpec("host", "text", required=True),
        FieldSpec("port", "number", default=587),
        FieldSpec("security", "select", default="starttls", options=("starttls", "tls", "none")),
        FieldSpec("username", "text"),
        FieldSpec("password", "password", secret=True),
        FieldSpec("from_address", "text", required=True),
        FieldSpec("to_addresses", "list", required=True),
    )
    ADDRESS: ClassVar[re.Pattern[str]] = re.compile(r"[^@\s<>,;\"]+@[^@\s<>,;\"]+\.[^@\s<>,;\"]+")

    @classmethod
    def check(cls, config: dict[str, Any], secrets: dict[str, Any]) -> None:  # noqa: ARG003
        """Addresses must be plain addresses: no header injection through them."""
        if not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", config.get("host", "")):
            raise ValueError("The SMTP host must be a host name or an IP address.")
        if not 0 < int(config.get("port", 587)) < 65536:  # noqa: PLR2004
            raise ValueError("The port must be between 1 and 65535.")
        for address in [config.get("from_address", ""), *config.get("to_addresses", [])]:
            if not cls.ADDRESS.fullmatch(address):
                raise ValueError(f"'{address}' is not an email address.")
        if not config.get("to_addresses"):
            raise ValueError("At least one recipient is required.")

    async def send(self, message: Message, config: dict[str, Any], secrets: dict[str, Any]) -> None:
        """Send one email."""
        hidden = [str(v) for v in secrets.values() if isinstance(v, str)]
        try:
            await outbound.check_hostname(config["host"])
        except outbound.OutboundURLError as exc:
            raise DeliveryError(str(exc), permanent=True) from None
        mail = EmailMessage()
        # EmailMessage refuses CR/LF in headers, which is the header-injection guard.
        mail["Subject"] = message.title.replace("\r", " ").replace("\n", " ")
        mail["From"] = config["from_address"]
        mail["To"] = ", ".join(config["to_addresses"])
        mail["Date"] = formatdate(localtime=False)
        mail["Message-ID"] = make_msgid(domain=config["from_address"].split("@")[-1])
        body = message.body + (f"\n\n{message.link}" if message.link else "")
        mail.set_content(body)
        try:
            await asyncio.to_thread(self._send, mail, config, secrets)
        except smtplib.SMTPAuthenticationError:
            raise DeliveryError("The SMTP server refused the username or password.", permanent=True) from None
        except (smtplib.SMTPException, OSError) as exc:
            raise DeliveryError(outbound.redact(f"{type(exc).__name__}: {exc}", hidden)) from None

    @staticmethod
    def _send(mail: EmailMessage, config: dict[str, Any], secrets: dict[str, Any]) -> None:
        host, port, security = config["host"], int(config.get("port", 587)), config.get("security", "starttls")
        context = ssl.create_default_context()
        if security == "tls":
            client: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=TIMEOUT, context=context)
        else:
            client = smtplib.SMTP(host, port, timeout=TIMEOUT)
        with client:
            if security == "starttls":
                client.starttls(context=context)
            if config.get("username"):
                client.login(config["username"], secrets.get("password", ""))
            client.send_message(mail)


class HomeAssistant(Provider):
    """Home Assistant: a persistent notification, a notify service, or an event."""

    name = "home_assistant"
    fields = (
        FieldSpec("url", "url", required=True),
        FieldSpec("token", "password", required=True, secret=True),
        FieldSpec(
            "mode", "select", default="persistent_notification", options=("persistent_notification", "notify", "event")
        ),
        FieldSpec("service", "text"),
    )

    @classmethod
    def check(cls, config: dict[str, Any], secrets: dict[str, Any]) -> None:  # noqa: ARG003
        """Require the service name in notify mode, e.g. mobile_app_pixel_8."""
        if config.get("mode") == "notify" and not re.fullmatch(r"[a-z0-9_]{1,64}", config.get("service", "")):
            raise ValueError("Enter the notify service, e.g. mobile_app_pixel_8 (lowercase, digits, _).")

    async def send(self, message: Message, config: dict[str, Any], secrets: dict[str, Any]) -> None:
        """Call the Home Assistant REST API with a long-lived access token."""
        base = config["url"].rstrip("/")
        mode = config.get("mode", "persistent_notification")
        headers = {"Authorization": f"Bearer {secrets['token']}"}
        if mode == "notify":
            url = f"{base}/api/services/notify/{config['service']}"
            payload: dict[str, Any] = {"title": message.title, "message": message.body}
            if message.link:
                payload["data"] = {"url": message.link, "clickAction": message.link}
        elif mode == "event":
            url = f"{base}/api/events/filoq_spoolman_notification"
            payload = message.as_json()
        else:
            url = f"{base}/api/services/persistent_notification/create"
            payload = {
                "title": message.title,
                "message": message.body,
                "notification_id": f"filoq_spoolman_{message.notification_id or 'test'}",
            }
        await _http("POST", url, secrets, json=payload, headers=headers)


PROVIDERS: Final[dict[str, type[Provider]]] = {
    cls.name: cls for cls in (Webhook, Ntfy, Gotify, Discord, Telegram, Email, HomeAssistant)
}


def get(name: str) -> type[Provider]:
    """Look a provider up."""
    try:
        return PROVIDERS[name]
    except KeyError as exc:
        raise ValueError(f"Unknown provider '{name}'. Known: {', '.join(PROVIDERS)}.") from exc
