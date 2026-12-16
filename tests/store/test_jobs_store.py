"""The store's part of the jobs pages (D44): one list over every mode, and a picture that ends once."""

from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from chatlpt.contracts import (
    DELETED_CHAT,
    BackgroundPicture,
    Conversation,
    GeneratedImage,
    JobFailure,
    LedgerKind,
    Message,
    Money,
    TokenUsage,
    UsageRecord,
    User,
    VoiceCall,
)
from chatlpt.protocols import AppStore
from chatlpt.store import SqlStore
from chatlpt.store.migrate import upgrade
from chatlpt.store.sql import create_engine
from tests.store.test_contract import NOW, user

PRICE = Money(amount=Decimal("0.005"))


def picture(owner: User, minute: int = 0) -> BackgroundPicture:
    at = NOW + timedelta(minutes=minute)
    return BackgroundPicture(
        id=uuid4(), user_id=owner.id, prompt="a red fox", asked_at=at, price=PRICE, created_at=at
    )


def charge(owner: User, record_id: UUID, kind: LedgerKind, minute: int, chat: UUID | None) -> UsageRecord:
    return UsageRecord(
        message_id=record_id,
        kind=kind,
        user_id=owner.id,
        conversation_id=chat,
        job_id=uuid4(),
        usage=TokenUsage(prompt_tokens=0, completion_tokens=0),
        retail=PRICE,
        created_at=NOW + timedelta(minutes=minute),
    )


async def test_a_background_picture_round_trips_and_ends_once_with_its_ledger_row(
    app_store: AppStore,
) -> None:
    alice = user()
    await app_store.create_user(alice, None)
    asked = picture(alice)
    await app_store.add_background(asked)
    assert await app_store.get_background(asked.id) == asked
    assert await app_store.get_background(uuid4()) is None
    running = asked.model_copy(update={"state": "running", "job_id": uuid4(), "started_at": NOW, "asks": 2})
    await app_store.update_background(running)
    assert await app_store.open_backgrounds() == [running]

    done = running.model_copy(
        update={
            "state": "succeeded",
            "retail": PRICE,
            "path": f"{asked.id}.png",
            "content_type": "image/png",
            "width": 512,
            "height": 512,
            "ended_at": NOW + timedelta(minutes=1),
        }
    )
    row = charge(alice, asked.id, "image", 1, None)
    assert await app_store.end_background(done, row) is True
    assert await app_store.end_background(done, row) is False  # a second settler charges nothing
    failed = done.model_copy(update={"state": "failed", "retail": None})
    assert await app_store.end_background(failed, None) is False  # and cannot take the result away
    await app_store.update_background(running)
    assert await app_store.get_background(asked.id) == done
    assert await app_store.open_backgrounds() == []
    totals = await app_store.totals(alice.id, NOW, NOW + timedelta(hours=1))
    assert totals.images == 1 and totals.retail == PRICE

    assert await app_store.backgrounds_to_expire(NOW) == []
    assert await app_store.backgrounds_to_expire(NOW + timedelta(days=1)) == [done]
    await app_store.expire_background(asked.id, NOW + timedelta(days=1))
    assert await app_store.backgrounds_to_expire(NOW + timedelta(days=1)) == []
    assert (await app_store.get_background(asked.id)).expired  # type: ignore[union-attr]


async def test_a_failure_is_kept_as_the_engine_gave_it(app_store: AppStore) -> None:
    alice = user()
    await app_store.create_user(alice, None)
    asked = picture(alice)
    await app_store.add_background(asked)
    failure = JobFailure(category="capacity", recovery="retry", message="nobody was free")
    ended = asked.model_copy(update={"state": "failed", "failure": failure, "ended_at": NOW})
    assert await app_store.end_background(ended, None)
    assert await app_store.get_background(asked.id) == ended
    assert (await app_store.totals(alice.id, NOW, NOW + timedelta(hours=1))).images == 0


async def test_a_picture_is_ended_with_its_ledger_row_or_not_at_all(tmp_path: Path) -> None:
    store = await SqlStore.connect(f"sqlite+aiosqlite:///{tmp_path}/store.db")
    try:
        alice = user()
        await store.create_user(alice, None)
        asked = picture(alice)
        await store.add_background(asked)
        row = charge(alice, asked.id, "image", 0, None)
        await store.record(row)  # the ledger refuses a second row under one key
        with pytest.raises(IntegrityError):
            await store.end_background(asked.model_copy(update={"state": "succeeded", "ended_at": NOW}), row)
        assert await store.get_background(asked.id) == asked
    finally:
        await store.close()


async def everything(store: AppStore, owner: User) -> dict[str, UUID]:
    """One of each: a reply, the picture it drew, a background picture and a call, a minute apart."""
    chat = Conversation(id=uuid4(), user_id=owner.id, title="Foxes", created_at=NOW, updated_at=NOW)
    await store.create_conversation(chat)
    question = Message(id=uuid4(), conversation_id=chat.id, role="user", content="q", created_at=NOW)
    reply = Message(
        id=uuid4(),
        conversation_id=chat.id,
        role="assistant",
        content="a",
        job_id=uuid4(),
        retail=PRICE,
        created_at=NOW + timedelta(minutes=1),
    )
    drawn = GeneratedImage(
        id=uuid4(),
        message_id=reply.id,
        conversation_id=chat.id,
        prompt="a fox",
        image_size="square",
        width=1,
        height=1,
        seed=None,
        content_type="image/png",
        size_bytes=1,
        job_id=uuid4(),
        orchestrator_url=None,
        retail=PRICE,
        created_at=NOW + timedelta(minutes=2),
    )
    behind = picture(owner, 3)
    call = VoiceCall(
        id=uuid4(),
        user_id=owner.id,
        conversation_id=chat.id,
        state="ended",
        ending="hangup",
        session_id=uuid4(),
        max_duration_s=60,
        voice="v",
        created_at=NOW + timedelta(minutes=4),
        live_at=NOW + timedelta(minutes=4),
        ended_at=NOW + timedelta(minutes=5),
        retail=PRICE,
    )
    said = reply.model_copy(update={"id": uuid4(), "voice_call_id": call.id, "job_id": None})
    for message in (question, reply, said):
        await store.add_message(message)
    await store.add_image(drawn, "x.png")
    await store.add_background(behind)
    await store.add_call(call)
    await store.record(charge(owner, reply.id, "chat", 1, chat.id))
    await store.record(charge(owner, drawn.id, "image", 2, chat.id))
    await store.record(charge(owner, call.id, "voice", 5, chat.id))
    return {"chat": chat.id, "reply": reply.id, "drawn": drawn.id, "behind": behind.id, "call": call.id}


async def test_every_mode_is_one_list_newest_first_and_only_the_owners(app_store: AppStore) -> None:
    alice, bob = user(), user("b@example.com")
    for person in (alice, bob):
        await app_store.create_user(person, None)
    ids = await everything(app_store, alice)
    await everything(app_store, bob)
    jobs = await app_store.list_jobs(alice.id, 10)
    assert [(j.id, j.kind, j.mode, j.state) for j in jobs] == [
        (ids["call"], "voice", "session", "succeeded"),
        (ids["behind"], "image", "async", "queued"),
        (ids["drawn"], "image", "immediate", "succeeded"),
        (ids["reply"], "chat", "immediate", "succeeded"),
    ]
    assert [j.title for j in jobs] == ["Foxes", "a red fox", "a fox", "Foxes"]
    assert [j.retail for j in jobs] == [PRICE, None, PRICE, PRICE]
    assert [j.conversation_id for j in jobs] == [ids["chat"], None, ids["chat"], ids["chat"]]

    first = await app_store.list_jobs(alice.id, 2)
    rest = await app_store.list_jobs(alice.id, 10, before=(first[-1].created_at, first[-1].id))
    assert [*first, *rest] == jobs
    for job in jobs:
        assert await app_store.find_job(alice.id, job.id) == job
        assert await app_store.find_job(bob.id, job.id) is None


async def test_jobs_of_the_same_moment_are_neither_repeated_nor_skipped(app_store: AppStore) -> None:
    alice = user()
    await app_store.create_user(alice, None)
    asked = {p.id for p in [picture(alice) for _ in range(5)] if await app_store.add_background(p) is None}
    seen: list[UUID] = []
    page = await app_store.list_jobs(alice.id, 2)
    while page:
        seen += [j.id for j in page]
        page = await app_store.list_jobs(alice.id, 2, before=(page[-1].created_at, page[-1].id))
    assert len(seen) == 5 and set(seen) == asked


async def test_deleting_a_chat_keeps_what_its_work_cost(app_store: AppStore) -> None:
    alice = user()
    await app_store.create_user(alice, None)
    ids = await everything(app_store, alice)
    await app_store.delete_conversation(ids["chat"])
    jobs = {j.id: j for j in await app_store.list_jobs(alice.id, 10)}
    assert set(jobs) == {ids["reply"], ids["drawn"], ids["behind"], ids["call"]}
    for name in ("reply", "drawn", "call"):
        job = jobs[ids[name]]
        assert (job.title, job.conversation_id, job.retail) == (DELETED_CHAT, None, PRICE)


@pytest.mark.parametrize(
    ("changes", "state"),
    [
        ({"state": "starting", "live_at": None, "ended_at": None, "ending": None}, "running"),
        ({"state": "live", "ended_at": None, "ending": None}, "running"),
        ({"live_at": None, "ending": "busy"}, "failed"),
        ({"ending": "abandoned"}, "uncertain"),
        ({"ending": "max_duration"}, "succeeded"),
    ],
)
async def test_a_call_is_a_job_with_a_state(
    app_store: AppStore, changes: dict[str, object], state: str
) -> None:
    alice = user()
    await app_store.create_user(alice, None)
    call = VoiceCall(
        id=uuid4(),
        user_id=alice.id,
        conversation_id=uuid4(),
        state="ended",
        max_duration_s=60,
        voice="v",
        created_at=NOW,
        live_at=NOW,
        ended_at=NOW,
    ).model_copy(update=changes)
    await app_store.add_call(call)
    [job] = await app_store.list_jobs(alice.id, 10)
    assert (job.state, job.ended_at) == (state, call.ended_at)


async def test_a_reply_a_restart_cut_off_is_uncertain(app_store: AppStore) -> None:
    alice = user()
    await app_store.create_user(alice, None)
    chat = Conversation(id=uuid4(), user_id=alice.id, title="t", created_at=NOW, updated_at=NOW)
    await app_store.create_conversation(chat)
    whole = Message(id=uuid4(), conversation_id=chat.id, role="assistant", content="a", created_at=NOW)
    cut = whole.model_copy(update={"id": uuid4(), "content": "", "state": "streaming"})
    failed = whole.model_copy(
        update={"id": uuid4(), "state": "failed", "failure_category": "capacity", "failure_recovery": "retry"}
    )
    for message in (whole, cut, failed):
        await app_store.add_message(message)
    states = {j.id: j.state for j in await app_store.list_jobs(alice.id, 10)}
    assert states == {whole.id: "succeeded", cut.id: "running", failed.id: "failed"}
    assert await app_store.end_streaming("cut off") == 1
    assert await app_store.end_streaming("cut off") == 0
    left = await app_store.get_message(cut.id)
    assert left is not None and (left.state, left.error) == ("uncertain", "cut off")
    assert await app_store.get_message(whole.id) == whole and await app_store.get_message(failed.id) == failed


async def test_the_migration_keeps_every_message_picture_and_charge(tmp_path: Path) -> None:
    """A remade ``messages`` table would take the rows of ``images`` with it."""
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path}/old.db")
    insert = [
        "INSERT INTO users (id, email, created_at) VALUES ('u', 'a@example.com', '2026-12-01 00:00:00')",
        "INSERT INTO conversations (id, user_id, title, created_at, updated_at) "
        "VALUES ('c', 'u', 't', '2026-12-01 00:00:00', '2026-12-01 00:00:00')",
        "INSERT INTO messages (id, conversation_id, role, content, state, created_at) "
        "VALUES ('m', 'c', 'assistant', 'hi', 'complete', '2026-12-01 00:00:00')",
        "INSERT INTO images (id, message_id, conversation_id, user_id, prompt, image_size, width, height, "
        "content_type, size_bytes, path, created_at) "
        "VALUES ('i', 'm', 'c', 'u', 'p', 's', 1, 1, 'image/png', 1, 'i.png', '2026-12-01 00:00:00')",
        "INSERT INTO usage_records (message_id, user_id, conversation_id, prompt_tokens, completion_tokens, "
        "retail_usd, created_at) VALUES ('m', 'u', 'c', 3, 4, '0.0007', '2026-12-01 00:00:00')",
    ]
    try:
        await upgrade(engine, "0003")
        async with engine.begin() as conn:
            for statement in insert:
                await conn.execute(text(statement))
        await upgrade(engine)
        async with engine.begin() as conn:
            for count in (
                "SELECT count(*) FROM messages",
                "SELECT count(*) FROM images",
                "SELECT count(*) FROM usage_records",
            ):
                assert (await conn.execute(text(count))).scalar_one() == 1
            kept = (await conn.execute(text("SELECT retail_usd, conversation_id FROM usage_records"))).one()
            assert tuple(kept) == ("0.0007", "c")
            indexes = (await conn.execute(text("PRAGMA index_list('usage_records')"))).mappings().all()
        assert {"ix_usage_user_created", "ix_usage_conversation"} <= {i["name"] for i in indexes}
    finally:
        await engine.dispose()
