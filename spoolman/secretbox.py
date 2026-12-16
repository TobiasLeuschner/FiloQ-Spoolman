"""Encryption of credentials stored in the database.

Notification channels and backup targets need credentials the server must be able to use
again (a Telegram bot token, an SMTP password, S3 keys), so they cannot be hashed. They are
encrypted with Fernet (AES-128-CBC + HMAC-SHA256) under a key derived from the instance secret
(``spoolman.auth.secret``) with HKDF, one derived key per purpose.

Consequences an operator has to know about, repeated in the documentation:

* A database dump or a backup alone does not reveal these credentials.
* Restoring a backup on an instance with a different secret key leaves them unreadable. They
  are then reported as "needs to be entered again" instead of failing the restore.
* Losing ``secret.key`` (or ``SPOOLMAN_SECRET_KEY``) has the same effect.

Values never leave the server through the API: responses say only which secret fields are set.
"""

import base64
import json
import logging
from typing import Any, Final

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from spoolman.auth import secret

logger = logging.getLogger(__name__)

PREFIX: Final = "fq1:"
_SALT: Final = b"filoq-spoolman-secretbox-v1"


class SecretUnavailableError(Exception):
    """A stored secret cannot be decrypted, usually because the instance secret key changed."""


def _fernet(purpose: str) -> Fernet:
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=_SALT, info=purpose.encode()).derive(
        secret.get_secret_key(),
    )
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_json(purpose: str, value: dict[str, Any]) -> str:
    """Encrypt a JSON object for storage."""
    token = _fernet(purpose).encrypt(json.dumps(value, separators=(",", ":")).encode())
    return PREFIX + token.decode("ascii")


def decrypt_json(purpose: str, stored: str | None) -> dict[str, Any]:
    """Decrypt a stored JSON object. An empty value decrypts to an empty object.

    Raises:
        SecretUnavailableError: The value cannot be decrypted with the current key.

    """
    if not stored:
        return {}
    if not stored.startswith(PREFIX):
        raise SecretUnavailableError("Unknown secret format.")
    try:
        raw = _fernet(purpose).decrypt(stored[len(PREFIX) :].encode("ascii"))
    except InvalidToken as exc:
        # Never log the token itself; it is useless without the key but there is no reason to.
        raise SecretUnavailableError("The stored secret cannot be decrypted with this instance's key.") from exc
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise SecretUnavailableError("Stored secret is not an object.")
    return value


def readable(purpose: str, stored: str | None) -> bool:
    """Whether a stored secret can be decrypted with the current key."""
    try:
        decrypt_json(purpose, stored)
    except SecretUnavailableError:
        return False
    return True


def merge_secrets(
    purpose: str,
    stored: str | None,
    update: dict[str, Any] | None,
) -> str | None:
    """Apply a partial update to a stored secret object.

    Keys absent from ``update`` keep their stored value, so a client can change a channel's
    URL without sending its token again (which it cannot read back anyway). A key set to None
    or "" is removed. An unreadable stored secret is replaced rather than merged.
    """
    try:
        current = decrypt_json(purpose, stored)
    except SecretUnavailableError:
        current = {}
    for key, value in (update or {}).items():
        if value is None or value == "":
            current.pop(key, None)
        else:
            current[key] = value
    return encrypt_json(purpose, current) if current else None
