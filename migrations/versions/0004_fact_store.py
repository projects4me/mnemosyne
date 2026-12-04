"""Facts per source file, conventions per repository and the build log.

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "source_files",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("repository_id", sa.Text(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("commit", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("parser", sa.Text(), nullable=False),
        sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("repository_id", "path", name="source_files_repository_path_key"),
    )
    op.create_table(
        "facts",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("identity", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("predicate", sa.Text(), nullable=False),
        sa.Column("value", JSONB(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column(
            "source_file_id", sa.BigInteger(), sa.ForeignKey("source_files.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("line_start", sa.Integer(), nullable=False),
        sa.Column("line_end", sa.Integer(), nullable=False),
        sa.CheckConstraint("line_start >= 1 AND line_end >= line_start", name="facts_lines_valid"),
        sa.UniqueConstraint(
            "source_file_id", "identity", "line_start", "line_end", name="facts_file_identity_lines_key"
        ),
    )
    op.create_index("facts_lower_subject_idx", "facts", [sa.text("lower(subject)")])
    op.create_table(
        "conventions",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("repository_id", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("expected", JSONB(), nullable=False),
        sa.Column("support", sa.Integer(), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("exceptions", JSONB(), nullable=False),
        sa.Column("evidence", JSONB(), nullable=False),
        sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("support > 0 AND support <= total", name="conventions_support_valid"),
        sa.UniqueConstraint("repository_id", "role", name="conventions_repository_role_key"),
    )
    op.create_table(
        "builds",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("repository_id", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("from_commit", sa.Text(), nullable=True),
        sa.Column("to_commit", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.CheckConstraint("kind IN ('full', 'incremental')", name="builds_kind_valid"),
        sa.CheckConstraint("status IN ('running', 'succeeded', 'failed')", name="builds_status_valid"),
    )
    op.create_index("builds_repository_finished_idx", "builds", ["repository_id", "finished_at"])


def downgrade() -> None:
    op.drop_table("builds")
    op.drop_table("conventions")
    op.drop_table("facts")
    op.drop_table("source_files")
