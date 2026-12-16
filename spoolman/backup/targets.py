"""Where backups are kept: the local backup folder, S3-compatible storage, WebDAV, FTP.

The local folder is ``<SPOOLMAN_DIR_BACKUPS>/filoq`` and nothing else: the path is not
configurable through the API, so an administrator's session cannot be used to write files
anywhere on the server. A NAS is used by mounting it there (a Docker or Unraid volume).

Remote targets go through spoolman.outbound (no redirects, no cloud metadata addresses; FTP
through its host check) and their errors are redacted of credentials. S3 requests are signed
with AWS Signature Version 4, which AWS, MinIO, Backblaze B2, Cloudflare R2, Wasabi and Garage
all accept.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import ftplib
import hashlib
import hmac
import re
import socket
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar, Final, TypeVar
from urllib.parse import quote, urlsplit

import httpx

from spoolman import env, outbound

NAME_PATTERN: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
TIMEOUT: Final = 120.0
_T = TypeVar("_T")


class TargetError(Exception):
    """A target failed. The message holds no credentials."""


@dataclass
class RemoteFile:
    """A backup file at a target."""

    name: str
    size: int | None
    modified: dt.datetime | None


def check_name(name: str) -> str:
    """Accept only plain file names: no folders, no traversal."""
    if not NAME_PATTERN.match(name) or ".." in name:
        raise TargetError(f"'{name}' is not a valid backup file name.")
    return name


def local_dir() -> Path:
    """Return the local backup folder, creating it."""
    folder = env.get_backups_dir() / "filoq"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def local_path(name: str) -> Path:
    """Return the path of a local backup file, refusing anything outside the folder."""
    folder = local_dir().resolve()
    path = (folder / check_name(name)).resolve()
    if path.parent != folder:
        raise TargetError("Invalid backup path.")
    return path


class Target:
    """A place to keep backups."""

    name: ClassVar[str]
    secret_keys: ClassVar[tuple[str, ...]] = ()

    def __init__(self, config: dict[str, Any], secrets: dict[str, Any]) -> None:
        """Keep the settings."""
        self.config = config
        self.secrets = secrets

    @classmethod
    def validate(cls, config: dict[str, Any], secrets: dict[str, Any]) -> dict[str, Any]:  # noqa: ARG003
        """Check and clean the plain settings."""
        return {}

    async def put(self, source: Path, name: str) -> None:
        """Store a file."""
        raise NotImplementedError

    async def get(self, name: str, target: Path) -> None:
        """Fetch a file."""
        raise NotImplementedError

    async def list(self) -> list[RemoteFile]:
        """List the backup files."""
        raise NotImplementedError

    async def delete(self, name: str) -> None:
        """Delete a file."""
        raise NotImplementedError

    def _hidden(self) -> list[str]:
        return [str(v) for v in self.secrets.values() if isinstance(v, str) and v]

    async def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:  # noqa: ANN401
        try:
            response = await outbound.request(method, url, timeout=TIMEOUT, **kwargs)
        except (outbound.OutboundURLError, httpx.HTTPError) as exc:
            raise TargetError(outbound.redact(f"{type(exc).__name__}: {exc}", self._hidden())) from None
        return response

    def _fail(self, response: httpx.Response, what: str) -> TargetError:
        detail = re.sub(r"<[^>]+>", " ", response.text[:300]).strip()
        detail = outbound.redact(detail, self._hidden())
        return TargetError(f"{what}: HTTP {response.status_code} {detail}".strip())


class Local(Target):
    """The local backup folder."""

    name = "local"

    async def put(self, source: Path, name: str) -> None:
        """Already there: backups are written to the local folder first."""
        if source.resolve() != local_path(name):
            raise TargetError("Local backups are written in place.")

    async def get(self, name: str, target: Path) -> None:
        """Copy a local file."""
        path = local_path(name)
        if not path.exists():
            raise TargetError(f"{name} does not exist.")
        target.write_bytes(path.read_bytes())

    async def list(self) -> list[RemoteFile]:
        """List the local backup files."""
        result = []
        for path in sorted(local_dir().glob("*.fqbak")):
            stat = path.stat()
            modified = dt.datetime.fromtimestamp(stat.st_mtime, tz=dt.timezone.utc).replace(tzinfo=None)
            result.append(RemoteFile(path.name, stat.st_size, modified))
        return result

    async def delete(self, name: str) -> None:
        """Delete a local file."""
        local_path(name).unlink(missing_ok=True)


class S3(Target):
    """S3-compatible object storage."""

    name = "s3"
    secret_keys = ("access_key", "secret_key")

    @classmethod
    def validate(cls, config: dict[str, Any], secrets: dict[str, Any]) -> dict[str, Any]:
        """Require endpoint, bucket and keys."""
        endpoint = outbound.validate_url(str(config.get("endpoint") or ""))
        bucket = str(config.get("bucket") or "")
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket):
            raise ValueError("Enter a valid bucket name.")
        region = str(config.get("region") or "us-east-1")
        if not re.fullmatch(r"[a-z0-9-]{1,32}", region):
            raise ValueError("Enter a valid region, e.g. eu-central-1.")
        prefix = str(config.get("prefix") or "").strip("/")
        if (prefix and not re.fullmatch(r"[A-Za-z0-9._/-]{1,128}", prefix)) or ".." in prefix:
            raise ValueError("The prefix may contain letters, digits, . _ - and /.")
        if not secrets.get("access_key") or not secrets.get("secret_key"):
            raise ValueError("Enter the access key and the secret key.")
        return {
            "endpoint": endpoint.rstrip("/"),
            "bucket": bucket,
            "region": region,
            "prefix": prefix,
            "path_style": bool(config.get("path_style", True)),
        }

    def _url(self, key: str = "", query: str = "") -> tuple[str, str, str]:
        """Return the URL, the host and the canonical path."""
        endpoint = urlsplit(self.config["endpoint"])
        bucket = self.config["bucket"]
        path_key = quote(key, safe="/-_.~")
        if self.config.get("path_style", True):
            host = endpoint.netloc
            path = f"/{bucket}/{path_key}" if key else f"/{bucket}"
        else:
            host = f"{bucket}.{endpoint.netloc}"
            path = f"/{path_key}"
        url = f"{endpoint.scheme}://{host}{path}" + (f"?{query}" if query else "")
        return url, host, path

    def _key(self, name: str) -> str:
        prefix = self.config.get("prefix") or ""
        return f"{prefix}/{name}" if prefix else name

    def _sign(
        self,
        method: str,
        host: str,
        path: str,
        query: str,
        payload_hash: str,
        now: dt.datetime | None = None,
    ) -> dict[str, str]:
        now = now or dt.datetime.now(tz=dt.timezone.utc)
        stamp = now.strftime("%Y%m%dT%H%M%SZ")
        day = now.strftime("%Y%m%d")
        region = self.config.get("region", "us-east-1")
        headers = {"host": host, "x-amz-content-sha256": payload_hash, "x-amz-date": stamp}
        signed = ";".join(sorted(headers))
        canonical_headers = "".join(f"{k}:{headers[k]}\n" for k in sorted(headers))
        canonical_query = _canonical_query(query)
        canonical = f"{method}\n{path}\n{canonical_query}\n{canonical_headers}\n{signed}\n{payload_hash}"
        scope = f"{day}/{region}/s3/aws4_request"
        to_sign = f"AWS4-HMAC-SHA256\n{stamp}\n{scope}\n{hashlib.sha256(canonical.encode()).hexdigest()}"
        key = ("AWS4" + self.secrets["secret_key"]).encode()
        for part in (day, region, "s3", "aws4_request"):
            key = hmac.new(key, part.encode(), hashlib.sha256).digest()
        signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
        authorization = (
            f"AWS4-HMAC-SHA256 Credential={self.secrets['access_key']}/{scope}, "
            f"SignedHeaders={signed}, Signature={signature}"
        )
        return {
            "Authorization": authorization,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": stamp,
        }

    async def _call(self, method: str, key: str = "", query: str = "", body: bytes = b"") -> httpx.Response:
        url, host, path = self._url(key, query)
        headers = self._sign(method, host, path, query, hashlib.sha256(body).hexdigest())
        return await self._request(method, url, headers=headers, content=body or None)

    async def put(self, source: Path, name: str) -> None:
        """Upload a file."""
        response = await self._call("PUT", self._key(check_name(name)), body=source.read_bytes())
        if response.status_code >= 300:  # noqa: PLR2004
            raise self._fail(response, "Upload failed")

    async def get(self, name: str, target: Path) -> None:
        """Download a file."""
        response = await self._call("GET", self._key(check_name(name)))
        if response.status_code >= 300:  # noqa: PLR2004
            raise self._fail(response, "Download failed")
        target.write_bytes(response.content)

    async def list(self) -> list[RemoteFile]:
        """List the backups under the prefix."""
        prefix = self.config.get("prefix") or ""
        query = "list-type=2" + (f"&prefix={quote(prefix + '/', safe='')}" if prefix else "")
        response = await self._call("GET", "", query)
        if response.status_code >= 300:  # noqa: PLR2004
            raise self._fail(response, "Listing failed")
        files = []
        for block in re.findall(r"<Contents>(.*?)</Contents>", response.text, re.DOTALL)[:10000]:
            key = re.search(r"<Key>(.*?)</Key>", block, re.DOTALL)
            if key is None:
                continue
            name = key.group(1).rsplit("/", 1)[-1]
            if not name.endswith(".fqbak") or not NAME_PATTERN.match(name):
                continue
            size = re.search(r"<Size>(\d+)</Size>", block)
            modified = re.search(r"<LastModified>(.*?)</LastModified>", block)
            files.append(
                RemoteFile(
                    name,
                    int(size.group(1)) if size else None,
                    _parse_time(modified.group(1)) if modified else None,
                ),
            )
        return files

    async def delete(self, name: str) -> None:
        """Delete a file."""
        response = await self._call("DELETE", self._key(check_name(name)))
        if response.status_code >= 300 and response.status_code != 404:  # noqa: PLR2004
            raise self._fail(response, "Delete failed")


class WebDAV(Target):
    """A WebDAV folder (Nextcloud, ownCloud, a NAS)."""

    name = "webdav"
    secret_keys = ("password",)

    @classmethod
    def validate(cls, config: dict[str, Any], secrets: dict[str, Any]) -> dict[str, Any]:  # noqa: ARG003
        """Require the folder URL."""
        url = outbound.validate_url(str(config.get("url") or ""))
        username = str(config.get("username") or "")
        if len(username) > 128:  # noqa: PLR2004
            raise ValueError("The user name is too long.")
        return {"url": url.rstrip("/") + "/", "username": username}

    def _auth(self) -> httpx.BasicAuth | None:
        if self.config.get("username"):
            return httpx.BasicAuth(self.config["username"], self.secrets.get("password") or "")
        return None

    async def put(self, source: Path, name: str) -> None:
        """Upload a file, creating the folder once if it is missing."""
        url = self.config["url"] + quote(check_name(name))
        response = await self._request("PUT", url, content=source.read_bytes(), auth=self._auth())
        if response.status_code == 409:  # noqa: PLR2004
            await self._request("MKCOL", self.config["url"], auth=self._auth())
            response = await self._request("PUT", url, content=source.read_bytes(), auth=self._auth())
        if response.status_code >= 300:  # noqa: PLR2004
            raise self._fail(response, "Upload failed")

    async def get(self, name: str, target: Path) -> None:
        """Download a file."""
        response = await self._request("GET", self.config["url"] + quote(check_name(name)), auth=self._auth())
        if response.status_code >= 300:  # noqa: PLR2004
            raise self._fail(response, "Download failed")
        target.write_bytes(response.content)

    async def list(self) -> list[RemoteFile]:
        """List the folder."""
        response = await self._request(
            "PROPFIND",
            self.config["url"],
            headers={"Depth": "1", "Content-Type": "application/xml"},
            auth=self._auth(),
        )
        if response.status_code >= 300:  # noqa: PLR2004
            raise self._fail(response, "Listing failed")
        files = []
        for block in re.findall(r"<(?:\w+:)?response\b.*?</(?:\w+:)?response>", response.text, re.DOTALL)[:10000]:
            href = re.search(r"<(?:\w+:)?href>(.*?)</(?:\w+:)?href>", block, re.DOTALL)
            if href is None:
                continue
            from urllib.parse import unquote  # noqa: PLC0415

            name = unquote(href.group(1).rstrip("/").rsplit("/", 1)[-1])
            if not name.endswith(".fqbak") or not NAME_PATTERN.match(name):
                continue
            size = re.search(r"<(?:\w+:)?getcontentlength>(\d+)<", block)
            modified = re.search(r"<(?:\w+:)?getlastmodified>(.*?)<", block)
            files.append(
                RemoteFile(
                    name,
                    int(size.group(1)) if size else None,
                    _parse_http_time(modified.group(1)) if modified else None,
                ),
            )
        return files

    async def delete(self, name: str) -> None:
        """Delete a file."""
        response = await self._request("DELETE", self.config["url"] + quote(check_name(name)), auth=self._auth())
        if response.status_code >= 300 and response.status_code != 404:  # noqa: PLR2004
            raise self._fail(response, "Delete failed")


class _SessionReusingFTPTLS(ftplib.FTP_TLS):
    """FTPS whose data connections resume the control connection's TLS session.

    vsftpd (require_ssl_reuse, its default), FileZilla Server and many NAS refuse a data
    connection that starts a fresh TLS session, and ftplib does not resume one by itself.
    """

    def ntransfercmd(self, cmd: str, rest: int | str | None = None) -> tuple[socket.socket, int | None]:
        """Open the data connection, then wrap it with the control connection's session."""
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)  # noqa: S321 - the TLS wrap follows
        if self._prot_p:  # type: ignore[attr-defined]
            conn = self.context.wrap_socket(
                conn,
                server_hostname=self.host,
                session=self.sock.session,  # type: ignore[union-attr]
            )
        return conn, size


class FTP(Target):
    """An FTP folder, by default over TLS (explicit FTPS).

    Plain FTP sends the password unencrypted and has to be chosen on purpose; it is meant for a
    NAS on the local network that offers nothing else. Passive mode connects to the address of
    the control connection, never to the one the server announces, so a server cannot point the
    data connection at another host.
    """

    name = "ftp"
    secret_keys = ("password",)
    SECURITY: ClassVar[tuple[str, ...]] = ("tls", "plain")

    @classmethod
    def validate(cls, config: dict[str, Any], secrets: dict[str, Any]) -> dict[str, Any]:  # noqa: ARG003
        """Require the host; check the port, user name and folder."""
        host = outbound.validate_host(str(config.get("host") or ""))
        port = config.get("port") or 21
        if not isinstance(port, int) or not 1 <= port <= 65535:  # noqa: PLR2004
            raise ValueError("The port must be a number from 1 to 65535.")
        username = str(config.get("username") or "")
        if len(username) > 128 or any(c in username for c in "\r\n"):  # noqa: PLR2004
            raise ValueError("Enter a valid user name.")
        folder = "/" + str(config.get("folder") or "").strip().strip("/")
        if len(folder) > 512 or ".." in folder.split("/") or any(ord(c) < 32 for c in folder):  # noqa: PLR2004
            raise ValueError("Enter a folder path such as /backups/filoq.")
        security = config.get("security") or "tls"
        if security not in cls.SECURITY:
            raise ValueError(f"security must be one of: {', '.join(cls.SECURITY)}.")
        return {
            "host": host,
            "port": port,
            "username": username,
            "folder": folder,
            "security": security,
            "verify_tls": config.get("verify_tls") is not False,
        }

    def _connect(self) -> ftplib.FTP:
        config = self.config
        if config["security"] == "tls":
            context = ssl.create_default_context()
            if not config.get("verify_tls", True):
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
            ftp: ftplib.FTP = _SessionReusingFTPTLS(context=context, timeout=TIMEOUT)
        else:
            ftp = ftplib.FTP(timeout=TIMEOUT)  # noqa: S321 - plain FTP only when chosen explicitly
        # The default, stated: PASV answers are not trusted for the address (see the class).
        ftp.trust_server_pasv_ipv4_address = False
        ftp.connect(config["host"], config["port"])
        try:
            ftp.login(config["username"] or "anonymous", self.secrets.get("password") or "")
            if isinstance(ftp, ftplib.FTP_TLS):
                ftp.prot_p()
        except BaseException:
            ftp.close()
            raise
        return ftp

    def _enter_folder(self, ftp: ftplib.FTP, *, create: bool) -> None:
        folder = self.config["folder"]
        try:
            ftp.cwd(folder)
        except ftplib.error_perm:
            if not create:
                raise
            ftp.cwd("/")
            for part in folder.strip("/").split("/"):
                try:
                    ftp.cwd(part)
                except ftplib.error_perm:  # noqa: PERF203 - one step per missing folder
                    ftp.mkd(part)
                    ftp.cwd(part)

    async def _run(self, what: str, action: Callable[[ftplib.FTP], _T], *, create: bool = False) -> _T:
        """Connect, enter the folder and run a blocking action in a worker thread."""
        try:
            await outbound.check_hostname(self.config["host"])
        except outbound.OutboundURLError as exc:
            raise TargetError(str(exc)) from None

        def work() -> _T:
            ftp = self._connect()
            try:
                self._enter_folder(ftp, create=create)
                return action(ftp)
            finally:
                try:
                    ftp.quit()
                except (*ftplib.all_errors, ssl.SSLError):
                    ftp.close()

        try:
            return await asyncio.to_thread(work)
        except TargetError:
            raise
        except (*ftplib.all_errors, ssl.SSLError) as exc:
            detail = outbound.redact(f"{type(exc).__name__}: {exc}", self._hidden())
            raise TargetError(f"{what}: {detail}") from None

    async def put(self, source: Path, name: str) -> None:
        """Upload a file, creating the folder if it is missing."""
        name = check_name(name)

        def upload(ftp: ftplib.FTP) -> None:
            with source.open("rb") as handle:
                ftp.storbinary(f"STOR {name}", handle)

        await self._run("Upload failed", upload, create=True)

    async def get(self, name: str, target: Path) -> None:
        """Download a file."""
        name = check_name(name)

        def download(ftp: ftplib.FTP) -> None:
            with target.open("wb") as handle:
                ftp.retrbinary(f"RETR {name}", handle.write)

        await self._run("Download failed", download)

    async def list(self) -> list[RemoteFile]:
        """List the folder, with MLSD where the server has it."""

        def listing(ftp: ftplib.FTP) -> list[RemoteFile]:
            files = []
            # MLSD only where FEAT announces it (RFC 3659). Trying it blind opens a data
            # connection for a command the server does not know, which some servers handle
            # badly (vsftpd's listener was seen to crash).
            if _has_mlsd(ftp):
                entries = [(n, f) for n, f in ftp.mlsd(facts=["type", "size", "modify"]) if f.get("type") == "file"]
            else:
                entries = [(n, {}) for n in ftp.nlst()]
            for name, facts in entries[:10000]:
                name = name.rsplit("/", 1)[-1]  # noqa: PLW2901
                if not name.endswith(".fqbak") or not NAME_PATTERN.match(name):
                    continue
                size = int(facts["size"]) if str(facts.get("size", "")).isdigit() else None
                modified = _parse_ftp_time(facts.get("modify", ""))
                if not facts:
                    size, modified = _ftp_size_and_time(ftp, name)
                files.append(RemoteFile(name, size, modified))
            return files

        return await self._run("Listing failed", listing)

    async def delete(self, name: str) -> None:
        """Delete a file; one that is already gone is fine."""
        name = check_name(name)

        def remove(ftp: ftplib.FTP) -> None:
            try:
                ftp.delete(name)
            except ftplib.error_perm as exc:
                if not str(exc).startswith("550"):
                    raise

        await self._run("Delete failed", remove)


def _parse_ftp_time(value: str) -> dt.datetime | None:
    """Read an MLSD or MDTM time (YYYYMMDDHHMMSS, UTC)."""
    try:
        return dt.datetime.strptime(value[:14], "%Y%m%d%H%M%S")  # noqa: DTZ007
    except ValueError:
        return None


def _has_mlsd(ftp: ftplib.FTP) -> bool:
    """Whether the server announces MLST/MLSD in its FEAT reply."""
    try:
        features = ftp.sendcmd("FEAT")
    except ftplib.error_perm:
        return False
    return any(line.strip().upper().startswith("MLST") for line in features.splitlines()[1:])


def _ftp_size_and_time(ftp: ftplib.FTP, name: str) -> tuple[int | None, dt.datetime | None]:
    """Ask for a file's size and time one by one, for servers without MLSD."""
    try:
        size = ftp.size(name)
    except ftplib.error_perm:
        size = None
    try:
        modified = _parse_ftp_time(ftp.sendcmd(f"MDTM {name}").split()[-1])
    except ftplib.error_perm:
        modified = None
    return size, modified


def _canonical_query(query: str) -> str:
    """Encode and sort query parameters the way SigV4 wants: every key with an =, even if empty."""
    if not query:
        return ""
    from urllib.parse import parse_qsl  # noqa: PLC0415

    pairs = parse_qsl(query, keep_blank_values=True)
    return "&".join(f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}" for k, v in sorted(pairs))


def _parse_time(value: str) -> dt.datetime | None:
    try:
        moment = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment.astimezone(dt.timezone.utc).replace(tzinfo=None)


def _parse_http_time(value: str) -> dt.datetime | None:
    from email.utils import parsedate_to_datetime  # noqa: PLC0415

    try:
        return parsedate_to_datetime(value).astimezone(dt.timezone.utc).replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


TARGETS: Final[dict[str, type[Target]]] = {"local": Local, "s3": S3, "webdav": WebDAV, "ftp": FTP}
