"""Connecting a company account, so that MCP clients signed in with it act as this ChatLPT user (D39).

The round trip to the issuer is bound to the person who began it: the signed cookie names their user id, and
the callback takes it only from the same session. It begins with a POST that carries the CSRF header, so
another site cannot start it.
"""

import logging
import secrets
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel

from chatlpt.contracts import User
from chatlpt.errors import Conflict, NotAuthenticated, NotFound
from chatlpt.http.sessions import OAUTH_COOKIE, Sessions, csrf_guard
from chatlpt.runtime import CONNECT_PATH, Application, public_url

_LOG = logging.getLogger(__name__)
CALLBACK_PATH = "/api/connect/callback"


class CompanyAccount(BaseModel):
    """``can_disconnect`` is false when the person signs in to ChatLPT with it (D43)."""

    email: str | None
    can_disconnect: bool = True


class ConnectOut(BaseModel):
    """``mcp_url`` is null when this ChatLPT serves no MCP; ``account`` when none is connected."""

    mcp_url: str | None = None
    account: CompanyAccount | None = None


def connect_router(
    app: Application, sessions: Sessions, current_user: Callable[[Request], Awaitable[User]]
) -> APIRouter:
    router = APIRouter(prefix="/api/connect", tags=["connect"], dependencies=[Depends(csrf_guard)])
    Current = Annotated[User, Depends(current_user)]

    @router.get("", response_model=ConnectOut)
    async def status(user: Current) -> ConnectOut:
        if app.mcp is None or app.links is None:
            return ConnectOut()
        linked = await app.links.current(user)
        return ConnectOut(
            mcp_url=public_url(app.settings, app.mcp.settings.mcp_path),
            account=None
            if linked is None
            else CompanyAccount(email=linked.email, can_disconnect=app.links.may_unlink(user)),
        )

    @router.post("/start")
    async def start(user: Current) -> JSONResponse:
        if app.issuer is None or app.mcp is None:
            raise NotFound("MCP is not enabled")
        state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
        url = await app.issuer.authorization_url(public_url(app.settings, CALLBACK_PATH), state, verifier)
        response = JSONResponse({"url": url})
        sessions.start_oauth(response, _purpose(user), state, verifier, CONNECT_PATH)
        return response

    @router.get("/callback", include_in_schema=False)
    async def callback(
        request: Request, code: str = "", state: str = "", error: str = ""
    ) -> RedirectResponse:
        if app.issuer is None or app.links is None or app.mcp is None:
            raise NotFound("MCP is not enabled")
        try:
            user = await current_user(request)
            verifier, _ = sessions.finish_oauth(request, _purpose(user), state)
            if error or not code:
                raise NotAuthenticated(error or "no code")
            identity = await app.issuer.exchange(public_url(app.settings, CALLBACK_PATH), code, verifier)
            await app.links.link(user, identity)
        except (NotAuthenticated, Conflict) as exc:
            _LOG.warning(
                "company account not connected",
                extra={"event": "auth.issuer_link_failed", "detail": str(exc)},
            )
            return _back("?error=taken" if isinstance(exc, Conflict) else "?error=failed")
        return _back()

    @router.delete("", status_code=204)
    async def disconnect(user: Current) -> Response:
        if app.links is not None:
            await app.links.unlink(user)
        return Response(status_code=204)

    return router


def _purpose(user: User) -> str:
    """What the sign-in cookie says it is for, so no other flow, and no other person, can finish it."""
    return f"connect:{user.id}"


def _back(query: str = "") -> RedirectResponse:
    redirect = RedirectResponse(CONNECT_PATH + query, status_code=302)
    redirect.delete_cookie(OAUTH_COOKIE, path="/")
    return redirect
