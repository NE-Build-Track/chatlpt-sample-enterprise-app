"""Who a ChatLPT user is at the embedded engine, and the allocation that pays for them (D31).

builder-core ``releases/m4`` pays each actor from its own allocation (builder-core D82: ``per_actor`` is
the only mode, and there is no shared key). A ChatLPT user is one actor of ChatLPT's tenant, whose id is
its grant's id (builder-core D83). Before a user's first paid call, ChatLPT allots that user an
allocation of ``CHATLPT_USER_ALLOTMENT_USD`` from the grant, as the tenant's admin, in process. The
signer then enforces each user's own spend: a user whose allocation is spent fails ``allowance_exhausted``
until an admin tops it up.

Allotment is repeat-safe: one operation reference per user and amount, so a second call (after a restart, or
a race between two tabs) is answered from the engine's operation ledger and moves no money twice. After
``CHATLPT_USER_ALLOTMENT_USD`` changes, the reference is a new one. A user the engine has on record is
``AlreadyAllotted`` and keeps the allocation they were given; one whose first allotment never reached the
clearinghouse is allotted the new amount. One case is refused (409): the clearinghouse made the first
allotment and its answer was lost. Only the same amount gets that answer again (``MEND``).
"""

import asyncio
import logging
from decimal import Decimal
from uuid import UUID

from livepeer_builder import (
    ActorContext,
    AllotRequest,
    AlreadyAllotted,
    EngineError,
    Money,
    OperationInProgress,
    ProviderError,
    ProviderUnavailable,
)
from livepeer_builder.api import PaymentsAdminApi

from chatlpt.contracts import JobFailure
from chatlpt.errors import ChatUnavailable

_LOG = logging.getLogger(__name__)
PERMISSIONS = frozenset({"discover", "jobs.run", "jobs.read", "costs.read"})
ALLOTTER_ID = "chatlpt-allotter"  # the in-process tenant admin that divides the grant; never a user
# For the operator, in the log beside the clearinghouse's own reason: what a 409 can mean and what to do.
MEND = (
    "If the reason is an idempotency key used before, CHATLPT_USER_ALLOTMENT_USD was changed while this "
    "user's first allotment was unfinished: set it back, restart, have the user ask again, then change it. "
    "If it is the grant's balance, fund it. If the user already has an allocation, another engine made it."
)


def actor_for(user_id: UUID, tenant_id: str) -> ActorContext:
    """A user's engine identity. Reads need nothing more; a paid call goes through ``EngineActors.payer``."""
    return ActorContext(actor_id=str(user_id), tenant_id=tenant_id, permissions=PERMISSIONS)


def allotment_ref(user_id: UUID, amount_usd: Decimal) -> str:
    return f"chatlpt-allot-{user_id}-{amount_usd}"


class EngineActors:
    def __init__(self, payments: PaymentsAdminApi, *, tenant_id: str, allotment_usd: Decimal) -> None:
        self._payments = payments
        self.tenant_id = tenant_id
        self._amount = Money(amount=allotment_usd, currency="USD")
        self._admin = ActorContext(
            actor_id=ALLOTTER_ID,
            tenant_id=tenant_id,
            credential_kind="tenant_admin",
            permissions=frozenset({"admin.allocations", "admin.read"}),
        )
        self._allotted: set[UUID] = set()
        self._locks: dict[UUID, asyncio.Lock] = {}

    def reader(self, user_id: UUID) -> ActorContext:
        return actor_for(user_id, self.tenant_id)

    async def payer(self, user_id: UUID) -> ActorContext:
        """The user's actor, allotted before its first paid call. Raises ``ChatUnavailable`` when the
        allotment cannot be made: the paid call would fail ``not_provisioned`` anyway."""
        if user_id not in self._allotted:
            lock = self._locks.setdefault(user_id, asyncio.Lock())
            async with lock:
                if user_id not in self._allotted:
                    await self._allot(user_id)
                    self._allotted.add(user_id)
            self._locks.pop(user_id, None)
        return self.reader(user_id)

    async def _allot(self, user_id: UUID) -> None:
        request = AllotRequest(
            tenant_id=self.tenant_id,
            actor_id=str(user_id),
            amount=self._amount,
            label=f"chatlpt/{user_id}",
            operation_ref=allotment_ref(user_id, self._amount.amount),
        )
        try:
            await self._payments.allot(self._admin, request)
        except AlreadyAllotted:
            return  # allotted before, as another amount or by an operator: it pays as it is
        except OperationInProgress as exc:
            raise ChatUnavailable("Your network allowance is being set up. Try again shortly.") from exc
        except EngineError as exc:
            waits = isinstance(exc, ProviderUnavailable)  # anything else is an answer, and an admin's to mend
            held = isinstance(exc, ProviderError) and exc.status_code == 409
            _LOG.warning(
                "allotment failed",
                extra={
                    "event": "engine.allot_failed",
                    "user_id": str(user_id),
                    "amount_usd": str(self._amount.amount),
                    "error": type(exc).__name__,
                    "reason": str(exc),
                    "mend": MEND if held else None,
                },
            )
            refused = ChatUnavailable(
                "Your network allowance could not be set up just now. Try again in a few minutes."
                if waits
                else "Your network allowance could not be set up. Please contact an admin."
            )
            refused.failure = JobFailure(category="payment", recovery="retry" if waits else "admin")
            raise refused from exc
        _LOG.info(
            "user allotted",
            extra={
                "event": "engine.allotted",
                "user_id": str(user_id),
                "amount_usd": str(self._amount.amount),
            },
        )
