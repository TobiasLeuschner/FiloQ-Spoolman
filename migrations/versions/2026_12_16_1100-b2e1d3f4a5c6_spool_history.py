"""spool history.

Revision ID: b2e1d3f4a5c6
Revises: a1f0c2d3e4b5
Create Date: 2026-12-16 11:00:00.000000
"""

import json
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "b2e1d3f4a5c6"
down_revision = "a1f0c2d3e4b5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the spool history table and record when tracking started.

    Purely additive. Nothing is back-filled: changes made before this revision were not
    recorded, and inventing history from the current state would present guesses as facts.
    The time tracking started is stored in the `spool_history_since` setting, so clients can say
    from when on the history is complete.
    """
    op.create_table(
        "spool_event",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("date", sa.DateTime(), nullable=False),
        sa.Column("date_end", sa.DateTime(), nullable=True),
        sa.Column("spool_id", sa.Integer(), nullable=True),
        sa.Column("spool_label", sa.String(length=256), nullable=True),
        sa.Column("filament_id", sa.Integer(), nullable=True),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("category", sa.String(length=16), nullable=False),
        sa.Column("field", sa.String(length=64), nullable=True),
        sa.Column("old_value", sa.Text(), nullable=True, comment="JSON."),
        sa.Column("new_value", sa.Text(), nullable=True, comment="JSON."),
        sa.Column(
            "weight_delta",
            sa.Float(),
            nullable=True,
            comment="Change of the remaining filament weight, grams.",
        ),
        sa.Column("consumed", sa.Float(), nullable=True, comment="Filament consumed, grams. Only for consumption."),
        sa.Column("cost", sa.Float(), nullable=True, comment="Value of the consumed filament."),
        sa.Column("currency", sa.String(length=8), nullable=True),
        sa.Column(
            "remaining_weight",
            sa.Float(),
            nullable=True,
            comment="Remaining filament after the event, grams.",
        ),
        sa.Column("location", sa.String(length=64), nullable=True),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("actor_kind", sa.String(length=16), nullable=True),
        sa.Column("actor_user_id", sa.Integer(), nullable=True),
        sa.Column("actor_name", sa.String(length=64), nullable=True),
        sa.Column("client", sa.String(length=128), nullable=True),
        sa.Column("printer", sa.String(length=64), nullable=True),
        sa.Column("job", sa.String(length=128), nullable=True),
        sa.Column("comment", sa.String(length=1024), nullable=True),
        sa.Column("batch_id", sa.String(length=32), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("merged_count", sa.Integer(), nullable=False, server_default="1"),
        sa.ForeignKeyConstraint(["spool_id"], ["spool.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("id", "date", "spool_id", "filament_id", "event_type", "category", "source", "printer", "batch_id"):
        op.create_index(op.f(f"ix_spool_event_{column}"), "spool_event", [column], unique=False)
    op.create_index("ix_spool_event_spool_id_date", "spool_event", ["spool_id", "date"], unique=False)

    setting = sa.table(
        "setting",
        sa.column("key", sa.String),
        sa.column("value", sa.Text),
        sa.column("last_updated", sa.DateTime),
    )
    now = datetime.now(tz=timezone.utc).replace(tzinfo=None, microsecond=0)
    # Replaced if present. A downgrade drops the history, so after upgrading again tracking
    # really does start now.
    op.execute(sa.delete(setting).where(setting.c.key == "spool_history_since"))
    op.bulk_insert(
        setting,
        [{"key": "spool_history_since", "value": json.dumps(now.isoformat() + "Z"), "last_updated": now}],
    )


def downgrade() -> None:
    """Drop the spool history. The recorded history is lost."""
    # Dropping a table drops its indexes too, on every supported database. MySQL refuses to drop
    # an index on its own while a foreign key needs it, so there is no op.drop_index here.
    # Through SQLAlchemy rather than raw SQL: "key" is a reserved word in MySQL and needs quoting.
    setting = sa.table("setting", sa.column("key", sa.String))
    op.execute(setting.delete().where(setting.c.key == "spool_history_since"))
    op.drop_table("spool_event")
