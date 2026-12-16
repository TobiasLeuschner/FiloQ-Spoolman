"""backups.

Revision ID: e5f4a6b7c8d9
Revises: d4e3f5a6b7c8
Create Date: 2026-12-16 14:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "e5f4a6b7c8d9"
down_revision = "d4e3f5a6b7c8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the backup history and configuration. Purely additive."""
    op.create_table(
        "backup_record",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created", sa.DateTime(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False, comment="manual, scheduled, pre_restore or uploaded."),
        sa.Column("status", sa.String(length=16), nullable=False, comment="running, success or failed."),
        sa.Column("filename", sa.String(length=128), nullable=True),
        sa.Column("size", sa.BigInteger(), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("encrypted", sa.Boolean(), nullable=False),
        sa.Column("app_version", sa.String(length=32), nullable=True),
        sa.Column("schema_revision", sa.String(length=32), nullable=True),
        sa.Column("counts", sa.Text(), nullable=True, comment="JSON: rows per table."),
        sa.Column("targets", sa.Text(), nullable=True, comment="JSON: target name to 'ok' or the error."),
        sa.Column("error", sa.String(length=1024), nullable=True),
        sa.Column("note", sa.String(length=256), nullable=True),
        sa.Column("local", sa.Boolean(), nullable=False, comment="Whether the file is in the local backup folder."),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_backup_record_id"), "backup_record", ["id"], unique=False)
    op.create_index(op.f("ix_backup_record_created"), "backup_record", ["created"], unique=False)

    op.create_table(
        "backup_config",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("config", sa.Text(), nullable=False, comment="JSON, no secrets."),
        sa.Column(
            "secret",
            sa.Text(),
            nullable=True,
            comment="Encrypted JSON: passphrase and target credentials.",
        ),
        sa.Column("updated", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    """Drop the backup history and configuration. Backup files on disk are kept."""
    # Dropping a table drops its indexes too, on every supported database. MySQL refuses to drop
    # an index on its own while a foreign key needs it, so there is no op.drop_index here.
    op.drop_table("backup_config")
    op.drop_table("backup_record")
