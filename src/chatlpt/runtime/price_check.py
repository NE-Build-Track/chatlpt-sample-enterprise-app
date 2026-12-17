"""The chat price file prices one model, and the chat app must be served by that model (D41).

A price file left at the old default while ``CHATLPT_CHAT_APP`` names another model would charge one model's
price for another's replies. The two can be compared only once discovery has named the model. That is usually
at the start, which a mismatch refuses. When discovery answers later, a mismatch turns chat off until it is
put right. A runner that names no model gives nothing to compare.
"""

import logging

from chatlpt.config import Settings
from chatlpt.contracts import UNKNOWN_MODEL, PriceTable
from chatlpt.protocols import ModelMetadataSource

_LOG = logging.getLogger(__name__)
REFUSAL = "the chat model and its price do not match; an admin needs to check the settings"


class ChatPriceCheck:
    def __init__(self, settings: Settings, priced: PriceTable, source: ModelMetadataSource | None) -> None:
        self._settings = settings
        self._priced = priced.model
        self._source = source  # None: no engine, so nothing is sold
        self._passed = False
        self._said = False

    def fault(self) -> str | None:
        """What is wrong, for the operator. None when they agree, and while there is nothing to compare.
        Once they agreed it is not asked again: what a runner charges later is the warnings' to tell."""
        if self._passed or self._source is None:
            return None
        served = self._source.model_from_discovery(self._settings.chat_app)
        if served is None or served.model_id == UNKNOWN_MODEL:
            return None
        if served.model_id.lower() == self._priced.lower():
            self._passed = True
            return None
        return (
            f"the chat price file {self._settings.pricing_file} prices {self._priced}, but the chat app "
            f"{self._settings.chat_app} is served by {served.model_id}: set CHATLPT_PRICING_FILE for the "
            "model the runner advertises, or CHATLPT_CHAT_APP for the priced one"
        )

    def refusal(self) -> str | None:
        """Why no reply may be sold now, in a user's words; the settings to mend go to the log, once."""
        fault = self.fault()
        if fault is None:
            return None
        if not self._said:
            self._said = True
            _LOG.error("chat is off: %s", fault, extra={"event": "billing.price_model_mismatch"})
        return REFUSAL
