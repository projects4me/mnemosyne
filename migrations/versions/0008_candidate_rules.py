"""Candidate rules (D-014): substitutions people keep making to Clio's suggestions, per project; hints only.

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "candidate_rules",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("project_id", sa.Text(), nullable=False),
        # The identifier or word people replaced, and what they replaced it with.
        sa.Column("from_token", sa.Text(), nullable=False),
        sa.Column("to_token", sa.Text(), nullable=False),
        sa.Column("support", sa.Integer(), nullable=False),
        sa.Column("contradictions", sa.Integer(), nullable=False),
        # Up to 3 of [{suggestionId, docId, suggested, kept}]: the changed line as suggested and as kept.
        sa.Column("examples", postgresql.JSONB(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("project_id", "from_token", "to_token", name="candidate_rules_project_rule_key"),
        sa.CheckConstraint("support > 0 AND contradictions >= 0", name="candidate_rules_counts_valid"),
    )


def downgrade() -> None:
    op.drop_table("candidate_rules")
