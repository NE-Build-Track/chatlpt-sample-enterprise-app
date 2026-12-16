"""Pictures drawn in the background (D44): asked for now, drawn by the engine's worker, settled here.

``ask`` keeps the picture, asks the engine for an async job and returns; no request waits for the drawing.
Everything after that is this service's loop, which works only from what is stored: ChatLPT's row and the
engine's job. A restart at any point therefore changes nothing.

**Charged once.** A picture is charged in the one transaction that also ends its row, and only if the row had
not ended: ``BackgroundPictureStore.end_background``. Whatever happened before that transaction is repeated
safely (the result is read again and the file written again), and after it the row is never looked at again.

**Paid once.** The row is kept before the engine is asked, and each ask has its own ``operation_ref``, under
which the engine runs at most one job. A row with no ``job_id`` is looked up by that reference before it is
asked for again.
"""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID
from weakref import WeakValueDictionary

from chatlpt.contracts import (
    BackgroundPicture,
    EngineJob,
    JobFailure,
    JobState,
    Money,
    NewPicture,
    PictureOffer,
    TokenUsage,
    UsageRecord,
    User,
)
from chatlpt.errors import AppError, ChatUnavailable, Conflict, NotFound, ReplyFailed
from chatlpt.protocols import BackgroundPictureStore, Clock, ImageFiles, ImagePriceSource, PictureJobs
from chatlpt.utils import new_id

_LOG = logging.getLogger(__name__)
POLL_S = 2.0  # how often an open picture's job is read, from the engine's own database in this process
LATER = timedelta(seconds=30)  # before a picture that could not be settled is tried again
ASK_FOR = timedelta(minutes=10)  # how long an engine that cannot take the job is asked again
COLLECT_FOR = timedelta(hours=1)  # how long a drawn picture's file is fetched again
LOST = JobFailure(category="reporting", recovery="check", message="the result is no longer kept")


class BackgroundPictures:
    def __init__(
        self,
        backend: PictureJobs | None,
        store: BackgroundPictureStore,
        files: ImageFiles,
        prices: ImagePriceSource,
        clock: Clock,
        *,
        retention: timedelta,
    ) -> None:
        self._backend = backend
        self._store = store
        self._files = files
        self._prices = prices
        self._clock = clock
        self._retention = retention
        self._wake = asyncio.Event()
        self._later: dict[UUID, datetime] = {}
        self._locks: WeakValueDictionary[UUID, asyncio.Lock] = WeakValueDictionary()  # kept while used

    # -- what a user does ---------------------------------------------------------------------------

    def offer(self) -> PictureOffer:
        table = self._prices.table()
        ready: bool = False
        reason: str | None = "pictures are not configured"
        if self._backend is not None:
            ready, reason = self._backend.ready()
        price = Money(amount=table.price_per_unit, currency=table.currency)
        return PictureOffer(available=ready, reason=reason, price=price)

    async def ask(self, user: User, request: NewPicture) -> BackgroundPicture:
        """Keep the picture, hand it to the engine, and return. It costs the price of now, if it arrives."""
        offer = self.offer()
        if not offer.available:
            raise ChatUnavailable(offer.reason or "pictures are not available right now")
        now = self._clock.now()
        picture = BackgroundPicture(
            id=new_id(),
            user_id=user.id,
            prompt=request.prompt.strip(),
            asked_at=now,
            price=offer.price,
            created_at=now,
        )
        await self._store.add_background(picture)
        self._wake.set()  # before the step below: the loop takes over if that fails or is cut off
        _log("asked", picture)
        await self._try(picture.id)
        return await self._owned(user, picture.id)

    async def cancel(self, user: User, picture_id: UUID) -> BackgroundPicture:
        """Only while it waits: once a runner has it, it is being paid for."""
        await self._owned(user, picture_id)
        backend = self._backend
        if backend is None:
            raise ChatUnavailable("pictures are not configured")
        async with self._locked(picture_id) as picture:
            if picture.state == "cancelled":
                return picture
            if picture.ended_at is not None:
                raise Conflict("This picture has already ended.")
            job_id = picture.job_id
            if job_id is None:
                found = await backend.find(user.id, picture.operation_ref, picture.asked_at)
                job_id = None if found is None else found.id
            if job_id is not None:
                try:
                    await backend.cancel(user.id, job_id)
                except Conflict as exc:
                    raise Conflict("It is already being drawn, so it cannot be cancelled.") from exc
            return await self._end(picture.model_copy(update={"job_id": job_id}), "cancelled", None)

    async def open(self, user: User, picture_id: UUID) -> tuple[BackgroundPicture, str]:
        """The picture and its file's path, for its owner."""
        picture = await self._owned(user, picture_id)
        if picture.path is None or picture.expired:
            raise NotFound("this picture is not available")
        return picture, self._files.path(picture.path)

    async def _owned(self, user: User, picture_id: UUID) -> BackgroundPicture:
        picture = await self._store.get_background(picture_id)
        if picture is None or picture.user_id != user.id:
            raise NotFound("job not found")  # never reveals another user's
        return picture

    # -- the loop -----------------------------------------------------------------------------------

    async def run(self) -> None:
        """Until cancelled. With nothing open it waits to be woken, and asks no database."""
        while True:
            self._wake.clear()
            try:
                left = await self.settle()
            except Exception:
                _LOG.exception("background pictures not settled", extra={"event": "background.loop_failed"})
                left = 1
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), POLL_S if left else None)

    async def settle(self) -> int:
        """One look at every open picture. How many are still open."""
        if self._backend is None:
            return 0  # no engine in this run: they wait for one that has it
        now = self._clock.now()
        for picture in await self._store.open_backgrounds():
            if self._later.get(picture.id, now) <= now:
                await self._try(picture.id)
        left = {p.id for p in await self._store.open_backgrounds()}
        self._later = {k: v for k, v in self._later.items() if k in left}
        return len(left)

    async def _try(self, picture_id: UUID) -> None:
        """One step for one picture. A failure here is ChatLPT's, not the job's: the picture stays open."""
        try:
            async with self._locked(picture_id) as picture:
                if picture.ended_at is None and self._backend is not None:
                    await self._step(self._backend, picture)
        except Exception:
            self._later[picture_id] = self._clock.now() + LATER
            _LOG.exception(
                "background picture not settled, tried again later",
                extra={"event": "background.settle_failed", "picture_id": str(picture_id)},
            )

    async def _step(self, backend: PictureJobs, picture: BackgroundPicture) -> None:
        if picture.job_id is None:
            job = await self._hand_over(backend, picture)
            if job is None:
                return
            picture = picture.model_copy(update={"job_id": job.id})
            await self._store.update_background(picture)
        else:
            try:
                job = await backend.get(picture.user_id, picture.job_id)
            except NotFound:  # the engine's database was reset
                await self._end(picture, "uncertain", LOST)
                return
        if job.state == "queued" or job.state == "running":
            if (job.state, job.started_at) != (picture.state, picture.started_at):
                changes = {"state": job.state, "started_at": job.started_at}
                await self._store.update_background(picture.model_copy(update=changes))
        elif job.state == "succeeded":
            await self._collect(backend, picture, job)
        elif job.ask_again and picture.asks == 1:
            _log("asked_again", picture)
            again: dict[str, Any] = {
                "asks": 2,
                "asked_at": self._clock.now(),
                "job_id": None,
                "state": "queued",
            }
            await self._store.update_background(picture.model_copy(update=again))
        else:
            picture = picture.model_copy(update={"started_at": job.started_at})
            await self._end(picture, job.state, job.failure)

    async def _hand_over(self, backend: PictureJobs, picture: BackgroundPicture) -> EngineJob | None:
        """The engine's job for the latest ask: the one it has already, or a new one. None: not yet."""
        found = await backend.find(picture.user_id, picture.operation_ref, picture.asked_at)
        if found is not None:
            return found
        try:
            return await backend.submit(picture.user_id, picture.prompt, picture.operation_ref)
        except ChatUnavailable as exc:
            waits = exc.failure is not None and exc.failure.recovery == "retry"
            if waits and self._clock.now() - picture.asked_at < ASK_FOR:
                self._later[picture.id] = self._clock.now() + LATER
                _log("waiting", picture, reason=str(exc))
                return None
            failure = (exc.failure or JobFailure()).model_copy(update={"message": str(exc)})
        except ReplyFailed as exc:
            failure = JobFailure(message=str(exc))
        await self._end(picture, "failed", failure)
        return None

    async def _collect(self, backend: PictureJobs, picture: BackgroundPicture, job: EngineJob) -> None:
        """Store the drawn picture, then end it and charge for it in one transaction."""
        picture = picture.model_copy(update={"started_at": job.started_at})
        try:
            result = await backend.picture(picture.user_id, job.id)
        except NotFound:  # ChatLPT was away for longer than the engine keeps results
            await self._end(picture, "failed", LOST)
            return
        except ReplyFailed as exc:
            unusable = JobFailure(category="execution", recovery="final", message=str(exc))
            await self._end(picture, "failed", unusable)
            return
        data = result.data
        if data is None:
            try:
                data = await self._files.fetch(result.url)
            except Exception:
                if self._clock.now() - (job.ended_at or picture.asked_at) < COLLECT_FOR:
                    raise
                await self._end(picture, "failed", LOST)
                return
        stored = {
            "path": self._files.save(picture.id, result.content_type, data),
            "content_type": result.content_type,
            "width": result.width,
            "height": result.height,
            "retail": picture.price,
        }
        await self._end(picture.model_copy(update=stored), "succeeded", None)

    async def _end(
        self, picture: BackgroundPicture, state: JobState, failure: JobFailure | None
    ) -> BackgroundPicture:
        """The one way a picture ends, and the one place that charges for it."""
        now = self._clock.now()
        ended = picture.model_copy(update={"state": state, "failure": failure, "ended_at": now})
        if await self._store.end_background(ended, _ledger_row(ended, now)):
            _log("ended", ended, state=state, failure=None if failure is None else failure.message)
        return ended

    @contextlib.asynccontextmanager
    async def _locked(self, picture_id: UUID) -> AsyncIterator[BackgroundPicture]:
        """The picture as it is now, held still: a cancel, an ask and the loop never act on it at once."""
        async with self._locks.setdefault(picture_id, asyncio.Lock()):
            picture = await self._store.get_background(picture_id)
            assert picture is not None  # rows are never deleted
            yield picture

    async def expire_old(self) -> int:
        """Delete files older than the retention window; rows stay and say so."""
        now = self._clock.now()
        expired = 0
        for picture in await self._store.backgrounds_to_expire(now - self._retention):
            assert picture.path is not None
            try:
                self._files.delete(picture.path)
            except (AppError, OSError) as error:
                _log("expire_failed", picture, reason=str(error))
                continue
            await self._store.expire_background(picture.id, now)
            expired += 1
        return expired


def _ledger_row(picture: BackgroundPicture, now: datetime) -> UsageRecord | None:
    """The retail book's entry. Only a stored picture has a price to pay."""
    if picture.retail is None:
        return None
    return UsageRecord(
        message_id=picture.id,
        kind="image",
        user_id=picture.user_id,
        conversation_id=None,
        job_id=picture.job_id,
        usage=TokenUsage(prompt_tokens=0, completion_tokens=0),
        retail=picture.retail,
        created_at=now,
    )


def _log(what: str, picture: BackgroundPicture, **more: Any) -> None:
    _LOG.info(
        "background picture",
        extra={
            "event": f"background.{what}",
            "picture_id": str(picture.id),
            "job_id": None if picture.job_id is None else str(picture.job_id),
            **more,
        },
    )
