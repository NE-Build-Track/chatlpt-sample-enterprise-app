"""Linking a company account to a ChatLPT user, so that its MCP tokens act as that user (D39), and so that
it signs in to the website as that user where company sign-in is on (D43).

The person is signed in to ChatLPT and has just proved the company account at the issuer, so the newest
link wins: it replaces their earlier account there, and any other user's link to this one. Emails are never
compared.

A link that is somebody's only way in stays: it is neither moved to another user nor taken off.
"""

import logging

from chatlpt.contracts import IssuerIdentity, User
from chatlpt.errors import Conflict
from chatlpt.protocols import IssuerLinkStore

_LOG = logging.getLogger(__name__)


class LinkService:
    def __init__(self, links: IssuerLinkStore, issuer: str, *, only_way_in: bool = False) -> None:
        """``only_way_in``: nobody signs in but with a company account (``CHATLPT_SIGN_IN=company``)."""
        self._links = links
        self._issuer = issuer
        self._only_way_in = only_way_in

    async def current(self, user: User) -> IssuerIdentity | None:
        return await self._links.issuer_link(user.id, self._issuer)

    async def link(self, user: User, identity: IssuerIdentity) -> None:
        before = await self._links.user_by_issuer(identity.issuer, identity.subject)
        moved = before is not None and before.id != user.id
        if moved and before is not None and not self.may_unlink(before):
            raise Conflict("that company account has its own ChatLPT account")
        if not self.may_unlink(user) and (before is None or moved):
            # proving the account it has again is fine; swapping it would hand this history to another
            raise Conflict("this ChatLPT account signs in with its own company account")
        await self._links.link_issuer(user.id, identity)
        _LOG.info(
            "company account linked",
            extra={
                "event": "auth.issuer_linked",
                "user_id": str(user.id),
                "moved_from": str(before.id) if before is not None and moved else None,
            },
        )

    def may_unlink(self, user: User) -> bool:
        """False when the link is the user's only way in: a company account's, or anybody's where only the
        company's accounts sign in."""
        return not (user.company or self._only_way_in)

    async def unlink(self, user: User) -> None:
        if not self.may_unlink(user):
            raise Conflict("you sign in to ChatLPT with this company account, so it stays connected")
        await self._links.unlink_issuer(user.id, self._issuer)
        _LOG.info(
            "company account unlinked", extra={"event": "auth.issuer_unlinked", "user_id": str(user.id)}
        )
