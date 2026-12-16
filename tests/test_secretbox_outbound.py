"""Encrypted credentials and the outbound request guard."""

from collections.abc import Iterator

import pytest

from spoolman import outbound, secretbox
from spoolman.auth import secret


@pytest.fixture(autouse=True)
def _key(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("SPOOLMAN_SECRET_KEY", "a" * 64)
    secret.reset_cache()
    yield
    secret.reset_cache()


def test_round_trip_and_purpose_separation():
    stored = secretbox.encrypt_json("channel", {"token": "s3cr3t"})
    assert "s3cr3t" not in stored
    assert secretbox.decrypt_json("channel", stored) == {"token": "s3cr3t"}
    with pytest.raises(secretbox.SecretUnavailableError):
        secretbox.decrypt_json("backup-target", stored)


def test_other_instance_key_cannot_read(monkeypatch: pytest.MonkeyPatch):
    stored = secretbox.encrypt_json("channel", {"token": "x"})
    monkeypatch.setenv("SPOOLMAN_SECRET_KEY", "b" * 64)
    secret.reset_cache()
    assert not secretbox.readable("channel", stored)


def test_merge_keeps_unsent_and_removes_cleared():
    stored = secretbox.encrypt_json("channel", {"token": "t", "password": "p"})
    merged = secretbox.merge_secrets("channel", stored, {"password": None, "user": "u"})
    assert secretbox.decrypt_json("channel", merged) == {"token": "t", "user": "u"}
    assert secretbox.merge_secrets("channel", merged, {"token": "", "user": None}) is None


@pytest.mark.parametrize(
    "url",
    ["ftp://example.com/x", "file:///etc/passwd", "http://user:pw@example.com/", "http:///nohost", ""],
)
def test_bad_urls_are_refused(url: str):
    with pytest.raises(outbound.OutboundURLError):
        outbound.validate_url(url)


@pytest.mark.parametrize(
    ("address", "allowed"),
    [
        ("169.254.169.254", False),
        ("fe80::1", False),
        ("::ffff:169.254.169.254", False),
        ("127.0.0.1", False),
        ("::1", False),
        ("0.0.0.0", False),
        ("192.168.1.20", True),
        ("10.0.0.5", True),
        ("93.184.216.34", True),
    ],
)
def test_address_policy(address: str, *, allowed: bool):
    assert outbound._address_allowed(address) is allowed  # noqa: SLF001


def test_loopback_can_be_allowed(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SPOOLMAN_OUTBOUND_ALLOW_LOOPBACK", "true")
    assert outbound._address_allowed("127.0.0.1")  # noqa: SLF001
    assert not outbound._address_allowed("169.254.169.254")  # noqa: SLF001


@pytest.mark.asyncio
async def test_check_host_refuses_localhost():
    with pytest.raises(outbound.OutboundURLError):
        await outbound.check_host("http://localhost:7912/")


def test_redaction():
    text = (
        "Error for https://api.telegram.org/bot123456:ABC-def_123/sendMessage and "
        "https://discord.com/api/webhooks/42/tokenpart and http://bob:pw@nas.local/dav, mypassword"
    )
    redacted = outbound.redact(text, ["mypassword"])
    assert "ABC-def_123" not in redacted
    assert "tokenpart" not in redacted
    assert "bob:pw" not in redacted
    assert "mypassword" not in redacted
