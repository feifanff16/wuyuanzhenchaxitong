"""add recognition radar library mapping fields

Revision ID: 20260728_0003
Revises: 20260728_0002
Create Date: 2026-07-28
"""

from alembic import op
import sqlalchemy as sa


revision = "20260728_0003"
down_revision = "20260728_0002"
branch_labels = None
depends_on = None


MAPPING_COLUMNS = (
    sa.Column("predicted_radar_id", sa.Integer(), nullable=True),
    sa.Column("canonical_name", sa.String(256), nullable=True),
    sa.Column("display_name", sa.String(256), nullable=True),
    sa.Column("platform_type", sa.String(32), nullable=True),
    sa.Column("is_unknown", sa.Boolean(), nullable=False, server_default=sa.false()),
    sa.Column("raw_class_index", sa.Integer(), nullable=True),
    sa.Column("raw_algorithm_label", sa.String(256), nullable=True),
    sa.Column("radar_library_version", sa.Integer(), nullable=True),
    sa.Column("mapping_status", sa.String(32), nullable=True),
    sa.Column("algorithm_id", sa.String(64), nullable=True),
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "recognition_result" not in inspector.get_table_names():
        return
    existing = {column["name"] for column in inspector.get_columns("recognition_result")}
    with op.batch_alter_table("recognition_result") as batch_op:
        for column in MAPPING_COLUMNS:
            if column.name not in existing:
                batch_op.add_column(column)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "recognition_result" not in inspector.get_table_names():
        return
    existing = {column["name"] for column in inspector.get_columns("recognition_result")}
    with op.batch_alter_table("recognition_result") as batch_op:
        for column in reversed(MAPPING_COLUMNS):
            if column.name in existing:
                batch_op.drop_column(column.name)
