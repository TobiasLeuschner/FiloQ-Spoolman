"""imports.

Revision ID: d4e3f5a6b7c8
Revises: c3d2e4f5a6b7
Create Date: 2026-12-16 13:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "d4e3f5a6b7c8"
down_revision = "c3d2e4f5a6b7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the import journal. Purely additive."""
    op.create_table(
        "import_batch",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created", sa.DateTime(), nullable=False),
        sa.Column("entity", sa.String(length=16), nullable=False, comment="vendor, filament, spool or location."),
        sa.Column("filename", sa.String(length=256), nullable=True),
        sa.Column("batch_key", sa.String(length=32), nullable=False),
        sa.Column("actor_user_id", sa.Integer(), nullable=True),
        sa.Column("actor_name", sa.String(length=128), nullable=True),
        sa.Column("options", sa.Text(), nullable=False, comment="JSON: the options and the column mapping used."),
        sa.Column("summary", sa.Text(), nullable=False, comment="JSON: counts by action and entity."),
        sa.Column("event_mark", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, comment="applied or reverted."),
        sa.Column("reverted", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("id", "created", "batch_key"):
        op.create_index(op.f(f"ix_import_batch_{column}"), "import_batch", [column], unique=False)

    op.create_table(
        "import_item",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("batch_id", sa.Integer(), nullable=False),
        sa.Column("entity", sa.String(length=16), nullable=False),
        sa.Column("entity_key", sa.String(length=64), nullable=False, comment="The id, or the name of a location."),
        sa.Column("action", sa.String(length=16), nullable=False, comment="created or updated."),
        sa.Column("line", sa.Integer(), nullable=True, comment="The CSV line, for created and updated rows."),
        sa.Column("before", sa.Text(), nullable=True, comment="JSON: changed fields before the import."),
        sa.Column("after", sa.Text(), nullable=True, comment="JSON: the same fields after the import."),
        sa.ForeignKeyConstraint(["batch_id"], ["import_batch.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_import_item_id"), "import_item", ["id"], unique=False)
    op.create_index(op.f("ix_import_item_batch_id"), "import_item", ["batch_id"], unique=False)


def downgrade() -> None:
    """Drop the import journal. Imported data stays; only the ability to revert is lost."""
    op.drop_index(op.f("ix_import_item_batch_id"), table_name="import_item")
    op.drop_index(op.f("ix_import_item_id"), table_name="import_item")
    op.drop_table("import_item")
    for column in ("batch_key", "created", "id"):
        op.drop_index(op.f(f"ix_import_batch_{column}"), table_name="import_batch")
    op.drop_table("import_batch")
