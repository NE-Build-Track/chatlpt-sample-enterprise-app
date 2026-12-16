"""The app database schema. Decimals are stored as text so they stay exact in SQLite.

A schema change needs a migration in ``migrations/versions`` and ``chatlpt gen-docs``
(tests/store/test_durability.py catches drift).
"""

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, MetaData, String, Table, Text

VERSION_TABLE = "chatlpt_alembic_version"
ID = 36
DEC = 64  # a Decimal as text

metadata = MetaData()

users = Table(
    "users",
    metadata,
    Column("id", String(ID), primary_key=True),
    Column("email", String(320), nullable=False, unique=True),
    Column("display_name", String(120), nullable=False, server_default=""),
    Column("password_hash", String(255), nullable=True),
    Column("is_admin", Boolean, nullable=False, server_default="0"),
    Column("disabled", Boolean, nullable=False, server_default="0"),
    Column("email_verified", Boolean, nullable=False, server_default="0"),  # a provider confirmed it (D26)
    Column("created_at", DateTime(timezone=True), nullable=False),
)

identities = Table(
    "identities",
    metadata,
    Column("provider", String(16), primary_key=True),
    Column("subject", String(255), primary_key=True),
    Column("user_id", String(ID), ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("email", String(320), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Index("ix_identities_user", "user_id"),
)

# A company account at the issuer of MCP's tokens (D39): one account to one user, at each issuer.
issuer_links = Table(
    "issuer_links",
    metadata,
    Column("issuer", String(255), primary_key=True),
    Column("subject", String(200), primary_key=True),
    Column("user_id", String(ID), ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("email", String(320), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Index("ix_issuer_links_user", "issuer", "user_id", unique=True),
)

conversations = Table(
    "conversations",
    metadata,
    Column("id", String(ID), primary_key=True),
    Column("user_id", String(ID), ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("title", String(200), nullable=False),
    Column("thinking", String(8), nullable=False, server_default="medium"),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Index("ix_conversations_user_updated", "user_id", "updated_at"),
)

messages = Table(
    "messages",
    metadata,
    Column("id", String(ID), primary_key=True),
    Column("conversation_id", String(ID), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
    Column("role", String(16), nullable=False),
    Column("kind", String(16), nullable=False, server_default="text"),
    Column("content", Text, nullable=False),
    Column("reasoning", Text, nullable=True),
    Column("tool_calls", Text, nullable=True),  # JSON list of {id, name, arguments}
    Column("state", String(16), nullable=False),
    Column("job_id", String(ID), nullable=True),
    Column("orchestrator_url", String(255), nullable=True),
    Column("prompt_tokens", Integer, nullable=True),
    Column("completion_tokens", Integer, nullable=True),
    Column("reasoning_tokens", Integer, nullable=True),
    Column("cached_prompt_tokens", Integer, nullable=True),
    Column("retail_usd", String(DEC), nullable=True),
    Column("finish_reason", String(32), nullable=True),
    Column("continues_message_id", String(ID), nullable=True),
    Column("dropped_turns", Integer, nullable=True),
    Column("error", Text, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("voice_call_id", String(ID), nullable=True),
    Column("failure_category", String(32), nullable=True),
    Column("failure_recovery", String(32), nullable=True),
    Index("ix_messages_conversation_created", "conversation_id", "created_at"),
)

# The retail ledger outlives conversations (deleting a chat keeps its usage), so no foreign keys here.
# Network cost is not stored: it is read from the engine by job_id (D29).
usage_records = Table(
    "usage_records",
    metadata,
    Column("message_id", String(ID), primary_key=True),  # the record key: message id or image id
    Column("kind", String(8), nullable=False, server_default="chat"),
    Column("user_id", String(ID), nullable=False),
    Column("conversation_id", String(ID), nullable=True),  # a picture may be asked for outside a chat (D44)
    Column("job_id", String(ID), nullable=True),
    Column("prompt_tokens", Integer, nullable=False),
    Column("completion_tokens", Integer, nullable=False),
    Column("reasoning_tokens", Integer, nullable=False, server_default="0"),
    Column("cached_prompt_tokens", Integer, nullable=False, server_default="0"),
    Column("retail_usd", String(DEC), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Index("ix_usage_user_created", "user_id", "created_at"),
    Index("ix_usage_conversation", "conversation_id"),
)

images = Table(
    "images",
    metadata,
    Column("id", String(ID), primary_key=True),
    Column("message_id", String(ID), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False),
    Column("conversation_id", String(ID), nullable=False),
    Column("user_id", String(ID), nullable=False),
    Column("prompt", Text, nullable=False),
    Column("image_size", String(32), nullable=False),
    Column("width", Integer, nullable=False),
    Column("height", Integer, nullable=False),
    Column("seed", Integer, nullable=True),
    Column("content_type", String(64), nullable=False),
    Column("size_bytes", Integer, nullable=False),
    Column("path", String(255), nullable=False),
    Column("job_id", String(ID), nullable=True),
    Column("orchestrator_url", String(255), nullable=True),
    Column("retail_usd", String(DEC), nullable=True),
    Column("expired_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Index("ix_images_message", "message_id"),
    Index("ix_images_created", "created_at"),
)

voice_calls = Table(
    "voice_calls",
    metadata,
    Column("id", String(ID), primary_key=True),
    Column("user_id", String(ID), ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("conversation_id", String(ID), nullable=False),
    Column("state", String(16), nullable=False),
    Column("ending", String(32), nullable=True),
    Column("session_id", String(ID), nullable=True),
    Column("max_duration_s", Integer, nullable=False),
    Column("voice", String(64), nullable=False),
    Column("first_audio_ms", Integer, nullable=True),
    Column("retail_usd", String(DEC), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("live_at", DateTime(timezone=True), nullable=True),
    Column("ended_at", DateTime(timezone=True), nullable=True),
    Index("ix_voice_calls_user", "user_id", "created_at"),
    Index("ix_voice_calls_state", "state"),
)

# Pictures drawn by async jobs (D44). ``ended_at`` is set once, in the transaction that writes the ledger row.
background_pictures = Table(
    "background_pictures",
    metadata,
    Column("id", String(ID), primary_key=True),
    Column("user_id", String(ID), ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("prompt", Text, nullable=False),
    Column("state", String(16), nullable=False),
    Column("asks", Integer, nullable=False),
    Column("asked_at", DateTime(timezone=True), nullable=False),
    Column("job_id", String(ID), nullable=True),
    Column("price_usd", String(DEC), nullable=False),
    Column("retail_usd", String(DEC), nullable=True),
    Column("failure_category", String(32), nullable=True),
    Column("failure_recovery", String(32), nullable=True),
    Column("failure_message", Text, nullable=True),
    Column("path", String(255), nullable=True),
    Column("content_type", String(64), nullable=True),
    Column("width", Integer, nullable=True),
    Column("height", Integer, nullable=True),
    Column("expired_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("started_at", DateTime(timezone=True), nullable=True),
    Column("ended_at", DateTime(timezone=True), nullable=True),
    Index("ix_background_pictures_user", "user_id", "created_at"),
    Index("ix_background_pictures_ended", "ended_at"),
)

model_info = Table(
    "model_info",
    metadata,
    Column("app", String(200), primary_key=True),
    Column("model_id", String(200), nullable=False),
    Column("max_model_len", Integer, nullable=False),
    Column("observed_at", DateTime(timezone=True), nullable=False),
)
