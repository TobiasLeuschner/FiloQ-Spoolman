"""api key may edit workflows.

Revision ID: a7b8c9d0e1f2
Revises: f6a5b7c8d9e0
Create Date: 2026-12-25 10:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "a7b8c9d0e1f2"
down_revision = "f6a5b7c8d9e0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the opt-in for editing workflows with an API key. Existing keys stay without it."""
    op.add_column(
        "auth_api_key",
        sa.Column("edit_workflows", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    """Remove the opt-in."""
    with op.batch_alter_table("auth_api_key") as batch_op:
        batch_op.drop_column("edit_workflows")
