"""Signing in to the website with a company account (plan 13): who it is, and who it can never become."""

import asyncio
from uuid import UUID

import pytest

from chatlpt.contracts import IssuerIdentity, Login, NewUser, OAuthIdentity, User
from chatlpt.errors import AccountDisabled, Conflict, InvalidRequest, NotAuthenticated, NotFound
from chatlpt.services.auth import AuthService
from chatlpt.services.company import CompanySignIn
from chatlpt.services.links import LinkService
from chatlpt.testing import FixedClock, MemoryStore, PlainHasher

ISSUER = "https://login.example/realms/corp"
ANN = IssuerIdentity(issuer=ISSUER, subject="ann-7", email="ann@corp.example", display_name="Ann Example")


class World:
    """One ChatLPT, with its company sign-in. ``only``: the company's accounts and no others."""

    def __init__(self, *, only: bool = False, store: MemoryStore | None = None) -> None:
        self.store = store or MemoryStore()
        clock = FixedClock()
        self.links = LinkService(self.store, ISSUER, only_way_in=only)
        self.company = CompanySignIn(self.store, clock)
        self.auth = AuthService(
            self.store, PlainHasher(), clock, allow_signup=True, company=self.links, company_only=only
        )

    async def local(self, email: str) -> User:
        return await self.auth.signup(NewUser(email=email, password="correct horse"))


async def test_the_first_sign_in_makes_an_account_and_the_next_finds_it() -> None:
    world = World()
    ann = await world.company.sign_in(ANN)
    assert (ann.display_name, ann.company_email) == ("Ann Example", "ann@corp.example")
    assert ann.company and not ann.is_admin and not ann.email_verified
    moved = ANN.model_copy(update={"email": "ann.new@corp.example"})
    again = await world.company.sign_in(moved)
    assert again.id == ann.id and again.company_email == "ann.new@corp.example"  # the email is only shown
    assert await world.links.current(ann) == moved.model_copy(update={"display_name": ""})


async def test_an_account_with_the_same_email_is_neither_taken_nor_in_the_way() -> None:
    """Whoever can set an address at the issuer, or signed up here with it first, gains and blocks nothing."""
    world = World()
    here = await world.local("ann@corp.example")
    ann = await world.company.sign_in(ANN)
    assert ann.id != here.id and ann.company_email == here.email
    still = await world.auth.login(Login(email="ann@corp.example", password="correct horse"))
    assert still.id == here.id


async def test_a_provider_with_the_same_email_neither_joins_nor_retires_a_company_account() -> None:
    """Google's sign-in looks its email up among ChatLPT's own accounts (D26). A company account is not
    one: else an address anybody may claim at the issuer would open a Google user's account, or close it."""
    world = World()
    ann = await world.company.sign_in(ANN)
    google = OAuthIdentity(provider="google", subject="g-1", email="ann@corp.example")
    other = await world.auth.sign_in_with(google)
    assert isinstance(other, User) and other.id != ann.id
    assert (await world.company.sign_in(ANN)).id == ann.id


async def test_the_subject_belongs_to_its_issuer() -> None:
    world = World()
    ann = await world.company.sign_in(ANN)
    elsewhere = await world.company.sign_in(ANN.model_copy(update={"issuer": "https://other.example"}))
    assert elsewhere.id != ann.id


async def test_a_connected_account_signs_in_to_the_user_who_connected_it() -> None:
    world = World()
    here = await world.local("ann@home.example")
    await world.links.link(here, ANN)
    ann = await world.company.sign_in(ANN)
    assert ann.id == here.id and not ann.company


async def test_a_disabled_user_stays_out_and_gets_no_second_account() -> None:
    world = World()
    ann = await world.company.sign_in(ANN)
    await world.store.set_disabled(ann.id, True)
    with pytest.raises(AccountDisabled):
        await world.company.sign_in(ANN)
    assert len(await world.store.list_users()) == 1


async def test_two_first_sign_ins_at_once_are_one_user() -> None:
    class Slow(MemoryStore):
        async def user_by_issuer(self, issuer: str, subject: str) -> User | None:
            found = await super().user_by_issuer(issuer, subject)
            await asyncio.sleep(0)  # both look before either has written
            return found

    company = CompanySignIn(Slow(), FixedClock())
    one, two = await asyncio.gather(company.sign_in(ANN), company.sign_in(ANN))
    assert one.id == two.id


@pytest.mark.parametrize(
    ("email", "name", "shown"),
    [("ann@corp.example", "", "ann"), (None, "", "Company account"), (None, "A" * 300, "A" * 120)],
)
async def test_what_an_account_is_called_when_the_issuer_says_little(
    email: str | None, name: str, shown: str
) -> None:
    identity = IssuerIdentity(issuer=ISSUER, subject="s", email=email, display_name=name)
    assert (await World().company.sign_in(identity)).display_name == shown


# -- connecting, now that a company account is also a way in -----------------------------------------


async def test_an_account_with_its_own_user_cannot_be_connected_to_another() -> None:
    """Its owner's next sign-in would open the other person's account, and their own would have no way in."""
    world = World()
    ann = await world.company.sign_in(ANN)
    eve = await world.local("eve@example.com")
    with pytest.raises(Conflict, match="its own"):
        await world.links.link(eve, ANN)
    other = IssuerIdentity(issuer=ISSUER, subject="bob-1")
    await world.links.link(eve, other)
    for swap in (other, IssuerIdentity(issuer=ISSUER, subject="unused")):  # nor may its user swap it
        with pytest.raises(Conflict, match="signs in with"):
            await world.links.link(ann, swap)
    await world.links.link(ann, ANN)  # connecting what is connected changes nothing
    assert (await world.company.sign_in(ANN)).id == ann.id


async def test_the_only_way_in_cannot_be_disconnected() -> None:
    world = World()
    ann = await world.company.sign_in(ANN)
    assert not world.links.may_unlink(ann)
    with pytest.raises(Conflict):
        await world.links.unlink(ann)
    here = await world.local("here@example.com")
    await world.links.link(here, IssuerIdentity(issuer=ISSUER, subject="s-2"))
    await world.links.unlink(here)  # a password is another way in
    assert await world.links.current(here) is None
    assert not World(only=True).links.may_unlink(here)  # unless only the company's accounts sign in


async def test_where_only_the_company_signs_in_nobodys_link_is_moved_or_swapped() -> None:
    """There a link is every account's only way in, a password account's from before the switch too. Moving
    it would shut that account out, and swapping one's own would hand one's history to another account."""
    world = World(only=True)
    before_the_switch = await World(store=world.store).local("lee@example.com")
    lee = IssuerIdentity(issuer=ISSUER, subject="lee-3")
    await World(store=world.store).links.link(before_the_switch, lee)
    ann = await world.company.sign_in(ANN)
    with pytest.raises(Conflict, match="has its own"):
        await world.links.link(ann, lee)
    assert (await world.company.sign_in(lee)).id == before_the_switch.id
    member = await world.auth.current(before_the_switch.id)
    with pytest.raises(Conflict, match="has its own"):
        await world.links.link(member, ANN)
    with pytest.raises(Conflict, match="signs in with"):
        await world.links.link(member, IssuerIdentity(issuer=ISSUER, subject="unused"))
    await world.links.link(member, lee.model_copy(update={"email": "lee@corp.example"}))  # proved again
    assert (await world.company.sign_in(lee)).id == member.id


async def test_an_address_that_looks_like_a_company_accounts_is_not_one() -> None:
    """Only company sign-in makes ``company+<id>@invalid``; signup refuses ``.invalid``. A password account
    named ``company+…`` at a real domain keeps every rule of a password account."""
    with pytest.raises(ValueError, match="not a valid email address"):
        NewUser(email="company+1@invalid", password="correct horse")
    world = World()
    lookalike = await world.local("company+ann@corp.example")
    assert not lookalike.company
    with pytest.raises(InvalidRequest, match="not verified"):
        await world.auth.set_admin("company+ann@corp.example", True)
    assert world.links.may_unlink(lookalike)
    await world.links.link(lookalike, ANN)
    await world.links.unlink(lookalike)


# -- the company's accounts and no others ------------------------------------------------------------


async def test_the_default_enrollment_is_off_when_only_the_company_signs_in() -> None:
    with pytest.raises(ValueError, match="company's links"):
        AuthService(MemoryStore(), PlainHasher(), FixedClock(), allow_signup=True, company_only=True)
    world = World(only=True)
    google = OAuthIdentity(provider="google", subject="g-1", email="ann@example.com")
    nobody = UUID(int=0)
    for refused in (
        world.auth.signup(NewUser(email="ann@example.com", password="correct horse")),
        world.auth.login(Login(email="ann@example.com", password="correct horse")),
        world.auth.sign_in_with(google),
        world.auth.keep_account(google, nobody, "correct horse"),
        world.auth.claim(google, nobody),
    ):
        with pytest.raises(NotFound, match="company account"):
            await refused
    assert await world.store.list_users() == []


async def test_a_session_from_before_ends_unless_its_user_is_connected() -> None:
    before = World()
    stranger, member = await before.local("stranger@example.com"), await before.local("ann@home.example")
    await before.links.link(member, ANN)
    auth = World(only=True, store=before.store).auth
    with pytest.raises(NotAuthenticated):
        await auth.current(stranger.id)
    assert (await auth.current(member.id)).id == member.id


async def test_a_company_accounts_session_ends_when_its_way_in_is_gone() -> None:
    """Company sign-in turned off, or moved to another issuer: such an account has no other way in, so a
    session it already holds is not good either (as a local account's is not, the other way round)."""
    before = World()
    ann = await before.company.sign_in(ANN)
    here = await before.local("here@example.com")
    assert (await before.auth.current(ann.id)).id == ann.id
    local_only = AuthService(before.store, PlainHasher(), FixedClock(), allow_signup=True)
    moved = LinkService(before.store, "https://login.other.example/realms/corp")
    elsewhere = AuthService(before.store, PlainHasher(), FixedClock(), allow_signup=True, company=moved)
    for auth in (local_only, elsewhere):
        with pytest.raises(NotAuthenticated, match="not offered here now"):
            await auth.current(ann.id)
        assert (await auth.current(here.id)).id == here.id  # a password is still a way in


async def test_make_admin_takes_a_company_account_by_its_user_id() -> None:
    """Its email proves nothing, so the command does not look a company account up by it."""
    world = World()
    ann = await world.company.sign_in(ANN)
    with pytest.raises(NotFound):
        await world.auth.set_admin("ann@corp.example", True)
    assert (await world.auth.set_admin(str(ann.id), True)).is_admin
    assert (await world.auth.current(ann.id)).is_admin
    assert not (await world.auth.set_admin(str(ann.id), False)).is_admin
