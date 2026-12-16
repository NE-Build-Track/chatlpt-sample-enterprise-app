"""Background pictures (D44): drawn without anybody waiting, charged once, whatever is cut off where.

A restart is a second ``BackgroundPictures`` over the same store and the same engine: all a process leaves.
"""

import asyncio
import contextlib
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from chatlpt.contracts import BackgroundPicture, JobFailure, NewPicture, UsageRecord, User
from chatlpt.errors import ChatUnavailable, Conflict, NotFound, ReplyFailed
from chatlpt.services import background
from chatlpt.services.background import BackgroundPictures
from chatlpt.testing import (
    FixedClock,
    MemoryImageFiles,
    MemoryStore,
    ScriptedPicture,
    ScriptedPictureJobs,
    StaticImagePrices,
)

PRICE = Decimal("0.0075")
FOX = NewPicture(prompt="a red fox")


def person(clock: FixedClock, email: str = "a@example.com") -> User:
    return User(
        id=uuid4(), email=email, display_name="", is_admin=False, disabled=False, created_at=clock.now()
    )


class World:
    """What outlives a process, and the process."""

    def __init__(self) -> None:
        self.clock = FixedClock()
        self.store = MemoryStore()
        self.files = MemoryImageFiles()
        self.engine = ScriptedPictureJobs()
        self.alice = person(self.clock)
        self.pictures = self.restart()

    def restart(self) -> BackgroundPictures:
        self.pictures = BackgroundPictures(
            self.engine,
            self.store,
            self.files,
            StaticImagePrices(),
            self.clock,
            retention=timedelta(days=30),
        )
        return self.pictures

    async def ask(self) -> BackgroundPicture:
        return await self.pictures.ask(self.alice, FOX)

    def row(self) -> BackgroundPicture:
        [picture] = self.store.backgrounds.values()
        return picture

    @property
    def charged(self) -> list[Decimal]:
        return [record.retail.amount for record in self.store.records.values()]


@pytest.fixture
def world() -> World:
    return World()


async def test_asking_returns_at_once_and_the_picture_is_charged_when_it_arrives(world: World) -> None:
    asked = await world.ask()
    assert asked.state == "queued" and asked.job_id is not None and asked.retail is None
    assert world.engine.submitted == [(world.alice.id, "a red fox", f"chatlpt-picture-{asked.id}")]
    assert await world.pictures.settle() == 1 and world.charged == []
    world.engine.move("running", at=world.clock.now())
    assert await world.pictures.settle() == 1
    assert (world.row().state, world.row().started_at) == ("running", world.clock.now())
    world.engine.draw()
    assert await world.pictures.settle() == 0
    done = world.row()
    assert done.state == "succeeded" and done.retail is not None and done.ended_at is not None
    assert world.files.files[done.path or ""] == b"\x89PNG the picture"
    [record] = world.store.records.values()
    assert (record.message_id, record.kind, record.job_id) == (asked.id, "image", asked.job_id)
    assert record.conversation_id is None and world.charged == [PRICE]
    reads = world.engine.reads
    assert await world.pictures.settle() == 0
    assert world.engine.reads == reads  # an ended picture is never looked at again


# -- a restart at each point -----------------------------------------------------------------------------


async def test_cut_off_before_the_engine_was_asked(world: World) -> None:
    """The row is there and the engine has nothing under its reference: it is asked now."""
    world.engine.refuse = RuntimeError("the process stopped here")
    asked = await world.ask()
    assert asked.job_id is None and asked.state == "queued" and world.engine.submitted == []
    world.engine.refuse = None
    await world.restart().settle()
    assert len(world.engine.submitted) == 1
    world.engine.draw()
    assert await world.pictures.settle() == 0 and world.charged == [PRICE]


async def test_cut_off_after_the_engine_took_it_and_before_chatlpt_knew(world: World) -> None:
    """The engine's job is found by the reference, and no second one is paid for."""
    world.engine.lose_answer = True
    asked = await world.ask()
    assert asked.job_id is None and len(world.engine.submitted) == 1
    world.engine.draw()
    await world.restart().settle()
    assert len(world.engine.submitted) == 1
    assert world.row().state == "succeeded" and world.charged == [PRICE]


async def test_cut_off_while_it_was_drawn(world: World) -> None:
    await world.ask()
    world.engine.move("running")
    world.engine.draw()  # the engine's own business, with ChatLPT away
    await world.restart().settle()
    assert world.row().state == "succeeded" and world.charged == [PRICE]


async def test_cut_off_after_the_file_was_written_and_before_the_charge(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    await world.ask()
    world.engine.draw()

    async def cut_off(picture: BackgroundPicture, record: UsageRecord | None) -> bool:
        raise RuntimeError("the process stopped here")

    with monkeypatch.context() as patched:
        patched.setattr(world.store, "end_background", cut_off)
        assert await world.pictures.settle() == 1
    assert len(world.files.files) == 1 and world.charged == [] and world.row().state == "queued"
    await world.restart().settle()
    assert len(world.files.files) == 1 and world.charged == [PRICE]  # written again over itself


async def test_cut_off_after_the_charge(world: World) -> None:
    await world.ask()
    world.engine.draw()
    await world.pictures.settle()
    await world.restart().settle()
    assert world.charged == [PRICE]


async def test_two_settlers_at_once_charge_once(world: World) -> None:
    await world.ask()
    world.engine.draw()
    other = BackgroundPictures(
        world.engine, world.store, world.files, StaticImagePrices(), world.clock, retention=timedelta(days=1)
    )
    await asyncio.gather(world.pictures.settle(), other.settle(), world.pictures.settle())
    assert world.charged == [PRICE]


# -- what gives no picture costs nothing -------------------------------------------------------------------


@pytest.mark.parametrize("state", ["failed", "uncertain"])
async def test_a_job_that_gave_nothing_is_not_charged(world: World, state: Any) -> None:
    await world.ask()
    failure = JobFailure(category="execution", recovery="check", message="timed out")
    world.engine.move(state, failure=failure)
    assert await world.pictures.settle() == 0
    assert (world.row().state, world.row().failure, world.row().retail) == (state, failure, None)
    assert world.charged == []


@pytest.mark.parametrize(
    ("result", "recovery"),
    [(ReplyFailed("not a PNG", payment_sent=True), "final"), (NotFound("gone"), "check")],
)
async def test_an_answer_without_a_usable_picture_is_not_charged(
    world: World, result: Any, recovery: str
) -> None:
    await world.ask()
    world.engine.draw(result)
    assert await world.pictures.settle() == 0
    failure = world.row().failure
    assert world.row().state == "failed" and failure is not None and failure.recovery == recovery
    assert world.charged == []


async def test_a_job_the_engine_has_no_record_of_is_uncertain(world: World) -> None:
    await world.ask()
    world.engine.owners.clear()  # its database was reset
    assert await world.pictures.settle() == 0
    assert world.row().state == "uncertain" and world.charged == []


async def test_a_runner_that_refuses_at_first_is_asked_once_more_under_its_own_reference(
    world: World,
) -> None:
    """T13: the default picture app's runner does this, so without it most background pictures would fail."""
    asked = await world.ask()
    refused = JobFailure(category="validation", recovery="fix_request", message="refused")
    world.engine.move("failed", failure=refused, ask_again=True)
    assert await world.pictures.settle() == 1
    world.clock.advance(hours=2)
    await world.restart().settle()  # a restart between the two asks loses neither
    refs = [ref for _, _, ref in world.engine.submitted]
    assert refs == [f"chatlpt-picture-{asked.id}", f"chatlpt-picture-{asked.id}:2"]
    world.engine.move("failed", failure=refused, ask_again=True)
    assert await world.pictures.settle() == 0  # at most once more
    assert world.row().state == "failed" and len(world.engine.submitted) == 2 and world.charged == []


# -- the engine cannot take it now ---------------------------------------------------------------------------


async def test_an_engine_that_cannot_take_it_is_asked_again_and_not_for_ever(world: World) -> None:
    world.engine.refuse = ChatUnavailable("the queue is full")
    asked = await world.ask()
    assert asked.state == "queued" and asked.job_id is None
    world.clock.advance(minutes=1)
    assert await world.pictures.settle() == 1
    world.clock.advance(minutes=10)
    assert await world.pictures.settle() == 0
    failure = world.row().failure
    assert world.row().state == "failed" and failure is not None
    assert (failure.category, failure.recovery) == ("capacity", "retry") and world.charged == []


async def test_what_only_an_admin_can_mend_fails_at_once(world: World) -> None:
    refused = ChatUnavailable("the grant is empty")
    refused.failure = JobFailure(category="payment", recovery="admin")
    world.engine.refuse = refused
    asked = await world.ask()
    assert asked.state == "failed" and asked.failure is not None and asked.failure.recovery == "admin"


async def test_a_request_the_engine_will_never_take_fails_at_once(world: World) -> None:
    world.engine.refuse = ReplyFailed("no such option", payment_sent=False)
    asked = await world.ask()
    assert asked.state == "failed" and asked.failure == JobFailure(message="no such option")


async def test_nothing_is_kept_when_pictures_are_not_available(world: World) -> None:
    world.engine.available = (False, "no runner advertises it")
    with pytest.raises(ChatUnavailable, match="no runner advertises it"):
        await world.ask()
    assert world.store.backgrounds == {}
    without = BackgroundPictures(
        None, world.store, world.files, StaticImagePrices(), world.clock, retention=timedelta(days=1)
    )
    assert without.offer().available is False and without.offer().price.amount == PRICE
    with pytest.raises(ChatUnavailable):
        await without.ask(world.alice, FOX)


async def test_without_an_engine_open_pictures_wait_for_a_run_that_has_one(world: World) -> None:
    asked = await world.ask()
    without = BackgroundPictures(
        None, world.store, world.files, StaticImagePrices(), world.clock, retention=timedelta(days=1)
    )
    assert await without.settle() == 0
    assert world.row().state == "queued"
    with pytest.raises(ChatUnavailable):
        await without.cancel(world.alice, asked.id)


# -- a picture kept behind a URL (the fal app) -----------------------------------------------------------------


async def test_a_file_that_cannot_be_fetched_yet_is_fetched_later(world: World) -> None:
    await world.ask()
    world.engine.draw(ScriptedPicture(data=None))
    world.files.fail_fetch = True
    assert await world.pictures.settle() == 1
    assert await world.pictures.settle() == 1
    assert len(world.files.fetched) == 1  # left alone for a while
    world.clock.advance(seconds=31)
    world.files.fail_fetch = False
    assert await world.pictures.settle() == 0
    assert world.row().state == "succeeded" and world.charged == [PRICE]


async def test_a_file_that_never_comes_ends_uncharged(world: World) -> None:
    await world.ask()
    world.engine.draw(ScriptedPicture(data=None))
    world.files.fail_fetch = True
    world.clock.advance(hours=2)
    assert await world.pictures.settle() == 0
    assert world.row().state == "failed" and world.row().failure == background.LOST and world.charged == []


# -- cancelling ------------------------------------------------------------------------------------------------


async def test_a_waiting_picture_is_cancelled_and_costs_nothing(world: World) -> None:
    asked = await world.ask()
    cancelled = await world.pictures.cancel(world.alice, asked.id)
    assert cancelled.state == "cancelled" and cancelled.failure is None
    assert [job.state for job in world.engine.jobs.values()] == ["cancelled"]
    assert await world.pictures.cancel(world.alice, asked.id) == cancelled  # asked twice, answered twice
    assert await world.pictures.settle() == 0 and world.charged == []


async def test_cut_off_between_the_engines_cancel_and_ours(world: World) -> None:
    asked = await world.ask()
    assert asked.job_id is not None
    await world.engine.cancel(world.alice.id, asked.job_id)
    await world.restart().settle()
    assert world.row().state == "cancelled" and world.charged == []


async def test_a_picture_being_drawn_or_ended_is_not_cancelled(world: World) -> None:
    asked = await world.ask()
    world.engine.move("running")
    with pytest.raises(Conflict, match="already being drawn"):
        await world.pictures.cancel(world.alice, asked.id)
    world.engine.draw()
    await world.pictures.settle()
    with pytest.raises(Conflict, match="already ended"):
        await world.pictures.cancel(world.alice, asked.id)
    assert world.charged == [PRICE]


@pytest.mark.parametrize("taken", [True, False])
async def test_cancelling_one_the_engine_may_not_have(world: World, taken: bool) -> None:
    if taken:
        world.engine.lose_answer = True
    else:
        world.engine.refuse = RuntimeError("the process stopped here")
    asked = await world.ask()
    world.engine.refuse = None
    cancelled = await world.pictures.cancel(world.alice, asked.id)
    assert cancelled.state == "cancelled" and (cancelled.job_id is not None) is taken
    assert await world.pictures.settle() == 0
    assert len(world.engine.submitted) == (1 if taken else 0)


# -- whose it is, and how long it is kept -------------------------------------------------------------------------


async def test_only_its_owner_opens_or_cancels_it_and_its_file_expires(world: World) -> None:
    asked = await world.ask()
    bob = person(world.clock, "b@example.com")
    with pytest.raises(NotFound):
        await world.pictures.cancel(bob, asked.id)
    with pytest.raises(NotFound, match="not available"):
        await world.pictures.open(world.alice, asked.id)
    world.engine.draw()
    await world.pictures.settle()
    picture, path = await world.pictures.open(world.alice, asked.id)
    assert picture.id == asked.id and path == f"/memory/{picture.path}"
    with pytest.raises(NotFound):
        await world.pictures.open(bob, asked.id)
    assert await world.pictures.expire_old() == 0
    world.clock.advance(days=31)
    assert await world.pictures.expire_old() == 1 and world.files.files == {}
    assert await world.pictures.expire_old() == 0
    with pytest.raises(NotFound, match="not available"):
        await world.pictures.open(world.alice, asked.id)
    assert world.charged == [PRICE]


async def test_a_file_that_cannot_be_deleted_is_tried_again(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    await world.ask()
    world.engine.draw()
    await world.pictures.settle()
    world.clock.advance(days=31)

    def stuck(relative: str) -> None:
        raise OSError("read-only file system")

    with monkeypatch.context() as patched:
        patched.setattr(world.files, "delete", stuck)
        assert await world.pictures.expire_old() == 0
    assert await world.pictures.expire_old() == 1


# -- the loop -----------------------------------------------------------------------------------------------------


async def test_the_loop_is_woken_by_an_ask_and_survives_a_failure(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(background, "POLL_S", 0.01)
    failures = 1
    listed = world.store.open_backgrounds

    async def sometimes() -> list[BackgroundPicture]:
        nonlocal failures
        if failures:
            failures -= 1
            raise RuntimeError("the database is away")
        return await listed()

    monkeypatch.setattr(world.store, "open_backgrounds", sometimes)
    loop = asyncio.create_task(world.pictures.run())
    try:
        await asyncio.sleep(0.05)
        await world.ask()
        world.engine.draw()
        for _ in range(200):
            if world.charged:
                break
            await asyncio.sleep(0.01)
    finally:
        loop.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await loop
    assert world.charged == [PRICE]


async def test_the_same_on_a_real_database_across_two_processes(tmp_path: Path) -> None:
    """The exactly-once rule is the database's: a row that ends once, in the transaction that charges."""
    from chatlpt.store import SqlStore

    url = f"sqlite+aiosqlite:///{tmp_path}/app.db"
    clock, engine, files = FixedClock(), ScriptedPictureJobs(), MemoryImageFiles()
    alice = person(clock)
    first, second = await SqlStore.connect(url), await SqlStore.connect(url)
    try:
        await first.create_user(alice, None)
        one, two = (
            BackgroundPictures(engine, store, files, StaticImagePrices(), clock, retention=timedelta(days=1))
            for store in (first, second)
        )
        asked = await one.ask(alice, FOX)
        engine.draw()
        await asyncio.gather(one.settle(), two.settle())
        assert await one.settle() == 0 and await two.settle() == 0
        totals = await second.totals(alice.id, clock.now(), clock.now() + timedelta(days=1))
        assert totals.images == 1 and totals.retail.amount == PRICE
        kept = await second.get_background(asked.id)
        assert kept is not None and kept.state == "succeeded" and kept.retail == kept.price
    finally:
        await first.close()
        await second.close()
