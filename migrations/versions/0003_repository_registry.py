"""The repository registry: a mirror of Gaia's repositories and projects, for caller access filtering (D-003).

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "repositories",
        # The Gaia Repository id.
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("workspace_id", sa.Text(), nullable=True),
        # Null for a workspace-wide repository (Gaia workspaces D-015).
        sa.Column("project_id", sa.Text(), nullable=True),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("base_branch", sa.Text(), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id <> ''", name="repositories_id_not_empty"),
    )
    op.create_index("repositories_project_id", "repositories", ["project_id"])
    op.create_table(
        "projects",
        # The Gaia Project id; only its workspace is mirrored, to resolve workspace-wide repositories.
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("workspace_id", sa.Text(), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id <> ''", name="projects_id_not_empty"),
    )


def downgrade() -> None:
    op.drop_table("projects")
    op.drop_index("repositories_project_id", table_name="repositories")
    op.drop_table("repositories")
