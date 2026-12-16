"""Sign in with Google and GitHub (authorization code with PKCE), D6, D26, and prove a company account at the
issuer of MCP's tokens (D39). The only module importing authlib.

Google and GitHub return a verified email. Google's comes from its OIDC userinfo endpoint and GitHub's from
``/user/emails`` (the primary verified address), each called with the access token just obtained from the
provider's token endpoint over TLS with our client secret. No ``id_token`` is used, so there is no nonce
to check. Every provider or network failure becomes NotAuthenticated, so the HTTP layer can send the
person back to the login page with a plain message.
"""

from typing import Any

import httpx2
from authlib.integrations.base_client.errors import OAuthError
from authlib.integrations.httpx_client import AsyncOAuth2Client

from chatlpt.contracts import IssuerIdentity, OAuthIdentity, OAuthProviderName
from chatlpt.errors import IssuerUnavailable, NotAuthenticated, UnverifiedEmail

GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"  # noqa: S105  (an endpoint, not a credential)
GOOGLE_USERINFO = "https://openidconnect.googleapis.com/v1/userinfo"
GITHUB_AUTH = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN = "https://github.com/login/oauth/access_token"  # noqa: S105
GITHUB_API = "https://api.github.com"


class _CodeFlow:
    """One client at one authorization server: the redirect there, and the code for an access token."""

    name: str
    auth_url: str
    token_url: str
    scope: str

    def __init__(
        self, client_id: str, client_secret: str, *, transport: httpx2.AsyncBaseTransport | None = None
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._transport = transport  # tests inject httpx2.MockTransport

    def _http(self, **kwargs: Any) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(timeout=15, transport=self._transport, **kwargs)

    def _client(self, redirect_uri: str) -> AsyncOAuth2Client:
        return AsyncOAuth2Client(
            self._client_id,
            self._client_secret,
            scope=self.scope,
            redirect_uri=redirect_uri,
            code_challenge_method="S256",
            transport=self._transport,
        )

    def authorization_url(self, redirect_uri: str, state: str, code_verifier: str) -> str:
        url, _ = self._client(redirect_uri).create_authorization_url(
            self.auth_url, state=state, code_verifier=code_verifier
        )
        return str(url)

    async def _token(self, redirect_uri: str, code: str, code_verifier: str) -> dict[str, Any]:
        async with self._client(redirect_uri) as client:
            token = await client.fetch_token(
                self.token_url,
                code=code,
                redirect_uri=redirect_uri,
                code_verifier=code_verifier,
                headers={"Accept": "application/json"},
            )
        access = token.get("access_token")
        if not isinstance(access, str) or not access:
            raise NotAuthenticated(f"{self.name} returned no access token")
        return dict(token)


class _Provider(_CodeFlow):
    name: OAuthProviderName

    async def exchange(self, redirect_uri: str, code: str, code_verifier: str) -> OAuthIdentity:
        try:
            token = await self._token(redirect_uri, code, code_verifier)
            return await self._identity(token["access_token"])
        except (OAuthError, httpx2.HTTPError, ValueError, KeyError) as exc:
            raise NotAuthenticated(f"{self.name} sign-in failed: {type(exc).__name__}") from exc

    async def _identity(self, access_token: str) -> OAuthIdentity:
        raise NotImplementedError


class GoogleProvider(_Provider):
    name: OAuthProviderName = "google"
    auth_url = GOOGLE_AUTH
    token_url = GOOGLE_TOKEN
    scope = "openid email profile"

    async def _identity(self, access_token: str) -> OAuthIdentity:
        async with self._http() as http:
            response = await http.get(GOOGLE_USERINFO, headers={"Authorization": f"Bearer {access_token}"})
        if response.status_code != 200:
            raise NotAuthenticated("google userinfo failed")
        info = response.json()
        if not info.get("email_verified") or not info.get("email") or not info.get("sub"):
            raise UnverifiedEmail("google account has no verified email")
        return OAuthIdentity(
            provider="google",
            subject=str(info["sub"]),
            email=str(info["email"]).lower(),
            display_name=str(info.get("name") or ""),
        )


class GitHubProvider(_Provider):
    name: OAuthProviderName = "github"
    auth_url = GITHUB_AUTH
    token_url = GITHUB_TOKEN
    scope = "read:user user:email"

    async def _identity(self, access_token: str) -> OAuthIdentity:
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/vnd.github+json",
        }
        async with self._http(base_url=GITHUB_API) as http:
            user, emails = (
                await http.get("/user", headers=headers),
                await http.get("/user/emails", headers=headers),
            )
        if user.status_code != 200 or emails.status_code != 200:
            raise NotAuthenticated("github user lookup failed")
        primary = next((e for e in emails.json() if e.get("primary") and e.get("verified")), None)
        if primary is None:
            raise UnverifiedEmail("github account has no verified primary email")
        profile = user.json()
        return OAuthIdentity(
            provider="github",
            subject=str(profile["id"]),
            email=str(primary["email"]).lower(),
            display_name=str(profile.get("name") or profile.get("login") or ""),
        )


class _IssuerFlow(_CodeFlow):
    name = "issuer"
    scope = "openid email"

    def __init__(self, *args: Any, auth_url: str, token_url: str, userinfo_url: str, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.auth_url, self.token_url, self._userinfo_url = auth_url, token_url, userinfo_url

    async def identity(self, redirect_uri: str, code: str, code_verifier: str) -> dict[str, Any]:
        token = await self._token(redirect_uri, code, code_verifier)
        async with self._http() as http:
            answer = await http.get(
                self._userinfo_url, headers={"Authorization": f"Bearer {token['access_token']}"}
            )
        answer.raise_for_status()
        return dict(answer.json())


class IssuerAccounts:
    """ChatLPT's own client at the issuer whose access tokens its MCP endpoint takes (``LPB_JWT_ISSUER``).

    It proves which subject a signed-in person is there, so a token with that subject is theirs (D39). The
    endpoints come from the issuer's OpenID discovery document, read on first use and kept once it is good.
    """

    def __init__(
        self,
        issuer: str,
        client_id: str,
        client_secret: str,
        *,
        allow_http: bool = False,  # a local Keycloak; LPB_JWT_ALLOW_HTTP
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self.issuer = issuer
        self._client = (client_id, client_secret)
        self._allow_http = allow_http
        self._transport = transport
        self._flow: _IssuerFlow | None = None

    async def authorization_url(self, redirect_uri: str, state: str, code_verifier: str) -> str:
        try:
            flow = await self._discovered()
        except (httpx2.HTTPError, ValueError, KeyError) as exc:
            raise IssuerUnavailable("your company's sign-in is not answering; try again shortly") from exc
        return flow.authorization_url(redirect_uri, state, code_verifier)

    async def exchange(self, redirect_uri: str, code: str, code_verifier: str) -> IssuerIdentity:
        try:
            info = await (await self._discovered()).identity(redirect_uri, code, code_verifier)
            return IssuerIdentity(issuer=self.issuer, subject=info["sub"], email=info.get("email"))
        except (OAuthError, httpx2.HTTPError, ValueError, KeyError) as exc:
            raise NotAuthenticated(f"the company sign-in failed: {type(exc).__name__}") from exc

    async def _discovered(self) -> _IssuerFlow:
        if self._flow is None:
            async with httpx2.AsyncClient(timeout=15, transport=self._transport) as http:
                answer = await http.get(self.issuer.rstrip("/") + "/.well-known/openid-configuration")
            answer.raise_for_status()
            document = answer.json()
            if document["issuer"] != self.issuer:
                raise ValueError("the discovery document names another issuer")
            self._flow = _IssuerFlow(
                *self._client,
                transport=self._transport,
                auth_url=self._endpoint(document, "authorization_endpoint"),
                token_url=self._endpoint(document, "token_endpoint"),
                userinfo_url=self._endpoint(document, "userinfo_endpoint"),
            )
        return self._flow

    def _endpoint(self, document: dict[str, Any], name: str) -> str:
        url = str(document[name])
        if not url.startswith("https://") and not (self._allow_http and url.startswith("http://")):
            raise ValueError(f"the issuer's {name} is not https")
        return url
