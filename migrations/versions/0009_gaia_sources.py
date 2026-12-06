"""The Gaia source store (D-010): a local copy of the issues, comments, docs and doc contents the build reads,
a read cursor per type, the projects the copy covers, and the journal of real content changes.

Revision ID: 0009
Revises: 0008
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "gaia_sources",
        # issue, comment, doc or doccontent
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("gaia_id", sa.Text(), nullable=False),
        sa.Column("project_id", sa.Text(), nullable=False),
        # The issue of a comment, the doc of a doc content; null otherwise.
        sa.Column("parent_id", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        # Text per field as Gaia sent it (HTML kept as is, so tables keep their structure).
        sa.Column("fields", postgresql.JSONB(), nullable=False),
        sa.Column("date_modified", sa.Text(), nullable=False),
        sa.Column("deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("type", "gaia_id", name="gaia_sources_pkey"),
        sa.CheckConstraint("type IN ('issue', 'comment', 'doc', 'doccontent')", name="gaia_sources_type_known"),
    )
    op.create_index("gaia_sources_project_idx", "gaia_sources", ["project_id"])
    op.create_table(
        "gaia_cursors",
        sa.Column("type", sa.Text(), primary_key=True),
        sa.Column("date_modified", sa.Text(), nullable=False),
        sa.Column("gaia_id", sa.Text(), nullable=False),
    )
    op.create_table("gaia_source_projects", sa.Column("project_id", sa.Text(), primary_key=True))
    op.create_table(
        "source_journal",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("gaia_id", sa.Text(), nullable=False),
        sa.Column("change", sa.Text(), nullable=False),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_by_build", sa.BigInteger(), nullable=True),
        sa.CheckConstraint("change IN ('created', 'updated', 'deleted')", name="source_journal_change_known"),
    )
    op.create_index(
        "source_journal_pending_idx", "source_journal", ["id"], postgresql_where=sa.text("consumed_by_build IS NULL")
    )


def downgrade() -> None:
    op.drop_index("source_journal_pending_idx", table_name="source_journal")
    op.drop_table("source_journal")
    op.drop_table("gaia_source_projects")
    op.drop_table("gaia_cursors")
    op.drop_index("gaia_sources_project_idx", table_name="gaia_sources")
    op.drop_table("gaia_sources")
