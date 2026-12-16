"""Linking a company account to a ChatLPT user, so that its MCP tokens act as that user (D39).

The person is signed in to ChatLPT and has just proved the company account at the issuer, so the newest
link wins: it replaces their earlier account there, and any other user's link to this one. Emails are never
compared.
"""

import logging

from chatlpt.contracts import IssuerIdentity, User
from chatlpt.protocols import IssuerLinkStore

_LOG = logging.getLogger(__name__)


class LinkService:
    def __init__(self, links: IssuerLinkStore, issuer: str) -> None:
        self._links = links
        self._issuer = issuer

    async def current(self, user: User) -> IssuerIdentity | None:
        return await self._links.issuer_link(user.id, self._issuer)

    async def link(self, user: User, identity: IssuerIdentity) -> None:
        before = await self._links.user_by_issuer(identity.issuer, identity.subject)
        await self._links.link_issuer(user.id, identity)
        moved = before is not None and before.id != user.id
        _LOG.info(
            "company account linked",
            extra={
                "event": "auth.issuer_linked",
                "user_id": str(user.id),
                "moved_from": str(before.id) if before is not None and moved else None,
            },
        )

    async def unlink(self, user: User) -> None:
        await self._links.unlink_issuer(user.id, self._issuer)
        _LOG.info(
            "company account unlinked", extra={"event": "auth.issuer_unlinked", "user_id": str(user.id)}
        )
