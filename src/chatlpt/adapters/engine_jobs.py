"""Pictures as the engine's async jobs (D44): asked for now, read back by id, paid by the user's own actor.

The engine stores the job before it answers, runs it in its own worker, and keeps the result. It runs at most
one job under one ``operation_ref``, so ChatLPT can ask ``find`` what became of a request it lost track of.
"""

from datetime import datetime, timedelta
from uuid import UUID

from livepeer_builder import (
    ActorApi,
    EngineError,
    JobFailed,
    JobNotQueued,
    NoCapacity,
    NotProvisioned,
    ProviderUnavailable,
    ResultExpired,
    job_cursor,
)
from livepeer_builder import Job as EngineOwnJob
from livepeer_builder import NotFound as EngineNotFound

from chatlpt.adapters.engine_actors import EngineActors
from chatlpt.adapters.engine_images import EngineImages, EngineOpenAIImages, picture_from, refused_input
from chatlpt.contracts import EngineJob, JobFailure, JobState
from chatlpt.errors import ChatUnavailable, Conflict, NotFound, ReplyFailed
from chatlpt.protocols import ImageResult

_PAGE = 50
_CLOCK_SLACK = timedelta(minutes=1)  # the engine stamps its jobs with a clock of its own


class EnginePictureJobs:
    """The PictureJobs port. ``images`` is the picture app's adapter: it knows the app's format."""

    def __init__(
        self, engine: ActorApi, actors: EngineActors, images: EngineImages | EngineOpenAIImages
    ) -> None:
        self._engine = engine
        self._actors = actors
        self._images = images

    def ready(self) -> tuple[bool, str | None]:
        return self._images.ready()

    async def submit(self, user_id: UUID, prompt: str, operation_ref: str) -> EngineJob:
        request = self._images.request(prompt, "square", operation_ref)
        request = request.model_copy(update={"mode": "async"})
        actor = await self._actors.payer(user_id)
        try:
            return self._job(await self._engine.jobs.submit(actor, request))
        except JobFailed as exc:  # refused at the door: the engine kept it as a failed job
            return self._job(exc.job)
        except (NoCapacity, NotProvisioned, ProviderUnavailable) as exc:  # nothing was kept
            raise ChatUnavailable(str(exc)) from exc
        except EngineError as exc:
            raise ReplyFailed(str(exc), payment_sent=False) from exc

    async def find(self, user_id: UUID, operation_ref: str, since: datetime) -> EngineJob | None:
        actor = self._actors.reader(user_id)
        cursor: str | None = None
        while True:  # newest first
            page = await self._engine.jobs.list_jobs(actor, limit=_PAGE, cursor=cursor)
            for job in page:
                if job.operation_ref == operation_ref:
                    return self._job(job)
                if job.created_at < since - _CLOCK_SLACK:
                    return None
            if len(page) < _PAGE:
                return None
            cursor = job_cursor(page[-1].id)

    async def get(self, user_id: UUID, job_id: UUID) -> EngineJob:
        try:
            return self._job(await self._engine.jobs.get(self._actors.reader(user_id), job_id))
        except EngineNotFound as exc:
            raise NotFound(f"job {job_id} not found") from exc

    async def picture(self, user_id: UUID, job_id: UUID) -> ImageResult:
        try:
            result = await self._engine.jobs.result(self._actors.reader(user_id), job_id)
        except (EngineNotFound, ResultExpired) as exc:
            raise NotFound(str(exc)) from exc
        attempts = result.job.attempts
        return picture_from(result.data or {}, job_id, attempts[-1].orchestrator_url if attempts else None)

    async def cancel(self, user_id: UUID, job_id: UUID) -> EngineJob:
        try:
            return self._job(await self._engine.jobs.cancel(self._actors.reader(user_id), job_id))
        except JobNotQueued as exc:
            raise Conflict(str(exc)) from exc
        except EngineNotFound as exc:
            raise NotFound(f"job {job_id} not found") from exc

    def _job(self, job: EngineOwnJob) -> EngineJob:
        failure = job.failure
        state: JobState = job.state
        if failure is not None and failure.reason == "cancelled":
            state, failure = "cancelled", None  # its owner's wish, not a failure
        return EngineJob(
            id=job.id,
            state=state,
            started_at=job.started_at,
            ended_at=job.completed_at,
            failure=None
            if failure is None
            else JobFailure(category=job.category, recovery=job.recovery, message=failure.message),
            ask_again=self._images.refuses_at_first and refused_input(job),
        )
