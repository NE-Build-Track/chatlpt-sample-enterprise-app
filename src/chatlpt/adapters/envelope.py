"""What a runner's discovery ``metadata`` says about its model: one reader for the formats in use.

The live runner standard's envelope (``runner_contract`` 1) has ``model.name``, ``limits.context_tokens`` and
``reasoning.default``: whether the model reasons when a request doesn't say (``on`` or ``off``). Its earlier
form (``inference_contract`` 1) has ``model_name`` beside the same limits, and a BlueClaw chat runner writes
``model_id`` and ``max_context`` instead. Metadata is the runner's own claim, so a field that is missing or
not of its type reads as None.
"""

import json
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RunnerEnvelope:
    model_name: str | None = None
    context_tokens: int | None = None
    reasoning_default: str | None = None


def read_envelope(metadata: str | None) -> RunnerEnvelope:
    try:
        data = json.loads(metadata or "")
    except ValueError:
        return RunnerEnvelope()
    if not isinstance(data, dict):
        return RunnerEnvelope()
    return RunnerEnvelope(
        model_name=_text(_table(data, "model").get("name"))
        or _text(data.get("model_name"))
        or _text(data.get("model_id")),
        context_tokens=_count(_table(data, "limits").get("context_tokens"))
        or _count(data.get("max_context")),
        reasoning_default=_text(_table(data, "reasoning").get("default")),
    )


def _table(data: dict[str, Any], key: str) -> dict[str, Any]:
    value = data.get(key)
    return value if isinstance(value, dict) else {}


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None
