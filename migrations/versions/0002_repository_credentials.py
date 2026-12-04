"""Repository credentials, encrypted at rest (decision D-004).

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "repository_credentials",
        # The Gaia Repository id; also the AES-GCM associated data, so a ciphertext only opens for its repository.
        sa.Column("repository_id", sa.Text(), primary_key=True),
        sa.Column("key_id", sa.Text(), nullable=False),
        sa.Column("nonce", sa.LargeBinary(), nullable=False),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("rotated_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("repository_id <> ''", name="repository_credentials_repository_id_not_empty"),
    )


def downgrade() -> None:
    op.drop_table("repository_credentials")
