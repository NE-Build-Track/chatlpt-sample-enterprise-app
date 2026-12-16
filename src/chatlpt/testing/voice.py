"""Voice test doubles (plan 09): a scripted runner session, its backend, the browser's socket, a price."""

import asyncio
import json
from collections.abc import Callable
from decimal import Decimal
from typing import Any
from uuid import UUID

from chatlpt.contracts import EngineEnding, VoiceEnding, VoicePriceTable, VoiceSetup
from chatlpt.errors import VoiceRefused

Event = dict[str, Any]


class FakeVoiceLink:
    """The runner's side of one call. ``emit`` queues a runner event (or a raw frame); ``hang_up`` ends it
    the engine's way.

    ``answer`` maps a sent event's type to the runner events it answers with (``conversation.item.retrieve``
    answered with ``conversation.item.retrieved``, say). ``on_send`` runs for every event sent.
    """

    def __init__(self, session_id: UUID) -> None:
        self.session_id = session_id
        self.sent: list[Event] = []
        self.closes = 0
        self.answer: dict[str, Callable[[Event], list[Event]]] = {}
        self.on_send: Callable[[Event], None] | None = None
        self._inbox: asyncio.Queue[str | None] = asyncio.Queue()
        self._engine_ending: EngineEnding | None = None

    @property
    def ending(self) -> VoiceEnding | None:
        return self._engine_ending

    def emit(self, event: Event | str) -> None:
        self._inbox.put_nowait(event if isinstance(event, str) else json.dumps(event))

    def hang_up(self, ending: EngineEnding) -> None:
        self._engine_ending = ending
        self._inbox.put_nowait(None)

    async def receive(self) -> str | None:
        return await self._inbox.get()

    async def send(self, event: str) -> None:
        parsed = json.loads(event)
        self.sent.append(parsed)
        if self.on_send is not None:
            self.on_send(parsed)
        answer = self.answer.get(str(parsed.get("type", "")))
        for reply in answer(parsed) if answer is not None else []:
            self.emit(reply)

    async def close(self) -> None:
        self.closes += 1
        self._inbox.put_nowait(None)

    def sent_types(self) -> list[str]:
        return [str(e.get("type")) for e in self.sent]


class FakeVoiceBackend:
    """Opens a FakeVoiceLink per call; records each setup and close. ``refuse`` raises instead."""

    def __init__(self, *, app: str = "live/voice-agent") -> None:
        self.app = app
        self.available: tuple[bool, str | None] = (True, None)
        self.refuse: VoiceRefused | None = None
        self.opened: list[tuple[UUID, UUID, VoiceSetup]] = []
        self.links: list[FakeVoiceLink] = []
        self.closed: list[tuple[UUID, UUID]] = []
        self.on_open: Callable[[FakeVoiceLink], None] | None = None

    def ready(self) -> tuple[bool, str | None]:
        return self.available

    async def open(self, user_id: UUID, call_id: UUID, setup: VoiceSetup) -> FakeVoiceLink:
        self.opened.append((user_id, call_id, setup))
        if self.refuse is not None:
            raise self.refuse
        link = FakeVoiceLink(UUID(int=5000 + len(self.opened)))
        self.links.append(link)
        if self.on_open is not None:
            self.on_open(link)
        return link

    async def close(self, user_id: UUID, session_id: UUID) -> None:
        self.closed.append((user_id, session_id))


class FakeClientSocket:
    """The browser's side: ``say`` queues a frame from the browser, ``leave`` drops the socket."""

    def __init__(self) -> None:
        self.sent: list[Event] = []
        self.closed: tuple[int, str] | None = None
        self.restarting = False
        self.on_send: Callable[[Event], None] | None = None
        self._inbox: asyncio.Queue[str | None] = asyncio.Queue()

    def say(self, event: Event | str) -> None:
        self._inbox.put_nowait(event if isinstance(event, str) else json.dumps(event))

    def leave(self, *, restarting: bool = False) -> None:
        """The browser left; ``restarting`` as when the server's own shutdown closed the socket."""
        self.restarting = restarting
        self._inbox.put_nowait(None)

    async def receive(self) -> str | None:
        return await self._inbox.get()

    async def send(self, event: str) -> None:
        parsed = json.loads(event)
        self.sent.append(parsed)
        if self.on_send is not None:
            self.on_send(parsed)

    async def close(self, code: int, reason: str) -> None:
        if self.closed is None:
            self.closed = (code, reason)
        self._inbox.put_nowait(None)

    def of_type(self, kind: str) -> list[Event]:
        return [e for e in self.sent if e.get("type") == kind]


class StaticVoicePrices:
    def __init__(self, per_minute: str = "0.08") -> None:
        self._table = VoicePriceTable(
            per_minute=Decimal(per_minute), effective_date="2026-12-08", source="test list price"
        )

    def table(self) -> VoicePriceTable:
        return self._table
