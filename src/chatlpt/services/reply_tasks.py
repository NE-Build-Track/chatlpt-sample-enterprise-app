"""Replies run in tasks of their own, so that a browser that leaves does not lose a paid answer.

This owns those tasks, the queue each one's reader takes events from, and their end at shutdown: a reply gets
``DRAIN_S`` to finish, and one that has not is stopped and its message ended ``uncertain`` with what is known
of it. Nothing may stay ``streaming`` with nobody writing it.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from uuid import UUID

from chatlpt.contracts import ReplyEvent
from chatlpt.errors import AppError
from chatlpt.protocols import ConversationStore

_LOG = logging.getLogger(__name__)
ReplyQueue = asyncio.Queue[ReplyEvent | None]
DRAIN_S = 60.0  # how long a stop waits for replies to finish
END_S = 2.0  # and then for the ones it stopped to write down how they ended
STOPPED = "ChatLPT stopped while this reply was being written"
UNEXPECTED = "the reply failed unexpectedly"


class ReplyTasks:
    def __init__(self, store: ConversationStore) -> None:
        self._store = store
        self._tasks: set[asyncio.Task[None]] = set()

    def detach(self, events: AsyncIterator[ReplyEvent]) -> ReplyQueue:
        """Produce ``events`` in a task; they arrive on the queue, ``None`` last."""
        queue: ReplyQueue = asyncio.Queue()
        task = asyncio.create_task(self._drive(events, queue))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return queue

    async def _drive(self, events: AsyncIterator[ReplyEvent], queue: ReplyQueue) -> None:
        writing: UUID | None = None  # the reply being written: its row says "streaming" until it ends
        try:
            async for event in events:
                if event.type in ("start", "done"):
                    writing = event.message.id if event.type == "start" and event.message else None
                queue.put_nowait(event)
        except asyncio.CancelledError:  # only ``drain`` cancels
            await self._cut_off(writing, STOPPED)
            queue.put_nowait(ReplyEvent(type="error", error=STOPPED))
            raise
        except AppError as error:
            retry = getattr(error, "retry_after_s", None)
            await self._cut_off(writing, UNEXPECTED)
            queue.put_nowait(ReplyEvent(type="error", error=str(error), retry_after_s=retry))
        except Exception:
            _LOG.exception("reply crashed", extra={"event": "chat.reply_crashed"})
            await self._cut_off(writing, UNEXPECTED)
            queue.put_nowait(ReplyEvent(type="error", error=UNEXPECTED))
        finally:
            queue.put_nowait(None)

    async def _cut_off(self, message_id: UUID | None, why: str) -> None:
        """End a reply whose failure the pipeline did not record: nobody will write it any more."""
        try:
            message = None if message_id is None else await self._store.get_message(message_id)
            if message is not None and message.state == "streaming":
                await self._store.update_message(
                    message.model_copy(update={"state": "uncertain", "error": why})
                )
        except Exception:  # the person is still told; the next start ends the row (``reconcile``)
            _LOG.exception("cut-off reply not recorded", extra={"event": "chat.cut_off_failed"})

    async def drain(self) -> None:
        """At shutdown: wait for the replies being written, ``DRAIN_S`` at most, then stop the rest."""
        if not self._tasks:
            return
        _, late = await asyncio.wait(self._tasks, timeout=DRAIN_S)
        if not late:
            return
        _LOG.warning("replies stopped", extra={"event": "chat.stopped", "count": len(late)})
        for task in late:
            task.cancel()
        await asyncio.wait(late, timeout=END_S)
