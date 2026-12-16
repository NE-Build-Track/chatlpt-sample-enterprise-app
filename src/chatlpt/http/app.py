"""``create_app``: routes, error mapping, health, and the static React bundle with SPA fallback."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from chatlpt.contracts import AppHealth
from chatlpt.errors import AppError, ChatUnavailable, NotFound, TooManyAttempts, VoiceRefused
from chatlpt.http.mcp import mount_chatlpt_mcp
from chatlpt.http.routes_admin import admin_router
from chatlpt.http.routes_auth import auth_router, oauth_redirect_uris
from chatlpt.http.routes_chat import chat_router
from chatlpt.http.routes_company import SIGN_IN_CALLBACK_PATH, company_router
from chatlpt.http.routes_connect import CALLBACK_PATH, connect_router
from chatlpt.http.routes_jobs import jobs_router
from chatlpt.http.routes_voice import voice_router
from chatlpt.http.sessions import Sessions, current_user_dependency
from chatlpt.runtime import Application, package_version, public_url

_LOG = logging.getLogger(__name__)


def create_app(app: Application, *, manage_lifecycle: bool = True) -> FastAPI:
    secret = app.settings.session_secret
    if secret is None or not secret.get_secret_value():
        raise AppError("CHATLPT_SESSION_SECRET is required to serve (chatlpt gen-secret)")
    sessions = Sessions(
        secret.get_secret_value(),
        ttl_s=app.settings.session_ttl_hours * 3600,
        secure=app.settings.secure_cookies,
    )
    current_user = current_user_dependency(app, sessions)
    if app.oauth:
        _check_public_base_url(app.settings.public_base_url)
        _LOG.info(
            "register these OAuth redirect URIs with each provider",
            extra={"event": "auth.oauth_redirects", "redirect_uris": oauth_redirect_uris(app)},
        )
    if app.mcp is not None:
        _check_public_base_url(app.settings.public_base_url)
        _LOG.info(
            "register this redirect URI with the issuer of MCP's tokens",
            extra={"event": "mcp.redirect", "redirect_uri": public_url(app.settings, CALLBACK_PATH)},
        )

    if app.company is not None:
        _check_public_base_url(app.settings.public_base_url)
        _LOG.info(
            "register this redirect URI with the company's issuer",
            extra={
                "event": "auth.company_redirect",
                "redirect_uri": public_url(app.settings, SIGN_IN_CALLBACK_PATH),
            },
        )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if manage_lifecycle:
            await app.start()
        try:
            yield
        finally:
            if manage_lifecycle:
                await app.stop()

    api = FastAPI(title="ChatLPT", version=package_version(), lifespan=lifespan)
    _install_error_handlers(api)

    @api.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @api.get("/readyz", response_model=AppHealth)
    async def readyz() -> JSONResponse:
        health = await app.health()
        return JSONResponse(health.model_dump(mode="json"), status_code=200 if health.ready else 503)

    api.include_router(auth_router(app, sessions, current_user))
    api.include_router(company_router(app, sessions))
    api.include_router(chat_router(app, current_user))
    api.include_router(admin_router(app, current_user))
    api.include_router(jobs_router(app, current_user))
    api.include_router(voice_router(app, sessions, current_user))
    api.include_router(connect_router(app, sessions, current_user))
    if app.mcp is not None:
        mount_chatlpt_mcp(api, app, app.mcp)
    _mount_static(api, Path(app.settings.static_dir))
    return api


def _check_public_base_url(url: str) -> None:
    """OAuth callbacks and the MCP address are built from CHATLPT_PUBLIC_BASE_URL, and must match what the
    providers have."""
    parts = urlsplit(url)
    local = parts.hostname in ("localhost", "127.0.0.1", "::1")
    if (parts.scheme != "https" and not (parts.scheme == "http" and local)) or not parts.hostname:
        raise AppError(
            f"CHATLPT_PUBLIC_BASE_URL={url!r} cannot carry a sign-in or MCP: use the https URL "
            "people open (http only on localhost). See docs/RELIABILITY.md#sign-in-with-google-and-github"
        )


def _install_error_handlers(api: FastAPI) -> None:
    @api.exception_handler(AppError)
    async def app_error(_: Request, exc: AppError) -> JSONResponse:
        retry = isinstance(exc, ChatUnavailable | TooManyAttempts | VoiceRefused)
        headers = {"Retry-After": str(exc.retry_after_s)} if retry else None  # type: ignore[attr-defined]
        body: dict[str, str] = {"error": str(exc), "type": type(exc).__name__}
        if isinstance(exc, VoiceRefused):
            body["ending"] = exc.ending
        return JSONResponse(body, status_code=exc.status_code, headers=headers)


def _mount_static(api: FastAPI, static_dir: Path) -> None:
    index = static_dir / "index.html"
    if not index.exists():
        return  # API-only (the UI is not built); /readyz still answers
    if (static_dir / "assets").is_dir():
        api.mount("/assets", StaticFiles(directory=static_dir / "assets"), name="assets")

    @api.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path.startswith(".well-known/"):  # a client asks for a document there: a web page is no answer
            raise NotFound("no such document")
        candidate = (static_dir / path).resolve()
        if path and candidate.is_file() and static_dir.resolve() in candidate.parents:
            return FileResponse(candidate)
        # The shell is never cached: a reload always names the current hashed assets.
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
