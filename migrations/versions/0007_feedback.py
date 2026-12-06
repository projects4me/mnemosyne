"""Feedback (D-014): the outcome of each Clio suggestion, one row per suggestion id.

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "feedback",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("suggestion_id", sa.Text(), nullable=False),
        sa.Column("project_id", sa.Text(), nullable=False),
        sa.Column("doc_id", sa.Text(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("grounded", sa.Boolean(), nullable=False),
        sa.Column("suggested", sa.Text(), nullable=False),
        sa.Column("kept", sa.Text(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        # The `sub` of the caller that sent it; null when the token has none.
        sa.Column("caller_sub", sa.Text(), nullable=True),
        sa.UniqueConstraint("project_id", "suggestion_id", name="feedback_project_suggestion_key"),
        sa.CheckConstraint("mode IN ('ask', 'review')", name="feedback_mode_known"),
        sa.CheckConstraint("outcome IN ('accepted', 'edited', 'rejected')", name="feedback_outcome_known"),
    )
    op.create_index("feedback_project_idx", "feedback", ["project_id"])


def downgrade() -> None:
    op.drop_index("feedback_project_idx", table_name="feedback")
    op.drop_table("feedback")
