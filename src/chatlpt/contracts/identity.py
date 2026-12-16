"""Identity contracts: users, credentials and linked sign-in identities.

See docs/product-specs/chatlpt.md#accounts.
"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import EmailStr, Field

from chatlpt.contracts.common import Contract

OAuthProviderName = Literal["google", "github"]


UNCLAIMED_PREFIX = "unclaimed+"  # a retired account's email: unclaimed+<id>@invalid (D26)
COMPANY_PREFIX = "company+"  # the email of an account made by company sign-in: company+<id>@invalid (D43)


class User(Contract):
    id: UUID
    email: str
    display_name: str
    is_admin: bool
    disabled: bool
    created_at: datetime
    # True only when Google or GitHub confirmed this email (D26). A password signup is unverified, and a
    # provider sign-in with the same email claims it.
    email_verified: bool = False
    # What the company's issuer calls the connected account. Shown, and never used to find a user (D43).
    company_email: str | None = None

    @property
    def company(self) -> bool:
        """Made by company sign-in (D43), which is its only way in. Its ``email`` is a placeholder, so no
        password, Google, GitHub or claim, which all go by email, can reach it. The whole placeholder decides:
        signup refuses ``.invalid``, while ``company+ann@corp.example`` is a password account's address."""
        return self.email.startswith(COMPANY_PREFIX) and self.email.endswith("@invalid")

    @property
    def unclaimed(self) -> bool:
        """Retired by a claim: a provider proved someone else owns the address this account used."""
        return self.email.startswith(UNCLAIMED_PREFIX)


class NewUser(Contract):
    """What signup needs. The password never appears on a stored record; only its hash does."""

    email: EmailStr
    password: str = Field(min_length=8, max_length=256)
    display_name: str = Field(default="", max_length=120)


class Login(Contract):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class OAuthIdentity(Contract):
    """A verified identity returned by a provider after the code exchange."""

    provider: OAuthProviderName
    subject: str  # the provider's stable user id
    email: str  # verified by the provider
    display_name: str = ""


NOT_CONNECTED = "not-connected"  # the MCP actor of a company account that is no ChatLPT user's: no user's id


class IssuerIdentity(Contract):
    """A company account at the issuer, linked to a ChatLPT user: for MCP (D39) and to sign in (D43).

    The pair (``issuer``, ``subject``) is the identity: a subject means nothing at another issuer. The email
    and the name are only shown, never matched: nothing here says the issuer verified them.
    """

    issuer: str
    subject: str = Field(min_length=1, max_length=200)  # what the engine takes of a token's ``sub``
    email: str | None = None
    display_name: str = ""  # what a new account is called; not kept with the link


class ClaimNeeded(Contract):
    """A provider proved ``identity.email``, but an unverified password account already uses it (D26).

    The person chooses: enter that account's password to keep it (``keep_account``), or continue with a
    new account, which retires the old one (``claim``).
    """

    identity: OAuthIdentity
    account_id: UUID


class SessionClaims(Contract):
    """What a session cookie carries. Signed by the HTTP layer; never a secret."""

    user_id: UUID
    issued_at: datetime
