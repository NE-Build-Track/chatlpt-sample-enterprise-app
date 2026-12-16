"""Google and GitHub providers: the authorization URL, and the identity each one derives after the exchange."""

import time
from collections.abc import Iterator
from typing import Any

import httpx2
import pytest
from authlib.oauth2.rfc7636 import create_s256_code_challenge

from chatlpt.adapters import oauth
from chatlpt.adapters.oauth import GitHubProvider, GoogleProvider, IssuerAccounts, TenantClaim
from chatlpt.contracts import IssuerIdentity
from chatlpt.errors import IssuerUnavailable, NotAuthenticated, UnverifiedEmail, WrongTenant
from tests.issuer import StubIssuer

REDIRECT = "http://localhost:3050/api/auth/oauth/google/callback"


def test_authorization_url_carries_state_pkce_scope_and_redirect() -> None:
    verifier = "v" * 64
    url = GoogleProvider("cid", "secret").authorization_url(REDIRECT, "st4te", verifier)
    assert url.startswith(oauth.GOOGLE_AUTH)
    assert "state=st4te" in url and "client_id=cid" in url and "nonce=" not in url
    challenge = create_s256_code_challenge(verifier)
    assert f"code_challenge={challenge}" in url and "code_challenge_method=S256" in url
    assert verifier not in url  # only the challenge travels through the browser
    assert "scope=openid+email+profile" in url and "redirect_uri=http%3A%2F%2Flocalhost%3A3050" in url
    github = GitHubProvider("cid", "secret").authorization_url(REDIRECT, "s", "n")
    assert github.startswith(oauth.GITHUB_AUTH) and "scope=read%3Auser+user%3Aemail" in github


async def _patch_token(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_token(self: Any, redirect_uri: str, code: str, code_verifier: str) -> dict[str, Any]:
        assert code == "c0de" and code_verifier == "n"
        return {"access_token": "tok", "token_type": "bearer"}

    monkeypatch.setattr(oauth._Provider, "_token", fake_token)


async def test_google_identity_comes_from_userinfo(monkeypatch: pytest.MonkeyPatch) -> None:
    await _patch_token(monkeypatch)
    seen: dict[str, str] = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["auth"] = request.headers["authorization"]
        return httpx2.Response(
            200, json={"sub": "g-1", "email": "Carol@Example.com", "email_verified": True, "name": "Carol"}
        )

    provider = GoogleProvider("cid", "secret", transport=httpx2.MockTransport(handler))
    identity = await provider.exchange(REDIRECT, "c0de", "n")
    assert identity.provider == "google" and identity.subject == "g-1"
    assert identity.email == "carol@example.com" and identity.display_name == "Carol"
    assert seen["auth"] == "Bearer tok"


async def test_google_rejects_unverified_email(monkeypatch: pytest.MonkeyPatch) -> None:
    await _patch_token(monkeypatch)
    transport = httpx2.MockTransport(
        lambda _: httpx2.Response(200, json={"sub": "g-1", "email": "x@y", "email_verified": False})
    )
    with pytest.raises(UnverifiedEmail):
        await GoogleProvider("cid", "secret", transport=transport).exchange(REDIRECT, "c0de", "n")
    failing = httpx2.MockTransport(lambda _: httpx2.Response(500))
    with pytest.raises(NotAuthenticated):
        await GoogleProvider("cid", "secret", transport=failing).exchange(REDIRECT, "c0de", "n")


async def test_github_identity_uses_the_primary_verified_email(monkeypatch: pytest.MonkeyPatch) -> None:
    await _patch_token(monkeypatch)

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/user":
            return httpx2.Response(200, json={"id": 42, "login": "dave", "name": None})
        return httpx2.Response(
            200,
            json=[
                {"email": "old@example.com", "primary": False, "verified": True},
                {"email": "Dave@Example.com", "primary": True, "verified": True},
            ],
        )

    identity = await GitHubProvider("cid", "secret", transport=httpx2.MockTransport(handler)).exchange(
        REDIRECT, "c0de", "n"
    )
    assert identity.provider == "github" and identity.subject == "42"
    assert identity.email == "dave@example.com" and identity.display_name == "dave"


async def test_github_without_a_verified_primary_email_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    await _patch_token(monkeypatch)

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/user":
            return httpx2.Response(200, json={"id": 1, "login": "x"})
        return httpx2.Response(200, json=[{"email": "a@b", "primary": True, "verified": False}])

    with pytest.raises(UnverifiedEmail):
        await GitHubProvider("cid", "secret", transport=httpx2.MockTransport(handler)).exchange(
            REDIRECT, "c0de", "n"
        )
    with pytest.raises(NotAuthenticated):
        await GitHubProvider(
            "cid", "secret", transport=httpx2.MockTransport(lambda _: httpx2.Response(401))
        ).exchange(REDIRECT, "c0de", "n")


async def test_missing_access_token_is_refused() -> None:
    class NoToken(GoogleProvider):
        def _client(self, redirect_uri: str) -> Any:
            class _Client:
                async def __aenter__(self) -> "_Client":
                    return self

                async def __aexit__(self, *args: object) -> None:
                    return None

                async def fetch_token(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
                    return {"token_type": "bearer"}

            return _Client()

    with pytest.raises(NotAuthenticated):
        await NoToken("cid", "secret").exchange(REDIRECT, "c0de", "n")


async def test_the_token_exchange_sends_the_pkce_verifier_and_maps_provider_errors() -> None:
    sent: dict[str, str] = {}

    def token_endpoint(request: httpx2.Request) -> httpx2.Response:
        sent.update(dict(httpx2.QueryParams(request.content.decode())))
        return httpx2.Response(400, json={"error": "invalid_grant"})  # e.g. a code used twice

    provider = GoogleProvider("cid", "secret", transport=httpx2.MockTransport(token_endpoint))
    with pytest.raises(NotAuthenticated, match="google sign-in failed"):
        await provider.exchange(REDIRECT, "c0de", "the-verifier")
    assert sent["code_verifier"] == "the-verifier" and sent["code"] == "c0de"

    def unreachable(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("no route", request=request)

    with pytest.raises(NotAuthenticated, match="ConnectError"):
        await GoogleProvider("cid", "secret", transport=httpx2.MockTransport(unreachable)).exchange(
            REDIRECT, "c0de", "v"
        )


ISSUER = "https://login.example/realms/corp"
DOCUMENT = {
    "issuer": ISSUER,
    "authorization_endpoint": ISSUER + "/auth",
    "token_endpoint": ISSUER + "/token",
    "jwks_uri": ISSUER + "/keys",
}


def issuer_accounts(document: dict[str, str], status: int = 200) -> tuple[IssuerAccounts, list[str]]:
    asked: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        asked.append(str(request.url))
        return httpx2.Response(status, json=document)

    return IssuerAccounts(ISSUER, "cid", "secret", transport=httpx2.MockTransport(handler)), asked


async def test_the_issuers_endpoints_are_read_once() -> None:
    accounts, asked = issuer_accounts(DOCUMENT)
    url = await accounts.authorization_url(REDIRECT, "st4te", "v" * 48)
    assert url.startswith(ISSUER + "/auth?") and "state=st4te" in url and "code_challenge=" in url
    await accounts.authorization_url(REDIRECT, "again", "v" * 48)
    assert asked == [ISSUER + "/.well-known/openid-configuration"]


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"issuer": "https://evil.example"}, 200),
        ({"authorization_endpoint": "http://login.example/auth"}, 200),  # plain http, not allowed here
        ({}, 503),
    ],
)
async def test_an_issuer_that_cannot_be_trusted_or_read_is_unavailable(
    change: dict[str, str], status: int
) -> None:
    accounts, asked = issuer_accounts({**DOCUMENT, **change}, status)
    for _ in range(2):  # a bad answer is not kept: the next person asks again
        with pytest.raises(IssuerUnavailable):
            await accounts.authorization_url(REDIRECT, "st4te", "v" * 48)
    assert len(asked) == 2


# -- the company's ID token, from a real key set over HTTP -------------------------------------------


@pytest.fixture(scope="module")
def idp() -> Iterator[StubIssuer]:
    issuer = StubIssuer()
    yield issuer
    issuer.close()


async def proved(idp: StubIssuer, claims: dict[str, Any], **client: Any) -> IssuerIdentity:
    accounts = IssuerAccounts(idp.url, "chatlpt", "its-secret", allow_http=True, **client)
    url = await accounts.authorization_url(REDIRECT, "st4te", "v" * 48)
    return await accounts.exchange(REDIRECT, idp.sign_in(url, claims)["code"], "v" * 48)


async def test_the_issuer_is_asked_for_the_persons_name(idp: StubIssuer) -> None:
    accounts = IssuerAccounts(idp.url, "chatlpt", "its-secret", allow_http=True)
    assert "scope=openid+email+profile" in await accounts.authorization_url(REDIRECT, "st4te", "v" * 48)


async def test_the_id_token_says_who_the_person_is(idp: StubIssuer) -> None:
    ann = await proved(idp, {"sub": "ann-7", "email": "ann@corp.example", "name": "Ann"})
    assert ann == IssuerIdentity(
        issuer=idp.url, subject="ann-7", email="ann@corp.example", display_name="Ann"
    )
    assert (await proved(idp, {"sub": "s", "preferred_username": "ann"})).display_name == "ann"
    assert (await proved(idp, {"sub": "s", "aud": ["chatlpt", "other"]})).subject == "s"


@pytest.mark.parametrize(
    ("claims", "why"),
    [
        ({"nonce": "of-another-sign-in"}, "InvalidClaim"),
        ({"nonce": None}, "MissingClaim"),
        ({"iss": "https://evil.example"}, "InvalidClaim"),
        ({"aud": "another-client"}, "InvalidClaim"),
        ({"aud": ["chatlpt", "other"], "azp": "other"}, "InvalidClaim"),
        ({"exp": 1}, "ExpiredToken"),
        ({"exp": None}, "MissingClaim"),
        ({"iat": 4102444800}, "InvalidClaim"),
        ({"sub": ""}, "InvalidClaim"),
        ({"sub": "s" * 201}, "ValidationError"),  # cut short, it could be somebody else's
    ],
)
async def test_an_id_token_that_is_not_for_this_sign_in_is_refused(
    idp: StubIssuer, claims: dict[str, Any], why: str
) -> None:
    with pytest.raises(NotAuthenticated, match=why):
        await proved(idp, {"sub": "ann-7", **claims})


async def test_the_clocks_may_differ_by_the_engines_leeway(idp: StubIssuer) -> None:
    late = {"sub": "ann-7", "exp": int(time.time()) - 45}
    with pytest.raises(NotAuthenticated, match="ExpiredToken"):
        await proved(idp, late)  # 30 s, the engine's default
    assert (await proved(idp, late, leeway_s=60)).subject == "ann-7"


@pytest.mark.parametrize("header", [{"alg": "HS256"}, {"kid": "unknown"}])
async def test_an_id_token_not_signed_by_the_issuers_key_is_refused(
    idp: StubIssuer, monkeypatch: pytest.MonkeyPatch, header: dict[str, str]
) -> None:
    sign = idp.id_token
    monkeypatch.setattr(idp, "id_token", lambda claims: sign(claims, **header))
    with pytest.raises(NotAuthenticated, match="company sign-in failed"):
        await proved(idp, {"sub": "ann-7"})
    other = StubIssuer()  # the right key id, and another's key
    try:
        monkeypatch.setattr(idp, "id_token", lambda claims: other.id_token({"iss": idp.url, **claims}))
        with pytest.raises(NotAuthenticated, match="BadSignature"):
            await proved(idp, {"sub": "ann-7"})
    finally:
        other.close()


async def test_another_tenants_account_is_refused_by_name(idp: StubIssuer) -> None:
    ours = TenantClaim("org", "corp")
    assert (await proved(idp, {"sub": "ann-7", "org": "corp"}, tenant=ours)).subject == "ann-7"
    for claims in ({"org": "rival"}, {"org": ["corp", "rival"]}, {"org": ""}, {}):
        with pytest.raises(WrongTenant):
            await proved(idp, {"sub": "dave-1", **claims}, tenant=ours)
