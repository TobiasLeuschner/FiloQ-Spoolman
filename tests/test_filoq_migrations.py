"""The FiloQ ecosystem migrations on a real SQLite file with data in it.

Upgrading an existing installation must keep every row and id, must not invent history for the
time before the history existed, and a downgrade must take the new tables away again.
"""

import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest
import sqlalchemy as sa

ROOT = Path(__file__).parent.parent
# The last revision before the FiloQ ecosystem extensions.
BEFORE = "9c2e5f7a1b38"
NEW_TABLES = (
    "idempotency_record",
    "spool_event",
    "notification",
    "notification_read",
    "notification_channel",
    "notification_delivery",
    "notification_threshold",
    "notification_preference",
    "import_batch",
    "import_item",
    "backup_record",
    "backup_config",
    "sensor_source",
    "sensor_binding",
    "sensor_reading",
)


@pytest.fixture
def db(tmp_path: Path) -> tuple[dict[str, str], sa.Engine]:
    env = {**os.environ, "SPOOLMAN_DB_TYPE": "sqlite", "SPOOLMAN_DIR_DATA": str(tmp_path)}
    return env, sa.create_engine(f"sqlite:///{tmp_path / 'spoolman.db'}")


def _alembic(env: dict[str, str], *args: str) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-3000:]


def _seed(conn: sa.Connection) -> None:
    now = datetime(2026, 1, 1)  # noqa: DTZ001
    conn.execute(sa.text("INSERT INTO vendor (id, registered, name) VALUES (7, :d, 'V')"), {"d": now})
    conn.execute(
        sa.text(
            "INSERT INTO filament (id, registered, name, vendor_id, density, diameter, weight) "
            "VALUES (11, :d, 'F', 7, 1.24, 1.75, 1000)",
        ),
        {"d": now},
    )
    for spool_id in (3, 42, 1000):
        conn.execute(
            sa.text(
                "INSERT INTO spool (id, registered, filament_id, used_weight, location) "
                "VALUES (:id, :d, 11, 100, 'Shelf')",
            ),
            {"id": spool_id, "d": now},
        )


def _rows(conn: sa.Connection) -> dict[str, list]:
    return {
        table: sorted(conn.execute(sa.text(f"SELECT * FROM {table}")).all())  # noqa: S608
        for table in ("vendor", "filament", "spool")
    }


def test_upgrade_keeps_data_and_does_not_backfill(db: tuple[dict[str, str], sa.Engine]):
    env, engine = db
    _alembic(env, "upgrade", BEFORE)
    with engine.begin() as conn:
        _seed(conn)
        before = _rows(conn)

    _alembic(env, "upgrade", "head")

    with engine.connect() as conn:
        assert _rows(conn) == before
        assert conn.execute(sa.text("SELECT COUNT(*) FROM spool_event")).scalar() == 0
        since = conn.execute(sa.text("SELECT value FROM setting WHERE key = 'spool_history_since'")).scalar()
        assert since is not None
        assert since.startswith('"20')


def test_downgrade_removes_the_new_tables_and_keeps_data(db: tuple[dict[str, str], sa.Engine]):
    env, engine = db
    _alembic(env, "upgrade", BEFORE)
    with engine.begin() as conn:
        _seed(conn)
        before = _rows(conn)
    _alembic(env, "upgrade", "head")
    _alembic(env, "downgrade", BEFORE)

    with engine.connect() as conn:
        assert _rows(conn) == before
        tables = set(sa.inspect(conn).get_table_names())
        assert not tables & set(NEW_TABLES)
        assert conn.execute(sa.text("SELECT COUNT(*) FROM setting WHERE key = 'spool_history_since'")).scalar() == 0

    _alembic(env, "upgrade", "head")


def test_downgrades_run_on_mysql_too():
    """Two things SQLite accepts and MySQL refuses, checked without a MySQL server.

    MySQL will not drop an index on its own while a foreign key needs it (error 1553); dropping
    the table drops its indexes anyway. And ``key`` is a reserved word there, so raw SQL naming
    the setting table's key column breaks.
    """
    for path in sorted((ROOT / "migrations" / "versions").glob("2026_12_16_*.py")):
        downgrade = path.read_text().partition("def downgrade()")[2]
        assert "op.drop_index(" not in downgrade, path.name
        assert "WHERE key" not in downgrade, path.name
