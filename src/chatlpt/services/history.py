"""History as the model sees it (D24, D25), and the tool the assistant may call."""

from collections.abc import Sequence
from uuid import UUID

from chatlpt.contracts import ChatTurn, Message, ToolSpec
from chatlpt.services.images import SIZES

GENERATE_IMAGE = ToolSpec(
    name="generate_image",
    description=(
        "Generate an image from a text prompt. Call this whenever the user asks you to draw, paint, render, "
        "illustrate, sketch or create a picture or photo. Write a vivid, specific prompt."
    ),
    parameters={
        "type": "object",
        "properties": {
            "prompt": {"type": "string", "description": "A detailed description of the image to generate"},
            "image_size": {"type": "string", "enum": sorted(SIZES), "description": "Aspect ratio and size"},
        },
        "required": ["prompt"],
    },
)


def turns_from(messages: Sequence[Message]) -> list[ChatTurn]:
    """History as the model should see it: continuation segments fold into the message they extend."""
    turns: list[ChatTurn] = []
    for message in messages:
        if message.role in ("system", "tool") or lost_segment(message):
            continue
        content = message.content
        if message.kind == "tool_call":
            prompts = [i.prompt for i in message.images] or [
                str(c.arguments.get("prompt", "")) for c in message.tool_calls
            ]
            content = "\n".join(f"[Generated an image from the prompt: {p}]" for p in prompts if p)
        if not content:
            continue
        if message.role == "assistant" and turns and turns[-1].role == "assistant":
            glue = "" if message.continues_message_id is not None else "\n"
            turns[-1] = ChatTurn(role="assistant", content=turns[-1].content + glue + content)
            continue
        turns.append(ChatTurn(role=message.role, content=content))
    return turns


def lost_segment(message: Message) -> bool:
    """A continuation that failed. The one asked for after it starts from the same place, so the model is not
    shown its piece, and it does not end the chain."""
    return message.continues_message_id is not None and message.state in ("failed", "uncertain")


def chain_of(messages: Sequence[Message], message_id: UUID) -> list[Message]:
    """The reply a segment belongs to and every continuation of it, in order. A continuation names the reply;
    one kept before 16 December 2026 may name the segment before it."""
    first: dict[UUID, UUID] = {}
    for message in messages:
        parent = message.continues_message_id
        first[message.id] = message.id if parent is None else first.get(parent, parent)
    wanted = first.get(message_id)
    return [m for m in messages if first[m.id] == wanted and not lost_segment(m)]
