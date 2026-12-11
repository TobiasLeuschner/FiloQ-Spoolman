"""location ids.

Revision ID: 9c2e5f7a1b38
Revises: 3d8f2b6c9e14
Create Date: 2026-12-11 12:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "9c2e5f7a1b38"
down_revision = "3d8f2b6c9e14"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the table of location ids and number the locations that exist.

    Purely additive: spools keep their location as a string, and location_field is only read.
    Nothing here can fail on the data: the name carries no unique constraint (a location may
    hold several ids, see spoolman.database.location), so names that a database collation
    treats as equal, or that differ only in case or trailing spaces, cannot break the upgrade.
    """
    conn = op.get_bind()
    # SQLite runs DDL outside the transaction: an upgrade that stopped after creating the table
    # left it behind without recording the revision. Pick up from there instead of failing.
    if not sa.inspect(conn).has_table("location_id"):
        op.create_table(
            "location_id",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(length=64), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(op.f("ix_location_id_id"), "location_id", ["id"], unique=False)
        op.create_index(op.f("ix_location_id_name"), "location_id", ["name"], unique=False)
    table = sa.table("location_id", sa.column("id", sa.Integer()), sa.column("name", sa.String()))

    names = {
        row[0]
        for row in conn.execute(
            sa.text(
                "SELECT location FROM spool WHERE location IS NOT NULL AND location <> '' "
                "UNION SELECT location FROM location_field",
            ),
        )
        if row[0]
    }
    numbered = {row[0] for row in conn.execute(sa.select(table.c.name))}
    # Sorted, so the numbering is the same on every database.
    rows = [{"name": name} for name in sorted(names - numbered)]
    if rows:
        op.bulk_insert(table, rows)


def downgrade() -> None:
    """Drop the location ids. Spools and location extra fields are untouched."""
    op.drop_index(op.f("ix_location_id_name"), table_name="location_id")
    op.drop_index(op.f("ix_location_id_id"), table_name="location_id")
    op.drop_table("location_id")
