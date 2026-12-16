"""The store's part of the jobs pages (D44): background pictures, and one list over every mode's table."""

from collections.abc import Mapping
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Select, and_, case, exists, insert, literal, null, or_, select, union_all, update
from sqlalchemy.ext.asyncio import AsyncEngine

from chatlpt.contracts import DELETED_CHAT, BackgroundPicture, Job, JobFailure, UsageRecord
from chatlpt.store import rows as r
from chatlpt.store import schema as t
from chatlpt.utils import utc


class SqlJobs:
    """A part of ``SqlStore``, which has the engine."""

    engine: AsyncEngine

    # -- replies a restart cut off ------------------------------------------------------------------

    async def end_streaming(self, error: str) -> int:
        async with self.engine.begin() as conn:
            result = await conn.execute(
                update(t.messages)
                .where(t.messages.c.state == "streaming")
                .values(state="uncertain", error=error)
            )
        return result.rowcount

    # -- background pictures ------------------------------------------------------------------------

    async def add_background(self, picture: BackgroundPicture) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(insert(t.background_pictures).values(_values(picture)))

    async def get_background(self, picture_id: UUID) -> BackgroundPicture | None:
        query = select(t.background_pictures).where(t.background_pictures.c.id == str(picture_id))
        async with self.engine.connect() as conn:
            row = (await conn.execute(query)).mappings().first()
        return _picture_from(row) if row else None

    async def open_backgrounds(self) -> list[BackgroundPicture]:
        table = t.background_pictures
        query = select(table).where(table.c.ended_at.is_(None)).order_by(table.c.created_at, table.c.id)
        async with self.engine.connect() as conn:
            return [_picture_from(row) for row in (await conn.execute(query)).mappings()]

    async def update_background(self, picture: BackgroundPicture) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(_while_open(picture))

    async def end_background(self, picture: BackgroundPicture, record: UsageRecord | None) -> bool:
        async with self.engine.begin() as conn:
            if (await conn.execute(_while_open(picture))).rowcount != 1:
                return False
            if record is not None:
                await conn.execute(insert(t.usage_records).values(r.usage_record_values(record)))
        return True

    async def backgrounds_to_expire(self, cutoff: datetime) -> list[BackgroundPicture]:
        table = t.background_pictures
        query = select(table).where(
            table.c.ended_at < cutoff, table.c.path.is_not(None), table.c.expired_at.is_(None)
        )
        async with self.engine.connect() as conn:
            return [_picture_from(row) for row in (await conn.execute(query)).mappings()]

    async def expire_background(self, picture_id: UUID, at: datetime) -> None:
        table = t.background_pictures
        async with self.engine.begin() as conn:
            await conn.execute(update(table).where(table.c.id == str(picture_id)).values(expired_at=at))

    # -- every mode ---------------------------------------------------------------------------------

    async def list_jobs(
        self, user_id: UUID, limit: int, before: tuple[datetime, UUID] | None = None
    ) -> list[Job]:
        jobs = union_all(*_sources(str(user_id))).subquery()
        query = select(jobs).order_by(jobs.c.created_at.desc(), jobs.c.id.desc()).limit(limit)
        if before is not None:
            at, record_id = before
            query = query.where(
                or_(jobs.c.created_at < at, and_(jobs.c.created_at == at, jobs.c.id < str(record_id)))
            )
        async with self.engine.connect() as conn:
            return [_job_from(row) for row in (await conn.execute(query)).mappings()]

    async def find_job(self, user_id: UUID, record_id: UUID) -> Job | None:
        jobs = union_all(*_sources(str(user_id))).subquery()
        async with self.engine.connect() as conn:
            row = (await conn.execute(select(jobs).where(jobs.c.id == str(record_id)))).mappings().first()
        return _job_from(row) if row else None


def _while_open(picture: BackgroundPicture) -> Any:
    table = t.background_pictures
    values = _values(picture)
    values.pop("id")
    return update(table).where(table.c.id == str(picture.id), table.c.ended_at.is_(None)).values(values)


def _sources(user_id: str) -> list[Select[Any]]:
    """The same columns from each table that holds a user's work."""
    messages, chats, images = t.messages.c, t.conversations.c, t.images.c
    pictures, calls, ledger = t.background_pictures.c, t.voice_calls.c, t.usage_records.c
    replies = (
        select(
            messages.id.label("id"),
            literal("chat").label("kind"),
            literal("immediate").label("mode"),
            case(
                (messages.state == "streaming", "running"),
                (messages.state == "complete", "succeeded"),
                else_=messages.state,
            ).label("state"),
            chats.title.label("title"),
            chats.id.label("conversation_id"),
            messages.job_id.label("job_id"),
            messages.retail_usd.label("retail_usd"),
            messages.created_at.label("created_at"),
            # the first query types the union's columns
            literal(None, t.messages.c.created_at.type).label("ended_at"),
        )
        .join(t.conversations, chats.id == messages.conversation_id)
        # what was said in a call is the call's, not a reply of its own
        .where(chats.user_id == user_id, messages.role == "assistant", messages.voice_call_id.is_(None))
    )
    drawn = select(
        images.id,
        literal("image"),
        literal("immediate"),
        literal("succeeded"),
        images.prompt,
        images.conversation_id,
        images.job_id,
        images.retail_usd,
        images.created_at,
        images.created_at,
    ).where(images.user_id == user_id)
    background = select(
        pictures.id,
        literal("image"),
        literal("async"),
        pictures.state,
        pictures.prompt,
        null(),
        pictures.job_id,
        pictures.retail_usd,
        pictures.created_at,
        pictures.ended_at,
    ).where(pictures.user_id == user_id)
    spoken = (
        select(
            calls.id,
            literal("voice"),
            literal("session"),
            case(
                (calls.state != "ended", "running"),
                (calls.live_at.is_(None), "failed"),
                (calls.ending == "abandoned", "uncertain"),
                else_="succeeded",
            ),
            case((chats.id.is_(None), DELETED_CHAT), else_=chats.title),
            chats.id,
            calls.session_id,
            calls.retail_usd,
            calls.created_at,
            calls.ended_at,
        )
        .select_from(t.voice_calls)
        .outerjoin(t.conversations, chats.id == calls.conversation_id)
        .where(calls.user_id == user_id)
    )
    deleted = select(
        ledger.message_id,
        ledger.kind,
        literal("immediate"),
        literal("succeeded"),
        literal(DELETED_CHAT),
        null(),
        ledger.job_id,
        ledger.retail_usd,
        ledger.created_at,
        ledger.created_at,
    ).where(
        ledger.user_id == user_id,
        ledger.kind != "voice",
        ~exists().where(messages.id == ledger.message_id),
        ~exists().where(images.id == ledger.message_id),
        ~exists().where(pictures.id == ledger.message_id),
    )
    return [replies, drawn, background, spoken, deleted]


def _job_from(row: Mapping[Any, Any]) -> Job:
    return Job(
        id=UUID(row["id"]),
        kind=row["kind"],
        mode=row["mode"],
        state=row["state"],
        title=row["title"],
        conversation_id=r.uuid_or_none(row["conversation_id"]),
        job_id=r.uuid_or_none(row["job_id"]),
        retail=r.money_or_none(row["retail_usd"]),
        created_at=utc(row["created_at"]),
        ended_at=_utc(row["ended_at"]),
    )


def _utc(value: datetime | None) -> datetime | None:
    return None if value is None else utc(value)


def _picture_from(row: Mapping[Any, Any]) -> BackgroundPicture:
    failed = row["failure_message"] is not None
    price = r.money_or_none(row["price_usd"])
    assert price is not None  # the column is NOT NULL
    return BackgroundPicture(
        id=UUID(row["id"]),
        user_id=UUID(row["user_id"]),
        prompt=row["prompt"],
        state=row["state"],
        asks=row["asks"],
        asked_at=utc(row["asked_at"]),
        job_id=r.uuid_or_none(row["job_id"]),
        price=price,
        retail=r.money_or_none(row["retail_usd"]),
        failure=JobFailure(
            category=row["failure_category"],
            recovery=row["failure_recovery"],
            message=row["failure_message"],
        )
        if failed
        else None,
        path=row["path"],
        content_type=row["content_type"],
        width=row["width"],
        height=row["height"],
        expired=row["expired_at"] is not None,
        created_at=utc(row["created_at"]),
        started_at=_utc(row["started_at"]),
        ended_at=_utc(row["ended_at"]),
    )


def _values(picture: BackgroundPicture) -> dict[str, Any]:
    failure = picture.failure
    return {
        "id": str(picture.id),
        "user_id": str(picture.user_id),
        "prompt": picture.prompt,
        "state": picture.state,
        "asks": picture.asks,
        "asked_at": picture.asked_at,
        "job_id": None if picture.job_id is None else str(picture.job_id),
        "price_usd": str(picture.price.amount),
        "retail_usd": None if picture.retail is None else str(picture.retail.amount),
        "failure_category": None if failure is None else failure.category,
        "failure_recovery": None if failure is None else failure.recovery,
        "failure_message": None if failure is None else failure.message,
        "path": picture.path,
        "content_type": picture.content_type,
        "width": picture.width,
        "height": picture.height,
        "created_at": picture.created_at,
        "started_at": picture.started_at,
        "ended_at": picture.ended_at,
    }
