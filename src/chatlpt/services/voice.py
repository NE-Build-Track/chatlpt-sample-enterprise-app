"""Voice calls (plan 09, D32): who may call, when, for how long, and one cleanup path for every ending.

A call has three steps, each its own request:

1. **Start** (``POST``): the user's own conversation, the operator's flag, one active call per user and
   today's voice time are checked, and the call is kept as ``starting`` before the browser is answered.
   Nothing is paid yet. A repeated start returns the same call.
2. **Socket** (same-origin WebSocket): the runner's session is opened for the user's actor (paid from
   their allocation, D31), the call goes ``live`` and the relay runs until an ending.
3. **End** (``POST``, or the socket's own hangup): the relay stops; cleanup closes the session.

A call is either **waiting** (no socket has claimed it: whoever ends it, ends its row) or **claimed** (only
its own run ends it; everyone else asks that run to stop). The two are told apart under the call's lock, so
a hang-up, the watchdog or a shutdown that meets an arriving socket never leaves a session behind.

Every ending, whoever causes it, goes through ``_finish``: it closes the session (funding stops), records
how the call ended and its live seconds, and writes the call's one retail ledger row with it, once.
"""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import cast
from uuid import UUID
from weakref import WeakValueDictionary

from chatlpt.contracts import (
    Money,
    TokenUsage,
    UsageRecord,
    User,
    VoiceAvailability,
    VoiceCall,
    VoiceEnding,
    VoiceStarted,
)
from chatlpt.errors import AccessDenied, Conflict, NotFound, VoiceRefused
from chatlpt.protocols import (
    ClientSocket,
    Clock,
    ConversationStore,
    VoiceBackend,
    VoiceCallStore,
    VoiceLink,
    VoicePriceSource,
)
from chatlpt.services.conversations import ConversationService
from chatlpt.services.history import GENERATE_IMAGE
from chatlpt.services.images import ImageService
from chatlpt.services.voice_prompt import voice_setup
from chatlpt.services.voice_relay import VoiceRelay, chatlpt_event
from chatlpt.utils import new_id

_LOG = logging.getLogger(__name__)
MIN_CALL_S = 10  # less voice time left than this today, and no call starts
DRAIN_S = 8.0  # how long a hang-up waits for its call, and a shutdown for every call, to end by itself
GIVE_UP_S = 2.0  # and then, at a shutdown, how long ending the rest may take
SOCKET_PATH = "/api/voice/calls/{call_id}/socket"
# WebSocket close codes the browser can tell apart (4000-4999 are the application's own)
CLOSE_NORMAL = 1000
CLOSE_REFUSED = 4003
CLOSE_NOT_WAITING = 4009


@dataclass(frozen=True)
class VoicePolicy:
    enabled: bool  # the operator's flag
    users: frozenset[str]  # lowercase emails allowed to call; empty allows everyone
    voice: str
    max_call_s: int
    daily_seconds: int
    connect_timeout_s: float = 30.0  # a started call with no socket by then ends as never_connected


class VoiceService:
    def __init__(
        self,
        backend: VoiceBackend | None,
        calls: VoiceCallStore,
        conversations: ConversationService,
        messages: ConversationStore,
        prices: VoicePriceSource,
        images: ImageService,
        clock: Clock,
        *,
        policy: VoicePolicy,
    ) -> None:
        self._backend = backend
        self._calls = calls
        self._conversations = conversations
        self._messages = messages
        self._prices = prices
        self._images = images
        self._clock = clock
        self._policy = policy
        self._claimed: set[UUID] = set()  # calls whose socket arrived; one socket per call
        self._relays: dict[UUID, VoiceRelay] = {}
        self._stops: dict[UUID, VoiceEnding] = {}  # an ending asked for before the relay ran
        self._done: dict[UUID, asyncio.Event] = {}
        self._watchdogs: dict[UUID, asyncio.Task[None]] = {}
        self._settling: set[asyncio.Task[None]] = set()  # ended calls whose pictures are still being drawn
        self._user_locks: dict[UUID, asyncio.Lock] = {}
        self._call_locks: WeakValueDictionary[UUID, asyncio.Lock] = WeakValueDictionary()  # kept while used

    # who may call, and whether a call can start now
    def allowed(self, user: User) -> bool:
        return self._policy.enabled and (not self._policy.users or user.email.lower() in self._policy.users)

    def ready(self) -> tuple[bool, str | None]:
        if self._backend is None:
            return False, "voice is not configured"
        return self._backend.ready()

    async def availability(self, user: User) -> VoiceAvailability:
        if not self.allowed(user):
            return VoiceAvailability(enabled=False, available=False, reason="voice is not enabled for you")
        ready, reason = self.ready()
        left = await self._seconds_left(user)
        if ready and left < MIN_CALL_S:
            ready, reason = False, "today's voice time is used up"
        return VoiceAvailability(
            enabled=True,
            available=ready,
            reason=reason,
            voice=self._policy.voice,
            max_duration_s=min(self._policy.max_call_s, left),
            seconds_left_today=left,
            price=self._prices.table(),
        )

    # 1. start
    async def start(self, user: User, conversation_id: UUID) -> VoiceStarted:
        if not self.allowed(user):
            raise AccessDenied("voice is not enabled for you")
        conversation = await self._conversations.get(user, conversation_id)
        async with self._user_locks.setdefault(user.id, asyncio.Lock()):
            for open_call in await self._calls.active_calls(user.id):
                waiting = open_call.state == "starting" and open_call.id not in self._claimed
                if waiting and open_call.conversation_id == conversation.id:
                    return self._started(open_call)  # a repeated start: the same call
                raise Conflict("You already have a voice call open. Hang up first.")
            ready, reason = self.ready()
            if not ready:
                raise VoiceRefused("unavailable", f"Voice is unavailable: {reason}.", 60)
            left = await self._seconds_left(user)
            if left < MIN_CALL_S:
                raise VoiceRefused("quota", "Today's voice time is used up.", self._seconds_to_midnight())
            call = VoiceCall(
                id=new_id(),
                user_id=user.id,
                conversation_id=conversation.id,
                state="starting",
                max_duration_s=min(self._policy.max_call_s, left),
                voice=self._policy.voice,
                created_at=self._clock.now(),
            )
            await self._calls.add_call(call)
        self._watchdogs[call.id] = asyncio.create_task(self._expire(call.id), name=f"voice-expire-{call.id}")
        _LOG.info("voice call started", extra={"event": "voice.started", "call_id": str(call.id)})
        return self._started(call)

    # 2. the socket
    async def connect(self, user: User, call_id: UUID, client: ClientSocket) -> None:
        """Run one call over the browser's socket, to its end and cleanup. Never raises VoiceRefused."""
        await self._owned(user, call_id)
        call = await self._claim(call_id)
        if call is None:
            await client.close(CLOSE_NOT_WAITING, "this call is not waiting for a socket")
            return
        if (watchdog := self._watchdogs.pop(call.id, None)) is not None:
            watchdog.cancel()
        try:
            await self._run(user, call, client)
        finally:
            self._relays.pop(call.id, None)
            self._stops.pop(call.id, None)
            self._claimed.discard(call.id)  # the row is ended now: a second socket is refused by its state
            self._done.pop(call.id).set()

    async def _claim(self, call_id: UUID) -> VoiceCall | None:
        """The call, from now on this socket's; None when it is not waiting for one."""
        async with self._locked(call_id) as call:
            if call.state != "starting" or call.id in self._claimed:
                return None
            self._claimed.add(call.id)
            self._done[call.id] = asyncio.Event()
            return call

    async def _run(self, user: User, call: VoiceCall, client: ClientSocket) -> None:
        """Open, relay, and always clean up: whatever fails or is cancelled, the call ends through
        ``_finish``, which closes any session it opened, and the browser is told how it ended."""
        assert self._backend is not None  # a call only starts when voice is ready
        link: VoiceLink | None = None
        relay: VoiceRelay | None = None
        ending: VoiceEnding = "setup_failed"
        message: str | None = "The voice service could not be set up."
        close_code = CLOSE_REFUSED
        try:
            conversation = await self._conversations.get(user, call.conversation_id)
            left = await self._seconds_left(user)
            limit = max(1, min(self._policy.max_call_s, left))
            limit_ending: VoiceEnding = "max_duration" if self._policy.max_call_s <= left else "quota"
            call = call.model_copy(update={"max_duration_s": limit})
            setup = voice_setup(
                await self._messages.list_messages(conversation.id),
                voice=call.voice,
                max_duration_s=limit,
                tools=[GENERATE_IMAGE] if self._images.available else [],
            )
            if (asked := self._stops.get(call.id)) is not None:  # hung up already: pay for nothing
                ending, message, close_code = asked, None, CLOSE_NORMAL
                return
            try:
                link = await self._backend.open(user.id, call.id, setup)
            except VoiceRefused as refused:
                ending, message = cast(VoiceEnding, refused.ending), str(refused)
                return
            if not await self._go_live(
                call := call.model_copy(
                    update={"state": "live", "session_id": link.session_id, "live_at": self._clock.now()}
                )
            ):
                ending, message, close_code = "engine_stopped", None, CLOSE_NORMAL
                return
            relay = VoiceRelay(
                call, user, conversation, link, client, self._messages, self._images, self._clock
            )
            self._relays[call.id] = relay
            if (asked := self._stops.get(call.id)) is not None:
                relay.stop(asked)  # hung up while the session was opening
            _LOG.info(
                "voice call live",
                extra={"event": "voice.live", "call_id": str(call.id), "session_id": str(link.session_id)},
            )
            ending, message, close_code = "interrupted", None, CLOSE_NORMAL
            await client.send(chatlpt_event("live", call=call))
            ending = await relay.run(limit, limit_ending)
        except asyncio.CancelledError:
            ending = "engine_stopped"
            raise
        except Exception:
            _LOG.exception(
                "voice call failed", extra={"event": "voice.call_crashed", "call_id": str(call.id)}
            )
        finally:
            first_audio_ms = None if relay is None else relay.first_audio_ms
            try:
                ended = await asyncio.shield(self._finish(call.id, ending, link, first_audio_ms))
                extra = {} if message is None else {"message": message}
                await client.send(chatlpt_event("ended", call=ended, **extra))
                await client.close(close_code, ending)
            finally:
                if relay is not None:
                    await self._settle(relay)

    async def _settle(self, relay: VoiceRelay) -> None:
        """Wait for the pictures an ended call still draws, in a task of its own: at a shutdown the server
        cancels the socket's handler first, and they still have the rest of ``drain``'s time."""
        settling = asyncio.create_task(relay.settle())
        self._settling.add(settling)
        settling.add_done_callback(self._settling.discard)
        await asyncio.shield(settling)

    async def _go_live(self, call: VoiceCall) -> bool:
        """Keep the call as live. False when a shutdown gave up waiting for it and ended its row."""
        async with self._locked(call.id) as kept:
            if kept.state == "ended":
                _LOG.warning(
                    "voice session opened after its call ended",
                    extra={
                        "event": "voice.opened_late",
                        "call_id": str(call.id),
                        "session_id": str(call.session_id),
                    },
                )
                return False
            await self._calls.update_call(call)
            return True

    async def get(self, user: User, call_id: UUID) -> VoiceCall:
        return await self._owned(user, call_id)

    # 3. the end
    async def end(self, user: User, call_id: UUID) -> VoiceCall:
        """Hang up. A live call is stopped and cleaned up by its socket; this waits for that, briefly."""
        call = await self._owned(user, call_id)
        if call.state == "ended":
            return call
        if (ended := await self._finish_waiting(call.id, "hangup")) is not None:
            return ended
        self._stop(call.id, "hangup")
        if (done := self._done.get(call.id)) is not None:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(done.wait(), DRAIN_S)
        return await self._owned(user, call_id)

    async def reconcile(self) -> int:
        """At startup: every call a previous process left unfinished is closed and ended as abandoned."""
        left = await self._calls.active_calls()
        for call in left:
            await self._finish(call.id, "abandoned")
        if left:
            _LOG.warning("voice calls abandoned", extra={"event": "voice.abandoned", "count": len(left)})
        return len(left)

    async def drain(self) -> None:
        """At shutdown: every call ends with the engine's own reason, before the engine stops. It takes at
        most ``DRAIN_S`` and ``GIVE_UP_S``: a row still open after that is ended at the next start."""
        for watchdog in self._watchdogs.values():
            watchdog.cancel()
        self._watchdogs.clear()
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(DRAIN_S):
                for call in await self._calls.active_calls():
                    if await self._finish_waiting(call.id, "engine_stopped") is None:
                        self._stop(call.id, "engine_stopped")
                await asyncio.gather(*(e.wait() for e in list(self._done.values())))
                if self._settling:
                    await asyncio.wait(self._settling)
        for settling in self._settling:
            settling.cancel()  # its picture is ended, not left as if it were still drawn
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(GIVE_UP_S):
                await asyncio.gather(*self._settling, return_exceptions=True)
                late = await self._calls.active_calls()  # together: one that hangs holds up no other
                await asyncio.gather(*(self._finish(call.id, "engine_stopped") for call in late))

    # the one cleanup path
    async def _finish(
        self,
        call_id: UUID,
        ending: VoiceEnding,
        link: VoiceLink | None = None,
        first_audio_ms: int | None = None,
    ) -> VoiceCall:
        """End a call for good: its own run's last step, or the last resort of a start or a shutdown."""
        async with self._locked(call_id) as call:
            return await self._end(call, ending, link, first_audio_ms)

    async def _finish_waiting(self, call_id: UUID, ending: VoiceEnding) -> VoiceCall | None:
        """End a call no socket has claimed. None, and nothing done, when one has."""
        async with self._locked(call_id) as call:
            return None if call_id in self._claimed else await self._end(call, ending)

    @contextlib.asynccontextmanager
    async def _locked(self, call_id: UUID) -> AsyncIterator[VoiceCall]:
        """The call as it is now, its row and its claim held still until the block ends."""
        lock = self._call_locks.setdefault(call_id, asyncio.Lock())
        async with lock:
            call = await self._calls.get_call(call_id)
            if call is None:
                raise NotFound("voice call not found")
            yield call

    async def _end(
        self,
        call: VoiceCall,
        ending: VoiceEnding,
        link: VoiceLink | None = None,
        first_audio_ms: int | None = None,
    ) -> VoiceCall:
        """Under the call's lock."""
        if link is not None:
            await _close_quietly(link.close(), call.id)  # idempotent: funding stops, the runner hangs up
        if call.state == "ended":
            return call
        if link is None and call.session_id is not None and self._backend is not None:
            # a session left by a restart; the engine may have ended it already
            await _close_quietly(self._backend.close(call.user_id, call.session_id), call.id)
        now = self._clock.now()
        ended = call.model_copy(
            update={"state": "ended", "ending": ending, "ended_at": now, "first_audio_ms": first_audio_ms}
        )
        if ended.session_id is not None:
            table = self._prices.table()
            amount = (Decimal(ended.seconds) * table.per_minute / 60).quantize(Decimal("0.000001"))
            ended = ended.model_copy(update={"retail": Money(amount=amount, currency=table.currency)})
        await self._calls.end_call(ended, _ledger_row(ended, now))
        _LOG.info(
            "voice call ended",
            extra={
                "event": "voice.ended",
                "call_id": str(call.id),
                "session_id": None if ended.session_id is None else str(ended.session_id),
                "ending": ending,
                "seconds": ended.seconds,
                "first_audio_ms": first_audio_ms,
            },
        )
        return ended

    def _stop(self, call_id: UUID, ending: VoiceEnding) -> None:
        relay = self._relays.get(call_id)
        if relay is not None:
            relay.stop(ending)
        else:
            self._stops.setdefault(call_id, ending)

    async def _expire(self, call_id: UUID) -> None:
        await asyncio.sleep(self._policy.connect_timeout_s)
        self._watchdogs.pop(call_id, None)
        await self._finish_waiting(call_id, "never_connected")

    async def _owned(self, user: User, call_id: UUID) -> VoiceCall:
        call = await self._calls.get_call(call_id)
        if call is None or call.user_id != user.id:
            raise NotFound("voice call not found")  # never reveals another user's call
        return call

    async def _seconds_left(self, user: User) -> int:
        day = self._clock.now().replace(hour=0, minute=0, second=0, microsecond=0)
        return max(0, self._policy.daily_seconds - await self._calls.voice_seconds(user.id, day))

    def _seconds_to_midnight(self) -> int:
        now = self._clock.now()
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        return max(1, int((midnight - now).total_seconds()))

    @staticmethod
    def _started(call: VoiceCall) -> VoiceStarted:
        return VoiceStarted(call=call, socket_path=SOCKET_PATH.format(call_id=call.id))


def _ledger_row(call: VoiceCall, now: datetime) -> UsageRecord | None:
    """The retail book's entry for an ended call; a call that opened no session has none."""
    if call.session_id is None or call.retail is None:
        return None
    return UsageRecord(
        message_id=call.id,
        kind="voice",
        user_id=call.user_id,
        conversation_id=call.conversation_id,
        job_id=call.session_id,  # a session's id is its job's: the network book (D29)
        usage=TokenUsage(prompt_tokens=0, completion_tokens=0),
        retail=call.retail,
        created_at=now,
    )


async def _close_quietly(closing: Awaitable[None], call_id: UUID) -> None:
    """Close a call's session without letting a failure keep the call open.

    A call row left open would refuse the user's every later call. A close that fails is logged and
    the call still ends: the engine's own idle and wall-clock caps end the session it could not stop.
    """
    try:
        await closing
    except Exception:
        _LOG.exception(
            "voice session close failed; the call ends anyway",
            extra={"event": "voice.close_failed", "call_id": str(call_id)},
        )
