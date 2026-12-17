"""Voice calls (plan 09, D32): start, the relay, every ending through one cleanup, and the books."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest

from chatlpt.contracts import Conversation, Message, UsageRecord, User, VoiceCall
from chatlpt.errors import AccessDenied, Conflict, NotFound, ReplyFailed, VoiceRefused
from chatlpt.services import voice as voice_service
from chatlpt.services import voice_relay
from chatlpt.services.conversations import ConversationService
from chatlpt.services.images import ImageService
from chatlpt.services.voice import CLOSE_NORMAL, CLOSE_NOT_WAITING, CLOSE_REFUSED, VoicePolicy, VoiceService
from chatlpt.services.voice_prompt import SEED_CHAR_BUDGET, VOICE_PROMPT, seeded_instructions
from chatlpt.services.voice_relay import CLIENT_FRAME_LIMIT, IMAGE_FAILED, client_event
from chatlpt.testing import (
    FakeClientSocket,
    FakeVoiceBackend,
    FakeVoiceLink,
    FixedClock,
    MemoryImageFiles,
    MemoryStore,
    ScriptedImageBackend,
    StaticImagePrices,
    StaticVoicePrices,
)
from chatlpt.utils import new_id


@dataclass
class Env:
    voice: VoiceService
    store: MemoryStore
    backend: FakeVoiceBackend
    images: ScriptedImageBackend
    clock: FixedClock
    user: User
    conversation: Conversation


def policy(**overrides: Any) -> VoicePolicy:
    values: dict[str, Any] = {
        "enabled": True,
        "users": frozenset(),
        "voice": "af_heart",
        "max_call_s": 120,
        "daily_seconds": 600,
    }
    return VoicePolicy(**(values | overrides))


async def make_env(store: MemoryStore | None = None, **overrides: Any) -> Env:
    store, clock = store or MemoryStore(), FixedClock()
    backend, images = FakeVoiceBackend(), ScriptedImageBackend()
    conversations = ConversationService(store, clock, MemoryImageFiles())
    image_service = ImageService(
        images, MemoryImageFiles(), store, store, StaticImagePrices(), clock, retention=timedelta(days=30)
    )
    voice = VoiceService(
        backend,
        store,
        conversations,
        store,
        StaticVoicePrices(),
        image_service,
        clock,
        policy=policy(**overrides),
    )
    user = User(
        id=new_id(),
        email="caller@example.com",
        display_name="Caller",
        is_admin=False,
        disabled=False,
        created_at=clock.now(),
    )
    await store.create_user(user, None)
    conversation = await conversations.create(user)
    return Env(voice, store, backend, images, clock, user, conversation)


@pytest.fixture
async def env() -> Env:
    return await make_env()


async def until(check: Callable[[], object], steps: int = 500) -> None:
    for _ in range(steps):
        if check():
            return
        await asyncio.sleep(0.001)
    raise AssertionError("condition never held")


Script = Callable[[FakeVoiceLink, FakeClientSocket], Awaitable[None]]


async def run_call(
    env: Env, script: Script, client: FakeClientSocket | None = None
) -> tuple[VoiceCall, FakeVoiceLink, FakeClientSocket]:
    started = await env.voice.start(env.user, env.conversation.id)
    client = client or FakeClientSocket()
    task = asyncio.create_task(env.voice.connect(env.user, started.call.id, client))
    await until(lambda: client.of_type("chatlpt.live"))
    link = env.backend.links[-1]
    await script(link, client)
    await asyncio.wait_for(task, 5)
    ended = await env.store.get_call(started.call.id)
    assert ended is not None
    return ended, link, client


def voice_messages(env: Env) -> list[Message]:
    return sorted(
        (m for m in env.store.messages.values() if m.voice_call_id is not None), key=lambda m: m.created_at
    )


# who may call
async def test_availability_follows_the_flag_the_rollout_list_and_todays_time() -> None:
    off = await make_env(enabled=False)
    assert (await off.voice.availability(off.user)).enabled is False
    listed = await make_env(users=frozenset({"someone-else@example.com"}))
    assert (await listed.voice.availability(listed.user)).enabled is False
    with pytest.raises(AccessDenied):
        await listed.voice.start(listed.user, listed.conversation.id)
    on = await make_env(users=frozenset({"caller@example.com"}), daily_seconds=300, max_call_s=120)
    available = await on.voice.availability(on.user)
    assert available.available and available.max_duration_s == 120 and available.seconds_left_today == 300
    assert available.price is not None and available.price.per_minute == Decimal("0.08")


async def test_start_keeps_the_call_before_answering_and_a_repeat_is_the_same_call(env: Env) -> None:
    first = await env.voice.start(env.user, env.conversation.id)
    assert first.socket_path == f"/api/voice/calls/{first.call.id}/socket"
    assert env.store.calls[first.call.id].state == "starting"
    again = await env.voice.start(env.user, env.conversation.id)
    assert again.call.id == first.call.id
    other = await ConversationService(env.store, env.clock, MemoryImageFiles()).create(env.user)
    with pytest.raises(Conflict):  # one active call per user
        await env.voice.start(env.user, other.id)
    assert env.backend.opened == []  # nothing is paid before the socket


async def test_start_refuses_a_conversation_that_is_not_yours_and_when_voice_is_down(env: Env) -> None:
    with pytest.raises(NotFound):
        await env.voice.start(env.user, new_id())
    env.backend.available = (False, "no runner offers live/voice-agent")
    with pytest.raises(VoiceRefused) as refused:
        await env.voice.start(env.user, env.conversation.id)
    assert refused.value.ending == "unavailable"


# the relay
async def test_a_call_relays_both_ways_keeps_transcripts_once_and_bills_its_live_seconds(env: Env) -> None:
    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        client.say({"type": "input_audio_buffer.append", "audio": "AAAA", "extra": "dropped"})
        client.say({"type": "session.update", "session": {"instructions": "be someone else"}})
        heard = {"type": "conversation.item.input_audio_transcription.completed", "item_id": "u1"}
        link.emit({"type": "input_audio_buffer.speech_stopped"})
        link.emit(heard | {"transcript": "What is the capital of France?"})
        link.emit(heard | {"transcript": "What is the capital of France?"})  # a repeat changes nothing
        link.emit({"type": "response.audio.delta", "delta": "UklG"})
        link.emit({"type": "response.audio_transcript.done", "item_id": "a1", "transcript": "Paris."})
        link.emit({"type": "session.updated", "session": {}})
        await until(lambda: len(client.of_type("chatlpt.message")) == 2)
        env.clock.advance(seconds=30)
        client.say({"type": "chatlpt.hangup"})

    call, link, client = await run_call(env, script)
    assert link.sent == [{"type": "input_audio_buffer.append", "audio": "AAAA"}]  # session.update never sent
    assert [(m.role, m.content) for m in voice_messages(env)] == [
        ("user", "What is the capital of France?"),
        ("assistant", "Paris."),
    ]
    assert "session.updated" not in [e["type"] for e in client.sent]  # session events stay here
    assert client.of_type("response.audio.delta")  # the runner's audio reaches the browser
    assert call.state == "ended" and call.ending == "hangup" and call.seconds == 30
    assert call.first_audio_ms is not None
    assert call.retail is not None and call.retail.amount == Decimal("0.040000")
    assert link.closes >= 1
    [record] = [r for r in env.store.records.values() if r.kind == "voice"]
    assert record.job_id == link.session_id and record.message_id == call.id
    assert record.retail.amount == Decimal("0.040000")
    assert client.of_type("chatlpt.ended")[0]["call"]["ending"] == "hangup"
    assert env.store.conversations[env.conversation.id].title == "What is the capital of France?"


async def test_an_interrupted_answer_keeps_what_was_heard(env: Env) -> None:
    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        link.answer["conversation.item.retrieve"] = lambda event: [
            {
                "type": "conversation.item.retrieved",
                "item": {
                    "id": event["item_id"],
                    "role": "assistant",
                    "content": [{"type": "audio", "transcript": "The capital of"}],
                },
            }
        ]
        link.emit({"type": "response.audio.delta", "item_id": "a1", "delta": "UklG"})
        client.say({"type": "conversation.item.truncate", "item_id": "a1", "audio_end_ms": 640})
        await until(lambda: "conversation.item.truncate" in link.sent_types())
        link.emit({"type": "conversation.item.truncated", "item_id": "a1", "audio_end_ms": 640})
        await until(lambda: client.of_type("chatlpt.message"))
        link.emit(
            {
                "type": "response.audio_transcript.done",
                "item_id": "a1",
                "transcript": "The capital of France.",
            }
        )
        await until(lambda: client.of_type("response.audio_transcript.done"))
        client.say({"type": "chatlpt.hangup"})

    _, link, _ = await run_call(env, script)
    assert "conversation.item.retrieve" in link.sent_types()
    [answer] = voice_messages(env)
    assert answer.content == "The capital of" and answer.finish_reason == "interrupted"


def _answers_truncation(link: FakeVoiceLink, heard: str, after_s: float = 0.02) -> None:
    """The runner's side of a truncate, each answer a network's delay later: it is acknowledged, and a
    retrieve gives the transcript heard."""

    def later(event: dict[str, Any]) -> list[dict[str, Any]]:
        asyncio.get_running_loop().call_later(after_s, link.emit, event)
        return []

    link.answer["conversation.item.truncate"] = lambda event: later(
        {
            "type": "conversation.item.truncated",
            "item_id": event["item_id"],
            "audio_end_ms": event["audio_end_ms"],
        }
    )
    link.answer["conversation.item.retrieve"] = lambda event: later(
        {
            "type": "conversation.item.retrieved",
            "item": {
                "id": event["item_id"],
                "role": "assistant",
                "content": [{"type": "audio", "transcript": heard}],
            },
        }
    )


async def test_hanging_up_mid_answer_keeps_what_was_heard_before_the_call_ends(env: Env) -> None:
    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        _answers_truncation(link, "Paris was founded")
        link.emit({"type": "response.audio.delta", "item_id": "a1", "delta": "UklG"})
        await until(lambda: client.of_type("response.audio.delta"))
        # the page cuts the answer still being spoken, then hangs up at once
        client.say({"type": "conversation.item.truncate", "item_id": "a1", "audio_end_ms": 2400})
        client.say({"type": "chatlpt.hangup"})

    call, link, _ = await run_call(env, script)
    assert call.ending == "hangup"
    assert "conversation.item.retrieve" in link.sent_types()
    [answer] = voice_messages(env)
    assert answer.content == "Paris was founded" and answer.finish_reason == "interrupted"


async def test_a_hang_up_waits_for_the_runners_answer_to_a_cut_only_so_long(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(voice_relay, "TRUNCATE_SETTLE_S", 0.01)

    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        link.emit({"type": "response.audio.delta", "item_id": "a1", "delta": "UklG"})
        await until(lambda: client.of_type("response.audio.delta"))
        client.say({"type": "conversation.item.truncate", "item_id": "a1", "audio_end_ms": 2400})
        client.say({"type": "chatlpt.hangup"})  # the runner never answers the truncate

    call, _, _ = await run_call(env, script)
    assert call.ending == "hangup" and voice_messages(env) == []


def _refuses(event: dict[str, Any]) -> list[dict[str, Any]]:
    error = {"code": "invalid_value", "param": "audio_end_ms", "event_id": event.get("event_id")}
    return [{"type": "error", "error": error}]


@pytest.mark.parametrize("refused", ["conversation.item.truncate", "conversation.item.retrieve"])
async def test_a_cut_the_runner_refuses_does_not_hold_up_the_hang_up(env: Env, refused: str) -> None:
    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        _answers_truncation(link, "never given")
        link.answer[refused] = _refuses
        link.emit({"type": "response.audio.delta", "item_id": "a1", "delta": "UklG"})
        await until(lambda: client.of_type("response.audio.delta"))
        client.say({"type": "conversation.item.truncate", "item_id": "a1", "audio_end_ms": 2400})
        client.say({"type": "chatlpt.hangup"})

    started = asyncio.get_running_loop().time()
    call, _, _ = await run_call(env, script)
    assert call.ending == "hangup" and voice_messages(env) == []
    assert asyncio.get_running_loop().time() - started < voice_relay.TRUNCATE_SETTLE_S / 2


async def test_an_error_about_something_else_does_not_lose_the_answer_being_cut(env: Env) -> None:
    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        _answers_truncation(link, "Paris was founded")
        link.emit({"type": "response.audio.delta", "item_id": "a1", "delta": "UklG"})
        await until(lambda: client.of_type("response.audio.delta"))
        client.say({"type": "conversation.item.truncate", "item_id": "a1", "audio_end_ms": 2400})
        client.say({"type": "chatlpt.hangup"})
        link.emit({"type": "error", "error": {"code": "response_cancel_not_active", "event_id": None}})

    await run_call(env, script)
    [answer] = voice_messages(env)
    assert answer.content == "Paris was founded" and answer.finish_reason == "interrupted"


async def test_the_runners_error_text_is_not_sent_to_the_browser(
    env: Env, caplog: pytest.LogCaptureFixture
) -> None:
    text = "connection refused: http://127.0.0.1:9000/v1"
    failure = {"type": "server_error", "code": "generation_failed", "message": text, "param": None}

    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        link.emit({"type": "error", "error": failure})
        link.emit({"type": "error", "error": "not an object"})
        details = {"type": "failed", "error": failure}
        link.emit({"type": "response.done", "response": {"status": "failed", "status_details": details}})
        link.emit({"type": "response.done", "response": None})
        await until(lambda: len(client.of_type("response.done")) == 2)
        client.say({"type": "chatlpt.hangup"})

    _, _, client = await run_call(env, script)
    assert client.of_type("error") == [] and text not in json.dumps(client.sent)
    assert client.of_type("response.done")[0] == {"type": "response.done", "response": {"status": "failed"}}
    codes = [
        getattr(r, "code", None) for r in caplog.records if getattr(r, "event", "") == "voice.runner_error"
    ]
    assert codes == ["generation_failed", None]
    assert text not in caplog.text


async def test_a_spoken_picture_runs_once_per_runner_call_id_and_the_runner_continues(env: Env) -> None:
    draw = {
        "type": "function_call",
        "call_id": "fc_1",
        "name": "generate_image",
        "arguments": json.dumps({"prompt": "a red fox in snow"}),
    }

    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        link.emit({"type": "response.done", "response": {"output": [draw]}})
        link.emit({"type": "response.done", "response": {"output": [draw]}})  # the same call, again
        await until(lambda: "response.create" in link.sent_types())
        client.say({"type": "chatlpt.hangup"})

    _, link, client = await run_call(env, script)
    assert len(env.images.calls) == 1
    outputs = [e for e in link.sent if e["type"] == "conversation.item.create"]
    assert len(outputs) == 1 and outputs[0]["item"]["call_id"] == "fc_1"
    assert link.sent_types().count("response.create") == 1
    [drawn] = voice_messages(env)
    assert drawn.kind == "tool_call" and drawn.state == "complete"
    assert client.of_type("chatlpt.image")
    kinds = [r.kind for r in env.store.records.values()]
    assert kinds.count("image") == 1 and kinds.count("voice") == 1  # the picture is billed apart


async def test_a_failed_picture_tells_the_model_and_the_browser_without_the_runners_text(env: Env) -> None:
    env.images.fail_with = ReplyFailed("runner at http://10.0.0.9:8935 said 400", payment_sent=True)
    draw = {
        "type": "function_call",
        "call_id": "fc_1",
        "name": "generate_image",
        "arguments": json.dumps({"prompt": "a red fox"}),
    }

    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        link.emit({"type": "response.done", "response": {"output": [draw]}})
        await until(lambda: "response.create" in link.sent_types())
        client.say({"type": "chatlpt.hangup"})

    _, link, client = await run_call(env, script)
    [output] = [e for e in link.sent if e["type"] == "conversation.item.create"]
    assert json.loads(output["item"]["output"]) == {"error": IMAGE_FAILED}
    [drawn] = voice_messages(env)
    assert drawn.state == "failed" and drawn.error == IMAGE_FAILED
    assert "10.0.0.9" not in json.dumps(client.sent, default=str)


async def test_a_picture_that_breaks_unexpectedly_still_answers_the_model(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A full disk is no AppError: the message must still end, and the model must still get its answer."""

    async def full(*_: Any, **__: Any) -> Any:
        raise OSError("no space left on device")

    monkeypatch.setattr(env.images, "generate", full)
    draw = {
        "type": "function_call",
        "call_id": "fc_1",
        "name": "generate_image",
        "arguments": json.dumps({"prompt": "a red fox"}),
    }

    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        link.emit({"type": "response.done", "response": {"output": [draw]}})
        await until(lambda: "response.create" in link.sent_types())
        client.say({"type": "chatlpt.hangup"})

    _, link, _ = await run_call(env, script)
    [answer] = [e for e in link.sent if e["type"] == "conversation.item.create"]
    assert json.loads(answer["item"]["output"]) == {"error": IMAGE_FAILED}
    [kept] = voice_messages(env)
    assert (kept.state, kept.error) == ("failed", IMAGE_FAILED)


async def test_the_voice_setup_carries_the_tool_the_voice_and_the_conversation_so_far(env: Env) -> None:
    await env.store.add_message(
        Message(
            id=new_id(),
            conversation_id=env.conversation.id,
            role="user",
            content="We were talking about foxes.",
            created_at=env.clock.now(),
        )
    )

    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        client.leave()

    call, _, _ = await run_call(env, script)
    [(_, _, setup)] = env.backend.opened
    assert setup.voice == "af_heart" and setup.max_duration_s == 120
    assert [t["name"] for t in setup.tools] == ["generate_image"]
    assert "We were talking about foxes." in setup.instructions
    assert call.ending == "disconnected"


async def test_an_answer_transcribed_before_the_interruption_is_cut_to_what_was_heard(env: Env) -> None:
    heard = {"a1": "The capital of", "a2": "", "a3": ""}  # a2: the runner gives no text; a3: never said

    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        link.answer["conversation.item.retrieve"] = lambda event: [
            {
                "type": "conversation.item.retrieved",
                "item": {
                    "id": event["item_id"],
                    "role": "assistant",
                    "content": [{"type": "audio", "transcript": heard[event["item_id"]]}],
                },
            }
        ]
        link.emit(
            {
                "type": "response.audio_transcript.done",
                "item_id": "a1",
                "transcript": "The capital of France.",
            }
        )
        link.emit(
            {"type": "response.audio_transcript.done", "item_id": "a2", "transcript": "Paris is lovely."}
        )
        await until(lambda: len(client.of_type("chatlpt.message")) == 2)
        for item in ("a3", "a1", "a2"):  # a3's empty answer is read before the two updates are awaited
            link.emit({"type": "conversation.item.truncated", "item_id": item, "audio_end_ms": 640})
        await until(lambda: len(client.of_type("chatlpt.message")) == 4)
        client.say({"type": "chatlpt.hangup"})

    await run_call(env, script)
    kept = {m.content: m.finish_reason for m in voice_messages(env)}
    assert kept == {"The capital of": "interrupted", "Paris is lovely.": "interrupted"}


async def test_a_picture_still_drawing_at_hangup_is_finished_and_kept_without_the_runner(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawing, release = asyncio.Event(), asyncio.Event()
    generate = env.images.generate

    async def slow(*args: Any, **kwargs: Any) -> Any:
        drawing.set()
        await release.wait()
        return await generate(*args, **kwargs)

    monkeypatch.setattr(env.images, "generate", slow)
    draw = {
        "type": "function_call",
        "call_id": "fc_1",
        "name": "generate_image",
        "arguments": json.dumps({"prompt": "a red fox in snow"}),
    }

    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        link.emit({"type": "response.done", "response": {"output": [draw]}})
        await until(drawing.is_set)
        client.say({"type": "chatlpt.hangup"})
        await until(lambda: client.of_type("chatlpt.ended"))
        release.set()  # the call has ended; the picture finishes inside the settle window

    call, link, _ = await run_call(env, script)
    assert call.ending == "hangup"
    assert "conversation.item.create" not in link.sent_types()  # the runner's session is gone
    [drawn] = voice_messages(env)
    assert drawn.kind == "tool_call" and drawn.state == "complete"
    assert [r.kind for r in env.store.records.values()].count("image") == 1  # paid for, so kept


async def test_a_picture_that_outlasts_the_settle_window_is_given_up(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(voice_relay, "TOOL_SETTLE_S", 0.01)

    async def never(*_: Any, **__: Any) -> Any:
        await asyncio.Event().wait()

    monkeypatch.setattr(env.images, "generate", never)
    draw = {
        "type": "function_call",
        "call_id": "fc_1",
        "name": "generate_image",
        "arguments": json.dumps({"prompt": "a red fox"}),
    }

    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        link.emit({"type": "response.done", "response": {"output": [draw]}})
        await until(lambda: client.of_type("chatlpt.message"))
        client.say({"type": "chatlpt.hangup"})

    call, _, _ = await run_call(env, script)
    assert call.ending == "hangup"
    assert "image" not in [r.kind for r in env.store.records.values()]
    assert (await env.voice.start(env.user, env.conversation.id)).call.state == "starting"


async def test_odd_tool_calls_get_a_plain_error_and_draw_nothing(env: Env) -> None:
    output: list[object] = [
        "not an item",
        {"type": "message"},
        {"type": "function_call", "name": "generate_image", "arguments": "{}"},  # no call id
        {"type": "function_call", "call_id": "fc_1", "name": "play_music", "arguments": "{}"},
        {"type": "function_call", "call_id": "fc_2", "name": "generate_image", "arguments": "{not json"},
    ]

    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        link.emit({"type": "response.done", "response": {"output": output}})
        await until(lambda: link.sent_types().count("response.create") == 2)
        client.say({"type": "chatlpt.hangup"})

    _, link, _ = await run_call(env, script)
    answers = {
        e["item"]["call_id"]: json.loads(e["item"]["output"])
        for e in link.sent
        if e["type"] == "conversation.item.create"
    }
    assert answers == {
        "fc_1": {"error": "There is no tool named play_music."},
        "fc_2": {"error": "generate_image needs a prompt."},
    }
    assert env.images.calls == []


async def test_a_call_draws_at_most_three_pictures(env: Env) -> None:
    def draw(n: int) -> dict[str, object]:
        return {
            "type": "function_call",
            "call_id": f"fc_{n}",
            "name": "generate_image",
            "arguments": json.dumps({"prompt": f"picture {n}"}),
        }

    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        def answered(count: int) -> Callable[[], bool]:
            return lambda: link.sent_types().count("response.create") == count

        for n in range(1, 5):  # one at a time: each answer comes back before the next call
            link.emit({"type": "response.done", "response": {"output": [draw(n)]}})
            await until(answered(n))
        client.say({"type": "chatlpt.hangup"})

    _, link, _ = await run_call(env, script)
    assert len(env.images.calls) == 3
    last = [e for e in link.sent if e["type"] == "conversation.item.create"][-1]
    assert last["item"]["call_id"] == "fc_4"
    assert json.loads(last["item"]["output"])["error"].startswith("That is enough pictures")


# endings
async def test_the_engines_own_ending_is_the_calls(env: Env) -> None:
    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        link.hang_up("funding_stopped")

    call, _, client = await run_call(env, script)
    assert call.ending == "funding_stopped"
    assert client.closed is not None and client.closed[1] == "funding_stopped"


@pytest.mark.parametrize(("side", "ending"), [("client", "disconnected"), ("runner", "interrupted")])
async def test_a_relay_side_that_fails_ends_the_call_and_names_which(
    env: Env, side: str, ending: str
) -> None:
    async def broken() -> str | None:
        raise RuntimeError("the socket broke")

    client = FakeClientSocket()
    if side == "client":
        client.receive = broken  # type: ignore[method-assign]
    else:
        env.backend.on_open = lambda link: setattr(link, "receive", broken)

    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        return None

    call, link, client = await run_call(env, script, client)
    assert call.ending == ending
    assert link.closes >= 1  # funding stopped
    assert client.of_type("chatlpt.ended")


async def test_hanging_up_while_the_session_opens_ends_the_call_once_it_is_open(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    opening, release = asyncio.Event(), asyncio.Event()
    open_link = env.backend.open

    async def slow_open(*args: Any, **kwargs: Any) -> FakeVoiceLink:
        opening.set()
        await release.wait()
        return await open_link(*args, **kwargs)

    monkeypatch.setattr(env.backend, "open", slow_open)
    started = await env.voice.start(env.user, env.conversation.id)
    client = FakeClientSocket()
    task = asyncio.create_task(env.voice.connect(env.user, started.call.id, client))
    await until(opening.is_set)
    hangup = asyncio.create_task(env.voice.end(env.user, started.call.id))
    await asyncio.sleep(0.01)  # the hang-up is asked for while the session is still opening
    release.set()
    await asyncio.wait_for(task, 5)
    assert (await hangup).ending == "hangup"
    assert env.backend.links[0].closes >= 1  # the session that did open is closed


class YieldingStore(MemoryStore):
    """A store that lets other tasks run around every read and write of a call, as a database does."""

    async def get_call(self, call_id: UUID) -> VoiceCall | None:
        await asyncio.sleep(0)
        call = await super().get_call(call_id)
        await asyncio.sleep(0)
        return call

    async def update_call(self, call: VoiceCall) -> None:
        await asyncio.sleep(0)
        await super().update_call(call)

    async def end_call(self, call: VoiceCall, record: UsageRecord | None) -> None:
        await asyncio.sleep(0)
        await super().end_call(call, record)


@pytest.mark.parametrize("ender", ["hangup", "expiry", "shutdown"])
@pytest.mark.parametrize("head_start", range(16))
async def test_a_call_ended_while_its_socket_connects_never_outlives_its_row(
    ender: str, head_start: int
) -> None:
    """The socket arrives and something else ends the call, at every distance from each other: the call
    either never opens a session, or its one session is closed and billed."""
    env = await make_env(YieldingStore(), connect_timeout_s=0 if ender == "expiry" else 30)
    started = await env.voice.start(env.user, env.conversation.id)
    client = FakeClientSocket()

    async def ends() -> None:
        if ender == "hangup":
            await env.voice.end(env.user, started.call.id)
        elif ender == "shutdown":
            await env.voice.drain()

    async def connects() -> None:
        await env.voice.connect(env.user, started.call.id, client)

    first, second = (ends, connects) if head_start % 2 else (connects, ends)
    tasks = [asyncio.create_task(first())]
    for _ in range(head_start // 2):
        await asyncio.sleep(0)
    tasks.append(asyncio.create_task(second()))
    await until(lambda: client.closed is not None or env.store.calls[started.call.id].state == "live")
    if ender == "expiry" and client.closed is None:
        client.say({"type": "chatlpt.hangup"})  # the socket won: the watchdog must leave the call alone
    await asyncio.wait_for(asyncio.gather(*tasks), 5)

    call = env.store.calls[started.call.id]
    assert call.state == "ended" and client.closed is not None
    assert len(env.backend.links) <= 1 and all(link.closes for link in env.backend.links)
    assert [r.job_id for r in env.store.records.values()] == [link.session_id for link in env.backend.links]
    assert call.session_id == (env.backend.links[0].session_id if env.backend.links else None)
    if env.backend.links:
        assert call.ending != "never_connected"


async def test_hanging_up_before_the_session_opens_pays_for_nothing(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    reading, release = asyncio.Event(), asyncio.Event()
    list_messages = env.store.list_messages

    async def slow_messages(conversation_id: UUID) -> list[Message]:
        reading.set()
        await release.wait()
        return await list_messages(conversation_id)

    monkeypatch.setattr(env.store, "list_messages", slow_messages)
    started = await env.voice.start(env.user, env.conversation.id)
    client = FakeClientSocket()
    task = asyncio.create_task(env.voice.connect(env.user, started.call.id, client))
    await until(reading.is_set)
    hangup = asyncio.create_task(env.voice.end(env.user, started.call.id))
    await asyncio.sleep(0.01)  # the hang-up is asked for before anything is paid
    release.set()
    await asyncio.wait_for(task, 5)
    ended = await hangup
    assert ended.ending == "hangup" and ended.session_id is None
    assert env.backend.opened == []
    assert client.closed == (CLOSE_NORMAL, "hangup")


async def test_a_session_that_opens_after_shutdown_gave_up_on_it_is_closed(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    opening, release = asyncio.Event(), asyncio.Event()
    open_link = env.backend.open

    async def slow_open(*args: Any, **kwargs: Any) -> FakeVoiceLink:
        opening.set()
        await release.wait()
        return await open_link(*args, **kwargs)

    monkeypatch.setattr(env.backend, "open", slow_open)
    monkeypatch.setattr(voice_service, "DRAIN_S", 0.01)
    started = await env.voice.start(env.user, env.conversation.id)
    client = FakeClientSocket()
    task = asyncio.create_task(env.voice.connect(env.user, started.call.id, client))
    await until(opening.is_set)
    await env.voice.drain()
    assert env.store.calls[started.call.id].state == "ended"
    release.set()
    await asyncio.wait_for(task, 5)
    call = env.store.calls[started.call.id]
    assert call.state == "ended" and call.ending == "engine_stopped"  # not live again
    assert env.backend.links[0].closes >= 1
    assert client.of_type("chatlpt.live") == [] and client.closed is not None


async def test_a_call_whose_ending_cannot_be_written_is_ended_at_the_next_start(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        env.clock.advance(seconds=30)
        client.say({"type": "chatlpt.hangup"})

    async def fails(call: VoiceCall, record: UsageRecord | None) -> None:
        raise RuntimeError("the disk is full")

    with monkeypatch.context() as broken:
        broken.setattr(env.store, "end_call", fails)
        with pytest.raises(RuntimeError):
            await run_call(env, script)
    [call] = env.store.calls.values()
    assert call.state == "live" and call.retail is None and env.store.records == {}  # neither, not one
    assert env.backend.links[0].closes >= 1  # funding stopped all the same
    assert await env.voice.reconcile() == 1
    ended = env.store.calls[call.id]
    [record] = env.store.records.values()
    assert ended.state == "ended" and record.retail == ended.retail and record.job_id == ended.session_id


async def test_the_wall_clock_cap_ends_a_silent_call() -> None:
    env = await make_env(max_call_s=1)

    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        return  # silence

    call, _, _ = await run_call(env, script)
    assert call.ending == "max_duration"


async def test_a_refused_open_ends_the_call_with_its_reason_and_bills_nothing(env: Env) -> None:
    env.backend.refuse = VoiceRefused("busy", "Voice is busy right now. Try again in a minute.")
    started = await env.voice.start(env.user, env.conversation.id)
    client = FakeClientSocket()
    await env.voice.connect(env.user, started.call.id, client)
    call = env.store.calls[started.call.id]
    assert call.ending == "busy" and call.session_id is None and call.retail is None
    assert client.closed == (CLOSE_REFUSED, "busy")
    assert client.of_type("chatlpt.ended")[0]["message"].startswith("Voice is busy")
    assert [r for r in env.store.records.values() if r.kind == "voice"] == []
    assert (await env.voice.start(env.user, env.conversation.id)).call.id != call.id  # free to retry


async def test_a_second_socket_and_another_users_socket_are_refused(env: Env) -> None:
    started = await env.voice.start(env.user, env.conversation.id)
    first = FakeClientSocket()
    task = asyncio.create_task(env.voice.connect(env.user, started.call.id, first))
    await until(lambda: first.of_type("chatlpt.live"))
    second = FakeClientSocket()
    await env.voice.connect(env.user, started.call.id, second)
    assert second.closed is not None and second.closed[0] == CLOSE_NOT_WAITING
    stranger = env.user.model_copy(update={"id": new_id()})
    with pytest.raises(NotFound):
        await env.voice.connect(stranger, started.call.id, FakeClientSocket())
    with pytest.raises(NotFound):
        await env.voice.end(stranger, started.call.id)
    ended = await env.voice.end(env.user, started.call.id)
    await asyncio.wait_for(task, 5)
    assert ended.ending == "hangup"


async def test_a_started_call_without_a_socket_ends_never_connected() -> None:
    env = await make_env(connect_timeout_s=0.01)
    started = await env.voice.start(env.user, env.conversation.id)
    await until(lambda: env.store.calls[started.call.id].state == "ended")
    assert env.store.calls[started.call.id].ending == "never_connected"
    assert env.backend.opened == []


async def test_hanging_up_before_the_socket_ends_the_call_and_twice_is_harmless(env: Env) -> None:
    started = await env.voice.start(env.user, env.conversation.id)
    first = await env.voice.end(env.user, started.call.id)
    second = await env.voice.end(env.user, started.call.id)
    assert first.ending == second.ending == "hangup"
    client = FakeClientSocket()
    await env.voice.connect(env.user, started.call.id, client)
    assert client.closed is not None and client.closed[0] == CLOSE_NOT_WAITING


async def test_a_restart_closes_and_ends_the_calls_it_left(env: Env) -> None:
    session_id = new_id()
    left = VoiceCall(
        id=new_id(),
        user_id=env.user.id,
        conversation_id=env.conversation.id,
        state="live",
        session_id=session_id,
        max_duration_s=120,
        voice="af_heart",
        created_at=env.clock.now(),
        live_at=env.clock.now(),
    )
    await env.store.add_call(left)
    env.clock.advance(hours=3)  # the process was down: nobody knows how long the call really ran
    assert await env.voice.reconcile() == 1
    ended = env.store.calls[left.id]
    assert ended.ending == "abandoned" and ended.seconds == 0
    assert await env.store.voice_seconds(env.user.id, left.created_at) == 0  # nor is it off their daily time
    assert env.backend.closed == [(env.user.id, session_id)]
    [record] = [r for r in env.store.records.values() if r.kind == "voice"]
    assert (
        record.retail.amount == 0 and ended.retail == record.retail
    )  # our crash is not the customer's to pay
    assert record.job_id == session_id  # and what the network charged can still be found


async def test_a_close_that_fails_still_ends_the_call_and_frees_the_user(env: Env) -> None:
    left = VoiceCall(
        id=new_id(),
        user_id=env.user.id,
        conversation_id=env.conversation.id,
        state="live",
        session_id=new_id(),
        max_duration_s=120,
        voice="af_heart",
        created_at=env.clock.now(),
        live_at=env.clock.now(),
    )
    await env.store.add_call(left)

    async def refuse(user_id: object, session_id: object) -> None:
        raise RuntimeError("the engine is unreachable")

    env.backend.close = refuse  # type: ignore[method-assign]
    assert await env.voice.reconcile() == 1
    assert env.store.calls[left.id].ending == "abandoned"
    started = await env.voice.start(env.user, env.conversation.id)  # not refused as busy
    assert started.call.state == "starting"


async def test_a_socket_closed_by_the_servers_shutdown_ends_the_call_as_the_engine_stopping(env: Env) -> None:
    started = await env.voice.start(env.user, env.conversation.id)
    client = FakeClientSocket()
    task = asyncio.create_task(env.voice.connect(env.user, started.call.id, client))
    await until(lambda: client.of_type("chatlpt.live"))
    client.leave(restarting=True)  # the ASGI server closes every socket (1012) before the app's shutdown
    await asyncio.wait_for(task, 5)
    assert env.store.calls[started.call.id].ending == "engine_stopped"
    assert env.backend.links[0].closes >= 1


async def test_shutdown_drains_a_live_call_with_the_engines_reason(env: Env) -> None:
    started = await env.voice.start(env.user, env.conversation.id)
    client = FakeClientSocket()
    task = asyncio.create_task(env.voice.connect(env.user, started.call.id, client))
    await until(lambda: client.of_type("chatlpt.live"))
    await env.voice.drain()
    await asyncio.wait_for(task, 5)
    assert env.store.calls[started.call.id].ending == "engine_stopped"
    assert env.backend.links[0].closes >= 1


async def test_shutdown_is_bounded_when_a_session_does_not_close(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(voice_service, "DRAIN_S", 0.05)
    monkeypatch.setattr(voice_service, "GIVE_UP_S", 0.05)

    async def hangs(*_: Any) -> None:
        await asyncio.Event().wait()

    started = await env.voice.start(env.user, env.conversation.id)
    client = FakeClientSocket()
    task = asyncio.create_task(env.voice.connect(env.user, started.call.id, client))
    await until(lambda: client.of_type("chatlpt.live"))
    monkeypatch.setattr(env.backend.links[0], "close", hangs)
    await asyncio.wait_for(env.voice.drain(), 1)  # the next start ends the row: ``abandoned``, not charged
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("cut", ["while the session closes", "once the call has ended"])
async def test_a_picture_still_drawn_at_shutdown_is_waited_for_then_ended(
    env: Env, monkeypatch: pytest.MonkeyPatch, cut: str
) -> None:
    """The server cancels the socket's handler before the app stops, so the drain waits for the picture."""
    monkeypatch.setattr(voice_service, "DRAIN_S", 0.1)

    async def never(*_: Any, **__: Any) -> Any:
        await asyncio.Event().wait()

    monkeypatch.setattr(env.images, "generate", never)
    draw = {
        "type": "function_call",
        "call_id": "fc_1",
        "name": "generate_image",
        "arguments": json.dumps({"prompt": "a red fox"}),
    }
    started = await env.voice.start(env.user, env.conversation.id)
    client = FakeClientSocket()
    task = asyncio.create_task(env.voice.connect(env.user, started.call.id, client))
    await until(lambda: client.of_type("chatlpt.live"))
    env.backend.links[0].emit({"type": "response.done", "response": {"output": [draw]}})
    await until(lambda: client.of_type("chatlpt.message"))
    closing, link = asyncio.Event(), env.backend.links[0]
    close = link.close

    async def slow_close() -> None:
        closing.set()
        await asyncio.sleep(0.02)
        await close()

    monkeypatch.setattr(link, "close", slow_close)
    client.leave(restarting=True)
    if cut == "while the session closes":
        await asyncio.wait_for(closing.wait(), 1)
    else:
        await until(lambda: env.store.calls[started.call.id].state == "ended")
    task.cancel()  # uvicorn's own limit has passed
    await asyncio.wait_for(env.voice.drain(), 1)
    await asyncio.gather(task, return_exceptions=True)
    assert env.store.calls[started.call.id].ending == "engine_stopped"
    [kept] = voice_messages(env)
    assert kept.state == "uncertain"


async def test_todays_voice_time_bounds_the_next_call() -> None:
    env = await make_env(daily_seconds=60, max_call_s=120)

    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        env.clock.advance(seconds=55)
        client.say({"type": "chatlpt.hangup"})

    await run_call(env, script)
    assert (await env.voice.availability(env.user)).available is False
    with pytest.raises(VoiceRefused) as refused:
        await env.voice.start(env.user, env.conversation.id)
    assert refused.value.ending == "quota"


# the browser's events
def test_only_listed_browser_events_reach_the_runner_and_only_their_fields() -> None:
    assert client_event({"type": "input_audio_buffer.append", "audio": "AA", "x": 1}) == {
        "type": "input_audio_buffer.append",
        "audio": "AA",
    }
    assert client_event({"type": "response.cancel", "response_id": "r"}) == {"type": "response.cancel"}
    truncate = {"type": "conversation.item.truncate", "item_id": "a1", "content_index": 0, "audio_end_ms": 5}
    assert client_event(truncate) == truncate
    assert client_event(truncate | {"audio_end_ms": -1}) is None
    assert client_event(truncate | {"audio_end_ms": True}) is None
    for refused in ("session.update", "response.create", "conversation.item.create", None):
        assert client_event({"type": refused}) is None


async def test_an_oversized_frame_is_refused_and_the_call_goes_on(env: Env) -> None:
    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        client.say("x" * (CLIENT_FRAME_LIMIT + 1))
        client.say({"type": "input_audio_buffer.commit"})
        await until(lambda: link.sent)
        client.say({"type": "chatlpt.hangup"})

    _, link, client = await run_call(env, script)
    assert link.sent == [{"type": "input_audio_buffer.commit"}]
    assert client.of_type("chatlpt.error")


async def test_frames_that_are_not_json_objects_are_skipped_on_both_sides(env: Env) -> None:
    transcribed = "conversation.item.input_audio_transcription.completed"

    async def script(link: FakeVoiceLink, client: FakeClientSocket) -> None:
        client.say("not json")
        client.say("[1, 2]")
        link.emit("not json")
        link.emit("[1, 2]")
        link.emit({"type": transcribed, "transcript": "no item id"})
        link.emit({"type": transcribed, "item_id": "u0", "transcript": 7})
        link.emit({"type": transcribed, "item_id": "u1", "transcript": "Hello there"})
        await until(lambda: client.of_type("chatlpt.message"))
        client.say({"type": "input_audio_buffer.commit"})
        await until(lambda: link.sent)
        client.say({"type": "chatlpt.hangup"})

    call, link, _ = await run_call(env, script)
    assert call.ending == "hangup"
    assert link.sent == [{"type": "input_audio_buffer.commit"}]
    assert [m.content for m in voice_messages(env)] == ["Hello there"]


def test_the_seeded_conversation_is_bounded_and_keeps_the_newest_turns() -> None:
    now = FixedClock().now()
    conversation_id = new_id()
    messages = [
        Message(
            id=new_id(),
            conversation_id=conversation_id,
            role="user" if i % 2 == 0 else "assistant",
            content=f"turn {i} " + "word " * 200,
            created_at=now + timedelta(seconds=i),
        )
        for i in range(40)
    ]
    text = seeded_instructions(messages, tools=False)
    assert text.startswith(VOICE_PROMPT)
    assert len(text) < len(VOICE_PROMPT) + SEED_CHAR_BUDGET + 200
    assert "turn 39" in text and "turn 0 " not in text


async def test_a_call_whose_conversation_went_away_ends_and_frees_the_user(env: Env) -> None:
    started = await env.voice.start(env.user, env.conversation.id)
    await env.store.delete_conversation(env.conversation.id)
    client = FakeClientSocket()
    await env.voice.connect(env.user, started.call.id, client)
    assert env.store.calls[started.call.id].ending == "setup_failed"
    assert env.backend.opened == [] and client.closed is not None
    fresh = await ConversationService(env.store, env.clock, MemoryImageFiles()).create(env.user)
    assert (await env.voice.start(env.user, fresh.id)).call.state == "starting"


async def test_a_failure_after_the_session_opened_still_closes_it(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = env.store.update_call

    async def fails_going_live(call: VoiceCall) -> None:
        if call.state == "live":
            raise RuntimeError("the database went away")
        await real(call)

    monkeypatch.setattr(env.store, "update_call", fails_going_live)
    started = await env.voice.start(env.user, env.conversation.id)
    client = FakeClientSocket()
    await env.voice.connect(env.user, started.call.id, client)
    assert env.backend.links[0].closes >= 1  # funding stopped
    assert env.store.calls[started.call.id].state == "ended"
    assert client.of_type("chatlpt.ended")
