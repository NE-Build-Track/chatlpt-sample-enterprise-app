"""Company sign-in on the website (plan 13, D43): the round trip, what is off with it, and who stays out."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from chatlpt.adapters.oauth import IssuerAccounts, TenantClaim
from chatlpt.config import Settings
from chatlpt.errors import AppError
from chatlpt.http import create_app
from chatlpt.http.sessions import CLAIM_COOKIE, OAUTH_COOKIE, SESSION_COOKIE
from chatlpt.runtime import Application
from chatlpt.testing import FixedClock, MemoryStore, PlainHasher, StaticPrices
from tests.http.conftest import HEADERS, drawing_behind, signup
from tests.http.test_static_and_oauth import FakeProvider
from tests.issuer import StubIssuer

BASE = "http://localhost:3050"
ANN = {"sub": "ann-7", "email": "ann@corp.example", "name": "Ann Example", "org": "corp"}


@pytest.fixture(scope="module")
def idp() -> Iterator[StubIssuer]:
    issuer = StubIssuer()
    yield issuer
    issuer.close()


def make_app(idp: StubIssuer, sign_in: str = "company", store: MemoryStore | None = None) -> Application:
    return Application(
        Settings.model_validate(
            {"session_secret": "s", "static_dir": "/nonexistent", "public_base_url": BASE, "sign_in": sign_in}
        ),
        store=store or MemoryStore(),
        backend=None,
        clock=FixedClock(),
        hasher=PlainHasher(),
        prices=StaticPrices(),
        oauth={"google": FakeProvider()},
        issuer=IssuerAccounts(
            idp.url, "chatlpt", "its-secret", tenant=TenantClaim("org", "corp"), allow_http=True
        ),
    )


def browser(app: Application) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=create_app(app, manage_lifecycle=False))
    return httpx.AsyncClient(transport=transport, base_url=BASE, headers=HEADERS)


async def sign_in(
    web: httpx.AsyncClient, idp: StubIssuer, account: dict[str, Any], next_url: str = "/"
) -> httpx.Response:
    begun = await web.get("/api/auth/company/start", params={"next": next_url})
    assert begun.status_code == 302 and begun.headers["location"].startswith(idp.url + "/authorize?")
    brought = idp.sign_in(begun.headers["location"], account)
    return await web.get("/api/auth/company/callback", params=brought)


async def test_a_person_signs_in_and_comes_back_as_the_same_user(idp: StubIssuer) -> None:
    app = make_app(idp)
    async with browser(app) as web, browser(app) as phone:
        back = await sign_in(web, idp, ANN, "/c/9")
        assert (back.status_code, back.headers["location"]) == (302, "/c/9")
        me = (await web.get("/api/auth/me")).json()
        assert (me["display_name"], me["company_email"], me["is_admin"]) == (
            "Ann Example",
            "ann@corp.example",
            False,
        )
        sent = idp.exchanges[-1]
        assert sent["code_verifier"] and sent["redirect_uri"] == BASE + "/api/auth/company/callback"
        await sign_in(phone, idp, ANN)
        assert (await phone.get("/api/auth/me")).json()["id"] == me["id"]
        await web.post("/api/auth/logout")
        assert (await web.get("/api/auth/me")).status_code == 401


async def test_people_of_one_company_see_only_their_own(idp: StubIssuer) -> None:
    app = make_app(idp)
    async with browser(app) as web, browser(app) as other:
        await sign_in(web, idp, ANN)
        await sign_in(other, idp, {**ANN, "sub": "bob-1"})  # even with the same email
        hers = (await web.post("/api/conversations")).json()
        assert (await web.get(f"/api/conversations/{hers['id']}")).status_code == 200
        assert (await other.get(f"/api/conversations/{hers['id']}")).status_code == 404
        assert (await other.get("/api/conversations")).json() == []
        assert (await other.get("/api/admin/users")).status_code == 403


async def test_the_jobs_pages_work_for_a_company_account_and_give_another_company_nothing(
    idp: StubIssuer, tmp_path: Path
) -> None:
    """ISS-33 on top of ISS-34: the pages of a person's own work, signed in only with the company's account."""
    app = make_app(idp)
    engine = drawing_behind(app, tmp_path)
    async with browser(app) as web, browser(app) as colleague, browser(app) as rival:
        await sign_in(web, idp, ANN)
        ann = (await web.get("/api/auth/me")).json()["id"]
        await sign_in(colleague, idp, {**ANN, "sub": "bob-1"})
        refused = await sign_in(rival, idp, {**ANN, "sub": "dave-1", "org": "rival"})
        assert refused.headers["location"] == "/login?error=wrong_company"

        assert (await web.get("/api/jobs/pictures")).json()["available"] is True
        asked = await web.post("/api/jobs/pictures", json={"prompt": "a fox"})
        assert asked.status_code == 202, asked.text
        page = f"/api/jobs/{asked.json()['id']}"
        engine.draw()
        await app.background.settle()
        done = (await web.get(page)).json()
        assert done["state"] == "succeeded" and done["retail"]["amount"] == "0.0075"
        assert (await web.get(done["picture"])).status_code == 200
        listed = (await web.get("/api/jobs")).json()
        assert [job["id"] for job in listed["jobs"]] == [done["id"]]
        sent = json.dumps([done, listed]).lower()
        assert "network" not in sent and "wholesale" not in sent  # D42

        assert (await colleague.get("/api/jobs")).json()["jobs"] == []
        for method, path in (("GET", page), ("GET", done["picture"]), ("POST", f"{page}/cancel")):
            assert (await colleague.request(method, path)).status_code == 404

        for method, path in (
            ("GET", "/api/jobs"),
            ("GET", "/api/jobs/pictures"),
            ("POST", "/api/jobs/pictures"),
            ("GET", page),
            ("GET", done["picture"]),
            ("POST", f"{page}/cancel"),
        ):
            answer = await rival.request(method, path, json={"prompt": "a fox"} if method == "POST" else None)
            assert answer.status_code == 401, (method, path)
    assert [str(who) for who, _, _ in engine.submitted] == [ann]
    assert len(await app.store.list_users()) == 2  # ann and bob; dave has no account


@pytest.mark.parametrize("org", ["rival", None])
async def test_another_companys_person_gets_no_session_and_leaves_no_account(
    idp: StubIssuer, org: str | None
) -> None:
    app = make_app(idp)
    async with browser(app) as web:
        back = await sign_in(web, idp, {**ANN, "sub": "dave-1", "org": org})
        assert back.headers["location"] == "/login?error=wrong_company"
        assert SESSION_COOKIE not in web.cookies
        assert (await web.get("/api/model")).status_code == 401
    assert await app.store.list_users() == []


async def test_company_only_turns_the_default_enrollment_off_in_the_api(idp: StubIssuer) -> None:
    app = make_app(idp)
    async with browser(app) as web:
        ways = (await web.get("/api/auth/providers")).json()
        assert ways == {"providers": [], "allow_signup": False, "password": False, "company": True}
        person = {"email": "eve@example.com", "password": "correct horse"}
        assert (await web.post("/api/auth/signup", json=person)).status_code == 404
        assert (await web.post("/api/auth/login", json=person)).status_code == 404
        assert (await web.get("/api/auth/oauth/google/start")).status_code == 404
        assert (await web.get("/api/auth/oauth/google/callback")).status_code == 404
    assert await app.store.list_users() == []


async def test_what_was_begun_before_the_switch_does_not_finish_after_it(idp: StubIssuer) -> None:
    """A session, and the claim prompt's cookie (D26), are signed with the same secret before and after."""
    before = make_app(idp, "both")
    async with browser(before) as web:
        await signup(web, "carol@example.com")
        started = await web.get("/api/auth/oauth/google/start")
        state = started.headers["location"].split("state=")[1].split("&")[0]
        claim = await web.get("/api/auth/oauth/google/callback", params={"code": "c", "state": state})
        assert claim.headers["location"] == "/claim"
        kept = {name: web.cookies[name] for name in (SESSION_COOKIE, CLAIM_COOKIE)}
        assert (await web.get("/api/auth/me")).status_code == 200
    after = make_app(idp, "company", before.store)  # type: ignore[arg-type]
    async with browser(after) as web:
        for name, value in kept.items():
            web.cookies.set(name, value)
        assert (await web.get("/api/auth/me")).status_code == 401
        assert (await web.post("/api/auth/claim/new")).status_code == 404
        assert (await web.post("/api/auth/claim/keep", json={"password": "correct horse"})).status_code == 404
    assert len(await after.store.list_users()) == 1


async def test_a_company_accounts_session_ends_when_company_sign_in_is_turned_off(idp: StubIssuer) -> None:
    before = make_app(idp, "company")
    async with browser(before) as web:
        await sign_in(web, idp, ANN)
        kept = web.cookies[SESSION_COOKIE]
    for mode in ("local", "both"):
        after = make_app(idp, mode, before.store)  # type: ignore[arg-type]
        if mode == "local":
            assert after.company is None
        async with browser(after) as web:
            web.cookies.set(SESSION_COOKIE, kept)
            assert (await web.get("/api/auth/me")).status_code == (401 if mode == "local" else 200)


async def test_both_offers_both_and_keeps_them_apart(idp: StubIssuer) -> None:
    app = make_app(idp, "both")
    async with browser(app) as web, browser(app) as company:
        ways = (await web.get("/api/auth/providers")).json()
        assert ways == {"providers": ["google"], "allow_signup": True, "password": True, "company": True}
        here = await signup(web, "ann@corp.example")
        await sign_in(company, idp, ANN)  # the same address at the issuer
        assert (await company.get("/api/auth/me")).json()["id"] != here["id"]


async def test_local_sign_in_has_no_company_route(client: httpx.AsyncClient) -> None:
    ways = (await client.get("/api/auth/providers")).json()
    assert ways == {"providers": [], "allow_signup": True, "password": True, "company": False}
    assert (await client.get("/api/auth/company/start")).status_code == 404
    assert (await client.get("/api/auth/company/callback")).status_code == 404


@pytest.mark.parametrize(
    ("params", "reason"),
    [
        ({"error": "access_denied"}, "cancelled"),
        ({"error": "server_error"}, "company_failed"),
        ({}, "company_failed"),
        ({"code": "never-issued"}, "company_failed"),
        ({"code": "x", "state": "someone-elses"}, "mismatch"),
    ],
)
async def test_every_failure_returns_to_the_login_page(
    idp: StubIssuer, params: dict[str, str], reason: str
) -> None:
    async with browser(make_app(idp)) as web:
        begun = await web.get("/api/auth/company/start")
        state = begun.headers["location"].split("state=")[1].split("&")[0]
        back = await web.get("/api/auth/company/callback", params={"state": state, **params})
        assert (back.status_code, back.headers["location"]) == (302, f"/login?error={reason}")
        assert SESSION_COOKIE not in web.cookies


async def test_a_round_trip_works_once_and_in_the_browser_that_began_it(idp: StubIssuer) -> None:
    app = make_app(idp)
    async with browser(app) as web, browser(app) as other:
        begun = await web.get("/api/auth/company/start")
        brought = idp.sign_in(begun.headers["location"], ANN)
        stolen = await other.get("/api/auth/company/callback", params=brought)
        assert stolen.headers["location"] == "/login?error=expired"  # no cookie there
        assert OAUTH_COOKIE in web.cookies
        assert (await web.get("/api/auth/company/callback", params=brought)).headers["location"] == "/"
        again = await web.get("/api/auth/company/callback", params=brought)
        assert again.headers["location"] == "/login?error=expired"


async def test_a_code_from_another_round_trip_is_refused_by_its_nonce(idp: StubIssuer) -> None:
    """Somebody else's code, with this browser's own state: PKCE stops it at the issuer, the nonce here."""
    app = make_app(idp)
    async with browser(app) as web, browser(app) as eve:
        eves = idp.sign_in((await eve.get("/api/auth/company/start")).headers["location"], ANN)
        begun = await web.get("/api/auth/company/start")
        state = begun.headers["location"].split("state=")[1].split("&")[0]
        back = await web.get("/api/auth/company/callback", params={"code": eves["code"], "state": state})
        assert back.headers["location"] == "/login?error=company_failed"


async def test_a_disabled_person_and_an_issuer_that_is_down_are_told_so(idp: StubIssuer) -> None:
    app = make_app(idp)
    async with browser(app) as web:
        await sign_in(web, idp, ANN)
        [ann] = await app.store.list_users()
        await app.store.set_disabled(ann.id, True)
        assert (await web.get("/api/auth/me")).status_code == 401
        assert (await sign_in(web, idp, ANN)).headers["location"] == "/login?error=disabled"
    app.issuer = IssuerAccounts("http://127.0.0.1:9", "chatlpt", "its-secret", allow_http=True)
    async with browser(app) as web:
        down = await web.get("/api/auth/company/start")
        assert down.headers["location"] == "/login?error=company_unavailable"
        assert (await web.get("/api/auth/company/start", params={"next": "//evil"})).status_code == 400


async def test_an_unexpected_failure_is_a_message_never_a_500(idp: StubIssuer) -> None:
    class Broken(MemoryStore):
        async def user_by_issuer(self, issuer: str, subject: str) -> Any:
            raise RuntimeError("disk full")

    async with browser(make_app(idp, store=Broken())) as web:
        assert (await sign_in(web, idp, ANN)).headers["location"] == "/login?error=company_failed"


def test_company_sign_in_needs_its_issuer_and_a_url_to_come_back_to(
    idp: StubIssuer, caplog: pytest.LogCaptureFixture
) -> None:
    with pytest.raises(ValueError, match="issuer"):
        Application(
            Settings(session_secret=SecretStr("s"), sign_in="company"),
            store=MemoryStore(),
            backend=None,
            clock=FixedClock(),
            hasher=PlainHasher(),
            prices=StaticPrices(),
            oauth={},
        )
    app = make_app(idp)
    with caplog.at_level("INFO"):
        create_app(app, manage_lifecycle=False)
    logged = next(r for r in caplog.records if getattr(r, "event", None) == "auth.company_redirect")
    assert logged.redirect_uri == BASE + "/api/auth/company/callback"  # type: ignore[attr-defined]
    app.settings = app.settings.model_copy(update={"public_base_url": "http://chat.example.com"})
    with pytest.raises(AppError, match="CHATLPT_PUBLIC_BASE_URL"):
        create_app(app, manage_lifecycle=False)
