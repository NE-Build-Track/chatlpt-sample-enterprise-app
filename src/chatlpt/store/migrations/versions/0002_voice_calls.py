"""Voice calls (plan 09, D32): one row per call, and the spoken messages that name it.

``voice_calls`` keeps who owns a call, its state, its limits, the engine session it paid with and how it
ended, before the call is acknowledged. ``messages.voice_call_id`` marks a message as spoken in that call
(its transcript). Existing rows are untouched.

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
        "voice_calls",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", sa.String(36), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("ending", sa.String(32), nullable=True),
        sa.Column("session_id", sa.String(36), nullable=True),
        sa.Column("max_duration_s", sa.Integer, nullable=False),
        sa.Column("voice", sa.String(64), nullable=False),
        sa.Column("first_audio_ms", sa.Integer, nullable=True),
        sa.Column("retail_usd", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("live_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_voice_calls_user", "voice_calls", ["user_id", "created_at"])
    op.create_index("ix_voice_calls_state", "voice_calls", ["state"])
    with op.batch_alter_table("messages") as batch:
        batch.add_column(sa.Column("voice_call_id", sa.String(36), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("messages") as batch:
        batch.drop_column("voice_call_id")
    op.drop_index("ix_voice_calls_state", "voice_calls")
    op.drop_index("ix_voice_calls_user", "voice_calls")
    op.drop_table("voice_calls")
