"""add task analysis state

Revision ID: 20260719_0001
Revises:
Create Date: 2026-07-19
"""

from alembic import op
import sqlalchemy as sa


revision = "20260719_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    # This repository did not have a schema baseline before Alembic was added.
    # For a genuinely empty database, create the complete current schema first.
    if "task_info" not in inspector.get_table_names():
        from app.models.base import Base
        import app.models  # noqa: F401 -- registers every mapped table

        Base.metadata.create_all(bind=bind)
        return

    columns = {column["name"] for column in inspector.get_columns("task_info")}
    if "analysis_state" not in columns:
        op.add_column(
            "task_info",
            sa.Column("analysis_state", sa.Text(), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "task_info" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("task_info")}
    if "analysis_state" in columns:
        op.drop_column("task_info", "analysis_state")
