"""The change journal (D-006): per repository, the head its last poll saw and the paths changed between polls.

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "repository_heads",
        # The Gaia Repository id; not a foreign key, so a repository dropped from the registry keeps its history.
        sa.Column("repository_id", sa.Text(), primary_key=True),
        # The base branch head the last successful fetch saw; null until one succeeded.
        sa.Column("head_commit", sa.Text(), nullable=True),
        sa.Column("polled_at", sa.DateTime(timezone=True), nullable=True),
        # Set on first sight and on a rewritten base branch; the build clears it after a full rebuild.
        sa.Column("full_build_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
        # The last fetch failure (secret-free), cleared by the next successful poll.
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("repository_id <> ''", name="repository_heads_id_not_empty"),
    )
    op.create_table(
        "change_journal",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("repository_id", sa.Text(), nullable=False),
        sa.Column("from_commit", sa.Text(), nullable=False),
        sa.Column("to_commit", sa.Text(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("status", sa.String(1), nullable=False),
        # The path before a rename; null for every other status.
        sa.Column("old_path", sa.Text(), nullable=True),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False),
        # The build that consumed the entry; null while pending (the builds table comes with the build).
        sa.Column("consumed_by_build", sa.BigInteger(), nullable=True),
        sa.CheckConstraint("status IN ('A', 'M', 'D', 'R')", name="change_journal_status"),
        sa.CheckConstraint("(status = 'R') = (old_path IS NOT NULL)", name="change_journal_old_path_on_rename"),
    )
    op.create_index(
        "change_journal_pending",
        "change_journal",
        ["repository_id", "id"],
        postgresql_where=sa.text("consumed_by_build IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("change_journal_pending", table_name="change_journal")
    op.drop_table("change_journal")
    op.drop_table("repository_heads")
