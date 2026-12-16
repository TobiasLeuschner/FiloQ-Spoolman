"""The backup file: a zip of JSON Lines, one file per table, and a manifest.

    manifest.json           format, versions, time, tables with row counts and SHA-256
    tables/<table>.jsonl    one JSON object per row, every column by name

JSON Lines rather than a database dump, so one backup restores into SQLite, PostgreSQL,
MySQL/MariaDB and CockroachDB alike, and ids are kept. The manifest is signed with a key
derived from the instance secret: a restore can tell a backup this instance made from one
made elsewhere (or edited), and says so.

Encrypted backups wrap the whole zip: ``FQBAKENC`` + version + scrypt salt + nonce prefix +
a key check value (so a wrong passphrase is told apart from a damaged file), then chunks of
AES-256-GCM, each authenticated with its index and whether it is the last,
so chunks can be neither reordered nor cut off unnoticed.
"""

# ruff: noqa: C901, PLR0912 - format checks branch by nature

import base64
import hashlib
import hmac
import io
import json
import os
import struct
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import IO, Any, Final

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

FORMAT: Final = "filoq-spoolman-backup"
FORMAT_VERSION: Final = 1
EXTENSION: Final = ".fqbak"
MANIFEST: Final = "manifest.json"

MAGIC: Final = b"FQBAKENC"
ENCRYPTION_VERSION: Final = 1
CHUNK: Final = 1024 * 1024
SCRYPT_N: Final = 2**15

# Limits on what a restore will read, against archives built to exhaust memory or disk.
MAX_MANIFEST: Final = 1024 * 1024
MAX_LINE: Final = 16 * 1024 * 1024
MAX_UNCOMPRESSED: Final = 4 * 1024 * 1024 * 1024
MAX_RATIO: Final = 200


class ArchiveError(ValueError):
    """The file is not a usable backup."""


class PassphraseError(ArchiveError):
    """The backup is encrypted and the passphrase is missing or wrong."""


# Values.


def encode_value(value: Any) -> Any:  # noqa: ANN401
    """Make a column value JSON-ready."""
    if isinstance(value, datetime):
        return {"$dt": value.isoformat()}
    if isinstance(value, bytes):
        return {"$b64": base64.b64encode(value).decode()}
    return value


def decode_value(value: Any) -> Any:  # noqa: ANN401
    """Turn a JSON value back into a column value."""
    if isinstance(value, dict):
        if "$dt" in value:
            return datetime.fromisoformat(value["$dt"])
        if "$b64" in value:
            return base64.b64decode(value["$b64"])
    return value


# Signing.


def _signing_key(secret: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"filoq-backup", info=b"manifest").derive(secret)


def sign(manifest: bytes, secret: bytes) -> str:
    """Sign the manifest with the instance's key."""
    return hmac.new(_signing_key(secret), manifest, hashlib.sha256).hexdigest()


def verify(manifest: bytes, signature: str | None, secret: bytes) -> bool:
    """Check a manifest signature."""
    return bool(signature) and hmac.compare_digest(sign(manifest, secret), signature or "")


# Writing.


@dataclass
class TableWriter:
    """Streams one table's rows into the zip."""

    name: str
    handle: IO[bytes]
    digest: Any = field(default_factory=hashlib.sha256)
    rows: int = 0

    def write(self, row: dict[str, Any]) -> None:
        """Add one row."""
        line = json.dumps({k: encode_value(v) for k, v in row.items()}, separators=(",", ":")).encode() + b"\n"
        self.digest.update(line)
        self.handle.write(line)
        self.rows += 1


class Writer:
    """Builds an unencrypted backup zip at a path."""

    def __init__(self, path: Path, compression_level: int = 6) -> None:
        """Open the zip."""
        self.path = path
        method = zipfile.ZIP_DEFLATED if compression_level > 0 else zipfile.ZIP_STORED
        self.zip = zipfile.ZipFile(path, "w", compression=method, compresslevel=compression_level or None)
        self.tables: dict[str, dict[str, Any]] = {}

    def table(self, name: str) -> "_TableContext":
        """Start a table; use as a context manager."""
        return _TableContext(self, name)

    def finish(self, manifest: dict[str, Any], secret: bytes) -> dict[str, Any]:
        """Write the manifest and close. Returns the manifest."""
        manifest = {**manifest, "format": FORMAT, "format_version": FORMAT_VERSION, "tables": self.tables}
        body = json.dumps(manifest, indent=2, sort_keys=True).encode()
        self.zip.writestr(MANIFEST, body)
        self.zip.writestr("manifest.sig", sign(body, secret))
        self.zip.close()
        return manifest


class _TableContext:
    def __init__(self, writer: Writer, name: str) -> None:
        self.writer = writer
        self.name = name

    def __enter__(self) -> TableWriter:
        handle = self.writer.zip.open(f"tables/{self.name}.jsonl", "w", force_zip64=True)
        self.table = TableWriter(self.name, handle)
        return self.table

    def __exit__(self, *exc: object) -> None:
        self.table.handle.close()
        self.writer.tables[self.name] = {
            "file": f"tables/{self.name}.jsonl",
            "rows": self.table.rows,
            "sha256": self.table.digest.hexdigest(),
        }


# Encryption.


def _key(passphrase: str, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=SCRYPT_N, r=8, p=1).derive(passphrase.encode())


def _check_value(key: bytes) -> bytes:
    return hmac.new(key, b"filoq-backup-key-check", hashlib.sha256).digest()


def encrypt_file(source: Path, target: Path, passphrase: str) -> None:
    """Encrypt a file in chunks."""
    salt, prefix = os.urandom(16), os.urandom(8)
    key = _key(passphrase, salt)
    aead = AESGCM(key)
    size = source.stat().st_size
    with source.open("rb") as src, target.open("wb") as dst:
        dst.write(MAGIC + bytes([ENCRYPTION_VERSION]) + salt + prefix + _check_value(key))
        index = 0
        done = 0
        while True:
            chunk = src.read(CHUNK)
            done += len(chunk)
            last = done >= size
            nonce = prefix + struct.pack(">I", index)
            sealed = aead.encrypt(nonce, chunk, struct.pack(">IB", index, last))
            dst.write(struct.pack(">I", len(sealed)) + sealed)
            index += 1
            if last:
                break


def is_encrypted(path: Path) -> bool:
    """Tell whether a file is an encrypted backup."""
    with path.open("rb") as handle:
        return handle.read(len(MAGIC)) == MAGIC


def decrypt_file(source: Path, target: Path, passphrase: str | None) -> None:
    """Decrypt a file, checking every chunk."""
    if not passphrase:
        raise PassphraseError("This backup is encrypted. Enter its passphrase.")
    with source.open("rb") as src, target.open("wb") as dst:
        header = src.read(len(MAGIC) + 1 + 16 + 8 + 32)
        if len(header) < len(MAGIC) + 57 or not header.startswith(MAGIC):
            raise ArchiveError("Not an encrypted backup, or it is cut off.")
        if header[len(MAGIC)] != ENCRYPTION_VERSION:
            raise ArchiveError("This backup was encrypted by a newer version.")
        start = len(MAGIC) + 1
        salt, prefix, check = header[start : start + 16], header[start + 16 : start + 24], header[start + 24 :]
        key = _key(passphrase, salt)
        if not hmac.compare_digest(_check_value(key), check):
            raise PassphraseError("The passphrase is wrong.")
        aead = AESGCM(key)
        index = 0
        while True:
            length_bytes = src.read(4)
            if len(length_bytes) < 4:  # noqa: PLR2004
                raise ArchiveError("The backup is cut off.")
            (length,) = struct.unpack(">I", length_bytes)
            if length > CHUNK + 16:
                raise ArchiveError("The backup is damaged.")
            sealed = src.read(length)
            nonce = prefix + struct.pack(">I", index)
            for last in (False, True):
                try:
                    chunk = aead.decrypt(nonce, sealed, struct.pack(">IB", index, last))
                except InvalidTag:
                    continue
                break
            else:
                raise ArchiveError("The backup is damaged or cut off.")
            dst.write(chunk)
            index += 1
            if last:
                if src.read(1):
                    raise ArchiveError("The backup has data after its end.")
                return


# Reading.


@dataclass
class Opened:
    """A readable backup."""

    zip: zipfile.ZipFile
    manifest: dict[str, Any]
    manifest_bytes: bytes
    signature: str | None


def open_zip(path: Path) -> Opened:
    """Open a backup zip and read its manifest. Checks sizes, not contents."""
    try:
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise ArchiveError(f"Not a backup file: {exc}") from None
    total = 0
    for info in archive.infolist():
        name = info.filename
        if name.startswith(("/", "\\")) or ".." in Path(name).parts or ":" in name:
            raise ArchiveError(f"The backup contains an unsafe path: {name}")
        total += info.file_size
        if info.compress_size and info.file_size / info.compress_size > MAX_RATIO and info.file_size > CHUNK:
            raise ArchiveError(f"{name} is compressed suspiciously well.")
    if total > MAX_UNCOMPRESSED:
        raise ArchiveError("The backup is too large.")
    try:
        info = archive.getinfo(MANIFEST)
    except KeyError:
        raise ArchiveError("The backup has no manifest.") from None
    if info.file_size > MAX_MANIFEST:
        raise ArchiveError("The manifest is too large.")
    body = archive.read(MANIFEST)
    try:
        manifest = json.loads(body)
    except ValueError:
        raise ArchiveError("The manifest is not valid JSON.") from None
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise ArchiveError("This is not a FiloQ Spoolman backup.")
    if not isinstance(manifest.get("format_version"), int) or manifest["format_version"] > FORMAT_VERSION:
        raise ArchiveError("This backup was made by a newer version of FiloQ Spoolman.")
    tables = manifest.get("tables")
    if not isinstance(tables, dict):
        raise ArchiveError("The manifest lists no tables.")
    for name, entry in tables.items():
        if (
            not isinstance(entry, dict)
            or entry.get("file") != f"tables/{name}.jsonl"
            or not isinstance(entry.get("rows"), int)
            or not isinstance(entry.get("sha256"), str)
        ):
            raise ArchiveError(f"The manifest entry of {name} is malformed.")
    try:
        signature = archive.read("manifest.sig").decode()[:128]
    except KeyError:
        signature = None
    return Opened(zip=archive, manifest=manifest, manifest_bytes=body, signature=signature)


def rows(opened: Opened, table: str) -> Iterator[dict[str, Any]]:
    """Read a table's rows, checking the row count and checksum as it goes.

    The checksum is only known to be right at the end, so callers must treat the rows as
    provisional until the generator is exhausted (a restore does it all in one transaction).
    """
    entry = opened.manifest["tables"][table]
    digest = hashlib.sha256()
    count = 0
    with opened.zip.open(entry["file"]) as raw:
        stream = io.BufferedReader(raw)  # type: ignore[arg-type]
        while True:
            line = stream.readline(MAX_LINE + 1)
            if not line:
                break
            if len(line) > MAX_LINE:
                raise ArchiveError(f"A row of {table} is too large.")
            digest.update(line)
            try:
                row = json.loads(line)
            except ValueError:
                raise ArchiveError(f"A row of {table} is not valid JSON.") from None
            if not isinstance(row, dict):
                raise ArchiveError(f"A row of {table} is not an object.")
            count += 1
            yield {k: decode_value(v) for k, v in row.items()}
    if count != entry["rows"] or digest.hexdigest() != entry["sha256"]:
        raise ArchiveError(f"The data of {table} does not match its checksum: the backup is damaged or was edited.")


def verify_all(opened: Opened) -> None:
    """Read every table once to check its checksum."""
    for table in opened.manifest["tables"]:
        for _ in rows(opened, table):
            pass


def file_sha256(path: Path) -> str:
    """Hash a file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()
