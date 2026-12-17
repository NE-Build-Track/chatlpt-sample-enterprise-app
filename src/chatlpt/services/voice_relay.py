"""One live voice call: the browser's socket and the runner's, relayed both ways (plan 09, D32).

The browser speaks a short list of OpenAI Realtime events, each rewritten before it reaches the runner, so
nothing else (a new session, other instructions, other tools) can be sent on the user's paid session. The
runner's audio, transcript and turn events go back to the browser as the runner sent them; its session
events and its errors, whose text can name its address, stay here. ChatLPT adds its own events, all named
``chatlpt.*``.

Transcripts are kept as conversation messages, once each: a message's id is derived from the call and the
runner's item id, so a repeated event changes nothing. A reply the user talked over is truncated by the
browser at what it played; the runner then gives the item's transcript up to that point, and the message
keeps that and is marked ``interrupted``. The browser cuts the reply being spoken when it hangs up, too, so
a hang-up waits a moment for the runner's answer before the call ends.

The ``generate_image`` tool runs ChatLPT's own image service, at most once per runner call id.
"""

import asyncio
import contextlib
import json
import logging
import time
from typing import Any
from uuid import uuid5

from chatlpt.contracts import (
    Conversation,
    Message,
    Role,
    ToolCall,
    User,
    VoiceCall,
    VoiceEnding,
)
from chatlpt.errors import AppError
from chatlpt.protocols import ClientSocket, Clock, ConversationStore, VoiceLink
from chatlpt.services.conversations import NEW_TITLE, title_from
from chatlpt.services.history import GENERATE_IMAGE
from chatlpt.services.images import ImageService

_LOG = logging.getLogger(__name__)
CLIENT_FRAME_LIMIT = 256 * 1024  # ~2.7 s of 24 kHz PCM16 as base64; the browser sends ~100 ms frames
MAX_IMAGES_PER_CALL = 3
TOOL_SETTLE_S = 90.0  # a picture being drawn when the call ends is finished and kept, within this
TRUNCATE_SETTLE_S = 3.0  # at hang-up, what was heard of a reply the browser cut is kept, within this
HANGUP = "chatlpt.hangup"
IMAGE_FAILED = "The picture could not be made."
GIVEN_UP = "The call ended before the picture was made."
_FORWARDED = ("input_audio_buffer.", "conversation.item.", "response.")
_BARE = frozenset({"input_audio_buffer.commit", "input_audio_buffer.clear", "response.cancel"})


def chatlpt_event(kind: str, **fields: Any) -> str:
    """A ChatLPT event for the browser; contracts are serialized as JSON."""
    body = {k: v.model_dump(mode="json") if hasattr(v, "model_dump") else v for k, v in fields.items()}
    return json.dumps({"type": f"chatlpt.{kind}", **body})


def client_event(event: dict[str, Any]) -> dict[str, Any] | None:
    """The browser's event as the runner may receive it, or None: only these, only these fields."""
    kind = event.get("type")
    if kind == "input_audio_buffer.append":
        audio = event.get("audio")
        return {"type": kind, "audio": audio} if isinstance(audio, str) and audio else None
    if kind in _BARE:
        return {"type": kind}
    if kind == "conversation.item.truncate":
        item_id, index, end = event.get("item_id"), event.get("content_index", 0), event.get("audio_end_ms")
        if isinstance(item_id, str) and 0 < len(item_id) <= 128 and _count(index) and _count(end):
            return {"type": kind, "item_id": item_id, "content_index": index, "audio_end_ms": end}
    return None


def _count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _for_browser(event: dict[str, Any], raw: str) -> str | None:
    """The runner's event as the browser may have it, or None."""
    kind = event.get("type")
    if not isinstance(kind, str) or not kind.startswith(_FORWARDED):
        return None
    response = event.get("response")
    if isinstance(response, dict) and "status_details" in response:  # why it failed, in the runner's words
        return json.dumps(event | {"response": {k: v for k, v in response.items() if k != "status_details"}})
    return raw


class VoiceRelay:
    def __init__(
        self,
        call: VoiceCall,
        user: User,
        conversation: Conversation,
        link: VoiceLink,
        client: ClientSocket,
        messages: ConversationStore,
        images: ImageService,
        clock: Clock,
    ) -> None:
        self._call = call
        self._user = user
        self._conversation = conversation
        self._link = link
        self._client = client
        self._messages = messages
        self._images = images
        self._clock = clock
        self._stop = asyncio.Event()
        self._stop_ending: VoiceEnding = "hangup"
        self._tool_ids: set[str] = set()
        self._tools: set[asyncio.Task[None]] = set()
        self._cut: dict[str, asyncio.Event] = {}  # replies the browser cut, until what was heard is kept
        self._turn_ended: float | None = None
        self._ended = False
        self.first_audio_ms: int | None = None

    def stop(self, ending: VoiceEnding) -> None:
        """End the call from outside (the end route, or shutdown). The first reason given is kept."""
        if not self._stop.is_set():
            self._stop_ending = ending
            self._stop.set()

    async def run(self, limit_s: float, limit_ending: VoiceEnding) -> VoiceEnding:
        """Relay until one side ends the call or its time is up; returns why. Closes nothing."""
        if self._stop.is_set():
            return self._stop_ending
        named = {
            "stop": self._stopped(),
            "client": self._from_client(),
            "limit": self._after(limit_s, limit_ending),
            "runner": self._from_runner(),
        }
        tasks = {name: asyncio.create_task(work, name=f"voice-{name}") for name, work in named.items()}
        try:
            await asyncio.wait(tasks.values(), return_when=asyncio.FIRST_COMPLETED)
        finally:
            self._ended = True
            for task in tasks.values():
                task.cancel()
            await asyncio.gather(*tasks.values(), return_exceptions=True)
        for name, task in tasks.items():  # in order: a hangup outranks the socket closing it caused
            if task.cancelled() or not task.done():
                continue
            error = task.exception()
            if error is None:
                return task.result()
            _LOG.error(
                "voice relay failed",
                exc_info=error,
                extra={"event": "voice.relay_failed", "call_id": str(self._call.id), "side": name},
            )
            return "disconnected" if name == "client" else "interrupted"
        return "interrupted"

    async def settle(self) -> None:
        """Let a picture being drawn finish and be kept; it was paid for. Then give up on the rest."""
        if not self._tools:
            return
        tools = set(self._tools)
        try:
            await asyncio.wait(tools, timeout=TOOL_SETTLE_S)
        finally:  # also when a shutdown gives up on this: each then says how its picture ended
            for task in tools:
                task.cancel()  # nothing to one that is done
            await asyncio.gather(*tools, return_exceptions=True)

    async def _kept_what_was_heard(self) -> None:
        """Wait for the runner's answer to the browser's last cuts, so what was heard is kept; not long."""
        waiting = [cut.wait() for cut in self._cut.values()]
        if waiting:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(asyncio.gather(*waiting), TRUNCATE_SETTLE_S)

    async def _stopped(self) -> VoiceEnding:
        await self._stop.wait()
        return self._stop_ending

    @staticmethod
    async def _after(seconds: float, ending: VoiceEnding) -> VoiceEnding:
        await asyncio.sleep(seconds)
        return ending

    async def _from_client(self) -> VoiceEnding:
        while (frame := await self._client.receive()) is not None:
            if len(frame) > CLIENT_FRAME_LIMIT:
                await self._client.send(chatlpt_event("error", message="That frame is too large."))
                continue
            try:
                event = json.loads(frame)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get("type") == HANGUP:
                await self._kept_what_was_heard()
                return "hangup"
            clean = client_event(event)
            if clean is not None:
                if clean["type"] == "conversation.item.truncate":
                    self._cut.setdefault(clean["item_id"], asyncio.Event())
                    clean["event_id"] = clean["item_id"]  # an error names the event it answers by this
                await self._to_runner(clean)
        # the server's own shutdown closes the browser's socket before the app hears of the stop
        return "engine_stopped" if self._client.restarting else "disconnected"

    async def _from_runner(self) -> VoiceEnding:
        while (raw := await self._link.receive()) is not None:
            try:
                event = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            await self._on_runner(event)
            if (forwarded := _for_browser(event, raw)) is not None:
                await self._client.send(forwarded)
        return self._link.ending or "closed"

    async def _on_runner(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        item_id = event.get("item_id")
        if kind == "input_audio_buffer.speech_stopped":
            self._turn_ended = time.monotonic()
        elif kind == "response.audio.delta" and self.first_audio_ms is None and self._turn_ended is not None:
            self.first_audio_ms = round((time.monotonic() - self._turn_ended) * 1000)
        elif kind == "conversation.item.input_audio_transcription.completed":
            await self._keep("user", item_id, event.get("transcript"))
        elif kind == "response.audio_transcript.done":
            await self._keep("assistant", item_id, event.get("transcript"))
        elif kind == "conversation.item.truncated" and isinstance(item_id, str):
            # the runner's truncated event has no text; ask for the item, which has what was played
            await self._to_runner(
                {"type": "conversation.item.retrieve", "item_id": item_id, "event_id": item_id}
            )
        elif kind == "conversation.item.retrieved":
            item = event.get("item")
            if isinstance(item, dict) and item.get("role") == "assistant":
                spoken = " ".join(
                    str(part.get("transcript") or part.get("text") or "")
                    for part in item.get("content") or []
                    if isinstance(part, dict)
                )
                await self._keep("assistant", item.get("id"), spoken, interrupted=True)
                self._settled(item.get("id"))
        elif kind == "response.done":
            self._tool_calls(event.get("response"))
        elif kind == "error":
            error = event.get("error")
            error = error if isinstance(error, dict) else {}
            _LOG.warning(
                "voice runner error",  # its message is in the runner's own log, under its session
                extra={
                    "event": "voice.runner_error",
                    "call_id": str(self._call.id),
                    "code": error.get("code"),
                    "param": error.get("param"),
                },
            )
            self._settled(error.get("event_id"))  # a refused cut has nothing more to wait for

    def _settled(self, item_id: object) -> None:
        """The runner answered the cut of this reply, if the browser cut it."""
        if isinstance(item_id, str) and (cut := self._cut.pop(item_id, None)) is not None:
            cut.set()

    async def _keep(
        self, role: Role, item_id: object, transcript: object, *, interrupted: bool = False
    ) -> None:
        """Keep one transcript as a message, once per runner item (an interruption updates it)."""
        if not isinstance(item_id, str) or not item_id or not isinstance(transcript, str):
            return
        text = transcript.strip()
        message_id = uuid5(self._call.id, f"{role}:{item_id}")
        existing = await self._messages.get_message(message_id)
        if existing is not None:
            if not interrupted or existing.finish_reason == "interrupted":
                return
            # what was heard; a runner that gives no text for it leaves the answer whole, marked
            heard = text or existing.content
            message = existing.model_copy(update={"content": heard, "finish_reason": "interrupted"})
            await self._messages.update_message(message)
        else:
            if not text:
                return
            message = Message(
                id=message_id,
                conversation_id=self._conversation.id,
                role=role,
                content=text,
                finish_reason="interrupted" if interrupted else None,
                voice_call_id=self._call.id,
                created_at=self._clock.now(),
            )
            await self._messages.add_message(message)
            await self._touch(text if role == "user" else None)
        await self._client.send(chatlpt_event("message", message=message))

    async def _touch(self, user_text: str | None) -> None:
        now = self._clock.now()
        if user_text and self._conversation.title == NEW_TITLE:
            title = title_from(user_text)
            await self._messages.rename_conversation(self._conversation.id, title, now)
            self._conversation = self._conversation.model_copy(update={"title": title})
        else:
            await self._messages.touch_conversation(self._conversation.id, now)

    def _tool_calls(self, response: object) -> None:
        output = response.get("output") if isinstance(response, dict) else None
        for item in output if isinstance(output, list) else []:
            if not isinstance(item, dict) or item.get("type") != "function_call":
                continue
            call_id = item.get("call_id")
            if not isinstance(call_id, str) or not call_id or call_id in self._tool_ids:
                continue  # the runner's call id: one run per call, however often it is repeated
            self._tool_ids.add(call_id)
            task = asyncio.create_task(self._tool(call_id, item.get("name"), item.get("arguments")))
            self._tools.add(task)
            task.add_done_callback(self._tools.discard)

    async def _tool(self, call_id: str, name: object, raw_arguments: object) -> None:
        try:
            arguments = json.loads(raw_arguments) if isinstance(raw_arguments, str) else {}
        except ValueError:
            arguments = {}
        arguments = arguments if isinstance(arguments, dict) else {}
        prompt = str(arguments.get("prompt") or "").strip()
        if name != GENERATE_IMAGE.name:
            output: dict[str, Any] = {"error": f"There is no tool named {name}."}
        elif not prompt:
            output = {"error": "generate_image needs a prompt."}
        elif len(self._tool_ids) > MAX_IMAGES_PER_CALL:
            output = {"error": "That is enough pictures for one call. Offer to keep talking instead."}
        else:
            output = await self._draw(call_id, arguments, prompt)
        if self._ended:
            return  # the runner's session is gone; the picture, if any, is kept
        await self._to_runner(
            {
                "type": "conversation.item.create",
                "item": {"type": "function_call_output", "call_id": call_id, "output": json.dumps(output)},
            }
        )
        await self._to_runner({"type": "response.create"})

    async def _draw(self, call_id: str, arguments: dict[str, Any], prompt: str) -> dict[str, Any]:
        message = Message(
            id=uuid5(self._call.id, f"tool:{call_id}"),
            conversation_id=self._conversation.id,
            role="assistant",
            kind="tool_call",
            content="",
            tool_calls=(ToolCall(id=call_id, name=GENERATE_IMAGE.name, arguments=arguments),),
            state="streaming",
            voice_call_id=self._call.id,
            created_at=self._clock.now(),
        )
        await self._messages.add_message(message)
        await self._client.send(chatlpt_event("message", message=message))
        size = str(arguments.get("image_size") or "") or None
        try:
            image = await self._images.generate(self._user, self._conversation, message.id, prompt, size)
        except asyncio.CancelledError:  # given up after the call: it may have been drawn, and is not charged
            given_up = message.model_copy(update={"state": "uncertain", "error": GIVEN_UP})
            await self._messages.update_message(given_up)
            raise
        except Exception as error:
            # AppError or not (a full disk, a chat deleted meanwhile): the message ends and the model is told.
            # The runner's own error text can name its address: it is logged, never spoken or shown
            _LOG.warning(
                "voice picture failed",
                extra={"event": "voice.image_failed", "call_id": str(self._call.id), "error": str(error)},
                exc_info=None if isinstance(error, AppError) else error,
            )
            failed = message.model_copy(update={"state": "failed", "error": IMAGE_FAILED})
            await self._messages.update_message(failed)
            await self._client.send(chatlpt_event("message", message=failed))
            return {"error": IMAGE_FAILED}
        done = message.model_copy(update={"state": "complete", "images": (image,)})
        await self._messages.update_message(done)
        await self._client.send(chatlpt_event("image", image=image))
        await self._client.send(chatlpt_event("message", message=done))
        return {
            "width": image.width,
            "height": image.height,
            "note": "The picture is on the user's screen. Say in a sentence what you drew.",
        }

    async def _to_runner(self, event: dict[str, Any]) -> None:
        """Send to the runner; a runner that went away is seen by the runner side's receive."""
        with contextlib.suppress(Exception):
            await self._link.send(json.dumps(event))
