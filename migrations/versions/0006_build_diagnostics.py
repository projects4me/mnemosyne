"""Build diagnostics (D-006): what a parser could not read during a build; stored, never fatal to the build.

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "build_diagnostics",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("build_id", sa.BigInteger(), sa.ForeignKey("builds.id", ondelete="CASCADE"), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        # 1-based; null when the diagnostic concerns the whole file.
        sa.Column("line", sa.Integer(), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.CheckConstraint("line IS NULL OR line >= 1", name="build_diagnostics_line_1_based"),
    )
    op.create_index("build_diagnostics_build_idx", "build_diagnostics", ["build_id"])


def downgrade() -> None:
    op.drop_index("build_diagnostics_build_idx", table_name="build_diagnostics")
    op.drop_table("build_diagnostics")
