"""add recognition training tables

Revision ID: 20260811_0004
Revises: 20260728_0003
Create Date: 2026-08-11
"""

from alembic import op
import sqlalchemy as sa


revision = "20260811_0004"
down_revision = "20260728_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "recognition_training_job" not in tables:
        op.create_table(
            "recognition_training_job",
            sa.Column("job_id", sa.String(64), primary_key=True),
            sa.Column("job_name", sa.String(256), nullable=False),
            sa.Column("algorithm_id", sa.String(64), nullable=False),
            sa.Column("model_name", sa.String(128), nullable=False),
            sa.Column("status", sa.String(32), nullable=False),
            sa.Column("params_json", sa.Text(), nullable=False),
            sa.Column("metrics_json", sa.Text(), nullable=True),
            sa.Column("dataset_dir", sa.String(512), nullable=True),
            sa.Column("output_dir", sa.String(512), nullable=True),
            sa.Column("log_path", sa.String(512), nullable=True),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_by", sa.String(64), nullable=True),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_recognition_training_job_algorithm_id", "recognition_training_job", ["algorithm_id"])
        op.create_index("ix_recognition_training_job_created_by", "recognition_training_job", ["created_by"])
        op.create_index("ix_recognition_training_job_status", "recognition_training_job", ["status"])
    if "recognition_model_version" not in tables:
        op.create_table(
            "recognition_model_version",
            sa.Column("model_id", sa.String(64), primary_key=True),
            sa.Column("job_id", sa.String(64), nullable=False),
            sa.Column("algorithm_id", sa.String(64), nullable=False),
            sa.Column("model_name", sa.String(128), nullable=False),
            sa.Column("version", sa.String(64), nullable=False),
            sa.Column("model_path", sa.String(512), nullable=False),
            sa.Column("metrics_json", sa.Text(), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_by", sa.String(64), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_recognition_model_version_algorithm_id", "recognition_model_version", ["algorithm_id"])
        op.create_index("ix_recognition_model_version_created_by", "recognition_model_version", ["created_by"])
        op.create_index("ix_recognition_model_version_is_active", "recognition_model_version", ["is_active"])
        op.create_index("ix_recognition_model_version_job_id", "recognition_model_version", ["job_id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "recognition_model_version" in tables:
        op.drop_table("recognition_model_version")
    if "recognition_training_job" in tables:
        op.drop_table("recognition_training_job")
