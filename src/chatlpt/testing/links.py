"""The in-memory store's company accounts (D39, D43): which account at which issuer is which user."""

from uuid import UUID

from chatlpt.contracts import IssuerIdentity


class MemoryIssuerLinks:
    """A part of ``MemoryStore``, which has the list."""

    issuer_links: list[tuple[UUID, IssuerIdentity]]

    async def link_issuer(self, user_id: UUID, identity: IssuerIdentity) -> None:
        kept = [
            (owner, link)
            for owner, link in self.issuer_links
            if link.issuer != identity.issuer or (owner != user_id and link.subject != identity.subject)
        ]
        self.issuer_links = [*kept, (user_id, identity.model_copy(update={"display_name": ""}))]

    async def issuer_link(self, user_id: UUID, issuer: str) -> IssuerIdentity | None:
        return next((k for u, k in self.issuer_links if u == user_id and k.issuer == issuer), None)

    async def unlink_issuer(self, user_id: UUID, issuer: str) -> None:
        self.issuer_links = [(u, k) for u, k in self.issuer_links if u != user_id or k.issuer != issuer]

    def issuer_owner(self, issuer: str, subject: str) -> UUID | None:
        return next((u for u, k in self.issuer_links if (k.issuer, k.subject) == (issuer, subject)), None)

    def company_email(self, user_id: UUID | None) -> str | None:
        """Shown with the user wherever they are read, as SQL joins it."""
        return max((k.email or "" for owner, k in self.issuer_links if owner == user_id), default="") or None
