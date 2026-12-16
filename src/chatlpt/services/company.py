"""Signing in to the website with a company account (plan 13, D43).

The account is the pair (issuer, subject), the same link MCP uses (D39), so one person is one user on the
website and in their other apps. A company account nobody has connected gets a ChatLPT user of its own. The
email its issuer sends is shown and never looked up: an existing user with the same address is left alone,
and can be reached only by connecting the company account while signed in as that user.
"""

import logging

from chatlpt.contracts import COMPANY_PREFIX, IssuerIdentity, User
from chatlpt.errors import AccountDisabled, Conflict
from chatlpt.protocols import Clock, IssuerLinkStore
from chatlpt.utils import new_id

_LOG = logging.getLogger(__name__)


class CompanySignIn:
    def __init__(self, links: IssuerLinkStore, clock: Clock) -> None:
        self._links = links
        self._clock = clock

    async def sign_in(self, identity: IssuerIdentity) -> User:
        user = await self._links.user_by_issuer(identity.issuer, identity.subject)
        if user is None:
            user = await self._create(identity)
        if user.disabled:
            raise AccountDisabled("this account is disabled")
        if user.company_email != identity.email:
            await self._links.link_issuer(user.id, identity)
            user = user.model_copy(update={"company_email": identity.email})
        _LOG.info("user signed in", extra={"event": "auth.company_login", "user_id": str(user.id)})
        return user

    async def _create(self, identity: IssuerIdentity) -> User:
        user_id = new_id()
        name = identity.display_name or (identity.email or "").split("@")[0] or "Company account"
        user = User(
            id=user_id,
            email=f"{COMPANY_PREFIX}{user_id}@invalid",
            display_name=name[:120],
            is_admin=False,
            disabled=False,
            created_at=self._clock.now(),
            company_email=identity.email,
        )
        try:
            await self._links.create_company_user(user, identity)
        except Conflict:  # the same person's other tab was first
            first = await self._links.user_by_issuer(identity.issuer, identity.subject)
            if first is None:
                raise
            return first
        _LOG.info(
            "company account signed in for the first time",
            # the subject, so that an operator can tell whose id to give `chatlpt make-admin`
            extra={"event": "auth.company_user", "user_id": str(user_id), "subject": identity.subject},
        )
        return user
