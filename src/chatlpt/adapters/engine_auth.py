"""Whose access token this is: the engine's token check, resolved to a ChatLPT user (D39).

The engine's own authenticator verifies the token (signature, issuer, audience, expiry). This one wraps it and
answers the actor the web app uses for that person, so both share one allocation. The token's subject is
looked up as a linked company account, never by email.

The actor may only read. A token that may not spend (no ``jobs.run`` scope) is refused whole, because
``chatlpt_ask`` spends. The engine's own ``run_job`` is then refused by its policy: it would spend the user's
allocation with no charge in ChatLPT's books.
"""

from livepeer_builder import AccessDenied, ActorContext, AuthRequest
from livepeer_builder.protocols import Authenticator

from chatlpt.protocols import IssuerLinkStore

READS = frozenset({"discover", "jobs.read", "costs.read"})


class LinkedUserAuthenticator:
    def __init__(
        self, inner: Authenticator, links: IssuerLinkStore, *, tenant_id: str, connect_url: str
    ) -> None:
        self._inner = inner
        self._links = links
        self._tenant_id = tenant_id
        self._connect_url = connect_url

    async def authenticate(self, request: AuthRequest) -> ActorContext | None:
        token = await self._inner.authenticate(request)
        if token is None or token.auth is None or token.auth.issuer is None:
            return None
        if "jobs.run" not in token.permissions:
            raise AccessDenied("this sign-in may not spend: ask for the jobs.run scope")
        user = await self._links.user_by_issuer(token.auth.issuer, token.actor_id)
        # 403, not 401: the sign-in is good, and a client answers a 401 by signing in again
        if user is None:
            raise AccessDenied(
                "this company account is not connected to a ChatLPT account: connect it at "
                f"{self._connect_url}"
            )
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
