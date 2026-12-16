"""A user's work in every mode, and one job's own page (D44).

Immediate (chat replies and the pictures they draw), async (background pictures) and persistent (voice calls)
jobs each live in their own table; this reads them as one history. It only reads, and what it answers has no
field for what the network charged (D42).
"""

from typing import Any
from uuid import UUID

from chatlpt.contracts import (
    OPEN_STATES,
    Job,
    JobDetail,
    JobFailure,
    JobPage,
    Message,
    User,
)
from chatlpt.errors import NotFound
from chatlpt.protocols import AppStore
from chatlpt.services.failures import explain

PAGE = 30
CHAT_GONE = "The chat was deleted, and this went with it."
EXPIRED = "Pictures are kept for a limited time, and this one has been deleted."


class JobService:
    def __init__(self, store: AppStore) -> None:
        self._store = store

    async def page(self, user: User, before: UUID | None = None) -> JobPage:
        after = None if before is None else await self._owned(user, before)
        start = None if after is None else (after.created_at, after.id)
        jobs = await self._store.list_jobs(user.id, PAGE + 1, start)
        return JobPage(jobs=tuple(jobs[:PAGE]), next=jobs[PAGE - 1].id if len(jobs) > PAGE else None)

    async def get(self, user: User, record_id: UUID) -> JobDetail:
        job = await self._owned(user, record_id)
        if job.mode == "async":
            found = await self._background(job)
        elif job.mode == "session":
            found = await self._call(job)
        elif job.kind == "image":
            found = await self._picture(job)
        else:
            found = await self._reply(job)
        return JobDetail(**dict(job), **found)

    async def _owned(self, user: User, record_id: UUID) -> Job:
        job = await self._store.find_job(user.id, record_id)
        if job is None:
            raise NotFound("job not found")  # never reveals another user's
        return job

    async def _reply(self, job: Job) -> dict[str, Any]:
        message = await self._store.get_message(job.id)
        if message is None:
            return {"unavailable": CHAT_GONE}
        found: dict[str, Any] = {"usage": message.usage, "text": message.content or None}
        if job.state in ("failed", "uncertain"):
            found["problem"] = explain(
                JobFailure(
                    category=message.failure_category,
                    recovery=message.failure_recovery,
                    message=message.error or "",
                )
            )
        elif job.state == "succeeded" and not message.content:
            found["unavailable"] = _no_text(message)
        return found

    async def _picture(self, job: Job) -> dict[str, Any]:
        image = await self._store.get_image(job.id)
        if image is None:
            return {"unavailable": CHAT_GONE}
        if image[0].expired:
            return {"unavailable": EXPIRED}
        return {"picture": f"/api/images/{job.id}"}

    async def _background(self, job: Job) -> dict[str, Any]:
        picture = await self._store.get_background(job.id)
        assert picture is not None  # it was listed from its row
        found: dict[str, Any] = {"started_at": picture.started_at}
        if picture.failure is not None:
            found["problem"] = explain(picture.failure)
        if job.state in OPEN_STATES:
            found |= {"price": picture.price, "can_cancel": job.state == "queued"}
        if picture.expired:
            found["unavailable"] = EXPIRED
        elif picture.path is not None:
            found["picture"] = f"/api/jobs/{job.id}/picture"
        return found

    async def _call(self, job: Job) -> dict[str, Any]:
        call = await self._store.get_call(job.id)
        assert call is not None  # it was listed from its row
        found: dict[str, Any] = {"started_at": call.live_at, "ending": call.ending}
        if job.state in OPEN_STATES:
            return found
        found["seconds"] = call.seconds
        if job.conversation_id is None:
            return found | {"unavailable": CHAT_GONE}
        said = [m for m in await self._store.list_messages(job.conversation_id) if m.voice_call_id == call.id]
        if not said:
            return found | {"unavailable": "Nothing was said in this call."}
        lines = (f"{'You' if m.role == 'user' else 'ChatLPT'}: {m.content}" for m in said)
        return found | {"text": "\n".join(lines)}


def _no_text(message: Message) -> str:
    if message.kind == "tool_call":
        return "This reply asked for a picture, which is a job of its own."
    return "The model answered with no text."
