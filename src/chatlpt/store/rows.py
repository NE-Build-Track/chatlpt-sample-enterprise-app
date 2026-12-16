"""Row ↔ contract conversion. Decimals are text in SQLite; datetimes come back naive and are made UTC."""

import json
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any
from uuid import UUID

from chatlpt.contracts import (
    Conversation,
    GeneratedImage,
    Message,
    ModelInfo,
    Money,
    TokenUsage,
    ToolCall,
    UsageRecord,
    User,
    VoiceCall,
)
from chatlpt.utils import utc


def _dec(value: Any) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def uuid_or_none(value: Any) -> UUID | None:
    return None if value is None else UUID(str(value))


def _text_id(value: UUID | None) -> str | None:
    return None if value is None else str(value)


def money_or_none(value: Any) -> Money | None:
    amount = _dec(value)
    return None if amount is None else Money(amount=amount, currency="USD")


def user_from(row: Mapping[Any, Any]) -> User:
    return User(
        id=UUID(row["id"]),
        email=row["email"],
        display_name=row["display_name"],
        is_admin=bool(row["is_admin"]),
        disabled=bool(row["disabled"]),
        created_at=utc(row["created_at"]),
        email_verified=bool(row["email_verified"]),
        company_email=row["company_email"],
    )


def conversation_from(row: Mapping[Any, Any]) -> Conversation:
    return Conversation(
        id=UUID(row["id"]),
        user_id=UUID(row["user_id"]),
        title=row["title"],
        thinking=row["thinking"] or "medium",
        created_at=utc(row["created_at"]),
        updated_at=utc(row["updated_at"]),
    )


def usage_from(row: Mapping[Any, Any]) -> TokenUsage | None:
    if row["prompt_tokens"] is None or row["completion_tokens"] is None:
        return None
    return TokenUsage(
        prompt_tokens=row["prompt_tokens"],
        completion_tokens=row["completion_tokens"],
        reasoning_tokens=row["reasoning_tokens"] or 0,
        cached_prompt_tokens=row["cached_prompt_tokens"] or 0,
    )


def message_from(row: Mapping[Any, Any], images: Sequence[GeneratedImage] = ()) -> Message:
    return Message(
        id=UUID(row["id"]),
        conversation_id=UUID(row["conversation_id"]),
        role=row["role"],
        kind=row["kind"] or "text",
        content=row["content"],
        reasoning=row["reasoning"],
        tool_calls=tool_calls_from(row["tool_calls"]),
        images=tuple(images),
        state=row["state"],
        job_id=None if row["job_id"] is None else UUID(row["job_id"]),
        orchestrator_url=row["orchestrator_url"],
        usage=usage_from(row),
        retail=money_or_none(row["retail_usd"]),
        finish_reason=row["finish_reason"],
        continues_message_id=None
        if row["continues_message_id"] is None
        else UUID(row["continues_message_id"]),
        dropped_turns=row["dropped_turns"],
        error=row["error"],
        voice_call_id=None if row["voice_call_id"] is None else UUID(row["voice_call_id"]),
        failure_category=row["failure_category"],
        failure_recovery=row["failure_recovery"],
        created_at=utc(row["created_at"]),
    )


def message_values(message: Message) -> dict[str, Any]:
    usage = message.usage
    return {
        "id": str(message.id),
        "conversation_id": str(message.conversation_id),
        "role": message.role,
        "kind": message.kind,
        "content": message.content,
        "reasoning": message.reasoning,
        "tool_calls": json.dumps([c.model_dump() for c in message.tool_calls])
        if message.tool_calls
        else None,
        "state": message.state,
        "job_id": None if message.job_id is None else str(message.job_id),
        "orchestrator_url": message.orchestrator_url,
        "prompt_tokens": None if usage is None else usage.prompt_tokens,
        "completion_tokens": None if usage is None else usage.completion_tokens,
        "reasoning_tokens": None if usage is None else usage.reasoning_tokens,
        "cached_prompt_tokens": None if usage is None else usage.cached_prompt_tokens,
        "retail_usd": None if message.retail is None else str(message.retail.amount),
        "finish_reason": message.finish_reason,
        "continues_message_id": None
        if message.continues_message_id is None
        else str(message.continues_message_id),
        "dropped_turns": message.dropped_turns,
        "error": message.error,
        "voice_call_id": None if message.voice_call_id is None else str(message.voice_call_id),
        "failure_category": message.failure_category,
        "failure_recovery": message.failure_recovery,
        "created_at": message.created_at,
    }


def tool_calls_from(raw: Any) -> tuple[ToolCall, ...]:
    if not raw:
        return ()
    try:
        items = json.loads(raw)
    except ValueError:
        return ()
    return tuple(ToolCall.model_validate(item) for item in items if isinstance(item, dict))


def image_from(row: Mapping[Any, Any]) -> GeneratedImage:
    return GeneratedImage(
        id=UUID(row["id"]),
        message_id=UUID(row["message_id"]),
        conversation_id=UUID(row["conversation_id"]),
        prompt=row["prompt"],
        image_size=row["image_size"],
        width=row["width"],
        height=row["height"],
        seed=row["seed"],
        content_type=row["content_type"],
        size_bytes=row["size_bytes"],
        job_id=uuid_or_none(row["job_id"]),
        orchestrator_url=row["orchestrator_url"],
        retail=money_or_none(row["retail_usd"]),
        expired=row["expired_at"] is not None,
        created_at=utc(row["created_at"]),
    )


def image_values(image: GeneratedImage, path: str, user_id: UUID) -> dict[str, Any]:
    return {
        "id": str(image.id),
        "message_id": str(image.message_id),
        "conversation_id": str(image.conversation_id),
        "user_id": str(user_id),
        "prompt": image.prompt,
        "image_size": image.image_size,
        "width": image.width,
        "height": image.height,
        "seed": image.seed,
        "content_type": image.content_type,
        "size_bytes": image.size_bytes,
        "path": path,
        "job_id": _text_id(image.job_id),
        "orchestrator_url": image.orchestrator_url,
        "retail_usd": None if image.retail is None else str(image.retail.amount),
        "expired_at": None,
        "created_at": image.created_at,
    }


def usage_record_from(row: Mapping[Any, Any]) -> UsageRecord:
    usage = usage_from(row)
    assert usage is not None  # the ledger columns are NOT NULL
    return UsageRecord(
        message_id=UUID(row["message_id"]),
        kind=row["kind"] or "chat",
        user_id=UUID(row["user_id"]),
        conversation_id=uuid_or_none(row["conversation_id"]),
        job_id=None if row["job_id"] is None else UUID(row["job_id"]),
        usage=usage,
        retail=Money(amount=Decimal(row["retail_usd"]), currency="USD"),
        created_at=utc(row["created_at"]),
    )


def usage_record_values(record: UsageRecord) -> dict[str, Any]:
    return {
        "message_id": str(record.message_id),
        "kind": record.kind,
        "user_id": str(record.user_id),
        "conversation_id": _text_id(record.conversation_id),
        "job_id": None if record.job_id is None else str(record.job_id),
        "prompt_tokens": record.usage.prompt_tokens,
        "completion_tokens": record.usage.completion_tokens,
        "reasoning_tokens": record.usage.reasoning_tokens,
        "cached_prompt_tokens": record.usage.cached_prompt_tokens,
        "retail_usd": str(record.retail.amount),
        "created_at": record.created_at,
    }


def model_info_from(row: Mapping[Any, Any]) -> ModelInfo:
    return ModelInfo(
        app=row["app"],
        model_id=row["model_id"],
        max_model_len=row["max_model_len"],
        observed_at=utc(row["observed_at"]),
    )


def voice_call_from(row: Mapping[Any, Any]) -> VoiceCall:
    return VoiceCall(
        id=UUID(row["id"]),
        user_id=UUID(row["user_id"]),
        conversation_id=UUID(row["conversation_id"]),
        state=row["state"],
        ending=row["ending"],
        session_id=None if row["session_id"] is None else UUID(row["session_id"]),
        max_duration_s=row["max_duration_s"],
        voice=row["voice"],
        first_audio_ms=row["first_audio_ms"],
        retail=money_or_none(row["retail_usd"]),
        created_at=utc(row["created_at"]),
        live_at=None if row["live_at"] is None else utc(row["live_at"]),
        ended_at=None if row["ended_at"] is None else utc(row["ended_at"]),
    )


def voice_call_values(call: VoiceCall) -> dict[str, Any]:
    return {
        "id": str(call.id),
        "user_id": str(call.user_id),
        "conversation_id": str(call.conversation_id),
        "state": call.state,
        "ending": call.ending,
        "session_id": None if call.session_id is None else str(call.session_id),
        "max_duration_s": call.max_duration_s,
        "voice": call.voice,
        "first_audio_ms": call.first_audio_ms,
        "retail_usd": None if call.retail is None else str(call.retail.amount),
        "created_at": call.created_at,
        "live_at": call.live_at,
        "ended_at": call.ended_at,
    }
