"""Whose access token this is: the engine's token check, resolved to a ChatLPT user (D39).

The engine's own authenticator verifies the token (signature, issuer, audience, expiry). This one wraps it and
answers the actor the web app uses for that person, so both share one allocation. The token's subject is
looked up as a linked company account, never by email.

The actor may only read. A token that may not spend (no ``jobs.run`` scope) is refused whole, because
``chatlpt_ask`` spends. The engine's own ``run_job`` is then refused by its policy: it would spend the user's
allocation with no charge in ChatLPT's books.

A good sign-in whose account is not connected is let in with no permission, so that ChatLPT's tools can tell
the person where to connect it. Refused here, an MCP app only asks them to sign in again (D39).
"""

from livepeer_builder import AccessDenied, ActorContext, AuthRequest
from livepeer_builder.protocols import Authenticator

from chatlpt.contracts import NOT_CONNECTED
from chatlpt.protocols import IssuerLinkStore

READS = frozenset({"discover", "jobs.read", "costs.read"})


class LinkedUserAuthenticator:
    def __init__(self, inner: Authenticator, links: IssuerLinkStore, *, tenant_id: str) -> None:
        self._inner = inner
        self._links = links
        self._tenant_id = tenant_id

    async def authenticate(self, request: AuthRequest) -> ActorContext | None:
        token = await self._inner.authenticate(request)
        if token is None or token.auth is None or token.auth.issuer is None:
            return None
        if "jobs.run" not in token.permissions:
            raise AccessDenied("this sign-in may not spend: ask for the jobs.run scope")
        user = await self._links.user_by_issuer(token.auth.issuer, token.actor_id)
        if user is None:  # without ``auth``: the engine lists each person it is given as an actor to allot
            return ActorContext(actor_id=NOT_CONNECTED, tenant_id=self._tenant_id)
        if user.disabled:
            raise AccessDenied("this ChatLPT account is disabled")
        return ActorContext(
            actor_id=str(user.id),
            tenant_id=self._tenant_id,
            permissions=READS & token.permissions,
            auth=token.auth,
        )

    def challenge(self) -> str | None:
        return self._inner.challenge()
