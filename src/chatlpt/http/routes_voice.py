"""Voice call routes (plan 09, D32): availability, start, the call's same-origin WebSocket, and hang up.

The socket is bound three ways before anything is paid: the signed-in session's cookie, an Origin that is
the app's own, and the call's owner. The service then opens the runner's session and relays until the
call ends; see ``chatlpt.services.voice``.
"""

import logging
from collections.abc import Awaitable, Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, WebSocket

from chatlpt.contracts import User, VoiceAvailability, VoiceCall, VoiceStarted
from chatlpt.errors import AppError
from chatlpt.http.sessions import Sessions, csrf_guard
from chatlpt.http.voice_socket import BrowserSocket, same_origin
from chatlpt.runtime import Application

_LOG = logging.getLogger(__name__)
CLOSE_POLICY = 1008  # the upgrade was not the app's own, or not the call owner's


def voice_router(
    app: Application, sessions: Sessions, current_user: Callable[[Request], Awaitable[User]]
) -> APIRouter:
    router = APIRouter(prefix="/api", tags=["voice"])
    Current = Annotated[User, Depends(current_user)]

    @router.get("/voice", response_model=VoiceAvailability)
    async def availability(user: Current) -> VoiceAvailability:
        return await app.voice.availability(user)

    @router.post(
        "/conversations/{conversation_id}/voice",
        response_model=VoiceStarted,
        dependencies=[Depends(csrf_guard)],
    )
    async def start(conversation_id: UUID, user: Current) -> VoiceStarted:
        return await app.voice.start(user, conversation_id)

    @router.get("/voice/calls/{call_id}", response_model=VoiceCall)
    async def get_call(call_id: UUID, user: Current) -> VoiceCall:
        return await app.voice.get(user, call_id)

    @router.post("/voice/calls/{call_id}/end", response_model=VoiceCall, dependencies=[Depends(csrf_guard)])
    async def end(call_id: UUID, user: Current) -> VoiceCall:
        return await app.voice.end(user, call_id)

    @router.websocket("/voice/calls/{call_id}/socket")
    async def socket(websocket: WebSocket, call_id: UUID) -> None:
        user = await _socket_user(app, sessions, websocket)
        if user is None:
            await websocket.close(code=CLOSE_POLICY, reason="not allowed")
            return
        await websocket.accept()
        try:
            await app.voice.connect(user, call_id, BrowserSocket(websocket))
        except AppError as error:  # not the owner's, or gone: the same answer either way
            await BrowserSocket(websocket).close(CLOSE_POLICY, type(error).__name__)

    return router


async def _socket_user(app: Application, sessions: Sessions, websocket: WebSocket) -> User | None:
    """The signed-in user behind an upgrade from the app's own origin, or None (refused before accept)."""
    if not same_origin(websocket, app.settings.public_base_url):
        _LOG.warning("voice socket refused", extra={"event": "voice.cross_origin"})
        return None
    user_id = sessions.read(websocket)
    if user_id is None:
        return None
    try:
        return await app.auth.current(user_id)
    except AppError:
        return None
