"""stocktake.

Revision ID: 3d8f2b6c9e14
Revises: 6e496ae15523
Create Date: 2026-12-07 12:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "3d8f2b6c9e14"
down_revision = "6e496ae15523"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the stocktake tables."""
    # Purely additive: nothing existing is touched.
    op.create_table(
        "stocktake",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created", sa.DateTime(), nullable=False),
        sa.Column("finished", sa.DateTime(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("locations", sa.Text(), nullable=True, comment="JSON array of location names. Null for all."),
        sa.Column("comment", sa.String(length=1024), nullable=True),
        sa.Column("weight_tolerance", sa.Float(), nullable=False, comment="Allowed weight deviation in grams."),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("finished_by", sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_stocktake_id"), "stocktake", ["id"], unique=False)
    op.create_index(op.f("ix_stocktake_status"), "stocktake", ["status"], unique=False)

    op.create_table(
        "stocktake_item",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("stocktake_id", sa.Integer(), nullable=False),
        sa.Column("spool_id", sa.Integer(), nullable=True),
        sa.Column("spool_label", sa.String(length=256), nullable=True),
        sa.Column(
            "expected",
            sa.Boolean(),
            nullable=False,
            comment="Whether the spool was in the stocktake's snapshot.",
        ),
        sa.Column("expected_location", sa.String(length=64), nullable=True),
        sa.Column("expected_weight", sa.Float(), nullable=True, comment="Remaining filament weight, grams."),
        sa.Column("expected_value", sa.Float(), nullable=True, comment="Value of the remaining filament."),
        sa.Column("status", sa.String(length=16), nullable=False, comment="pending, found or missing."),
        sa.Column("counted", sa.DateTime(), nullable=True),
        sa.Column("counted_by", sa.String(length=64), nullable=True),
        sa.Column("found_location", sa.String(length=64), nullable=True),
        sa.Column("measured_gross_weight", sa.Float(), nullable=True, comment="Spool and filament, as weighed."),
        sa.Column(
            "measured_weight",
            sa.Float(),
            nullable=True,
            comment="Remaining filament derived from the gross weight.",
        ),
        sa.Column("condition", sa.String(length=32), nullable=True),
        sa.Column("note", sa.String(length=1024), nullable=True),
        sa.Column("action", sa.String(length=32), nullable=True, comment="Location correction chosen for this item."),
        sa.Column("apply_weight", sa.Boolean(), nullable=True, comment="Whether to apply the measured weight."),
        sa.Column("applied", sa.String(length=128), nullable=True, comment="Corrections applied when finished."),
        sa.ForeignKeyConstraint(["stocktake_id"], ["stocktake.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["spool_id"], ["spool.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_stocktake_item_id"), "stocktake_item", ["id"], unique=False)
    op.create_index(op.f("ix_stocktake_item_stocktake_id"), "stocktake_item", ["stocktake_id"], unique=False)
    op.create_index(op.f("ix_stocktake_item_spool_id"), "stocktake_item", ["spool_id"], unique=False)


def downgrade() -> None:
    """Perform the downgrade."""
    op.drop_index(op.f("ix_stocktake_item_spool_id"), table_name="stocktake_item")
    op.drop_index(op.f("ix_stocktake_item_stocktake_id"), table_name="stocktake_item")
    op.drop_index(op.f("ix_stocktake_item_id"), table_name="stocktake_item")
    op.drop_table("stocktake_item")
    op.drop_index(op.f("ix_stocktake_status"), table_name="stocktake")
    op.drop_index(op.f("ix_stocktake_id"), table_name="stocktake")
    op.drop_table("stocktake")
