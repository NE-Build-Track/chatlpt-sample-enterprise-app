"""Voice contracts: a call, how it ended, and what the browser is told (plan 09, D32).

A voice call is one bounded, paid conversation with the network's persistent ``live/voice-agent`` runner,
relayed by ChatLPT over one same-origin WebSocket. The browser never sees the runner, the engine session
or the runner's client secret.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import Field

from chatlpt.contracts.billing import LeastCharge
from chatlpt.contracts.common import Contract, Money

# "starting": allocated, the socket not yet relayed. "live": the runner's session is open and relayed.
# "ended": cleaned up, with an ending.
VoiceCallState = Literal["starting", "live", "ended"]
# Why a call ended, each a distinct user-visible outcome. Once the runner's session is open its endings are
# the engine's own (builder-core SessionEnding, ISS-27), passed through as the engine names them; ChatLPT
# adds only the reasons the engine cannot know: the browser's side, its own limits, and a refused open.
EngineEnding = Literal[
    "closed",  # the session's socket closed: ChatLPT hung up, or the runner did
    "idle",  # no traffic for the session's idle_timeout_s
    "max_duration",  # the call reached its wall-clock cap (ChatLPT's own, with the engine's behind it)
    "released",  # the orchestrator released the session
    "funding_stopped",  # a renewal was refused for good mid-call
    "engine_stopped",  # the engine stopped (ChatLPT shutting down) and closed it
    "interrupted",  # the engine lost the session (a restart, or an orchestrator 404)
]
VoiceEnding = (
    EngineEnding
    | Literal[
        "hangup",  # the user hung up
        "disconnected",  # the browser's socket dropped
        "quota",  # the user's daily voice time ran out during the call
        "busy",  # the open was refused: the runner had no free slot (capacity 1)
        "allowance_exhausted",  # the open was refused: the user's own allocation is spent
        "unavailable",  # the open was refused: no runner offers the voice app on an approved orchestrator
        "setup_failed",  # opened, but the runner's session or socket could not be set up
        "abandoned",  # found unfinished at startup (a restart)
        "never_connected",  # started, and no socket arrived in time
    ]
)


class VoiceCall(Contract):
    id: UUID
    user_id: UUID
    conversation_id: UUID
    state: VoiceCallState
    ending: VoiceEnding | None = None
    session_id: UUID | None = None  # the engine's session, which is its job (network cost, D29)
    max_duration_s: int
    voice: str
    created_at: datetime
    live_at: datetime | None = None
    ended_at: datetime | None = None
    first_audio_ms: int | None = None  # from the first user turn's end to the first reply audio
    retail: Money | None = None  # set once the call ended: seconds live x the dated rate

    @property
    def seconds(self) -> int:
        if self.live_at is None or self.ended_at is None:
            return 0
        live = round((self.ended_at - self.live_at).total_seconds())
        return max(0, min(live, self.max_duration_s))  # an abandoned call: its cap at most (T11)


class VoicePriceTable(Contract):
    """ChatLPT's own dated retail rate for voice, disclosed before a call starts (plan 09 step 4)."""

    currency: Literal["USD"] = "USD"
    per_minute: Decimal = Field(ge=0)
    effective_date: str
    source: str

    @property
    def least_charge(self) -> LeastCharge:
        second = self.per_minute / 60
        return LeastCharge(base=second, per_second=second)  # the shortest call sold is one second


class VoiceAvailability(Contract):
    """What the composer needs to offer **Start voice chat**."""

    enabled: bool  # the operator's flag, and this user is on the rollout list
    available: bool  # enabled, and a runner offers the voice app now
    reason: str | None = None
    voice: str | None = None
    max_duration_s: int | None = None
    seconds_left_today: int | None = None
    price: VoicePriceTable | None = None


class VoiceSetup(Contract):
    """What the runner's session starts with: its ``POST /session`` body, built by the service."""

    instructions: str
    voice: str
    tools: tuple[dict[str, Any], ...] = ()
    max_duration_s: int


class VoiceStarted(Contract):
    call: VoiceCall
    socket_path: str  # same-origin, relative: /api/voice/calls/{id}/socket
