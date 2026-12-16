"""Company accounts linked for MCP (plan 11, D39): which ChatLPT user an access token's subject is.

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
        "issuer_links",
        sa.Column("issuer", sa.String(255), primary_key=True),
        sa.Column("subject", sa.String(200), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("email", sa.String(320), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_issuer_links_user", "issuer_links", ["issuer", "user_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_issuer_links_user", "issuer_links")
    op.drop_table("issuer_links")
