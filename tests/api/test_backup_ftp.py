"""The FTP backup target, against a real FTP and FTPS server (pyftpdlib) on loopback."""

import datetime as dt
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler, TLS_FTPHandler
from pyftpdlib.ioloop import IOLoop
from pyftpdlib.servers import FTPServer

from spoolman.backup import targets

USER = "filoq"
PASSWORD = "ftp-secret-4711"


@dataclass
class Server:
    """A running test server."""

    port: int
    root: Path


def _self_signed(folder: Path) -> tuple[Path, Path]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    cert_path, key_path = folder / "cert.pem", folder / "key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ),
    )
    return cert_path, key_path


def _serve(tmp_path: Path, *, tls: bool) -> Iterator[Server]:
    root = tmp_path / "ftp-root"
    root.mkdir()
    authorizer = DummyAuthorizer()
    authorizer.add_user(USER, PASSWORD, str(root), perm="elradfmw")
    if tls:
        cert, key = _self_signed(tmp_path)
        handler = type("Handler", (TLS_FTPHandler,), {})
        handler.certfile, handler.keyfile = str(cert), str(key)
        # Refuse anything unencrypted, so a passing test proves both channels used TLS.
        handler.tls_control_required = True
        handler.tls_data_required = True
    else:
        handler = type("Handler", (FTPHandler,), {})
    handler.authorizer = authorizer
    server = FTPServer(("127.0.0.1", 0), handler, ioloop=IOLoop())
    stop = threading.Event()

    def run() -> None:
        # Polled in short steps and closed in this thread: closing the loop from another
        # thread while it waits would pull the file descriptor out from under it.
        while not stop.is_set():
            server.serve_forever(timeout=0.05, blocking=False)
        server.close_all()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        yield Server(server.address[1], root)
    finally:
        stop.set()
        thread.join(timeout=5)


@pytest.fixture
def allow_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SPOOLMAN_OUTBOUND_ALLOW_LOOPBACK", "TRUE")


@pytest.fixture
def ftp_server(tmp_path: Path, allow_loopback: None) -> Iterator[Server]:  # noqa: ARG001
    yield from _serve(tmp_path, tls=False)


@pytest.fixture
def ftps_server(tmp_path: Path, allow_loopback: None) -> Iterator[Server]:  # noqa: ARG001
    yield from _serve(tmp_path, tls=True)


def _target(server: Server, **config: object) -> targets.FTP:
    values = targets.FTP.validate(
        {"host": "127.0.0.1", "port": server.port, "username": USER, "folder": "/backups/filoq", **config},
        {},
    )
    return targets.FTP(values, {"password": PASSWORD})


def test_validation():
    ok = targets.FTP.validate({"host": "nas.local", "folder": "backups/"}, {})
    assert ok == {
        "host": "nas.local",
        "port": 21,
        "username": "",
        "folder": "/backups",
        "security": "tls",
        "verify_tls": True,
    }
    for bad in (
        {"host": "ftp://nas.local"},
        {"host": "169.254.169.254"},
        {"host": "nas.local", "port": 70000},
        {"host": "nas.local", "folder": "/a/../etc"},
        {"host": "nas.local", "security": "ssl"},
        {"host": "nas.local", "username": "a\r\nDELE x"},
    ):
        with pytest.raises(ValueError):  # noqa: PT011
            targets.FTP.validate(bad, {})


@pytest.mark.asyncio
async def test_plain_ftp_round_trip(ftp_server: Server, tmp_path: Path):
    target = _target(ftp_server, security="plain")
    source = tmp_path / "2026-12-16_120000.fqbak"
    source.write_bytes(b"backup-bytes" * 100)

    await target.put(source, source.name)  # creates /backups/filoq
    assert (ftp_server.root / "backups" / "filoq" / source.name).read_bytes() == source.read_bytes()
    (ftp_server.root / "backups" / "filoq" / "notes.txt").write_text("ignored")

    files = await target.list()
    assert [(f.name, f.size) for f in files] == [(source.name, 1200)]
    assert files[0].modified is not None

    copy = tmp_path / "copy.fqbak"
    await target.get(source.name, copy)
    assert copy.read_bytes() == source.read_bytes()

    await target.delete(source.name)
    await target.delete(source.name)  # already gone: fine
    assert await target.list() == []

    with pytest.raises(targets.TargetError):
        await target.get("../../etc/passwd", copy)


@pytest.mark.asyncio
async def test_ftps_encrypts_both_channels(ftps_server: Server, tmp_path: Path):
    source = tmp_path / "a.fqbak"
    source.write_bytes(b"x" * 5000)

    # A self-signed certificate is refused unless verification is turned off on purpose.
    with pytest.raises(targets.TargetError, match=r"CERTIFICATE_VERIFY_FAILED|certificate verify failed"):
        await _target(ftps_server).put(source, source.name)

    target = _target(ftps_server, verify_tls=False)
    await target.put(source, source.name)
    assert [f.name for f in await target.list()] == ["a.fqbak"]
    copy = tmp_path / "b.fqbak"
    await target.get("a.fqbak", copy)
    assert copy.read_bytes() == source.read_bytes()

    # The server requires TLS, so plain FTP is turned away there.
    with pytest.raises(targets.TargetError):
        await _target(ftps_server, security="plain").list()


@pytest.mark.asyncio
async def test_errors_hold_no_password(ftp_server: Server):
    values = targets.FTP.validate({"host": "127.0.0.1", "port": ftp_server.port, "username": PASSWORD}, {})
    target = targets.FTP({**values, "security": "plain"}, {"password": PASSWORD})
    with pytest.raises(targets.TargetError) as caught:
        await target.list()
    assert "Listing failed" in str(caught.value)
    assert PASSWORD not in str(caught.value)


@pytest.mark.asyncio
async def test_loopback_is_refused_by_default(ftp_server: Server, monkeypatch: pytest.MonkeyPatch):
    target = _target(ftp_server, security="plain", host="localhost")
    monkeypatch.delenv("SPOOLMAN_OUTBOUND_ALLOW_LOOPBACK")
    # A literal loopback address is refused when it is entered...
    with pytest.raises(ValueError, match="not allowed"):
        targets.FTP.validate({"host": "127.0.0.1"}, {})
    # ...and a name is checked again on every connection, after resolving it.
    with pytest.raises(targets.TargetError, match="not allowed"):
        await target.list()


@pytest.mark.asyncio
async def test_backups_upload_to_ftp(api: httpx.AsyncClient, ftp_server: Server):
    response = await api.put(
        "/backups/config",
        json={
            "config": {
                "upload_to": ["ftp"],
                "ftp": {
                    "host": "127.0.0.1",
                    "port": ftp_server.port,
                    "username": USER,
                    "folder": "/spoolman",
                    "security": "plain",
                },
            },
            "secrets": {"ftp": {"password": PASSWORD}},
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["secrets_set"]["ftp"] == ["password"]
    assert PASSWORD not in response.text

    backup = (await api.post("/backups", json={})).json()
    assert backup["targets"]["ftp"] == "ok"
    assert (ftp_server.root / "spoolman" / backup["filename"]).exists()

    test = (await api.post("/backups/targets/ftp/test")).json()
    assert test == {"ok": True, "files": 1}
    remote = (await api.get("/backups/remote/ftp")).json()
    assert [f["name"] for f in remote] == [backup["filename"]]
    # UTC, marked as such, so a browser does not read it as local time.
    assert remote[0]["modified"].endswith("Z")
    fetched = await api.post("/backups/remote/ftp/fetch", json={"name": backup["filename"]})
    assert fetched.status_code == 201, fetched.text
