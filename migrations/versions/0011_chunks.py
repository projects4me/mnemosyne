"""Chunks for search: the text of every source cut into pieces, indexed for keyword search (a generated tsvector)
and for meaning (a 768-dimension embedding that is filled in after the text, so an embedder that is down leaves
keyword search working).

Revision ID: 0011
Revises: 0010
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chunks",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        # issue, comment, doc or decision; the owner columns follow the claims table's.
        sa.Column("source_type", sa.Text(), nullable=False),
        sa.Column("source_id", sa.Text(), nullable=True),
        sa.Column("source_field", sa.Text(), nullable=False),
        sa.Column("project_id", sa.Text(), nullable=True),
        sa.Column("repository_id", sa.Text(), nullable=True),
        sa.Column("path", sa.Text(), nullable=True),
        sa.Column("record_type", sa.Text(), nullable=True),
        sa.Column("record_id", sa.Text(), nullable=True),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        # 0-based, end exclusive, in code points of the field's text; `text` is that slice.
        sa.Column("offset_start", sa.Integer(), nullable=False),
        sa.Column("offset_end", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("tsv", postgresql.TSVECTOR(), sa.Computed("to_tsvector('english', text)", persisted=True)),
        # `embedding vector(768)` is added below: null until the embedder has answered for this text. The model that
        # made it is kept so a change of model drops the vectors that are not comparable.
        sa.Column("embedding_model", sa.Text(), nullable=True),
        sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("source_type IN ('issue', 'comment', 'doc', 'decision')", name="chunks_source_type_known"),
        sa.CheckConstraint("offset_start >= 0 AND offset_end > offset_start", name="chunks_offsets_range"),
        sa.CheckConstraint(
            "(source_type = 'decision' AND repository_id IS NOT NULL AND path IS NOT NULL AND source_id IS NULL"
            " AND project_id IS NULL AND record_type IS NULL AND record_id IS NULL)"
            " OR (source_type <> 'decision' AND source_id IS NOT NULL AND project_id IS NOT NULL"
            " AND record_type IS NOT NULL AND record_id IS NOT NULL AND repository_id IS NULL AND path IS NULL)",
            name="chunks_source_shape",
        ),
    )
    op.execute("ALTER TABLE chunks ADD COLUMN embedding vector(768)")
    op.create_check_constraint(
        "chunks_embedding_model_kept", "chunks", "(embedding IS NULL) = (embedding_model IS NULL)"
    )
    op.create_index("chunks_record_idx", "chunks", ["record_type", "record_id"])
    op.create_index("chunks_repository_idx", "chunks", ["repository_id"])
    op.create_index("chunks_content_hash_idx", "chunks", ["content_hash"])
    op.create_index("chunks_tsv_idx", "chunks", ["tsv"], postgresql_using="gin")
    op.execute("CREATE INDEX chunks_embedding_idx ON chunks USING hnsw (embedding vector_cosine_ops)")


def downgrade() -> None:
    op.drop_table("chunks")
