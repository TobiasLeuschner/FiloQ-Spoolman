"""notifications.

Revision ID: c3d2e4f5a6b7
Revises: b2e1d3f4a5c6
Create Date: 2026-12-16 12:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "c3d2e4f5a6b7"
down_revision = "b2e1d3f4a5c6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the notification tables. Purely additive."""
    op.create_table(
        "notification",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created", sa.DateTime(), nullable=False),
        sa.Column("event_type", sa.String(length=48), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False, comment="info, warning or error."),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("dedup_key", sa.String(length=256), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, comment="Whether the condition still holds."),
        sa.Column("resolved", sa.DateTime(), nullable=True),
        sa.Column("entity_type", sa.String(length=16), nullable=True),
        sa.Column("entity_id", sa.Integer(), nullable=True),
        sa.Column("data", sa.Text(), nullable=True, comment="JSON object with the message parameters."),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("id", "created", "event_type", "dedup_key", "active"):
        op.create_index(op.f(f"ix_notification_{column}"), "notification", [column], unique=False)

    op.create_table(
        "notification_read",
        sa.Column("notification_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("read_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["notification_id"], ["notification.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("notification_id", "user_id"),
    )
    op.create_index(op.f("ix_notification_read_notification_id"), "notification_read", ["notification_id"])
    op.create_index(op.f("ix_notification_read_user_id"), "notification_read", ["user_id"])

    op.create_table(
        "notification_channel",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("config", sa.Text(), nullable=False, comment="JSON object, no secrets."),
        sa.Column("secret", sa.Text(), nullable=True, comment="Encrypted JSON object."),
        sa.Column("events", sa.Text(), nullable=True, comment="JSON array of event types. Null for all."),
        sa.Column("min_severity", sa.String(length=16), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False, comment="instant or digest."),
        sa.Column("digest_hour", sa.Integer(), nullable=False, comment="Local hour the daily digest is sent at."),
        sa.Column("last_digest", sa.DateTime(), nullable=True),
        sa.Column("created", sa.DateTime(), nullable=False),
        sa.Column("last_success", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.String(length=512), nullable=True),
        sa.Column("last_error_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_notification_channel_id"), "notification_channel", ["id"])

    op.create_table(
        "notification_delivery",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("notification_id", sa.Integer(), nullable=False),
        sa.Column("channel_id", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            comment="pending, digest, sent, failed or skipped.",
        ),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.String(length=512), nullable=True),
        sa.Column("created", sa.DateTime(), nullable=False),
        sa.Column("sent", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["notification_id"], ["notification.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["channel_id"], ["notification_channel.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("id", "notification_id", "channel_id", "status", "next_attempt"):
        op.create_index(op.f(f"ix_notification_delivery_{column}"), "notification_delivery", [column])

    op.create_table(
        "notification_threshold",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("scope", sa.String(length=16), nullable=False, comment="spool, filament or material."),
        sa.Column("scope_key", sa.String(length=64), nullable=False),
        sa.Column("low_weight", sa.Float(), nullable=False, comment="Grams."),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_notification_threshold_id"), "notification_threshold", ["id"])
    op.create_index(
        "ix_notification_threshold_scope_key",
        "notification_threshold",
        ["scope", "scope_key"],
        unique=True,
    )

    op.create_table(
        "notification_preference",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column(
            "muted_events",
            sa.Text(),
            nullable=False,
            comment="JSON array of event types the user does not see.",
        ),
        sa.Column("updated", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("user_id"),
    )


def downgrade() -> None:
    """Drop the notification tables. Notifications, channels and their credentials are lost."""
    op.drop_table("notification_preference")
    op.drop_index("ix_notification_threshold_scope_key", table_name="notification_threshold")
    op.drop_index(op.f("ix_notification_threshold_id"), table_name="notification_threshold")
    op.drop_table("notification_threshold")
    for column in ("id", "notification_id", "channel_id", "status", "next_attempt"):
        op.drop_index(op.f(f"ix_notification_delivery_{column}"), table_name="notification_delivery")
    op.drop_table("notification_delivery")
    op.drop_index(op.f("ix_notification_channel_id"), table_name="notification_channel")
    op.drop_table("notification_channel")
    op.drop_index(op.f("ix_notification_read_user_id"), table_name="notification_read")
    op.drop_index(op.f("ix_notification_read_notification_id"), table_name="notification_read")
    op.drop_table("notification_read")
    for column in ("id", "created", "event_type", "dedup_key", "active"):
        op.drop_index(op.f(f"ix_notification_{column}"), table_name="notification")
    op.drop_table("notification")
