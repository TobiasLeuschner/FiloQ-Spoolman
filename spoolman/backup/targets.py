"""Where backups are kept: the local backup folder, S3-compatible storage, WebDAV.

The local folder is ``<SPOOLMAN_DIR_BACKUPS>/filoq`` and nothing else: the path is not
configurable through the API, so an administrator's session cannot be used to write files
anywhere on the server. A NAS is used by mounting it there (a Docker or Unraid volume).

Remote targets go through spoolman.outbound (no redirects, no cloud metadata addresses) and
their errors are redacted of credentials. S3 requests are signed with AWS Signature Version 4,
which AWS, MinIO, Backblaze B2, Cloudflare R2, Wasabi and Garage all accept.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar, Final
from urllib.parse import quote, urlsplit

import httpx

from spoolman import env, outbound

NAME_PATTERN: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
TIMEOUT: Final = 120.0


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


TARGETS: Final[dict[str, type[Target]]] = {"local": Local, "s3": S3, "webdav": WebDAV}
