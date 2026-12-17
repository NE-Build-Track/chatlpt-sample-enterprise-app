"""What a runner's discovery ``metadata`` says about its model: one reader for the two formats ChatLPT takes.

A record with ``inference_contract`` 1 has ``model_name`` and ``limits.context_tokens``; a BlueClaw chat
runner writes ``model_id`` and ``max_context``. Nothing is read from a record in any other format (D45).
Metadata is the runner's own claim, so a field that is missing or not of its type reads as None.
"""

import json
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RunnerMetadata:
    model_name: str | None = None
    context_tokens: int | None = None


def read_metadata(metadata: str | None) -> RunnerMetadata:
    try:
        data = json.loads(metadata or "")
    except ValueError:
        return RunnerMetadata()
    if not isinstance(data, dict):
        return RunnerMetadata()
    if data.get("inference_contract") == 1:
        limits = data.get("limits")
        tokens = limits.get("context_tokens") if isinstance(limits, dict) else None
        return RunnerMetadata(_text(data.get("model_name")), _count(tokens))
    return RunnerMetadata(_text(data.get("model_id")), _count(data.get("max_context")))


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None
