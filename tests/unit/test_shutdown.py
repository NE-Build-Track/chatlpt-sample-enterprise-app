"""Stopping ChatLPT: every wait has a limit, and a reply that outlasts it ends with what is known of it."""

import asyncio
from typing import Any
from uuid import UUID

import pytest

from chatlpt.contracts import NewMessage, NewUser, ReplyChunk, TokenUsage, ToolCall
from chatlpt.runtime import Application
from chatlpt.services import reply_tasks
from chatlpt.testing import (
    FixedClock,
    MemoryImageFiles,
    MemoryStore,
    PlainHasher,
    ScriptedBackend,
    ScriptedImageBackend,
    StaticImagePrices,
    StaticPrices,
)

USAGE = TokenUsage(prompt_tokens=20, completion_tokens=7)


class EndlessReply:
    """A stream that says something and then holds the connection."""

    job_id = UUID(int=77)
    orchestrator_url = "https://orch.test:8935"

    def __init__(self, *chunks: ReplyChunk) -> None:
        self._chunks = chunks

    async def __aiter__(self) -> Any:
        for chunk in self._chunks:
            yield chunk
        await asyncio.Event().wait()


async def asked(app: Application, text: str = "hi") -> tuple[Any, asyncio.Queue[Any]]:
    user = await app.auth.signup(NewUser(email="stop@example.com", password="correct horse"))
    conversation = await app.conversations.create(user)
    return conversation, app.chat.start_reply(user, conversation.id, NewMessage(content=text))


async def until_event(queue: asyncio.Queue[Any], kind: str) -> None:
    while (await asyncio.wait_for(queue.get(), 5)).type != kind:
        pass


async def test_a_reply_that_outlasts_the_stop_is_ended_with_what_is_known(
    application: Application, store: MemoryStore, backend: ScriptedBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reply_tasks, "DRAIN_S", 0.05)

    async def endless(*_: Any, **__: Any) -> EndlessReply:
        return EndlessReply(
            ReplyChunk(kind="content", text="The first words"), ReplyChunk(kind="usage", usage=USAGE)
        )

    monkeypatch.setattr(backend, "open_reply", endless)
    conversation, queue = await asked(application)
    await until_event(queue, "content")
    await asyncio.wait_for(application.chat.drain(), 2)

    reply = next(m for m in await store.list_messages(conversation.id) if m.role == "assistant")
    assert (reply.state, reply.content) == ("uncertain", "The first words")
    assert reply.job_id == EndlessReply.job_id and reply.orchestrator_url == EndlessReply.orchestrator_url
    assert reply.usage == USAGE and reply.retail is None and store.records == {}  # known, and not charged
    assert "stopp" in (reply.error or "")
    assert (await queue.get()).type == "error" and await queue.get() is None  # whoever reads it is told


async def test_a_reply_that_ends_within_the_stop_is_kept_and_charged(
    application: Application, store: MemoryStore, backend: ScriptedBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened, release = asyncio.Event(), asyncio.Event()
    open_reply = backend.open_reply

    async def slow(*args: Any, **kwargs: Any) -> Any:
        opened.set()
        await release.wait()
        return await open_reply(*args, **kwargs)

    monkeypatch.setattr(backend, "open_reply", slow)
    conversation, _ = await asked(application)
    await asyncio.wait_for(opened.wait(), 5)
    asyncio.get_running_loop().call_later(0.05, release.set)
    await application.chat.drain()
    reply = next(m for m in await store.list_messages(conversation.id) if m.role == "assistant")
    assert reply.state == "complete" and len(store.records) == 1


async def test_a_stop_while_a_reply_is_being_written_down_writes_both_the_reply_and_its_charge(
    application: Application, store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The message and its ledger row are two writes: a stop between them must not keep only the first."""
    monkeypatch.setattr(reply_tasks, "DRAIN_S", 0.02)
    record, writing = store.record, asyncio.Event()

    async def slow_record(row: Any) -> None:
        writing.set()
        await asyncio.sleep(0.2)
        await record(row)

    monkeypatch.setattr(store, "record", slow_record)
    conversation, _ = await asked(application)
    await asyncio.wait_for(writing.wait(), 5)
    await application.chat.drain()
    reply = next(m for m in await store.list_messages(conversation.id) if m.role == "assistant")
    assert reply.state == "complete" and [r.message_id for r in store.records.values()] == [reply.id]


async def test_a_stop_while_a_picture_is_drawn_ends_the_reply_that_asked_for_it(
    settings: Any, store: MemoryStore, backend: ScriptedBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reply_tasks, "DRAIN_S", 0.05)
    images = ScriptedImageBackend()
    drawing = asyncio.Event()

    async def endless(*_: Any, **__: Any) -> Any:
        drawing.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(images, "generate", endless)
    app = Application(
        settings,
        store=store,
        backend=backend,
        clock=FixedClock(),
        hasher=PlainHasher(),
        prices=StaticPrices(),
        oauth={},
        image_backend=images,
        image_files=MemoryImageFiles(),
        image_prices=StaticImagePrices(),
    )
    draw = ToolCall(id="c1", name="generate_image", arguments={"prompt": "a fox"})
    backend.script = [
        ReplyChunk(kind="tool_call", tool_call=draw),
        ReplyChunk(kind="usage", usage=USAGE),
        ReplyChunk(kind="done", finish_reason="tool_calls"),
    ]
    conversation, _ = await asked(app, "draw")
    await asyncio.wait_for(drawing.wait(), 5)
    await asyncio.wait_for(app.chat.drain(), 2)
    reply = next(m for m in await store.list_messages(conversation.id) if m.role == "assistant")
    assert (reply.state, reply.kind) == ("uncertain", "tool_call")
    assert reply.job_id == backend.job_ids[0] and reply.usage == USAGE


async def test_the_engine_is_stopped_once_the_replies_limit_has_passed(
    application: Application, backend: ScriptedBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reply_tasks, "DRAIN_S", 0.05)

    async def endless(*_: Any, **__: Any) -> EndlessReply:
        return EndlessReply(ReplyChunk(kind="content", text="x"))

    monkeypatch.setattr(backend, "open_reply", endless)

    class Engine:
        stopped = False

        async def stop(self) -> None:
            self.stopped = True

    engine = Engine()
    monkeypatch.setattr(application, "_engine", engine)
    _, queue = await asked(application)
    await until_event(queue, "content")
    await asyncio.wait_for(application.stop(), 3)
    assert engine.stopped
