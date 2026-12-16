"""The network book, read from the engine when it is needed (D29), and who may see it (D42).

The embedded engine already keeps the Batteries usage rows and a cost per job, in its own database in
this container. ChatLPT does not copy them: a message's or an image's network cost is the engine's
``costs.for_job`` for its ``job_id``, and a user's network totals are the engine's cost summary. The
retail book stays in ChatLPT's ledger; the two join on the job id. A failed paid reply keeps its
``job_id`` on the message, so its cost shows too, and the engine's summary counts it.
"""

import logging
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from chatlpt.contracts import BothBooks, Money, NetworkTotals, UsageTotals, User, WholesaleCost
from chatlpt.errors import ChatUnavailable, NotFound
from chatlpt.protocols import ChatBackend, UsageLedger

_LOG = logging.getLogger(__name__)
_ZERO = Money(amount=Decimal(0), currency="USD")


class NetworkCostService:
    def __init__(self, ledger: UsageLedger, backend: ChatBackend | None) -> None:
        self._ledger = ledger
        self._backend = backend
        self._judged: set[UUID] = set()  # replies whose cost was held against their retail (D41)

    async def cost(self, user_id: UUID, job_id: UUID, *, paid: bool) -> WholesaleCost:
        """One job's network cost. ``unknown`` when the engine has no record of it, never $0."""
        if self._backend is None:
            return WholesaleCost(status="unknown")
        try:
            cost = await self._backend.wholesale(user_id, job_id)
        except (NotFound, ChatUnavailable) as exc:
            _LOG.warning(
                "network cost unknown",
                extra={"event": "billing.network_unknown", "job_id": str(job_id), "error": str(exc)},
            )
            return WholesaleCost(status="unknown")
        if cost.status == "none" and paid:
            _LOG.warning(
                "the engine reports no payment for a job the app believed paid",
                extra={"event": "billing.network_none_but_paid", "job_id": str(job_id)},
            )
        return cost

    async def warn_above_retail(self, since: datetime, until: datetime) -> None:
        """Say so for each reply charged in the period that the network charged more for (D41): keeping retail
        above wholesale is the operator's job, and this says when a reply broke it. Chat is sold per token, so
        it can only be judged once the engine has the cost. A job is judged once, when its cost is known; one
        still pending is looked at again. Pictures have one price, which discovery holds each runner's
        against; calls are not judged."""
        replies = [r for r in await self._ledger.records_between(since, until) if r.kind == "chat"]
        self._judged &= {r.job_id for r in replies if r.job_id is not None}
        for reply in replies:
            if reply.job_id is None or reply.job_id in self._judged:
                continue
            cost = await self.cost(reply.user_id, reply.job_id, paid=True)
            if cost.status in ("pending", "unknown"):
                continue
            self._judged.add(reply.job_id)
            if cost.amount is not None and cost.amount.amount > reply.retail.amount:
                _LOG.warning(
                    "a reply cost the network more than the customer was charged for it",
                    extra={
                        "event": "billing.reply_above_retail",
                        "job_id": str(reply.job_id),
                        "network_usd": str(cost.amount.amount),
                        "retail_usd": str(reply.retail.amount),
                    },
                )

    async def retail_totals(self, user_id: UUID, start: datetime, end: datetime) -> UsageTotals:
        """What the user was charged, and nothing of the network's: what a user may see (D42)."""
        return await self._ledger.totals(user_id, start, end)

    async def user_totals(self, user_id: UUID, start: datetime, end: datetime) -> BothBooks:
        retail = await self._ledger.totals(user_id, start, end)
        return _merge(retail, await self._network(user_id, start, end))

    async def totals_by_user(self, users: Sequence[User], start: datetime, end: datetime) -> list[BothBooks]:
        """One row per user, including users whose every reply failed (no retail, still network spend)."""
        retail = {t.user_id: t for t in await self._ledger.totals_by_user(start, end)}
        rows: list[BothBooks] = []
        for user in users:
            base = retail.get(user.id) or await self._ledger.totals(user.id, start, end)
            rows.append(_merge(base, await self._network(user.id, start, end)))
        return rows

    async def _network(self, user_id: UUID, start: datetime, end: datetime) -> NetworkTotals:
        if self._backend is None:
            return NetworkTotals(delivered=_ZERO, failed=_ZERO)
        try:
            return await self._backend.network_totals(user_id, start, end)
        except ChatUnavailable as exc:
            _LOG.warning(
                "network totals unavailable", extra={"event": "billing.network_unknown", "error": str(exc)}
            )
            return NetworkTotals(delivered=_ZERO, failed=_ZERO)


def _merge(retail: UsageTotals, network: NetworkTotals) -> BothBooks:
    return BothBooks(
        **dict(retail),
        wholesale=network.delivered,
        wholesale_failed=network.failed,
        wholesale_pending=network.pending,
    )
