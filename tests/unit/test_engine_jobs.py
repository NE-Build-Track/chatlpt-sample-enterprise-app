"""Pictures as the engine's async jobs (D44), over builder-core's own fakes and over its real engine."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from livepeer_builder import EngineError, JobRequest, NoCapacity, ProviderError, ProviderUnavailable, Runner
from livepeer_builder.testing import (
    Fails,
    FakeEngine,
    Raises,
    Reply,
    ScriptedStreamTransport,
    ScriptedTransport,
    make_engine,
)

from chatlpt.adapters.engine_actors import EngineActors
from chatlpt.adapters.engine_images import EngineImages, EngineOpenAIImages
from chatlpt.adapters.engine_jobs import EnginePictureJobs
from chatlpt.contracts import NewPicture, User
from chatlpt.errors import ChatUnavailable, Conflict, NotFound, ReplyFailed
from chatlpt.services.background import BackgroundPictures
from chatlpt.services.failures import explain
from chatlpt.testing import FixedClock, MemoryImageFiles, MemoryStore, StaticImagePrices
from tests.unit.engine_payments import TENANT, FakeAllotments, engine_actors
from tests.unit.test_image_adapters import FLUX2, IMAGE_APP, OPENAI_APP, OPENAI_PATH, OPENAI_RUNNER, png

ALICE, BOB = UUID(int=1), UUID(int=2)
UNPAYABLE = '{"error":"quote cannot be paid within ticket EV and funding limits"}\n'
LONG_AGO = datetime(2026, 1, 1, tzinfo=UTC)


def stored(image: bytes) -> Reply:
    """An answer as the engine stores it: bytes, from which it reads ``data`` again."""
    import base64

    body = {"created": 1, "data": [{"b64_json": base64.b64encode(image).decode()}]}
    return Reply(content=json.dumps(body).encode())


DRAWN = stored(png(512, 512))


def pictures(
    reply: Reply | Fails | Raises = DRAWN,
    *,
    runners: tuple[Runner, ...] = (OPENAI_RUNNER,),
    allotments: FakeAllotments | None = None,
) -> tuple[FakeEngine, EnginePictureJobs]:
    engine = FakeEngine(replies={(OPENAI_APP, OPENAI_PATH): reply}, runners=runners)
    actors = engine_actors(allotments)
    return engine, EnginePictureJobs(
        engine, actors, EngineOpenAIImages(engine, actors, app=OPENAI_APP, model=FLUX2)
    )


async def test_a_picture_is_queued_as_the_users_own_job_and_read_back() -> None:
    allotments = FakeAllotments()
    engine, jobs = pictures(allotments=allotments)
    assert jobs.ready() == (True, None)
    queued = await jobs.submit(ALICE, "a fox", "ref-1")
    actor, request = engine.jobs.requests[0]
    assert (actor.actor_id, actor.tenant_id) == (str(ALICE), TENANT)
    assert list(allotments.funded) == [str(ALICE)]  # from their own allocation (D31)
    assert isinstance(request, JobRequest)
    assert (request.mode, request.app, request.path, request.operation_ref) == (
        "async",
        OPENAI_APP,
        OPENAI_PATH,
        "ref-1",
    )
    assert request.payload == {"model": FLUX2, "prompt": "a fox", "n": 1, "size": "512x512"}
    assert queued.state == "queued" and queued.started_at is None and queued.failure is None
    assert await jobs.get(ALICE, queued.id) == queued
    await engine.jobs.advance()
    done = await jobs.get(ALICE, queued.id)
    assert done.state == "succeeded" and done.started_at is not None and done.ended_at is not None
    result = await jobs.picture(ALICE, queued.id)
    assert result.data == png(512, 512) and (result.width, result.height) == (512, 512)
    assert (result.job_id, result.orchestrator_url) == (queued.id, "https://ai1:8936")


async def test_another_users_job_is_not_found() -> None:
    _, jobs = pictures()
    queued = await jobs.submit(ALICE, "a fox", "ref-1")
    for read in (jobs.get, jobs.picture, jobs.cancel):
        with pytest.raises(NotFound):
            await read(BOB, queued.id)
    assert await jobs.find(BOB, "ref-1", LONG_AGO) is None


async def test_a_lost_job_is_found_by_its_reference_past_the_first_page() -> None:
    _, jobs = pictures()
    first = await jobs.submit(ALICE, "a fox", "ref-first")
    for number in range(60):
        await jobs.submit(ALICE, "more", f"ref-{number}")
    found = await jobs.find(ALICE, "ref-first", LONG_AGO)
    assert found is not None and found.id == first.id
    assert await jobs.find(ALICE, "ref-none", LONG_AGO) is None
    later = datetime.now(UTC) + timedelta(hours=1)
    assert await jobs.find(ALICE, "ref-first", later) is None  # not read further back than the ask


async def test_a_queued_job_is_cancelled_and_a_drawn_one_is_not() -> None:
    engine, jobs = pictures()
    queued = await jobs.submit(ALICE, "a fox", "ref-1")
    cancelled = await jobs.cancel(ALICE, queued.id)
    assert cancelled.state == "cancelled" and cancelled.failure is None
    assert (await jobs.cancel(ALICE, queued.id)).state == "cancelled"
    drawn = await jobs.submit(ALICE, "a fox", "ref-2")
    await engine.jobs.advance()
    with pytest.raises(Conflict):
        await jobs.cancel(ALICE, drawn.id)


async def test_a_result_the_engine_no_longer_keeps_is_not_found() -> None:
    engine, jobs = pictures()
    queued = await jobs.submit(ALICE, "a fox", "ref-1")
    await engine.jobs.advance()
    engine.jobs.expire_results()
    with pytest.raises(NotFound):
        await jobs.picture(ALICE, queued.id)


async def test_a_failed_job_carries_what_the_engine_says_of_it() -> None:
    fails = Fails(kind="runner_error", message="HTTP 500", payment_sent=True)
    engine, jobs = pictures(fails)
    queued = await jobs.submit(ALICE, "a fox", "ref-1")
    await engine.jobs.advance()
    failed = await jobs.get(ALICE, queued.id)
    assert failed.state == "failed" and failed.failure is not None and not failed.ask_again
    assert (failed.failure.category, failed.failure.recovery) == ("execution", "final")


async def test_only_the_app_that_refuses_at_first_is_asked_again() -> None:
    refuses = Fails(kind="runner_rejected", message="refused", status_code=400, payment_sent=True)
    engine, jobs = pictures(refuses)
    queued = await jobs.submit(ALICE, "a fox", "ref-1")
    await engine.jobs.advance()
    assert (await jobs.get(ALICE, queued.id)).ask_again
    fal = FakeEngine(replies={(IMAGE_APP, "/"): refuses})
    actors = engine_actors()
    others = EnginePictureJobs(fal, actors, EngineImages(fal, actors, app=IMAGE_APP))
    queued = await others.submit(ALICE, "a fox", "ref-1")
    await fal.jobs.advance()
    assert not (await others.get(ALICE, queued.id)).ask_again


async def test_a_price_the_orchestrator_would_not_be_paid_is_an_admins_matter_and_not_asked_again() -> None:
    """What ai1 answered on 16 December 2026, before any payment. The engine reads it as a refused request."""
    unpaid = Fails(kind="runner_rejected", message="HTTP 400", status_code=400, body=UNPAYABLE)
    engine, jobs = pictures(unpaid)
    queued = await jobs.submit(ALICE, "a fox", "ref-1")
    await engine.jobs.advance()
    failed = await jobs.get(ALICE, queued.id)
    assert failed.state == "failed" and failed.failure is not None and not failed.ask_again
    assert (failed.failure.category, failed.failure.recovery) == ("payment", "admin")
    told = explain(failed.failure)
    assert told.title == "It could not be paid for" and "admin" in told.next_step
    in_chat = EngineOpenAIImages(engine, engine_actors(), app=OPENAI_APP, model=FLUX2)
    with pytest.raises(ChatUnavailable, match="payment wallet") as raised:
        await in_chat.generate(ALICE, "a fox", "square", operation_ref="ref-2")
    assert raised.value.failure is not None and raised.value.failure.category == "payment"
    assert [r.operation_ref for _, r in engine.jobs.requests] == ["ref-1", "ref-2"]


async def test_the_answer_is_read_by_its_shape_whatever_app_is_configured_now() -> None:
    output = {"images": [{"url": "https://v3.fal.media/x.jpg", "width": 7, "height": 5}], "seed": 1}
    engine, jobs = pictures(Reply(content=json.dumps({"output": output}).encode()))
    queued = await jobs.submit(ALICE, "a fox", "ref-1")
    await engine.jobs.advance()
    result = await jobs.picture(ALICE, queued.id)
    assert (result.url, result.data, result.width) == ("https://v3.fal.media/x.jpg", None, 7)
    nothing_engine, nothing = pictures(Reply(content=b"not json"))
    queued = await nothing.submit(ALICE, "a fox", "ref-1")
    await nothing_engine.jobs.advance()
    with pytest.raises(ReplyFailed, match="no image"):
        await nothing.picture(ALICE, queued.id)


async def test_what_the_engine_does_not_take_is_unavailable_or_refused() -> None:
    _, full = pictures(Raises(NoCapacity("the queue is full")))
    with pytest.raises(ChatUnavailable) as waits:
        await full.submit(ALICE, "a fox", "ref-1")
    assert waits.value.failure is not None and waits.value.failure.recovery == "retry"
    _, odd = pictures(Raises(EngineError("no such option")))
    with pytest.raises(ReplyFailed, match="no such option"):
        await odd.submit(ALICE, "a fox", "ref-1")
    _, poor = pictures(Fails(kind="not_provisioned", message="no allocation"))
    refused = await poor.submit(ALICE, "a fox", "ref-1")  # the engine kept it, as a failed job
    assert refused.state == "failed" and refused.failure is not None
    assert (refused.failure.category, refused.failure.recovery) == ("payment", "admin")


@pytest.mark.parametrize(
    ("error", "recovery"), [(ProviderUnavailable("down"), "retry"), (ProviderError(409, "spent"), "admin")]
)
async def test_an_allotment_that_fails_says_whether_waiting_can_help(
    error: EngineError, recovery: str
) -> None:
    engine, jobs = pictures(allotments=FakeAllotments(fails=error))
    with pytest.raises(ChatUnavailable) as raised:
        await jobs.submit(ALICE, "a fox", "ref-1")
    assert raised.value.failure is not None
    assert (raised.value.failure.category, raised.value.failure.recovery) == ("payment", recovery)
    assert engine.jobs.requests == []


# -- the real engine: its queue, its worker and its restart rules -----------------------------------------------


def background(engine: Any, store: MemoryStore) -> BackgroundPictures:
    actors = EngineActors(engine.payments, tenant_id="default", allotment_usd=Decimal("0.25"))
    images = EngineOpenAIImages(engine, actors, app=OPENAI_APP, model=FLUX2)
    return BackgroundPictures(
        EnginePictureJobs(engine, actors, images),
        store,
        MemoryImageFiles(),
        StaticImagePrices(),
        FixedClock(datetime(2026, 10, 12, 12, 0, tzinfo=UTC)),  # the fake engine's own time
        retention=timedelta(days=30),
    )


async def test_a_picture_survives_the_end_of_the_whole_process(tmp_path: Path) -> None:
    """Asked in one process, drawn by the engine of the next, and paid for once."""
    from livepeer_builder import EngineSupply, generate_secret_key

    keeps = {"database_url": f"sqlite+aiosqlite:///{tmp_path}/engine.db", "secret_key": generate_secret_key()}
    store = MemoryStore()
    alice = User(
        id=uuid4(),
        email="a@example.com",
        display_name="",
        is_admin=False,
        disabled=False,
        created_at=LONG_AGO,
    )
    async with make_engine(runners=[OPENAI_RUNNER], **keeps) as engine:
        asked = await background(engine, store).ask(alice, NewPicture(prompt="a fox"))
        assert asked.state == "queued" and asked.job_id is not None
    transport = ScriptedStreamTransport(steps=[ScriptedTransport.ok(DRAWN.content)])
    async with make_engine(
        runners=[OPENAI_RUNNER], supply=EngineSupply(transport=transport), **keeps
    ) as engine:
        pictures_now = background(engine, store)
        assert await pictures_now.settle() == 1
        assert await engine.jobs.worker.run_once() == 1
        assert await pictures_now.settle() == 0
        assert await pictures_now.settle() == 0
        assert len(transport.calls) == 1
        cost = await engine.costs.for_job(
            EngineActors(engine.payments, tenant_id="default", allotment_usd=Decimal(1)).reader(alice.id),
            asked.job_id,
        )
        assert cost.status == "pending"  # the network's book has the same job (D29)
    done = store.backgrounds[asked.id]
    assert done.state == "succeeded" and done.job_id == asked.job_id
    assert [r.message_id for r in store.records.values()] == [asked.id]
