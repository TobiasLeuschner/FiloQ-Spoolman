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
    """Create the table of location ids and number the locations that exist."""
    # Additive: spools keep their location as a string.
    table = op.create_table(
        "location_id",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    op.create_index(op.f("ix_location_id_id"), "location_id", ["id"], unique=False)

    # Number the locations in a stable order, so the ids don't depend on the database.
    conn = op.get_bind()
    names = {
        row[0]
        for row in conn.execute(
            sa.text(
                "SELECT location FROM spool WHERE location IS NOT NULL AND location <> '' "
                "UNION SELECT location FROM location_field",
            ),
        )
    }
    # The UNION already folds names that the database's collation treats as equal.
    rows = [{"name": name} for name in sorted(names)]
    if rows:
        op.bulk_insert(table, rows)


def downgrade() -> None:
    """Perform the downgrade."""
    op.drop_index(op.f("ix_location_id_id"), table_name="location_id")
    op.drop_table("location_id")
