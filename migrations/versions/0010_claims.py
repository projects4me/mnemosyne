"""Claims (D-012): what Gaia records and repository decision records say about the code, and the builds that keep
the Gaia claims in step with the source copy.

Revision ID: 0010
Revises: 0009
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "claims",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        # Claim.identity: subject, predicate, value, source type, record and field, hashed.
        sa.Column("identity", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("predicate", sa.Text(), nullable=False),
        sa.Column("value", postgresql.JSONB(), nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        # issue, comment, doc or decision; the Gaia id of the record, or null for a decision record.
        sa.Column("source_type", sa.Text(), nullable=False),
        sa.Column("source_id", sa.Text(), nullable=True),
        sa.Column("source_field", sa.Text(), nullable=False),
        # 0-based, end exclusive, in code points of the field's plain text.
        sa.Column("offset_start", sa.Integer(), nullable=False),
        sa.Column("offset_end", sa.Integer(), nullable=False),
        # A Gaia record's project, or a decision record's repository and path (relative to the repository).
        sa.Column("project_id", sa.Text(), nullable=True),
        sa.Column("repository_id", sa.Text(), nullable=True),
        sa.Column("path", sa.Text(), nullable=True),
        # The gaia_sources row the claim was read from (a doc's body comes from its doccontent row).
        sa.Column("record_type", sa.Text(), nullable=True),
        sa.Column("record_id", sa.Text(), nullable=True),
        sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("source_type IN ('issue', 'comment', 'doc', 'decision')", name="claims_source_type_known"),
        sa.CheckConstraint("offset_start >= 0 AND offset_end > offset_start", name="claims_offsets_range"),
        sa.CheckConstraint(
            "(source_type = 'decision' AND repository_id IS NOT NULL AND path IS NOT NULL AND source_id IS NULL"
            " AND project_id IS NULL AND record_type IS NULL AND record_id IS NULL)"
            " OR (source_type <> 'decision' AND source_id IS NOT NULL AND project_id IS NOT NULL"
            " AND record_type IS NOT NULL AND record_id IS NOT NULL AND repository_id IS NULL AND path IS NULL)",
            name="claims_source_shape",
        ),
    )
    op.create_index("claims_subject_idx", "claims", ["subject"])
    op.create_index("claims_record_idx", "claims", ["record_type", "record_id"])
    op.create_index("claims_repository_idx", "claims", ["repository_id"])
    op.create_table(
        "claim_builds",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        # The model names the build resolved claim subjects against (sorted); a change forces a full build.
        sa.Column("models", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.CheckConstraint("kind IN ('full', 'incremental')", name="claim_builds_kind_known"),
        sa.CheckConstraint("status IN ('running', 'succeeded', 'failed')", name="claim_builds_status_known"),
    )


def downgrade() -> None:
    op.drop_table("claim_builds")
    op.drop_index("claims_repository_idx", table_name="claims")
    op.drop_index("claims_record_idx", table_name="claims")
    op.drop_index("claims_subject_idx", table_name="claims")
    op.drop_table("claims")
