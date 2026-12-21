"""Backups and restore: round trip, encryption, tampering, permissions, targets, schedule."""

import datetime as dt
import io
import json
import zipfile
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx
import pytest

from tests.api.conftest import make_spool

Maker = Callable[..., Awaitable[httpx.AsyncClient]]


async def _backup(api: httpx.AsyncClient, **body: object) -> dict:
    response = await api.post("/backups", json=body or None)
    assert response.status_code == 201, response.text
    return response.json()


async def _file(api: httpx.AsyncClient, backup_id: int) -> bytes:
    response = await api.get(f"/backups/{backup_id}/download")
    assert response.status_code == 200
    return response.content


async def _upload(api: httpx.AsyncClient, content: bytes, name: str = "x.fqbak") -> httpx.Response:
    return await api.post(
        "/backups/upload",
        params={"filename": name},
        content=content,
        headers={"Content-Type": "application/octet-stream"},
    )


def _rezip(content: bytes, change: Callable[[dict[str, bytes]], None]) -> bytes:
    with zipfile.ZipFile(io.BytesIO(content)) as source:
        files = {name: source.read(name) for name in source.namelist()}
    change(files)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as target:
        for name, data in files.items():
            target.writestr(name, data)
    return buffer.getvalue()


@pytest.mark.asyncio
async def test_backup_and_restore_round_trip(api: httpx.AsyncClient):
    spool = await make_spool(api, location="Shelf")
    await api.put(f"/spool/{spool['id']}/use", json={"use_weight": 25})
    await api.post("/setting/currency", json=json.dumps("CHF"))
    channel = await api.post(
        "/notification/channels",
        json={
            "name": "Hook",
            "provider": "webhook",
            "config": {"url": "https://hooks.example.com/x"},
            "secrets": {"authorization": "Bearer abc123456"},
        },
    )
    assert channel.status_code == 201

    backup = await _backup(api, note="before changes")
    assert backup["status"] == "success"
    assert backup["kind"] == "manual"
    assert backup["counts"]["spool"] == 1
    assert backup["counts"]["spool_event"] >= 2
    assert "auth_session" not in backup["counts"]
    content = await _file(api, backup["id"])
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    assert manifest["format"] == "filoq-spoolman-backup"
    assert manifest["schema_revision"]

    # Change everything.
    await api.delete(f"/spool/{spool['id']}")
    await api.post("/vendor", json={"name": "Newcomer"})
    await api.post("/setting/currency", json=json.dumps("USD"))

    inspected = (await api.post(f"/backups/{backup['id']}/inspect")).json()
    assert inspected["compatible"] is True
    assert inspected["signature"] == "this_instance"
    spool_table = next(t for t in inspected["tables"] if t["name"] == "spool")
    assert spool_table == {"name": "spool", "backup_rows": 1, "current_rows": 0}

    assert (await api.post(f"/backups/{backup['id']}/restore", json={"confirm": False})).status_code == 400
    response = await api.post(f"/backups/{backup['id']}/restore", json={"confirm": True})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["counts"]["spool"] == 1

    restored = (await api.get(f"/spool/{spool['id']}")).json()
    assert restored["id"] == spool["id"], "ids are kept"
    assert restored["location"] == "Shelf"
    assert restored["used_weight"] == 25
    assert [v["name"] for v in (await api.get("/vendor")).json()] == ["Prusament"]
    assert json.loads((await api.get("/setting/currency")).json()["value"]) == "CHF"
    history = (await api.get(f"/spool/{spool['id']}/history")).json()
    assert {e["event_type"] for e in history} >= {"created", "consumed"}
    channels = (await api.get("/notification/channels")).json()
    assert channels[0]["secrets_readable"] is True

    # The safety backup holds the state before the restore; the history survives the restore.
    listed = (await api.get("/backups")).json()
    kinds = [b["kind"] for b in listed]
    assert "pre_restore" in kinds
    assert backup["id"] in [b["id"] for b in listed]
    safety = next(b for b in listed if b["kind"] == "pre_restore")
    assert safety["counts"]["spool"] == 0

    # New ids continue after the restored ones.
    new = (await api.post("/spool", json={"filament_id": restored["filament"]["id"]})).json()
    assert new["id"] > spool["id"]


@pytest.mark.asyncio
async def test_encrypted_backups_need_the_passphrase(api: httpx.AsyncClient):
    await make_spool(api)
    short = await api.put("/backups/config", json={"config": {"encrypt": True}, "secrets": {"passphrase": "short"}})
    assert short.status_code == 400
    configured = await api.put(
        "/backups/config",
        json={"config": {"encrypt": True}, "secrets": {"passphrase": "correct horse battery"}},
    )
    assert configured.status_code == 200, configured.text
    assert configured.json()["secrets_set"]["passphrase"] is True
    assert "correct horse" not in configured.text
    assert "correct horse" not in (await api.get("/backups/config")).text

    backup = await _backup(api)
    assert backup["encrypted"] is True
    content = await _file(api, backup["id"])
    assert content.startswith(b"FQBAKENC")
    assert b"Prusament" not in content

    assert (await api.post(f"/backups/{backup['id']}/inspect")).status_code == 401
    wrong = await api.post(f"/backups/{backup['id']}/inspect", json={"passphrase": "wrong passphrase!"})
    assert wrong.status_code == 401
    right = await api.post(f"/backups/{backup['id']}/inspect", json={"passphrase": "correct horse battery"})
    assert right.status_code == 200
    restored = await api.post(
        f"/backups/{backup['id']}/restore",
        json={"confirm": True, "passphrase": "correct horse battery"},
    )
    assert restored.status_code == 200, restored.text

    # Cut off or altered files are noticed.
    upload = await _upload(api, content[:-20])
    assert upload.status_code == 201
    cut = await api.post(f"/backups/{upload.json()['id']}/inspect", json={"passphrase": "correct horse battery"})
    assert cut.status_code == 400
    flipped = bytearray(content)
    flipped[200] ^= 1
    upload = await _upload(api, bytes(flipped))
    damaged = await api.post(f"/backups/{upload.json()['id']}/inspect", json={"passphrase": "correct horse battery"})
    assert damaged.status_code == 400


@pytest.mark.asyncio
async def test_tampered_and_hostile_archives(api: httpx.AsyncClient):
    await make_spool(api)
    content = await _file(api, (await _backup(api))["id"])

    def edit_row(files: dict[str, bytes]) -> None:
        files["tables/vendor.jsonl"] = files["tables/vendor.jsonl"].replace(b"Prusament", b"Evil Corp")

    upload = await _upload(api, _rezip(content, edit_row))
    assert upload.status_code == 201
    inspected = await api.post(f"/backups/{upload.json()['id']}/inspect")
    assert inspected.status_code == 400
    assert "checksum" in inspected.json()["message"]

    # Edited consistently (checksum recomputed), the signature no longer matches.
    def edit_and_rehash(files: dict[str, bytes]) -> None:
        import hashlib  # noqa: PLC0415

        edit_row(files)
        manifest = json.loads(files["manifest.json"])
        manifest["tables"]["vendor"]["sha256"] = hashlib.sha256(files["tables/vendor.jsonl"]).hexdigest()
        files["manifest.json"] = json.dumps(manifest).encode()

    upload = await _upload(api, _rezip(content, edit_and_rehash))
    inspected = (await api.post(f"/backups/{upload.json()['id']}/inspect")).json()
    assert inspected["signature"] == "other"
    assert inspected["warnings"]

    def traversal(files: dict[str, bytes]) -> None:
        files["../../evil.sh"] = b"rm -rf /"

    assert (await _upload(api, _rezip(content, traversal))).status_code == 400
    assert (await _upload(api, b"not a zip at all")).status_code == 400

    def newer(files: dict[str, bytes]) -> None:
        manifest = json.loads(files["manifest.json"])
        manifest["schema_revision"] = "ffffffffffff"
        files["manifest.json"] = json.dumps(manifest).encode()

    upload = await _upload(api, _rezip(content, newer))
    inspected = (await api.post(f"/backups/{upload.json()['id']}/inspect")).json()
    assert inspected["compatible"] is False
    refused = await api.post(f"/backups/{upload.json()['id']}/restore", json={"confirm": True})
    assert refused.status_code == 409
    assert (await api.get("/vendor")).json()[0]["name"] == "Prusament"


@pytest.mark.asyncio
async def test_failed_restore_changes_nothing(api: httpx.AsyncClient):
    spool = await make_spool(api)
    content = await _file(api, (await _backup(api))["id"])

    def break_rows(files: dict[str, bytes]) -> None:
        import hashlib  # noqa: PLC0415

        # A spool pointing at a filament that is not there, and a row without a required value.
        files["tables/spool.jsonl"] = files["tables/spool.jsonl"].replace(b'"used_weight":0.0', b'"used_weight":null')
        manifest = json.loads(files["manifest.json"])
        manifest["tables"]["spool"]["sha256"] = hashlib.sha256(files["tables/spool.jsonl"]).hexdigest()
        files["manifest.json"] = json.dumps(manifest).encode()

    upload = await _upload(api, _rezip(content, break_rows))
    await api.post("/vendor", json={"name": "Added later"})
    response = await api.post(f"/backups/{upload.json()['id']}/restore", json={"confirm": True})
    assert response.status_code == 409, response.text
    assert "nothing was changed" in response.json()["message"]
    names = sorted(v["name"] for v in (await api.get("/vendor")).json())
    assert names == ["Added later", "Prusament"]
    assert (await api.get(f"/spool/{spool['id']}")).status_code == 200


@pytest.mark.asyncio
async def test_backups_are_for_administrators(as_user: Maker, as_key: Maker):
    admin = await as_user("admin", "manage", admin=True)
    manager = await as_user("manager", "manage")
    key = await as_key("Voron", "manage")
    backup = await _backup(admin)
    for client in (manager, key):
        assert (await client.get("/backups")).status_code == 403
        assert (await client.post("/backups")).status_code == 403
        assert (await client.get("/backups/config")).status_code == 403
        assert (await client.get(f"/backups/{backup['id']}/download")).status_code == 403
        assert (await client.post(f"/backups/{backup['id']}/restore", json={"confirm": True})).status_code == 403
        assert (await _upload(client, b"x")).status_code == 403
    assert (await manager.get("/backups/status")).status_code == 200
    events = {e["event"] for e in (await admin.get("/auth/audit")).json()}
    assert "backup.created" in events


@pytest.mark.asyncio
async def test_retention_keeps_the_newest(api: httpx.AsyncClient):
    from spoolman.backup import targets  # noqa: PLC0415

    assert (await api.put("/backups/config", json={"config": {"keep_count": 2}})).status_code == 200
    made = []
    for i in range(3):
        await api.post("/vendor", json={"name": f"V{i}"})
        made.append(await _backup(api))
        # File names carry the second; keep them apart.
        Path(targets.local_dir()).exists()
    listed = {b["id"]: b for b in (await api.get("/backups")).json()}
    assert listed[made[0]["id"]]["local"] is False
    assert listed[made[1]["id"]]["local"] is True
    assert listed[made[2]["id"]]["local"] is True
    assert (await api.get(f"/backups/{made[0]['id']}/download")).status_code == 404
    assert (await api.delete(f"/backups/{made[2]['id']}")).status_code == 204
    assert not (targets.local_dir() / made[2]["filename"]).exists()


@pytest.mark.asyncio
async def test_schedule(api: httpx.AsyncClient):
    from spoolman.backup import service  # noqa: PLC0415
    from spoolman.database.database import get_db_session  # noqa: PLC0415

    assert (await api.put("/backups/config", json={"config": {"schedule": "monthly"}})).status_code == 400
    assert (
        await api.put("/backups/config", json={"config": {"schedule": "daily", "time": "25:00"}})
    ).status_code == 400
    assert (
        await api.put("/backups/config", json={"config": {"schedule": "daily", "time": "03:00"}})
    ).status_code == 200

    generator = get_db_session()
    db = await anext(generator)
    try:
        assert await service.due(db) is True
        await service.tick()
        assert await service.due(db) is False
    finally:
        await generator.aclose()
    kinds = [b["kind"] for b in (await api.get("/backups")).json()]
    assert kinds == ["scheduled"]

    slot = service._slot  # noqa: SLF001
    now = dt.datetime(2026, 12, 16, 10, 30, tzinfo=dt.timezone.utc)  # a Wednesday
    assert slot({"schedule": "daily", "time": "03:00"}, now).hour == 3
    assert slot({"schedule": "daily", "time": "11:00"}, now).day == 15
    assert slot({"schedule": "weekly", "time": "03:00", "weekday": 0}, now).day == 14
    assert slot({"schedule": "hourly", "time": "00:45"}, now).hour == 9
    assert slot({"schedule": "off"}, now) is None


@pytest.mark.asyncio
async def test_maintenance_mode_blocks_the_api(api: httpx.AsyncClient):
    from spoolman import maintenance  # noqa: PLC0415

    with maintenance.enter("test"):
        blocked = await api.get("/spool")
        assert blocked.status_code == 503
        assert blocked.json()["maintenance"] is True
        assert blocked.headers["retry-after"]
        assert (await api.get("/info")).status_code == 200
        assert (await api.get("/backups/status")).json()["maintenance"] == "test"
    assert (await api.get("/spool")).status_code == 200


# Targets.


class FakeRemote:
    """Records requests instead of sending them."""

    def __init__(self) -> None:
        """Start empty."""
        self.calls: list[tuple[str, str, dict]] = []
        self.answers: dict[str, httpx.Response] = {}

    async def request(self, method: str, url: str, *, timeout: float = 10, **kwargs: object) -> httpx.Response:  # noqa: ARG002
        """Answer from the canned responses, 200 otherwise."""
        self.calls.append((method, url, kwargs))
        answer = self.answers.get(method)
        return answer or httpx.Response(200, request=httpx.Request(method, url))


@pytest.fixture
def remote(monkeypatch: pytest.MonkeyPatch) -> FakeRemote:
    from spoolman import outbound  # noqa: PLC0415

    fake = FakeRemote()
    monkeypatch.setattr(outbound, "request", fake.request)
    return fake


@pytest.mark.asyncio
async def test_s3_upload_and_credentials(api: httpx.AsyncClient, remote: FakeRemote):
    bad = await api.put(
        "/backups/config",
        json={"config": {"s3": {"endpoint": "http://169.254.169.254", "bucket": "b-1"}}, "secrets": {}},
    )
    assert bad.status_code == 400
    response = await api.put(
        "/backups/config",
        json={
            "config": {
                "upload_to": ["s3"],
                "s3": {"endpoint": "https://s3.example.com", "bucket": "filoq-backups", "region": "eu-central-1"},
            },
            "secrets": {"s3": {"access_key": "AKIDEXAMPLE", "secret_key": "s3cr3tKeyValue"}},
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["secrets_set"]["s3"] == ["access_key", "secret_key"]
    assert "s3cr3tKeyValue" not in response.text

    backup = await _backup(api)
    assert backup["targets"] == {"local": "ok", "s3": "ok"}
    method, url, kwargs = remote.calls[0]
    assert method == "PUT"
    assert url == f"https://s3.example.com/filoq-backups/{backup['filename']}"
    authorization = kwargs["headers"]["Authorization"]
    assert authorization.startswith("AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/")
    assert "/eu-central-1/s3/aws4_request" in authorization
    assert "s3cr3tKeyValue" not in authorization

    remote.answers["PUT"] = httpx.Response(403, text="<Error>AccessDenied s3cr3tKeyValue</Error>")
    failed = await _backup(api)
    assert failed["status"] == "success", "the local copy is fine"
    assert "403" in failed["targets"]["s3"]
    assert "s3cr3tKeyValue" not in json.dumps(failed)


def test_sigv4_matches_the_aws_example():
    from spoolman.backup.targets import S3  # noqa: PLC0415

    s3 = S3(
        {"endpoint": "https://s3.amazonaws.com", "bucket": "examplebucket", "region": "us-east-1", "path_style": False},
        {"access_key": "AKIAIOSFODNN7EXAMPLE", "secret_key": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"},
    )
    empty = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    headers = s3._sign(  # noqa: SLF001
        "GET",
        "examplebucket.s3.amazonaws.com",
        "/",
        "lifecycle",
        empty,
        now=dt.datetime(2013, 5, 24, tzinfo=dt.timezone.utc),
    )
    assert headers["Authorization"].endswith(
        "Signature=fea454ca298b7da1c68078a5d1bdbfbbe0d65c699e0f91ac7a200a0136783543",
    )


@pytest.mark.asyncio
async def test_webdav_listing_and_fetch(api: httpx.AsyncClient, remote: FakeRemote):
    await api.put(
        "/backups/config",
        json={
            "config": {
                "webdav": {"url": "https://cloud.example.com/remote.php/dav/files/me/backups", "username": "me"}
            },
            "secrets": {"webdav": {"password": "dav-pass-1234"}},
        },
    )
    listing = (
        '<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">'
        "<d:response><d:href>/remote.php/dav/files/me/backups/</d:href></d:response>"
        "<d:response><d:href>/remote.php/dav/files/me/backups/filoq-spoolman-20261216-030000-scheduled.fqbak</d:href>"
        "<d:propstat><d:prop><d:getcontentlength>1234</d:getcontentlength>"
        "<d:getlastmodified>Wed, 16 Dec 2026 03:00:05 GMT</d:getlastmodified></d:prop></d:propstat></d:response>"
        "<d:response><d:href>/remote.php/dav/files/me/backups/..%2F..%2Fetc%2Fpasswd</d:href></d:response>"
        "</d:multistatus>"
    )
    remote.answers["PROPFIND"] = httpx.Response(207, text=listing)
    files = (await api.get("/backups/remote/webdav")).json()
    assert [f["name"] for f in files] == ["filoq-spoolman-20261216-030000-scheduled.fqbak"]
    assert files[0]["size"] == 1234
    test = (await api.post("/backups/targets/webdav/test")).json()
    assert test == {"ok": True, "files": 1}
    _, _, kwargs = remote.calls[0]
    assert kwargs["auth"]._auth_header.startswith("Basic ")  # noqa: SLF001

    bad = await api.post("/backups/remote/webdav/fetch", json={"name": "../../etc/passwd"})
    assert bad.status_code == 400


@pytest.mark.asyncio
async def test_target_test_uses_the_unsaved_form(api: httpx.AsyncClient, remote: FakeRemote):
    """The form is tested as it is, before saving; an empty password means the stored one."""
    not_saved = await api.post(
        "/backups/targets/webdav/test",
        json={"config": {"url": "https://nas.example.com/dav/new", "username": "me"}, "secrets": {"password": "pw-1"}},
    )
    assert not_saved.json() == {"ok": True, "files": 0}
    assert remote.calls[-1][1] == "https://nas.example.com/dav/new/"

    await api.put(
        "/backups/config",
        json={
            "config": {"webdav": {"url": "https://nas.example.com/dav/old", "username": "me"}},
            "secrets": {"webdav": {"password": "stored-pass"}},
        },
    )
    changed = await api.post(
        "/backups/targets/webdav/test",
        json={
            "config": {"url": "https://nas.example.com/dav/changed", "username": "other"},
            "secrets": {"password": ""},
        },
    )
    assert changed.json()["ok"] is True
    _, url, kwargs = remote.calls[-1]
    assert url == "https://nas.example.com/dav/changed/"
    expected = httpx.BasicAuth("other", "stored-pass")._auth_header  # noqa: SLF001
    assert kwargs["auth"]._auth_header == expected  # noqa: SLF001
    saved = (await api.get("/backups/config")).json()["config"]["webdav"]
    assert saved["url"] == "https://nas.example.com/dav/old/", "testing saves nothing"

    bad = await api.post("/backups/targets/webdav/test", json={"config": {"url": "http://169.254.169.254/"}})
    assert bad.json()["ok"] is False
