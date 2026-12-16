"""idempotency records.

Revision ID: a1f0c2d3e4b5
Revises: 9c2e5f7a1b38
Create Date: 2026-12-16 10:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "a1f0c2d3e4b5"
down_revision = "9c2e5f7a1b38"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the idempotency record table. Purely additive."""
    op.create_table(
        "idempotency_record",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "scope",
            sa.String(length=64),
            nullable=False,
            comment="Whose key: user:<id>, apikey:<id> or anonymous.",
        ),
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("endpoint", sa.String(length=256), nullable=False, comment="Method and path the key was used with."),
        sa.Column("request_hash", sa.String(length=64), nullable=False, comment="SHA-256 of the request body."),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("response", sa.Text(), nullable=True),
        sa.Column("created", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_idempotency_record_id"), "idempotency_record", ["id"], unique=False)
    op.create_index(op.f("ix_idempotency_record_created"), "idempotency_record", ["created"], unique=False)
    # The unique index is what makes two concurrent requests with one key impossible.
    op.create_index("ix_idempotency_record_scope_key", "idempotency_record", ["scope", "key"], unique=True)


def downgrade() -> None:
    """Drop the idempotency record table."""
    op.drop_index("ix_idempotency_record_scope_key", table_name="idempotency_record")
    op.drop_index(op.f("ix_idempotency_record_created"), table_name="idempotency_record")
    op.drop_index(op.f("ix_idempotency_record_id"), table_name="idempotency_record")
    op.drop_table("idempotency_record")
