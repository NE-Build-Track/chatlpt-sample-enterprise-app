"""Fakes for the jobs pages (D44): the in-memory store's part of them, and a scripted engine of async jobs."""

from datetime import datetime
from uuid import UUID, uuid4

from chatlpt.contracts import (
    DELETED_CHAT,
    BackgroundPicture,
    Conversation,
    EngineJob,
    GeneratedImage,
    Job,
    JobFailure,
    JobState,
    Message,
    UsageRecord,
    VoiceCall,
)
from chatlpt.errors import AppError, Conflict, NotFound

_REPLY_STATES: dict[str, JobState] = {"streaming": "running", "complete": "succeeded"}


class MemoryJobs:
    """A part of ``MemoryStore``, which has the dictionaries."""

    conversations: dict[UUID, Conversation]
    messages: dict[UUID, Message]
    images: dict[UUID, tuple[GeneratedImage, str]]
    records: dict[UUID, UsageRecord]
    calls: dict[UUID, VoiceCall]
    backgrounds: dict[UUID, BackgroundPicture]

    async def end_streaming(self, error: str) -> int:
        left = [m for m in self.messages.values() if m.state == "streaming"]
        for message in left:
            self.messages[message.id] = message.model_copy(update={"state": "uncertain", "error": error})
        return len(left)

    async def add_background(self, picture: BackgroundPicture) -> None:
        self.backgrounds[picture.id] = picture

    async def get_background(self, picture_id: UUID) -> BackgroundPicture | None:
        return self.backgrounds.get(picture_id)

    async def open_backgrounds(self) -> list[BackgroundPicture]:
        left = (p for p in self.backgrounds.values() if p.ended_at is None)
        return sorted(left, key=lambda p: (p.created_at, str(p.id)))

    async def update_background(self, picture: BackgroundPicture) -> None:
        if self.backgrounds[picture.id].ended_at is None:
            self.backgrounds[picture.id] = picture

    async def end_background(self, picture: BackgroundPicture, record: UsageRecord | None) -> bool:
        if self.backgrounds[picture.id].ended_at is not None:
            return False
        self.backgrounds[picture.id] = picture
        if record is not None:
            self.records[record.message_id] = record
        return True

    async def backgrounds_to_expire(self, cutoff: datetime) -> list[BackgroundPicture]:
        return [
            p
            for p in self.backgrounds.values()
            if p.ended_at is not None and p.ended_at < cutoff and p.path is not None and not p.expired
        ]

    async def expire_background(self, picture_id: UUID, at: datetime) -> None:
        picture = self.backgrounds[picture_id]
        self.backgrounds[picture_id] = picture.model_copy(update={"expired": True})

    async def list_jobs(
        self, user_id: UUID, limit: int, before: tuple[datetime, UUID] | None = None
    ) -> list[Job]:
        jobs = sorted(self._jobs(user_id), key=lambda j: (j.created_at, str(j.id)), reverse=True)
        if before is not None:
            jobs = [j for j in jobs if (j.created_at, str(j.id)) < (before[0], str(before[1]))]
        return jobs[:limit]

    async def find_job(self, user_id: UUID, record_id: UUID) -> Job | None:
        return next((j for j in self._jobs(user_id) if j.id == record_id), None)

    def _jobs(self, user_id: UUID) -> list[Job]:
        chats = {c.id: c for c in self.conversations.values() if c.user_id == user_id}
        jobs = [
            Job(
                id=m.id,
                kind="chat",
                mode="immediate",
                state=_REPLY_STATES.get(m.state) or ("failed" if m.state == "failed" else "uncertain"),
                title=chats[m.conversation_id].title,
                conversation_id=m.conversation_id,
                job_id=m.job_id,
                retail=m.retail,
                created_at=m.created_at,
            )
            for m in self.messages.values()
            if m.conversation_id in chats and m.role == "assistant" and m.voice_call_id is None
        ]
        jobs += [
            Job(
                id=i.id,
                kind="image",
                mode="immediate",
                state="succeeded",
                title=i.prompt,
                conversation_id=i.conversation_id,
                job_id=i.job_id,
                retail=i.retail,
                created_at=i.created_at,
                ended_at=i.created_at,
            )
            for i, _ in self.images.values()
            if i.conversation_id in chats
        ]
        jobs += [
            Job(
                id=p.id,
                kind="image",
                mode="async",
                state=p.state,
                title=p.prompt,
                job_id=p.job_id,
                retail=p.retail,
                created_at=p.created_at,
                ended_at=p.ended_at,
            )
            for p in self.backgrounds.values()
            if p.user_id == user_id
        ]
        jobs += [
            _call_job(c, chats.get(c.conversation_id)) for c in self.calls.values() if c.user_id == user_id
        ]
        known = {j.id for j in jobs}
        jobs += [
            Job(
                id=x.message_id,
                kind=x.kind,
                mode="immediate",
                state="succeeded",
                title=DELETED_CHAT,
                job_id=x.job_id,
                retail=x.retail,
                created_at=x.created_at,
                ended_at=x.created_at,
            )
            for x in self.records.values()
            if x.user_id == user_id and x.message_id not in known
        ]
        return jobs


def _call_job(call: VoiceCall, chat: Conversation | None) -> Job:
    state: JobState = "succeeded"
    if call.state != "ended":
        state = "running"
    elif call.live_at is None:
        state = "failed"
    elif call.ending == "abandoned":
        state = "uncertain"
    return Job(
        id=call.id,
        kind="voice",
        mode="session",
        state=state,
        title=DELETED_CHAT if chat is None else chat.title,
        conversation_id=None if chat is None else chat.id,
        job_id=call.session_id,
        retail=call.retail,
        created_at=call.created_at,
        ended_at=call.ended_at,
    )


class ScriptedPictureJobs:
    """The engine's async jobs, by hand: a job stays queued until the test moves it. Like the engine it holds
    one job a reference, and keeps its jobs when the app that asked is gone."""

    def __init__(self) -> None:
        self.available: tuple[bool, str | None] = (True, None)
        self.jobs: dict[UUID, EngineJob] = {}
        self.refs: dict[str, UUID] = {}
        self.owners: dict[UUID, UUID] = {}
        self.submitted: list[tuple[UUID, str, str]] = []
        self.results: dict[UUID, ScriptedPicture | AppError] = {}
        self.refuse: Exception | None = None  # raised by the next submits, before the job is taken
        self.lose_answer = False  # the next submit is taken, and its answer never arrives
        self.reads = 0

    def ready(self) -> tuple[bool, str | None]:
        return self.available

    async def submit(self, user_id: UUID, prompt: str, operation_ref: str) -> EngineJob:
        if self.refuse is not None:
            raise self.refuse
        assert operation_ref not in self.refs, "asked twice under one reference"
        self.submitted.append((user_id, prompt, operation_ref))
        job = EngineJob(id=uuid4(), state="queued")
        self.jobs[job.id], self.refs[operation_ref], self.owners[job.id] = job, job.id, user_id
        if self.lose_answer:
            self.lose_answer = False
            raise RuntimeError("the process stopped here")
        return job

    async def find(self, user_id: UUID, operation_ref: str, since: datetime) -> EngineJob | None:
        job_id = self.refs.get(operation_ref)
        return None if job_id is None else self.jobs[job_id]

    async def get(self, user_id: UUID, job_id: UUID) -> EngineJob:
        self.reads += 1
        if self.owners.get(job_id) != user_id:
            raise NotFound("no such job")
        return self.jobs[job_id]

    async def picture(self, user_id: UUID, job_id: UUID) -> "ScriptedPicture":
        await self.get(user_id, job_id)
        result = self.results[job_id]
        if isinstance(result, AppError):
            raise result
        return result

    async def cancel(self, user_id: UUID, job_id: UUID) -> EngineJob:
        job = await self.get(user_id, job_id)
        if job.state != "queued":
            raise Conflict("it has started")
        self.jobs[job_id] = job.model_copy(update={"state": "cancelled"})
        return self.jobs[job_id]

    # what the test does with the latest job
    def move(
        self,
        state: JobState,
        *,
        failure: JobFailure | None = None,
        ask_again: bool = False,
        at: datetime | None = None,
    ) -> EngineJob:
        job_id = list(self.jobs)[-1]
        self.jobs[job_id] = self.jobs[job_id].model_copy(
            update={"state": state, "failure": failure, "ask_again": ask_again, "started_at": at}
        )
        return self.jobs[job_id]

    def draw(self, result: "ScriptedPicture | AppError | None" = None) -> EngineJob:
        job = self.move("succeeded")
        self.results[job.id] = result or ScriptedPicture()
        return job


class ScriptedPicture:
    """An ``ImageResult``: the image itself, or a URL to fetch when ``data`` is None."""

    def __init__(self, data: bytes | None = b"\x89PNG the picture") -> None:
        self.data = data
        self.url = "" if data is not None else "https://images.test/background.jpg"
        self.width, self.height = 512, 512
        self.seed: int | None = None
        self.content_type = "image/png"
        self.flagged = False
        self.job_id: UUID | None = None
        self.orchestrator_url: str | None = None
