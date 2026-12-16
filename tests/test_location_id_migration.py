"""The location id migration (9c2e5f7a1b38) on a real SQLite file: it must not lose or change data.

Runs alembic in a subprocess against a database built at the revision before it, filled with the
awkward location names a real instance has: case and trailing-space variants, the longest allowed
name, a location known only by its extra field values, empty and missing locations.
"""

import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest
import sqlalchemy as sa

BEFORE = "3d8f2b6c9e14"
ROOT = Path(__file__).parent.parent
NAMES = ["Shelf A", "shelf a", "Shelf A ", "Regal Ü-1 / oben: links 50%", "X" * 64, "Dry Box 1", "", None]
FIELD_ONLY = ["Empty shelf", "Shelf A"]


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


def _fill(conn: sa.Connection, table: sa.Table, values: dict[str, object]) -> int:
    """Insert a row, giving every other required column a dummy value."""
    row = dict(values)
    for col in table.columns:
        if col.name in row or col.nullable or col.primary_key or col.server_default is not None:
            continue
        if isinstance(col.type, (sa.Integer, sa.Float, sa.Numeric)):
            row[col.name] = 0
        elif isinstance(col.type, sa.DateTime):
            row[col.name] = datetime(2026, 1, 1)  # noqa: DTZ001
        elif isinstance(col.type, sa.Boolean):
            row[col.name] = False
        else:
            row[col.name] = "x"
    return conn.execute(table.insert().values(**row)).inserted_primary_key[0]


def _snapshot(conn: sa.Connection) -> dict[str, list[str]]:
    md = sa.MetaData()
    tables = ("spool", "location_field", "filament", "vendor", "setting")
    snapshot = {
        n: sorted(map(repr, conn.execute(sa.select(sa.Table(n, md, autoload_with=conn))).all())) for n in tables
    }
    # Written by a later migration (b2e1d3f4a5c6, the spool history) on purpose: when its tracking
    # started. Everything that existed before must still be there unchanged.
    snapshot["setting"] = [row for row in snapshot["setting"] if "'spool_history_since'" not in row]
    return snapshot


def _seed(env: dict[str, str], engine: sa.Engine) -> dict[str, list[str]]:
    _alembic(env, "upgrade", BEFORE)
    with engine.begin() as conn:
        md = sa.MetaData()
        vendor, filament, spool, field, setting = (
            sa.Table(n, md, autoload_with=conn) for n in ("vendor", "filament", "spool", "location_field", "setting")
        )
        conn.execute(
            setting.insert().values(key="label_designs", value='[{"id":"keep"}]', last_updated=datetime(2026, 1, 1)),  # noqa: DTZ001
        )
        vendor_id = _fill(conn, vendor, {"name": "V"})
        filament_id = _fill(conn, filament, {"name": "F", "vendor_id": vendor_id, "density": 1.24, "diameter": 1.75})
        for name in NAMES:
            _fill(conn, spool, {"filament_id": filament_id, "location": name, "used_weight": 0})
        for name in FIELD_ONLY:
            conn.execute(field.insert().values(location=name, key="note", value='"keep me"'))
        return _snapshot(conn)


def test_upgrade_keeps_data_and_numbers_every_location(db: tuple[dict[str, str], sa.Engine]):
    env, engine = db
    before = _seed(env, engine)

    _alembic(env, "upgrade", "head")

    with engine.connect() as conn:
        assert _snapshot(conn) == before
        named = {row[0] for row in conn.execute(sa.text("SELECT name FROM location_id"))}
    assert named == {name for name in NAMES + FIELD_ONLY if name}


def test_downgrade_and_upgrade_again_keep_data(db: tuple[dict[str, str], sa.Engine]):
    env, engine = db
    before = _seed(env, engine)

    _alembic(env, "upgrade", "head")
    _alembic(env, "downgrade", BEFORE)
    _alembic(env, "upgrade", "head")

    with engine.connect() as conn:
        assert _snapshot(conn) == before


def test_interrupted_upgrade_resumes(db: tuple[dict[str, str], sa.Engine]):
    # SQLite runs DDL outside the transaction, so an upgrade that stopped half way leaves the new
    # table behind without recording the revision. The next start must finish the job, not fail.
    env, engine = db
    before = _seed(env, engine)
    with engine.begin() as conn:
        sa.Table(
            "location_id",
            sa.MetaData(),
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(64), nullable=False),
        ).create(conn)

    _alembic(env, "upgrade", "head")

    with engine.connect() as conn:
        assert _snapshot(conn) == before
        assert conn.execute(sa.text("SELECT COUNT(*) FROM location_id")).scalar() == len(
            {n for n in NAMES + FIELD_ONLY if n}
        )
