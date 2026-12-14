"""A test double for the engine's allotment (``PaymentsAdminApi.allot``), which ``FakeEngine`` does not have.

It records every allotment and answers a repeat of one operation reference as the engine's ledger does:
with the first result, moving nothing twice.
"""

from decimal import Decimal
from typing import Any

from livepeer_builder import ActorContext, AllotRequest, EngineError

from chatlpt.adapters.engine_actors import EngineActors

TENANT = "grant-1"


class FakeAllotments:
    def __init__(self, *, fails: EngineError | None = None) -> None:
        self.requests: list[AllotRequest] = []
        self.admins: list[ActorContext] = []
        self.funded: dict[str, Decimal] = {}
        self._fails = fails

    async def allot(self, admin: ActorContext, request: AllotRequest) -> Any:
        self.admins.append(admin)
        self.requests.append(request)
        if self._fails is not None:
            raise self._fails
        self.funded.setdefault(request.actor_id, request.amount.amount)
        return None


def engine_actors(allotments: FakeAllotments | None = None, *, amount: str = "0.25") -> EngineActors:
    payments: Any = allotments or FakeAllotments()
    return EngineActors(payments, tenant_id=TENANT, allotment_usd=Decimal(amount))
