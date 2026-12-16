"""Billing contracts: tokens, prices and the two books (docs/product-specs/chatlpt.md#usage-and-cost).

Retail is ChatLPT's own prices: tokens times list price, and a price per picture.
Wholesale is the engine's network cost. Neither is derived from the other.
A wholesale cost that has not arrived is ``pending``, never zero.
"""

from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import Field

from chatlpt.contracts.common import Contract, Currency, Money


class TokenUsage(Contract):
    """Token counts as the runner reported them in its final chunk (D19)."""

    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    reasoning_tokens: int = Field(default=0, ge=0)  # included in completion_tokens when reported
    cached_prompt_tokens: int = Field(default=0, ge=0)  # included in prompt_tokens when reported

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class PriceTable(Contract):
    """List prices per million tokens for one model, with provenance (D4)."""

    model: str
    vendor: str
    region: str
    currency: Currency
    input_per_m: Decimal
    output_per_m: Decimal
    cached_input_per_m: Decimal | None = None
    thinking_output_per_m: Decimal | None = None
    source_url: str
    observed_at: datetime


# "unknown": the engine has no record of the job (its database was reset). Shown as unknown, never $0.
WholesaleStatus = Literal["none", "pending", "delivered", "failed_after_payment", "uncertain", "unknown"]


class WholesaleCost(Contract):
    """The network cost of one job, read from the engine when it is needed, never stored (D29).

    ``none`` means no attempt was paid: a settled $0. ``pending`` means the engine has not seen the
    usage yet. The amount is present for ``none`` (zero), ``delivered``, ``failed_after_payment`` and
    ``uncertain``. For ``delivered`` it is the delivered part only (builder-core ``billable``), and
    ``failed`` is what the attempts the reply failed over from cost (builder-core D52), if any.
    """

    status: WholesaleStatus
    amount: Money | None = None
    failed: Money | None = None
    updated_at: datetime | None = None

    @classmethod
    def pending(cls) -> "WholesaleCost":
        return cls(status="pending")


LedgerKind = Literal["chat", "image", "voice"]


ImageApi = Literal["fal", "openai"]  # the format a picture app speaks (D30)


class ImagePriceTable(Contract):
    """What a customer pays for one picture: a flat price, dated (D25, D41)."""

    app: str  # the runner app whose pictures are sold at this price: ``CHATLPT_IMAGE_APP``
    api: ImageApi  # and the format that app speaks: ``CHATLPT_IMAGE_API``
    model: str
    vendor: str
    region: str
    currency: Currency
    unit: Literal["picture"]  # one price per picture, whatever it cost the network to draw (D41)
    price_per_unit: Decimal
    source_url: str
    observed_at: datetime


class UsageRecord(Contract):
    """One paid job's entry in the retail book; the network book is the engine's, joined by ``job_id`` (D29).

    ``message_id`` is the record key: the assistant message for a chat job, the image id for an
    image job (``kind``), the call id for a voice call.
    """

    message_id: UUID
    kind: LedgerKind = "chat"
    user_id: UUID
    conversation_id: UUID | None  # None: a picture asked for outside a chat (D44)
    job_id: UUID | None
    usage: TokenUsage
    retail: Money
    created_at: datetime


class NetworkTotals(Contract):
    """The engine's network spend over a period (D29). Pending jobs are counted, never folded in."""

    delivered: Money
    failed: Money  # failed after payment plus uncertain: paid, and no usable result
    pending: int = 0


class UsageTotals(Contract):
    """What was used and charged, from the app's ledger: the retail book alone, which a user may see."""

    user_id: UUID | None
    start: datetime
    end: datetime
    replies: int
    prompt_tokens: int
    completion_tokens: int
    reasoning_tokens: int
    retail: Money
    images: int = 0
    voice_calls: int = 0


class BothBooks(UsageTotals):
    """The retail totals with the network's beside them, from the engine: for admins only (D29, D42). Pending
    jobs are counted, never folded into a total. ``wholesale`` is delivered spend; ``wholesale_failed`` is
    paid work that gave no usable result."""

    wholesale: Money
    wholesale_failed: Money
    wholesale_pending: int
