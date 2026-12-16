"""Job contracts: a user's own work in every mode, and what they may see of it (D44).

A job is one piece of paid work: a chat reply, a picture, a picture drawn in the background, or a voice call.
Its id here is its record's (the message, image, background picture or call), which is also its key in the
retail ledger. ``job_id`` is the engine's. What a user is sent has no field for the network's cost (D42).
"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field

from chatlpt.contracts.billing import LedgerKind, TokenUsage
from chatlpt.contracts.common import Contract, Money
from chatlpt.contracts.voice import VoiceEnding

# The engine's own names: "immediate", the answer comes back on the request; "async", the engine runs it by
# itself and keeps the result; "session", a persistent runner is held for a while.
JobMode = Literal["immediate", "async", "session"]
JobState = Literal["queued", "running", "succeeded", "failed", "uncertain", "cancelled"]
OPEN_STATES: tuple[JobState, ...] = ("queued", "running")
DELETED_CHAT = "A deleted chat"  # the title of work whose chat is gone: the ledger keeps what it cost


class JobFailure(Contract):
    """Why a job gave no result: the engine's ``category`` and ``recovery`` (builder-core ISS-28) and its
    message. Plain strings: a value this ChatLPT does not know must not break a page."""

    category: str | None = None
    recovery: str | None = None
    message: str = ""


class JobProblem(Contract):
    """A failure in the user's words."""

    title: str
    what: str
    next_step: str


class Job(Contract):
    """One line of the jobs list."""

    id: UUID
    kind: LedgerKind
    mode: JobMode
    state: JobState
    title: str  # the chat's title, or the picture's prompt
    conversation_id: UUID | None = None  # None: it had no chat, or the chat was deleted
    job_id: UUID | None = None  # the engine's id, for support; None when the engine never took the job
    retail: Money | None = None  # what the user paid; None while open, and for work they do not pay for
    created_at: datetime
    ended_at: datetime | None = None  # None while open, and for a reply, whose end is not kept


class JobPage(Contract):
    jobs: tuple[Job, ...]
    next: UUID | None = None  # pass it as ``before`` for the jobs older than these


class JobDetail(Job):
    """One job's own page: its stored result, or why there is none to show."""

    started_at: datetime | None = None
    text: str | None = None  # the reply, or what was said in the call
    picture: str | None = None  # where the stored picture is served
    unavailable: str | None = None  # why there is no result to show
    problem: JobProblem | None = None
    usage: TokenUsage | None = None  # None: the runner reported none, or the work is not counted in tokens
    seconds: int | None = None  # a call's live seconds
    ending: VoiceEnding | None = None
    price: Money | None = None  # what an open job will cost, if its result arrives
    can_cancel: bool = False


class NewPicture(Contract):
    prompt: str = Field(min_length=1, max_length=4000, pattern=r"\S")


class PictureOffer(Contract):
    """What the form needs before a picture is asked for."""

    available: bool
    reason: str | None = None
    price: Money


class EngineJob(Contract):
    """A background job as the engine has it now."""

    id: UUID
    state: JobState
    started_at: datetime | None = None
    ended_at: datetime | None = None
    failure: JobFailure | None = None
    ask_again: bool = False  # the runner refused a request that it takes the second time (T13)


class BackgroundPicture(Contract):
    """A picture drawn by an async job, from before the engine is asked until its file expires. Never sent to
    a browser as it is."""

    id: UUID
    user_id: UUID
    prompt: str
    state: JobState = "queued"
    asks: int = 1  # how often the engine was asked: each ask is one job, under its own reference
    asked_at: datetime  # when the latest ask began
    job_id: UUID | None = None  # None until the engine is known to have the latest ask
    price: Money  # what the user was told it costs
    retail: Money | None = None  # what they paid, once the picture was stored
    failure: JobFailure | None = None
    path: str | None = None
    content_type: str | None = None
    width: int | None = None
    height: int | None = None
    expired: bool = False
    created_at: datetime
    started_at: datetime | None = None
    ended_at: datetime | None = None  # set once, with the ledger row

    @property
    def operation_ref(self) -> str:
        """The engine runs at most one job under it, however often it is asked."""
        base = f"chatlpt-picture-{self.id}"
        return base if self.asks == 1 else f"{base}:{self.asks}"
