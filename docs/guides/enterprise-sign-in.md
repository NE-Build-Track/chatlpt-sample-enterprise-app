# Sign in with a company's own accounts

ChatLPT can let people in with the accounts their company already has, at any OpenID Connect issuer, in
place of ChatLPT's own email and password, Google and GitHub (plan 13, D43). It is configuration: the
engine's own access contract (`LPB_AUTH=jwt` and `LPB_JWT_*`, builder-core's `docs/contracts/access.md`)
describes the issuer, and the engine's source is not changed.

**This is an example, not a policy.** It shows how an app on the engine hands sign-in to an enterprise's
issuer. The only issuer tried is the local Keycloak in `deploy/keycloak/`. Nothing here promises that
another provider works, or says which one a company should use. What any provider must do is in
[What the issuer must issue](#what-the-issuer-must-issue).

**One deployment serves one tenant.** Every person who signs in is of `CHATLPT_TENANT_ID`, ChatLPT's tenant
(D31). A person of another tenant is refused on the website, on the Connect page and over MCP. To serve a
second company, run a second ChatLPT with its own tenant, database and client at the issuer.

## Settings

| Setting | Value |
| --- | --- |
| `CHATLPT_SIGN_IN` | `local` (the default): ChatLPT's own accounts, with Google and GitHub when configured. `company`: the company's accounts and no others. `both`: both, side by side |
| `CHATLPT_TENANT_ID` | ChatLPT's tenant, its grant's id (D31) |
| `CHATLPT_ISSUER_CLIENT_ID`, `CHATLPT_ISSUER_CLIENT_SECRET` | ChatLPT's own confidential client at the issuer. The same client connects accounts for MCP (D39) |
| `CHATLPT_PUBLIC_BASE_URL` | `https`, or `http` on localhost. The callback is this plus `/api/auth/company/callback`; the app logs it at start (`auth.company_redirect`) |
| `CHATLPT_SECURE_COOKIES` | `true` behind TLS |
| `LPB_DISCOVERY_URL` | required: ChatLPT reads the issuer from the engine's settings, and has none without it |
| `LPB_AUTH` | `jwt` alone. An engine key would act as its own actor, and could spend with no charge in ChatLPT's books |
| `LPB_JWT_ISSUER` | the issuer, exactly as its tokens name it in `iss` |
| `LPB_JWT_AUDIENCE` | any value that is not the MCP address. The engine requires one for its own REST API, which ChatLPT does not serve |
| `LPB_JWT_ACTOR_CLAIM` | `sub` (the default) |
| `LPB_JWT_TENANT_ID` | `CHATLPT_TENANT_ID`, when everybody the issuer lets in is of this company |
| `LPB_JWT_TENANT_CLAIM` | in place of `LPB_JWT_TENANT_ID`, when the issuer serves several companies: the claim that names a person's tenant |
| `LPB_JWT_ALGORITHMS` | the signing algorithms taken, asymmetric only (default `RS256,ES256`); for ID tokens too |
| `LPB_JWT_LEEWAY_S` | how far the issuer's clock may be from ChatLPT's (default 30 s); for ID tokens too |
| `LPB_JWT_ALLOW_HTTP` | `true` only for a local issuer over `http`; never in a deployment |

The engine itself needs exactly one of `LPB_JWT_TENANT_ID` and `LPB_JWT_TENANT_CLAIM`. MCP is separate and
optional: `CHATLPT_MCP_ENABLED` and `LPB_MCP_RESOURCE`, in [RELIABILITY](../RELIABILITY.md#use-from-mcp-apps).
`CHATLPT_ALLOW_SIGNUP` is about ChatLPT's own accounts only: the issuer decides who has a company account.

With `company` or `both`, ChatLPT does not start when a setting above is missing or does not hold, and the
message names it. Nothing is opened before that check.

## What ChatLPT does

### The round trip

1. **Continue with your company account** on the login page goes to `/api/auth/company/start?next=<path>`.
   `next` must be a path on this site (D27): another site, `//`, a backslash or a control character is
   refused with 400.
2. ChatLPT reads the issuer's discovery document (`<issuer>/.well-known/openid-configuration`), whose
   `issuer` must be `LPB_JWT_ISSUER` exactly and whose endpoints must be `https`. It keeps the document once
   it is good.
3. It sends the browser to the issuer with an authorization code request: PKCE with S256, a random `state`,
   and a `nonce` derived from the PKCE verifier. The state, the verifier and `next` ride in a signed,
   HTTP-only cookie for ten minutes. Nothing is stored on the server.
4. The issuer sends the browser back to the callback. The callback finishes only in the browser that
   began, once: the cookie must be there, be ChatLPT's, be for a company sign-in (not a Connect round trip)
   and name the same `state`. It is deleted whatever happens.
5. ChatLPT trades the code at the token endpoint with its client secret and the verifier, and checks the
   ID token (below). The access token is not used.
6. It finds the user by (issuer, subject), or makes one, and sets a new session cookie.

### The ID token

The ID token is the proof of who came back (OpenID Connect Core 3.1.3.7). Every one of these must hold, or
the person is back on the login page with `?error=company_failed`:

- its signature is by a key in the issuer's `jwks_uri`, read again at each sign-in so a new key works at
  once, with an algorithm in `LPB_JWT_ALGORITHMS`;
- `iss` is `LPB_JWT_ISSUER`, exactly;
- `aud` is ChatLPT's client id, or a list that holds it; `azp`, when present, is ChatLPT's client id;
- `exp` has not passed and `iat` is not in the future, each give or take `LPB_JWT_LEEWAY_S`;
- `sub` is a string of 1 to 200 characters;
- `nonce` is the one this browser's round trip sent.

With `LPB_JWT_TENANT_CLAIM` set, that claim of the ID token must be a string equal to `CHATLPT_TENANT_ID`.
A missing claim, a list or another value is `?error=wrong_company`, and no account is made.

### Who a person is

- **A person is the pair (issuer, subject).** It is the link MCP already uses (D39), so one person is one
  user on the website and in their other apps. A subject at another issuer is another person.
- **An email is never matched.** The issuer's `email` is shown and never looked up. An existing ChatLPT
  account with the same address is neither taken nor in the way: anyone who can set an address at the
  issuer, or signed up here with it first, gains nothing. Google and GitHub sign-in do not find a company
  account by email either.
- **The first sign-in makes an account.** Its name is the issuer's `name`, or `preferred_username`, or the
  start of the email. Its email is a placeholder, `company+<id>@invalid`, which no password, Google,
  GitHub or claim can reach. It is never an admin.
- **To keep an existing account's history,** sign in to it and connect the company account on the Connect
  page (with MCP on, D39). The company account then signs in to that account.
- **A disabled user** is refused (`?error=disabled`) and gets no second account.

### Default enrollment off

With `CHATLPT_SIGN_IN=company`:

- sign-up, password sign-in, Google, GitHub and the claim prompt (D26) all answer 404 from the service,
  whatever route asks; the Google and GitHub buttons are gone even when their clients are configured;
- `GET /api/auth/providers` says `password: false`, `allow_signup: false`, `company: true`, and the login
  page shows only the company's button. The sign-up page sends people to the login page;
- the Connect page cannot disconnect a person's company account: it is their only way in.

### Sessions when the setting changes

A session lasts while its user still has a way in. Each is checked on every request.

| Change | What happens to sessions already open |
| --- | --- |
| `local` to `company` | A user who has not connected a company account at this issuer is signed out at the next request. A user who has keeps their session. |
| `company` or `both` to `local` | An account that company sign-in made is signed out at the next request, and refused over MCP, until company sign-in is on again. Others keep theirs. |
| `LPB_JWT_ISSUER` changed | An account the old issuer's sign-in made is signed out for good: it has no other way in, and signing in at the new issuer makes a new account. The old one's history stays with it, for admins. With `company`, every user is signed out; one with a password or Google or GitHub can be carried over under `both`, by connecting the new issuer's account on the Connect page. |
| `LPB_JWT_TENANT_CLAIM` set where it was not | Not checked again for sessions already open. MCP refuses another tenant's token at once. **Change `CHATLPT_SESSION_SECRET` to sign everyone out.** |

### Connecting, now that a company account is a way in

The Connect page (D39) proves a company account while a person is signed in, and the newest proof wins. One
exception: a link that is somebody's only way in is neither moved to another user nor swapped for another
account. That is every link of an account company sign-in made, and every link where only the company's
accounts sign in. Proving the same account again is fine. Otherwise the page says `?error=taken`.

### Admins

Admin rights stay ChatLPT's own (D26). The issuer's roles and groups make nobody an admin. Grant them with
the user's id:

```sh
chatlpt make-admin 0b6c6b0e-5c1f-4b5e-9a57-0f8f8f3d6d21
```

The id is in the log line of a person's first sign-in (`auth.company_user`, with their subject), and a
signed-in person sees their own at `/api/auth/me`. An admin sees both books; a user only ever sees retail
(D42).

### Signing out

Signing out of ChatLPT ends ChatLPT's session only. The issuer's own session stays, so **Continue with your
company account** may sign the person straight back in. Sign out at the issuer to end both.

### Failures

Every failure is a plain message on the login page and a log line `auth.oauth_failed` with
`provider: company` and the reason. The secret, the code and the tokens are never logged.

| `?error=` | Why |
| --- | --- |
| `cancelled` | the person said no at the issuer |
| `expired` | the round trip took over ten minutes, was finished in another browser, or was finished twice |
| `mismatch` | the `state` was not this browser's |
| `company_failed` | the issuer's answer or its ID token did not hold |
| `company_unavailable` | the issuer's discovery document could not be read |
| `wrong_company` | the person is of another tenant |
| `disabled` | the ChatLPT account is disabled |

## What the issuer must issue

Any OpenID Connect issuer that does all of this should work. Only Keycloak has been tried.

- **Discovery** at `<issuer>/.well-known/openid-configuration`, naming the issuer exactly as its tokens do,
  with an `authorization_endpoint`, a `token_endpoint` and a `jwks_uri`, all `https`.
- **A confidential client for ChatLPT**, with a secret, the authorization code flow with PKCE (S256), and the
  callback registered exactly (`<CHATLPT_PUBLIC_BASE_URL>/api/auth/company/callback`; with MCP, also
  `/api/connect/callback`). ChatLPT asks for the scopes `openid email profile`,
  so the client must be allowed all three. It sends the secret by HTTP Basic.
  No password grant is needed, and none should be on.
- **An ID token** from the token endpoint, signed with an asymmetric key in `LPB_JWT_ALGORITHMS`, with `iss`,
  `aud` (ChatLPT's client id), `sub`, `exp`, `iat` and the `nonce` it was sent. `name`, `preferred_username`
  and `email` are optional and only shown.
- **A subject that stays the person's.** It is how ChatLPT knows them; at most 200 characters. For MCP it
  must also be the same in every client (Keycloak does this; Microsoft Entra ID does not).
- **When the issuer serves several companies:** the tenant claim in the ID token (for the website) and in
  the access tokens (for MCP), as a string, set by the company's administrators and never editable by the
  person. In the local realm it is a user attribute only an admin may change.
- **For MCP** (optional): RFC 9068 access tokens and a client for the MCP app, in
  [RELIABILITY](../RELIABILITY.md#use-from-mcp-apps).

## Check it

`deploy/keycloak/` is a local issuer for trying it: Keycloak 26.8.1, realm `chatlpt`, ChatLPT's client and
one for Claude Code, and three test users. `alice` and `bob` are of ChatLPT's tenant; `dave` is of another
(`rival`). Their tenant is a user attribute mapped to the `tenant` claim in ID and access tokens. The
overlay sets `CHATLPT_SIGN_IN=company` unless `deploy/.env` says otherwise, and turns MCP on.

`scripts/verify_access.py` signs in as alice, bob and dave as a browser does, through Keycloak's own login
form, to the website and to the MCP endpoint as Claude Code's client. It checks who gets in and what they
see, writes a table to `docs/references/evidence/`, and pays nothing: it asks no question and draws no
picture. Start only the `chatlpt` and `keycloak` services, so no signer, clearinghouse or discovery runs and
nothing can be paid:

```sh
cd deploy
docker compose -f compose.yaml -f keycloak/compose.yaml up -d --no-deps chatlpt keycloak
cd .. && DEMO_PASSWORD=... uv run python scripts/verify_access.py --note "how the stack was started"
```

It checks:

- not signed in: no model, no conversations, MCP 401;
- default enrollment off: sign-up, password, Google and GitHub are 404, and the issuer refuses a password
  grant;
- alice: signs in, is not an admin, sees the chat app and its retail price, sees what she was charged on
  the website and over MCP, opens her jobs page and its picture form (D44), and no field anywhere names a
  network cost; only ChatLPT's three tools; the admin page is 403; her ID token is not taken as an MCP token;
- bob: another user, who cannot read, delete or list alice's conversation, on the website or over MCP;
- dave: refused at sign-in with `wrong_company`, no session, no model, no conversations, no jobs, and MCP
  refuses his good token with 403.

Runs: [16 December, 29 of 29](../references/evidence/2026-12-16-company-sign-in.md); [16 December, on top of
ISS-34, 31 of 31](../references/evidence/2026-12-16-company-sign-in-on-iss-34.md).
