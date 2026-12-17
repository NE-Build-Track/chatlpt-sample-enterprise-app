# Security

## Trust boundaries

| Holder | Credential | Never reaches |
| --- | --- | --- |
| Browser | signed session cookie (HTTP-only, SameSite=Lax) | anything else |
| App process | `CHATLPT_SESSION_SECRET`, OAuth client secrets (Google, GitHub, the company's issuer), the issuer's ID tokens (checked, then dropped), `LPB_BATTERIES_TOKEN`, `LPB_SECRET_KEY` (which seals every user's payment key in the engine's store) | logs, responses, client bundles |
| MCP app (Claude Code, ChatGPT) | an access token from the company's issuer, for ChatLPT's MCP address only, at most an hour long (D39) | the website's API, logs |
| App process (voice) | the voice runner's single-use client secret, minted per call (D32) | the browser, logs, the database |
| Signer container | payer keystore + password, RPC URL, webhook token, Kafka credentials | the app |
| Batteries container | its credentials file | the app (it sees only the management token) |

## Rules

- Passwords: argon2id, per-user salt, never logged. Password reset is out of scope in phase 1.
- OAuth (D6, D27): authorization code with PKCE (S256) and a signed `state` cookie (10 minutes).
  The identity comes from Google's userinfo endpoint (`email_verified` required) and GitHub's
  `/user/emails` (the verified primary), each called with the access token from the provider's token
  endpoint. No `id_token` is used, so there is no nonce. Every failure returns to `/login?error=…`.
- Company sign-in (D43, [guide](guides/enterprise-sign-in.md)): the same round trip at the company's issuer
  (`LPB_JWT_ISSUER`), with a `nonce` derived from the PKCE verifier. The proof is the ID token: its signature
  by a key in the issuer's `jwks_uri` with an algorithm in `LPB_JWT_ALGORITHMS`, `iss`, `aud` and `azp`,
  `exp` and `iat` within `LPB_JWT_LEEWAY_S`, `sub` and the nonce are all checked, and with
  `LPB_JWT_TENANT_CLAIM` its tenant must be `CHATLPT_TENANT_ID`. The state cookie also names what the round
  trip is for, so one begun on the Connect page cannot finish a sign-in.
- Accounts (D26): a provider sign-in links only into a **verified** account. An unverified password
  account with the same email is kept only with its password, otherwise claimed (retired). Admin
  rights come only from `chatlpt make-admin`, never from configuration, signup or an issuer's roles.
- Company accounts (D43): a person is the (issuer, subject) of the ID token, never an email, so an account
  with the same address is neither taken nor in the way. The first sign-in makes an account whose email is a
  placeholder no other way in can reach (`company+<id>@invalid`; sign-up refuses `.invalid`). With
  `CHATLPT_SIGN_IN=company`, sign-up, password, Google, GitHub and claims are refused in `AuthService`, not
  only hidden. A session is checked on each request against its user's way in: when company sign-in is
  turned off, or moved to another issuer, an account it made is signed out, and where only company accounts
  sign in, a user with no company account here is. A tenant claim added later is not checked against
  sessions already open: change `CHATLPT_SESSION_SECRET` then. A link that is somebody's only way in is
  neither moved to another user nor swapped. Signing out ends ChatLPT's session, not the issuer's.
- Attempt limits (D26): login, signup and the claim prompt allow 5 a minute per email and 20 per
  client address, in memory. Behind a reverse proxy set `CHATLPT_TRUST_FORWARDED_FOR=true`, or every
  person shares the proxy's address. The address is then the entry our own outermost proxy wrote to
  `X-Forwarded-For`, counted from the right (`CHATLPT_TRUSTED_PROXY_HOPS`, default 1); what stands left of it
  is the client's own claim and is not believed ([RELIABILITY](RELIABILITY.md#behind-a-proxy)).
- Redirects after sign-in go only to paths on this site (`next` is checked server and client side).
- Sessions: itsdangerous-signed cookie carrying the user id and an expiry; rotated on login.
- CSRF: same-site cookie plus a custom header on state-changing JSON requests.
- The engine's `DefaultPolicy` still applies in embedded mode: a user reads only their own jobs.
- Voice (D32): the call's WebSocket is bound before anything is paid to the session cookie, an `Origin`
  that is the app's own (`CHATLPT_PUBLIC_BASE_URL`, or the host the browser addressed; this stops
  cross-site WebSocket hijacking) and the call's owner. The browser may send only audio frames, commit,
  clear, cancel and truncate, each rewritten field by field, at most 256 KiB a frame (uvicorn caps any
  frame at 1 MiB); nothing else reaches the user's paid session. The runner's secret, address,
  session events and error text stay in the backend; an error is logged by its code. Logs carry ids, endings, durations and latency, never audio,
  transcripts or credentials.
- MCP (D39): the engine checks each token (signature, issuer, the endpoint's own audience, expiry) and
  refuses an `Origin` not in `LPB_MCP_ALLOWED_ORIGINS`. ChatLPT then takes the user from the linked
  (issuer, subject), never from an email or a tool argument. The link is made by a signed-in person through a
  code exchange at the issuer with PKCE; the signed cookie names the user who began it, and only their session
  can finish it. The newest proof wins and logs `auth.issuer_linked`. Disconnecting, or disabling the user,
  works at once on tokens already issued. Engine keys are not taken (`LPB_AUTH` must be `jwt` alone). With
  `LPB_JWT_TENANT_CLAIM`, a token of another tenant is refused (403) before any user is looked up.
- Structured logs redact the value of a field whose name contains `token`, `secret`, `password`, `api_key`,
  `payment_key` or `authorization`, token counts aside (`runtime/logging.py`, `tests/unit/test_adapters_small.py`).
  `tests/structure/test_taste.py` refuses such a field in the code.
- Pictures: a runner's answer is kept only as JPEG, PNG or WebP and served with `nosniff`, so nothing a runner
  sends runs as a page of ChatLPT's. One fetched by URL (the `fal` format) is read up to 25 MB, and a redirect
  to another host is refused. The URL itself is the runner's choice: no setting lists the hosts it may name.
- Secrets live in `deploy/secrets/` and `deploy/.env`, both git-ignored, mode 0600.
- The app container runs as uid 10001 with a read-only root filesystem; `/data` is the only volume.

## Money

Every chat reply spends from the user's own allocation, allotted from ChatLPT's grant before their first
paid call (D31); the signer refuses a call past it. Admission is the engine's; the app adds no other
quota in phase 1 (phase 2). The admin page shows what each user has spent; what is left
of the grant and of each allocation is in Batteries (`clearinghouse grant` and `allocation`, T10).
