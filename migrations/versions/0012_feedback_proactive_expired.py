"""Feedback accepts mode proactive and outcome expired.

The downgrade deletes proactive and expired rows (intended: the narrower constraints cannot hold them);
candidate rules are recomputed from the remaining rows.

Revision ID: 0012
Revises: 0011
"""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("feedback_mode_known", "feedback")
    op.drop_constraint("feedback_outcome_known", "feedback")
    op.create_check_constraint("feedback_mode_known", "feedback", "mode IN ('ask', 'review', 'proactive')")
    op.create_check_constraint(
        "feedback_outcome_known", "feedback", "outcome IN ('accepted', 'edited', 'rejected', 'expired')"
    )


def downgrade() -> None:
    op.execute("DELETE FROM feedback WHERE mode = 'proactive' OR outcome = 'expired'")
    op.drop_constraint("feedback_mode_known", "feedback")
    op.drop_constraint("feedback_outcome_known", "feedback")
    op.create_check_constraint("feedback_mode_known", "feedback", "mode IN ('ask', 'review')")
    op.create_check_constraint("feedback_outcome_known", "feedback", "outcome IN ('accepted', 'edited', 'rejected')")
