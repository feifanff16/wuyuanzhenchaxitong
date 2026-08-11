"""add versioned radar model library

Revision ID: 20260728_0002
Revises: 20260719_0001
Create Date: 2026-07-28
"""

from alembic import op
import sqlalchemy as sa


revision = "20260728_0002"
down_revision = "20260719_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "radar_library_version" not in tables:
        op.create_table(
            "radar_library_version",
            sa.Column("version_id", sa.String(64), primary_key=True),
            sa.Column("version_no", sa.Integer(), nullable=False, unique=True),
            sa.Column("status", sa.String(16), nullable=False),
            sa.Column("source_filename", sa.String(256)),
            sa.Column("source_path", sa.String(1024)),
            sa.Column("source_sha256", sa.String(64)),
            sa.Column("source_row_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("model_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_by", sa.String(64)),
            sa.Column("published_by", sa.String(64)),
            sa.Column("published_at", sa.DateTime(timezone=True)),
            sa.Column("created_at", sa.DateTime(timezone=True)),
            sa.Column("updated_at", sa.DateTime(timezone=True)),
        )
        op.create_index("ix_radar_library_version_version_no", "radar_library_version", ["version_no"], unique=True)
        op.create_index("ix_radar_library_version_status", "radar_library_version", ["status"])
        op.create_index("ix_radar_library_version_created_by", "radar_library_version", ["created_by"])
    if "radar_model_entry" not in tables:
        op.create_table(
            "radar_model_entry",
            sa.Column("entry_id", sa.String(64), primary_key=True),
            sa.Column("version_id", sa.String(64), sa.ForeignKey("radar_library_version.version_id", ondelete="CASCADE"), nullable=False),
            sa.Column("radar_id", sa.Integer(), nullable=False),
            sa.Column("canonical_name", sa.String(256), nullable=False),
            sa.Column("display_name", sa.String(256), nullable=False),
            sa.Column("platform_type", sa.String(32), nullable=False),
            sa.Column("model_no", sa.Integer()),
            sa.Column("sample_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("features", sa.JSON(), nullable=False),
            sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("remark", sa.Text()),
            sa.Column("created_at", sa.DateTime(timezone=True)),
            sa.Column("updated_at", sa.DateTime(timezone=True)),
            sa.UniqueConstraint("version_id", "radar_id", name="uq_radar_model_version_id"),
            sa.UniqueConstraint("version_id", "canonical_name", name="uq_radar_model_version_name"),
        )
        op.create_index("ix_radar_model_entry_version_id", "radar_model_entry", ["version_id"])
        op.create_index("ix_radar_model_entry_radar_id", "radar_model_entry", ["radar_id"])


def downgrade() -> None:
    op.drop_table("radar_model_entry")
    op.drop_table("radar_library_version")
