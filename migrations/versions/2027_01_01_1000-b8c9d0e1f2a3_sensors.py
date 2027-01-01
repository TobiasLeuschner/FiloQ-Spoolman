"""sensors.

Revision ID: b8c9d0e1f2a3
Revises: a7b8c9d0e1f2
Create Date: 2027-01-01 10:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "b8c9d0e1f2a3"
down_revision = "a7b8c9d0e1f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the sensor sources, their assignments and the climate history. Purely additive."""
    op.create_table(
        "sensor_source",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False, comment="home_assistant or http."),
        sa.Column("config", sa.Text(), nullable=False, comment="JSON object, no secrets."),
        sa.Column("secret", sa.Text(), nullable=True, comment="Encrypted JSON object."),
        sa.Column("created", sa.DateTime(), nullable=False),
        sa.Column("last_success", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.String(length=512), nullable=True),
        sa.Column("last_error_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_sensor_source_id"), "sensor_source", ["id"], unique=False)

    op.create_table(
        "sensor_binding",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("location_id", sa.Integer(), nullable=True),
        sa.Column("spool_id", sa.Integer(), nullable=True),
        sa.Column("humidity", sa.Text(), nullable=True, comment="JSON: entity, path, fahrenheit."),
        sa.Column("temperature", sa.Text(), nullable=True, comment="JSON: entity, path, fahrenheit."),
        sa.Column("max_humidity", sa.Float(), nullable=True, comment="Percent. Null for the general limit."),
        sa.Column("created", sa.DateTime(), nullable=False),
        sa.Column("last_humidity", sa.Float(), nullable=True),
        sa.Column("last_temperature", sa.Float(), nullable=True),
        sa.Column("last_read", sa.DateTime(), nullable=True, comment="When a value was last read."),
        sa.Column("last_error", sa.String(length=512), nullable=True),
        sa.Column("last_error_at", sa.DateTime(), nullable=True),
        sa.Column(
            "last_stored",
            sa.DateTime(),
            nullable=True,
            comment="When a reading was last kept in the history.",
        ),
        sa.ForeignKeyConstraint(["source_id"], ["sensor_source.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["location_id"], ["location_id.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["spool_id"], ["spool.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_sensor_binding_id"), "sensor_binding", ["id"], unique=False)
    op.create_index(op.f("ix_sensor_binding_source_id"), "sensor_binding", ["source_id"], unique=False)
    op.create_index(op.f("ix_sensor_binding_location_id"), "sensor_binding", ["location_id"], unique=False)
    op.create_index(op.f("ix_sensor_binding_spool_id"), "sensor_binding", ["spool_id"], unique=False)

    op.create_table(
        "sensor_reading",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("binding_id", sa.Integer(), nullable=False),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.Column("humidity", sa.Float(), nullable=True),
        sa.Column("temperature", sa.Float(), nullable=True),
        sa.ForeignKeyConstraint(["binding_id"], ["sensor_binding.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_sensor_reading_at"), "sensor_reading", ["at"], unique=False)
    op.create_index("ix_sensor_reading_binding_at", "sensor_reading", ["binding_id", "at"], unique=False)
    # The opt-in for setting up sensors with an API key (the FiloQ app). Existing keys stay without it.
    op.add_column(
        "auth_api_key",
        sa.Column("edit_sensors", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    """Drop the sensor tables. The values already written to spools and locations are kept."""
    with op.batch_alter_table("auth_api_key") as batch_op:
        batch_op.drop_column("edit_sensors")
    op.drop_table("sensor_reading")
    op.drop_table("sensor_binding")
    op.drop_table("sensor_source")
