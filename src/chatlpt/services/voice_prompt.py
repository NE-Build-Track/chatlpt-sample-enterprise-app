"""What a voice call starts with: the spoken prompt, the conversation so far, and the tools (plan 09, D32).

The runner's session is set up once, by ``POST /session``, so the text conversation it continues is
seeded there, in its instructions, and bounded: the voice model is small and every token is spoken time.
"""

from collections.abc import Sequence
from typing import Any

from chatlpt.contracts import Message, ToolSpec, VoiceSetup
from chatlpt.services.history import turns_from

VOICE_PROMPT = (
    "You are ChatLPT, a helpful assistant running on the Livepeer network, speaking with the user by voice. "
    "Answer in short, natural spoken sentences. Do not use Markdown, lists, code or emoji: everything you "
    "write is read aloud."
)
SEED_CHAR_BUDGET = 4000  # the most recent turns that fit, newest kept
SEED_TURN_CHARS = 600  # one long turn is cut, so one answer cannot take the whole budget
# The image runner refused a short prompt ("a red fox sitting in the snow") and drew a longer one
# (live run, 2026-12-08); the voice model writes short prompts unless told otherwise.
TOOL_NOTE = (
    "When the user asks you to draw or make a picture, call generate_image with a detailed prompt of at "
    "least fifteen words: the subject, the setting, the style and the light. The picture appears on the "
    "user's screen; say in a sentence what you drew. If it fails, try once more with a longer prompt."
)


def seeded_instructions(messages: Sequence[Message], *, tools: bool) -> str:
    """The voice prompt, then as much of the conversation so far as fits the budget, newest kept."""
    lines: list[str] = []
    used = 0
    for turn in reversed(turns_from(messages)):
        text = " ".join(turn.content.split())
        if len(text) > SEED_TURN_CHARS:
            text = text[: SEED_TURN_CHARS - 1].rstrip() + "…"
        line = f"{'User' if turn.role == 'user' else 'Assistant'}: {text}"
        if used + len(line) > SEED_CHAR_BUDGET:
            break
        lines.append(line)
        used += len(line) + 1
    parts = [VOICE_PROMPT]
    if tools:
        parts.append(TOOL_NOTE)
    if lines:
        parts.append("The conversation so far, in text:\n" + "\n".join(reversed(lines)))
    return "\n\n".join(parts)


def realtime_tool(spec: ToolSpec) -> dict[str, Any]:
    """A tool in the OpenAI Realtime session shape (flat, unlike Chat Completions' nested function)."""
    return {
        "type": "function",
        "name": spec.name,
        "description": spec.description,
        "parameters": spec.parameters,
    }


def voice_setup(
    messages: Sequence[Message], *, voice: str, max_duration_s: int, tools: Sequence[ToolSpec]
) -> VoiceSetup:
    return VoiceSetup(
        instructions=seeded_instructions(messages, tools=bool(tools)),
        voice=voice,
        tools=tuple(realtime_tool(t) for t in tools),
        max_duration_s=max_duration_s,
    )
