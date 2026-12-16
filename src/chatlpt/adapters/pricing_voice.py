"""The voice price table (per minute of a call's live time), loaded from a dated JSON file (plan 09, D32)."""

import json
from pathlib import Path

from chatlpt.contracts import VoicePriceTable
from chatlpt.errors import InvalidRequest


class FileVoicePriceSource:
    def __init__(self, path: Path) -> None:
        if not path.exists():
            raise InvalidRequest(f"voice pricing file {path} not found (CHATLPT_VOICE_PRICING_FILE)")
        self._table = VoicePriceTable.model_validate(json.loads(path.read_text()))

    def table(self) -> VoicePriceTable:
        return self._table
