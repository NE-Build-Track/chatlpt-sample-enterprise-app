"""BufferedEngineChat over builder-core's FakeEngine: readiness, the paid call, model info, costs, errors."""

import base64
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from livepeer_builder import (
    AlreadyAllotted,
    EngineError,
    EngineHealth,
    EngineSupply,
    Fees,
    JobCost,
    NoCapacity,
    ProviderError,
    ProviderUnavailable,
    Runner,
)
from livepeer_builder.testing import (
    Fails,
    FakeAllocationManager,
    FakeEngine,
    Raises,
    Reply,
    make_engine,
    runner,
)
from livepeer_builder.testing import FixedClock as EngineClock

from chatlpt.adapters import engine_actors as engine_actors_module
from chatlpt.adapters.engine import CHAT_PATH, MODELS_PATH, BufferedEngineChat
from chatlpt.adapters.engine_actors import EngineActors
from chatlpt.contracts import ChatParams, ChatTurn, TokenUsage
from chatlpt.errors import ChatUnavailable, Conflict, NotFound, ReplyFailed
from chatlpt.testing import FixedClock
from tests.unit.engine_payments import TENANT, FakeAllotments, engine_actors

APP = "blueclaw/chat/qwen3.8-27b"
NOW = datetime(2026, 10, 19, tzinfo=UTC)
PARAMS = ChatParams(system_prompt="sys", temperature=Decimal("0.7"), max_output_tokens=256)
HI = [ChatTurn(role="user", content="hi")]
COMPLETION = {
    "choices": [{"message": {"content": "hey"}, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 3, "completion_tokens": 1},
}
CHAT_RUNNER = runner(APP, url="https://r", orchestrator_url="https://o:1")
ANSWERED = Reply(data=COMPLETION)


def health(*, ready: bool = True, fresh: bool = True) -> EngineHealth:
    return EngineHealth(
        ready=ready,
        discovery_fresh=fresh,
        discovery_observed_at=NOW,
        discovery_error=None,
        cost_sync_at=None,
        cost_sync_error=None,
        running_jobs=0,
        version="t",
    )


def engine_with(
    chat: Reply | Fails | Raises = ANSWERED,
    *,
    models: dict[str, Any] | None = None,
    runners: tuple[Runner, ...] = (CHAT_RUNNER,),
    costs: dict[UUID, JobCost | Raises] | None = None,
    ready: bool = True,
    fresh: bool = True,
) -> FakeEngine:
    replies: dict[tuple[str, str], Reply | Fails | Raises] = {(APP, CHAT_PATH): chat}
    if models is not None:
        replies[(APP, MODELS_PATH)] = Reply(data=models)
    return FakeEngine(replies=replies, runners=runners, costs=costs, health=health(ready=ready, fresh=fresh))


def backend(engine: FakeEngine) -> BufferedEngineChat:
    return BufferedEngineChat(engine, engine_actors(), FixedClock(), app=APP)


def pending(job_id: UUID) -> JobCost:
    return JobCost(
        job_id=job_id, status="pending", fees=Fees(), attempts=(), first_observed_at=None, updated_at=None
    )


def test_actor_context_is_scoped_to_the_tenant() -> None:
    actor = engine_actors().reader(UUID(int=7))
    assert actor.tenant_id == TENANT and "jobs.run" in actor.permissions and actor.credential_kind == "actor"


def test_ready_reports_each_reason() -> None:
    assert backend(engine_with()).ready() == (True, None)
    no_runner = backend(engine_with(runners=())).ready()
    assert no_runner[0] is False and "no runner" in (no_runner[1] or "")
    assert backend(engine_with(fresh=False)).ready() == (False, "runner discovery is stale")
    assert backend(engine_with(ready=False)).ready() == (False, "the engine is not ready")


async def test_open_reply_builds_the_job_and_yields_the_parsed_body() -> None:
    engine = engine_with()
    stream = await backend(engine).open_reply(UUID(int=1), HI, PARAMS, operation_ref="op-1")
    actor, request = engine.jobs.requests[0]
    assert actor.actor_id == str(UUID(int=1)) and request.app == APP and request.path == CHAT_PATH
    assert request.operation_ref == "op-1" and request.payload is not None
    assert (
        request.payload["messages"] == [{"role": "user", "content": "hi"}]
        and request.payload["stream"] is False
    )
    assert request.payload["chat_template_kwargs"] == {"enable_thinking": True}
    assert request.payload["max_tokens"] == 256
    kinds = [c.kind async for c in stream]
    assert kinds == ["content", "usage", "done"]
    assert stream.job_id is not None and stream.orchestrator_url == "https://o:1"  # from the job's attempt


async def test_model_info_reads_max_model_len() -> None:
    engine = engine_with(models={"object": "list", "data": [{"id": "Qwen3.8-27B", "max_model_len": 40960}]})
    info = await backend(engine).model_info(UUID(int=1))
    assert info.model_id == "Qwen3.8-27B" and info.max_model_len == 40960 and info.app == APP
    request = engine.jobs.requests[0][1]
    assert request.method == "GET" and request.path == MODELS_PATH
    with pytest.raises(ReplyFailed):
        await backend(engine_with(models={"data": [{"id": "x"}]})).model_info(UUID(int=1))


async def test_wholesale_maps_engine_errors() -> None:
    priced, missing, down = uuid4(), uuid4(), uuid4()
    chat = backend(engine_with(costs={priced: pending(priced), down: Raises(EngineError("down"))}))
    assert (await chat.wholesale(UUID(int=1), priced)).status == "pending"
    with pytest.raises(NotFound):
        await chat.wholesale(UUID(int=1), missing)
    with pytest.raises(ChatUnavailable):
        await chat.wholesale(UUID(int=1), down)


async def test_report_usage_reaches_the_engine_and_maps_its_errors() -> None:
    engine = engine_with()
    chat = backend(engine)
    reply = await chat.open_reply(UUID(int=1), HI, PARAMS, operation_ref="op")
    assert reply.job_id is not None
    await chat.report_usage(
        UUID(int=1), reply.job_id, TokenUsage(prompt_tokens=1, completion_tokens=2, reasoning_tokens=1)
    )
    assert engine.jobs.usage_reports == [
        (reply.job_id, {"prompt_tokens": 1, "completion_tokens": 2, "reasoning_tokens": 1})
    ]
    other = TokenUsage(prompt_tokens=9, completion_tokens=9)
    with pytest.raises(ChatUnavailable, match="already reported"):  # a job's usage is stored once
        await chat.report_usage(UUID(int=1), reply.job_id, other)
    fresh = await chat.open_reply(UUID(int=1), HI, PARAMS, operation_ref="op-2")
    assert fresh.job_id is not None
    negative = TokenUsage(prompt_tokens=0, completion_tokens=0).model_copy(update={"prompt_tokens": -1})
    with pytest.raises(ChatUnavailable, match="non-negative"):  # the engine refuses negative quantities
        await chat.report_usage(UUID(int=1), fresh.job_id, negative)
    with pytest.raises(ChatUnavailable):  # and a job it does not know
        await chat.report_usage(UUID(int=1), uuid4(), TokenUsage(prompt_tokens=1, completion_tokens=1))


async def test_run_maps_every_engine_exception() -> None:
    with pytest.raises(ChatUnavailable):
        await backend(engine_with(Raises(NoCapacity("busy")))).open_reply(UUID(int=1), HI, PARAMS, "a")
    with pytest.raises(ReplyFailed) as plain:
        await backend(engine_with(Raises(EngineError("odd")))).open_reply(UUID(int=1), HI, PARAMS, "c")
    assert plain.value.payment_sent is False
    paid_failure = Fails(message="500", body="trace", payment_sent=True)
    with pytest.raises(ReplyFailed) as paid:
        await backend(engine_with(paid_failure)).open_reply(UUID(int=1), HI, PARAMS, "d")
    assert paid.value.payment_sent and "trace" in str(paid.value)
    with pytest.raises(ChatUnavailable):
        await backend(engine_with(Fails(kind="no_offering", message="none"))).open_reply(
            UUID(int=1), HI, PARAMS, "e"
        )


async def test_a_repeated_operation_ref_is_a_conflict() -> None:
    chat = backend(engine_with())
    await chat.open_reply(UUID(int=1), HI, PARAMS, operation_ref="same")
    with pytest.raises(Conflict):  # the engine refuses to dispatch the same operation twice
        await chat.open_reply(UUID(int=1), HI, PARAMS, operation_ref="same")


async def test_a_users_first_paid_call_allots_them_once_from_the_tenants_grant() -> None:
    """D31: per-actor payment (builder-core D82). The first paid call allots, a repeat moves nothing."""
    allotments = FakeAllotments()
    chat = BufferedEngineChat(engine_with(), engine_actors(allotments), FixedClock(), app=APP)
    user = UUID(int=3)
    await chat.open_reply(user, HI, PARAMS, "a")
    await chat.open_reply(user, HI, PARAMS, "b")
    [request] = allotments.requests
    assert (request.tenant_id, request.actor_id, request.amount.amount) == (
        TENANT,
        str(user),
        Decimal("0.25"),
    )
    assert request.operation_ref == f"chatlpt-allot-{user}-0.25"
    [admin] = allotments.admins
    assert admin.credential_kind == "tenant_admin" and admin.tenant_id == TENANT


async def test_reads_never_allot() -> None:
    allotments = FakeAllotments()
    chat = BufferedEngineChat(engine_with(), engine_actors(allotments), FixedClock(), app=APP)
    await chat.network_totals(UUID(int=3), NOW, NOW)
    assert allotments.requests == []


async def test_an_allotment_that_fails_is_unavailable_and_runs_nothing() -> None:
    engine = engine_with()
    chat = BufferedEngineChat(
        engine, engine_actors(FakeAllotments(fails=ProviderUnavailable("down"))), FixedClock(), app=APP
    )
    with pytest.raises(ChatUnavailable, match="network allowance"):
        await chat.open_reply(UUID(int=3), HI, PARAMS, "a")
    assert await engine.jobs.list_jobs(engine_actors().reader(UUID(int=3))) == []


async def test_a_user_allotted_at_the_clearinghouse_by_another_engine_is_unavailable() -> None:
    """A worker holds no key for an allocation made elsewhere (builder-core #242): the clearinghouse refuses
    the allotment with a 409, which is not ``AlreadyAllotted`` (this engine's own record, which can pay)."""
    engine = engine_with()
    refused = FakeAllotments(fails=ProviderError(409, "actor already has an allocation"))
    chat = BufferedEngineChat(engine, engine_actors(refused), FixedClock(), app=APP)
    with pytest.raises(ChatUnavailable, match="network allowance"):
        await chat.open_reply(UUID(int=3), HI, PARAMS, "a")
    assert await engine.jobs.list_jobs(engine_actors().reader(UUID(int=3))) == []


async def test_an_actor_allotted_by_an_operator_pays_as_it_is() -> None:
    allotted: Any = SimpleNamespace(actor_id="u", allocation_id="a")
    allotments = FakeAllotments(fails=AlreadyAllotted(allotted))
    chat = BufferedEngineChat(engine_with(), engine_actors(allotments), FixedClock(), app=APP)
    reply = await chat.open_reply(UUID(int=3), HI, PARAMS, "a")
    assert reply.job_id is not None


class Clearinghouse(FakeAllocationManager):
    """Holds ChatLPT's grant. ``lose_next`` applies the next allotment and loses its answer."""

    lose_next = False

    def __init__(self) -> None:
        super().__init__()
        self.add_grant("default", 10)

    async def create_key_for_grant(self, *args: Any, **kwargs: Any) -> Any:
        key = await super().create_key_for_grant(*args, **kwargs)
        if self.lose_next:
            self.lose_next = False
            raise ProviderUnavailable("timed out")
        return key


class Restarts:
    """ChatLPT started again and again on one database file and one clearinghouse (#15)."""

    def __init__(self, folder: Path) -> None:
        self.clearinghouse = Clearinghouse()
        self.clock = EngineClock()
        self._settings = {
            "database_url": f"sqlite+aiosqlite:///{folder / 'engine.db'}",
            "secret_key": base64.urlsafe_b64encode(bytes(32)).decode(),
        }

    async def granted(self, user: UUID, amount: str) -> Decimal:
        """Start with ``amount`` configured and have ``user`` pay: what their allocation was granted."""
        supply = EngineSupply(
            allocation_manager=self.clearinghouse, grants_manager=self.clearinghouse, clock=self.clock
        )
        async with make_engine(supply=supply, **self._settings) as engine:
            actors = EngineActors(engine.payments, tenant_id="default", allotment_usd=Decimal(amount))
            key = await engine.payments.credential(await actors.payer(user))
            allowance = await engine.payments.read_allowance(key.allocation_id)
        assert key.token and allowance.granted is not None
        return Decimal(allowance.granted.amount)


OLD, NEW = UUID(int=3), UUID(int=4)


async def test_a_new_allotment_amount_is_for_new_users_only(tmp_path: Path) -> None:
    """Over real restarts and the engine's own ledger: who was allotted keeps paying and is given nothing more;
    who comes later gets the new amount, once."""
    app = Restarts(tmp_path)
    assert await app.granted(OLD, "0.25") == Decimal("0.25")
    for _ in range(2):
        assert await app.granted(OLD, "0.5") == Decimal("0.25")
        assert await app.granted(NEW, "0.5") == Decimal("0.5")
    assert app.clearinghouse.unallocated("default") == Decimal("9.25")


async def test_a_user_allotted_before_the_reference_named_the_amount_keeps_paying(tmp_path: Path) -> None:
    app = Restarts(tmp_path)
    with pytest.MonkeyPatch.context() as before:
        before.setattr(engine_actors_module, "allotment_ref", lambda user, _: f"chatlpt-allot-{user}")
        assert await app.granted(OLD, "0.25") == Decimal("0.25")
    assert await app.granted(OLD, "0.25") == Decimal("0.25")
    assert await app.granted(OLD, "0.5") == Decimal("0.25")
    assert app.clearinghouse.unallocated("default") == Decimal("9.75")


async def test_an_allotment_that_never_arrived_is_made_at_the_new_amount(tmp_path: Path) -> None:
    app = Restarts(tmp_path)
    app.clearinghouse.fail_once("create_key_for_grant", ProviderUnavailable("timed out"))
    with pytest.raises(ChatUnavailable, match="Try again in a few minutes"):
        await app.granted(OLD, "0.25")
    assert await app.granted(OLD, "0.5") == Decimal("0.5")
    assert app.clearinghouse.unallocated("default") == Decimal("9.5")


async def test_an_allotment_whose_answer_was_lost_needs_its_own_amount_again(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The clearinghouse made it, so another amount is refused and never paid twice. The user is sent to an
    admin, and the log says what to do; doing it works."""
    app = Restarts(tmp_path)
    app.clearinghouse.lose_next = True
    with pytest.raises(ChatUnavailable):
        await app.granted(OLD, "0.25")
    caplog.clear()
    with pytest.raises(ChatUnavailable, match="contact an admin") as refused:
        await app.granted(OLD, "0.5")
    assert refused.value.failure is not None and refused.value.failure.recovery == "admin"
    [line] = [vars(r) for r in caplog.records if vars(r).get("event") == "engine.allot_failed"]
    assert line["mend"] == engine_actors_module.MEND and "idempotency key" in line["reason"]
    app.clock.advance(3600)  # the first attempt is no longer taken to be running
    assert await app.granted(OLD, "0.25") == Decimal("0.25")
    assert await app.granted(OLD, "0.5") == Decimal("0.25")
    assert app.clearinghouse.unallocated("default") == Decimal("9.75")
