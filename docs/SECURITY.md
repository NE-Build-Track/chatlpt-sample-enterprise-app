# Security

## Trust boundaries

| Holder | Credential | Never reaches |
| --- | --- | --- |
| Browser | signed session cookie (HTTP-only, SameSite=Lax) | anything else |
| App process | `CHATLPT_SESSION_SECRET`, OAuth client secrets (Google, GitHub, the company's issuer), `LPB_BATTERIES_TOKEN`, `LPB_SECRET_KEY` (which seals every user's payment key in the engine's store) | logs, responses, client bundles |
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
- Accounts (D26): a provider sign-in links only into a **verified** account. An unverified password
  account with the same email is kept only with its password, otherwise claimed (retired). Admin
  rights come only from `chatlpt make-admin`, never from configuration or signup.
- Attempt limits (D26): login, signup and the claim prompt allow 5 a minute per email and 20 per
  client address, in memory. Behind a reverse proxy set `CHATLPT_TRUST_FORWARDED_FOR=true`, or every
  person shares the proxy's address.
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
  works at once on tokens already issued. Engine keys are not taken (`LPB_AUTH` must be `jwt` alone).
- Structured logs redact values of keys matching `token|secret|password|key`
  (`tests/structure/test_logging.py`).
- Secrets live in `deploy/secrets/` and `deploy/.env`, both git-ignored, mode 0600.
- The app container runs as uid 10001 with a read-only root filesystem; `/data` is the only volume.

## Money

Every chat reply spends from the user's own allocation, allotted from ChatLPT's grant before their first
paid call (D31); the signer refuses a call past it. Admission is the engine's; the app adds no other
quota in phase 1 (phase 2). Watch `GET /readyz` and the admin page's allowance.
