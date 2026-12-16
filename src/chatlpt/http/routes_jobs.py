"""The jobs pages' routes (D44): a user's own work in every mode, and pictures asked for in the background.

Another user's job is 404, as everything of theirs. Bodies carry what the user pays and nothing of the
network's (D42): see ``contracts/jobs.py``.
"""

from collections.abc import Awaitable, Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse

from chatlpt.contracts import JobDetail, JobPage, NewPicture, PictureOffer, User
from chatlpt.http.sessions import csrf_guard
from chatlpt.runtime import Application


def jobs_router(app: Application, current_user: Callable[[Request], Awaitable[User]]) -> APIRouter:
    router = APIRouter(prefix="/api/jobs", tags=["jobs"], dependencies=[Depends(csrf_guard)])
    Current = Annotated[User, Depends(current_user)]

    @router.get("", response_model=JobPage)
    async def list_jobs(user: Current, before: UUID | None = None) -> JobPage:
        """Newest first. ``before`` is the last answer's ``next``."""
        return await app.jobs.page(user, before)

    @router.get("/pictures", response_model=PictureOffer)
    async def offer(user: Current) -> PictureOffer:
        return app.background.offer()

    @router.post("/pictures", response_model=JobDetail, status_code=202)
    async def ask(body: NewPicture, user: Current) -> JobDetail:
        """Ask for a picture and leave: it is drawn, kept and charged whether or not anybody is watching."""
        picture = await app.background.ask(user, body)
        return await app.jobs.get(user, picture.id)

    @router.get("/{record_id}", response_model=JobDetail)
    async def get_job(record_id: UUID, user: Current) -> JobDetail:
        return await app.jobs.get(user, record_id)

    @router.post("/{record_id}/cancel", response_model=JobDetail)
    async def cancel(record_id: UUID, user: Current) -> JobDetail:
        """A background picture that still waits. 409 once it is being drawn."""
        await app.background.cancel(user, record_id)
        return await app.jobs.get(user, record_id)

    @router.get("/{record_id}/picture", include_in_schema=False)
    async def picture(record_id: UUID, user: Current) -> FileResponse:
        found, path = await app.background.open(user, record_id)
        return FileResponse(
            path, media_type=found.content_type, headers={"Cache-Control": "private, max-age=86400"}
        )

    return router
