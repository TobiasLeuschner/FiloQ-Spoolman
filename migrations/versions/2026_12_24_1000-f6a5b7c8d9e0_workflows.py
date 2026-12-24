"""workflows.

Revision ID: f6a5b7c8d9e0
Revises: e5f4a6b7c8d9
Create Date: 2026-12-24 10:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "f6a5b7c8d9e0"
down_revision = "e5f4a6b7c8d9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the workflow tables. Purely additive."""
    op.create_table(
        "workflow",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.String(length=1024), nullable=True),
        sa.Column("icon", sa.String(length=32), nullable=True),
        sa.Column("color", sa.String(length=16), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("enabled_since", sa.DateTime(), nullable=True),
        sa.Column("definition", sa.Text(), nullable=False, comment="JSON workflow definition, no secrets."),
        sa.Column("format_version", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column(
            "trigger_types",
            sa.String(length=512),
            nullable=False,
            comment="Comma-separated trigger types, for matching.",
        ),
        sa.Column("issues", sa.Text(), nullable=True, comment="JSON array of validation problems, null if none."),
        sa.Column("created", sa.DateTime(), nullable=False),
        sa.Column("updated", sa.DateTime(), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("updated_by", sa.String(length=64), nullable=True),
        sa.Column("last_run", sa.DateTime(), nullable=True),
        sa.Column("last_status", sa.String(length=16), nullable=True),
        sa.Column("run_count", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_workflow_id"), "workflow", ["id"])
    op.create_index(op.f("ix_workflow_enabled"), "workflow", ["enabled"])

    op.create_table(
        "workflow_event",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created", sa.DateTime(), nullable=False),
        sa.Column("kind", sa.String(length=48), nullable=False),
        sa.Column("entity_type", sa.String(length=16), nullable=True),
        sa.Column("entity_id", sa.Integer(), nullable=True),
        sa.Column("data", sa.Text(), nullable=False, comment="JSON: changes, snapshots and event details."),
        sa.Column("source", sa.String(length=32), nullable=True),
        sa.Column("chain", sa.Text(), nullable=True, comment="JSON: workflow ids and depth of the causing chain."),
        sa.Column("status", sa.String(length=16), nullable=False, comment="pending or done."),
        sa.Column("processed", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("id", "created", "kind", "entity_id", "status"):
        op.create_index(op.f(f"ix_workflow_event_{column}"), "workflow_event", [column])

    op.create_table(
        "workflow_execution",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workflow_id", sa.Integer(), nullable=True),
        sa.Column("workflow_name", sa.String(length=128), nullable=False),
        sa.Column("workflow_revision", sa.Integer(), nullable=False),
        sa.Column("dedup_key", sa.String(length=191), nullable=False),
        sa.Column("event_id", sa.Integer(), nullable=True),
        sa.Column("trigger_type", sa.String(length=48), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=True),
        sa.Column("entity_type", sa.String(length=16), nullable=True),
        sa.Column("entity_id", sa.Integer(), nullable=True),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            comment="pending, scheduled, running, success, partial, skipped, failed or cancelled.",
        ),
        sa.Column("created", sa.DateTime(), nullable=False),
        sa.Column("started", sa.DateTime(), nullable=True),
        sa.Column("finished", sa.DateTime(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("resume_at", sa.DateTime(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("steps", sa.Text(), nullable=True, comment="JSON array: the execution log, size-limited."),
        sa.Column("state", sa.Text(), nullable=True, comment="JSON: what a waiting run needs to continue."),
        sa.Column("summary", sa.String(length=512), nullable=True),
        sa.Column("error", sa.String(length=1024), nullable=True),
        sa.ForeignKeyConstraint(["workflow_id"], ["workflow.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dedup_key", name="uq_workflow_execution_dedup_key"),
    )
    for column in ("id", "workflow_id", "event_id", "entity_id", "status", "created", "resume_at"):
        op.create_index(op.f(f"ix_workflow_execution_{column}"), "workflow_execution", [column])

    op.create_table(
        "workflow_fire",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workflow_id", sa.Integer(), nullable=False),
        sa.Column("trigger_id", sa.String(length=32), nullable=False),
        sa.Column("fire_key", sa.String(length=128), nullable=False),
        sa.Column("fired", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["workflow_id"], ["workflow.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_workflow_fire_id"), "workflow_fire", ["id"])
    op.create_index(op.f("ix_workflow_fire_workflow_id"), "workflow_fire", ["workflow_id"])
    op.create_index("ix_workflow_fire_key", "workflow_fire", ["workflow_id", "trigger_id", "fire_key"], unique=True)

    op.create_table(
        "workflow_credential",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False, comment="basic, bearer, api_key or headers."),
        sa.Column("config", sa.Text(), nullable=False, comment="JSON, no secrets: the header name of an API key."),
        sa.Column("secret", sa.Text(), nullable=True, comment="Encrypted JSON object."),
        sa.Column("allowed_hosts", sa.Text(), nullable=False, comment="JSON array of host names."),
        sa.Column("created", sa.DateTime(), nullable=False),
        sa.Column("updated", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_workflow_credential_id"), "workflow_credential", ["id"])

    op.create_table(
        "workflow_webhook",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("slug", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("rate_limit", sa.Integer(), nullable=False, comment="Calls allowed per minute."),
        sa.Column("sample", sa.Text(), nullable=True, comment="JSON example payload for the editor."),
        sa.Column("created", sa.DateTime(), nullable=False),
        sa.Column("last_call", sa.DateTime(), nullable=True),
        sa.Column("last_status", sa.String(length=64), nullable=True),
        sa.Column("call_count", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slug", name="uq_workflow_webhook_slug"),
    )
    op.create_index(op.f("ix_workflow_webhook_id"), "workflow_webhook", ["id"])

    op.create_table(
        "workflow_template",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.String(length=1024), nullable=True),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("icon", sa.String(length=32), nullable=True),
        sa.Column("color", sa.String(length=16), nullable=True),
        sa.Column("definition", sa.Text(), nullable=False),
        sa.Column("created", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_workflow_template_id"), "workflow_template", ["id"])


def downgrade() -> None:
    """Drop the workflow tables. Workflows, their history, webhooks and credentials are lost."""
    op.drop_table("workflow_template")
    op.drop_table("workflow_webhook")
    op.drop_table("workflow_credential")
    op.drop_table("workflow_fire")
    op.drop_table("workflow_execution")
    op.drop_table("workflow_event")
    op.drop_table("workflow")
