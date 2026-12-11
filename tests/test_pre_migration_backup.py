"""The copy of a SQLite database taken before a schema upgrade."""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import URL

from spoolman.database import database

ROOT = Path(__file__).parent.parent
BEFORE = "3d8f2b6c9e14"


@pytest.fixture
def data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("SPOOLMAN_DIR_BACKUPS", str(tmp_path / "backups"))
    db_file = tmp_path / "spoolman.db"
    database.setup_db(URL.create("sqlite+aiosqlite", database=str(db_file)))
    return db_file


def _upgrade(db_file: Path, revision: str) -> None:
    env = {**os.environ, "SPOOLMAN_DB_TYPE": "sqlite", "SPOOLMAN_DIR_DATA": str(db_file.parent)}
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", revision],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-2000:]


def test_copies_a_database_about_to_be_upgraded(data: Path):
    _upgrade(data, BEFORE)
    with sqlite3.connect(data) as conn:
        conn.execute("INSERT INTO setting (key, value, last_updated) VALUES ('currency', '\"CHF\"', '2026-01-01')")

    copy = database.backup_before_migration(ROOT)

    assert copy is not None
    assert copy.name.startswith(f"spoolman.db.before-{BEFORE}-")
    with sqlite3.connect(copy) as conn:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone() == (BEFORE,)
        assert conn.execute("SELECT value FROM setting WHERE key = 'currency'").fetchone() == ('"CHF"',)


def test_no_copy_when_up_to_date_or_new(data: Path):
    assert database.backup_before_migration(ROOT) is None  # no database yet
    _upgrade(data, "head")
    assert database.backup_before_migration(ROOT) is None  # nothing to upgrade


def test_keeps_the_newest_copies(data: Path):
    _upgrade(data, BEFORE)
    backups = data.parent / "backups"
    backups.mkdir()
    # Older copies of other schemas; the revision in the name says nothing about age.
    for name in ("zzz-20250101-000000", "aaa-20260101-000000", "mmm-20260601-000000"):
        (backups / f"spoolman.db.before-{name}").write_text("old")

    copy = database.backup_before_migration(ROOT)

    kept = sorted(p.name for p in backups.glob("spoolman.db.before-*"))
    assert copy is not None
    assert copy.name in kept
    assert len(kept) == database.PRE_MIGRATION_BACKUPS
    assert "spoolman.db.before-zzz-20250101-000000" not in kept
