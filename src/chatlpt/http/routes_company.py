"""Signing in to the website with a company account (plan 13, D43): to the issuer, and back.

The round trip is the Google and GitHub one (D27): authorization code with PKCE, a signed cookie holding the
state, and every failure back on the login page with a reason. The issuer's ID token is the proof of who came
back; ``adapters/oauth.py`` checks it, its nonce and its tenant.
"""

import logging
import secrets

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from chatlpt.errors import (
    AccountDisabled,
    InvalidRequest,
    IssuerUnavailable,
    NotAuthenticated,
    NotFound,
    WrongTenant,
)
from chatlpt.http.routes_auth import back_from_sign_in, local_path, sign_in_failed
from chatlpt.http.sessions import Sessions
from chatlpt.runtime import Application, public_url

_LOG = logging.getLogger(__name__)
SIGN_IN_CALLBACK_PATH = "/api/auth/company/callback"
PURPOSE = "company"  # what the cookie is for: a round trip begun to connect an account is no sign-in


def company_router(app: Application, sessions: Sessions) -> APIRouter:
    router = APIRouter(prefix="/api/auth/company", include_in_schema=False)
    callback_url = public_url(app.settings, SIGN_IN_CALLBACK_PATH)

    @router.get("/start")
    async def start(next: str = "/") -> RedirectResponse:
        if app.issuer is None or app.company is None:
            raise NotFound("sign-in with a company account is not configured")
        next_url = local_path(next)
        if next_url is None:
            raise InvalidRequest("next must be a local path")
        state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
        try:
            url = await app.issuer.authorization_url(callback_url, state, verifier)
        except IssuerUnavailable as exc:
            return sign_in_failed(PURPOSE, "company_unavailable", str(exc))
        redirect = RedirectResponse(url, 302)
        sessions.start_oauth(redirect, PURPOSE, state, verifier, next_url)
        return redirect

    @router.get("/callback")
    async def callback(
        request: Request, code: str = "", state: str = "", error: str = ""
    ) -> RedirectResponse:
        if app.issuer is None or app.company is None:
            raise NotFound("sign-in with a company account is not configured")
        try:
            verifier, next_url = sessions.finish_oauth(request, PURPOSE, state)
        except NotAuthenticated as exc:
            return sign_in_failed(PURPOSE, str(exc))  # "expired" or "mismatch"
        if error or not code:
            return sign_in_failed(
                PURPOSE, "cancelled" if error == "access_denied" else "company_failed", error
            )
        try:
            identity = await app.issuer.exchange(callback_url, code, verifier)
            user = await app.company.sign_in(identity)
        except WrongTenant as exc:
            return sign_in_failed(PURPOSE, "wrong_company", str(exc))
        except AccountDisabled:
            return sign_in_failed(PURPOSE, "disabled")
        except NotAuthenticated as exc:
            return sign_in_failed(PURPOSE, "company_failed", str(exc))
        except Exception as exc:  # as for Google and GitHub: a message on the login page, never a 500
            _LOG.exception(
                "company sign-in failed", extra={"event": "auth.oauth_failed", "provider": PURPOSE}
            )
            return sign_in_failed(PURPOSE, "company_failed", type(exc).__name__, logged=True)
        redirect = back_from_sign_in(next_url)
        sessions.issue(redirect, user.id)
        return redirect

    return router
