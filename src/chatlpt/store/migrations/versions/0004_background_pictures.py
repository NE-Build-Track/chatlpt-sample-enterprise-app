"""Background pictures and the jobs page (plan 12, D44).

``background_pictures`` keeps a picture drawn by an async job, from before the engine is asked. A ledger row
may now have no conversation, as such a picture has none. A failed reply keeps what the engine said it was
about and what is safe next.

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "background_pictures",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("prompt", sa.Text, nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("asks", sa.Integer, nullable=False),
        sa.Column("asked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("job_id", sa.String(36), nullable=True),
        sa.Column("price_usd", sa.String(64), nullable=False),
        sa.Column("retail_usd", sa.String(64), nullable=True),
        sa.Column("failure_category", sa.String(32), nullable=True),
        sa.Column("failure_recovery", sa.String(32), nullable=True),
        sa.Column("failure_message", sa.Text, nullable=True),
        sa.Column("path", sa.String(255), nullable=True),
        sa.Column("content_type", sa.String(64), nullable=True),
        sa.Column("width", sa.Integer, nullable=True),
        sa.Column("height", sa.Integer, nullable=True),
        sa.Column("expired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_background_pictures_user", "background_pictures", ["user_id", "created_at"])
    op.create_index("ix_background_pictures_ended", "background_pictures", ["ended_at"])
    with op.batch_alter_table("usage_records") as batch:
        batch.alter_column("conversation_id", existing_type=sa.String(36), nullable=True)
    # in place, never as a batch: a batch may drop and remake the table, and ``images`` rows go with a message
    op.add_column("messages", sa.Column("failure_category", sa.String(32), nullable=True))
    op.add_column("messages", sa.Column("failure_recovery", sa.String(32), nullable=True))


def downgrade() -> None:
    op.drop_column("messages", "failure_recovery")
    op.drop_column("messages", "failure_category")
    op.execute("UPDATE usage_records SET conversation_id = message_id WHERE conversation_id IS NULL")
    with op.batch_alter_table("usage_records") as batch:
        batch.alter_column("conversation_id", existing_type=sa.String(36), nullable=False)
    op.drop_index("ix_background_pictures_ended", "background_pictures")
    op.drop_index("ix_background_pictures_user", "background_pictures")
    op.drop_table("background_pictures")
