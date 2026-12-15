"""Google and GitHub providers: the authorization URL, and the identity each one derives after the exchange."""

from typing import Any

import httpx2
import pytest
from authlib.oauth2.rfc7636 import create_s256_code_challenge

from chatlpt.adapters import oauth
from chatlpt.adapters.oauth import GitHubProvider, GoogleProvider, IssuerAccounts
from chatlpt.errors import IssuerUnavailable, NotAuthenticated, UnverifiedEmail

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
    "userinfo_endpoint": ISSUER + "/userinfo",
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
