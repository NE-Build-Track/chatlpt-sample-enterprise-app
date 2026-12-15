# Reliability

## Configuration

All settings come from the environment. `deploy/.env.example` lists every variable with its default.

| Prefix | Read by | Documented in |
| --- | --- | --- |
| `CHATLPT_*` | `src/chatlpt/config.py` | this file and `.env.example` |
| `LPB_*` | the embedded engine | builder-core `docs/RELIABILITY.md`; summary in [payment-stack](references/payment-stack.md) |

Key `CHATLPT_*` settings: `DATABASE_URL` (SQLite), `PUBLIC_BASE_URL`, `HTTP_HOST`, `HTTP_PORT`
(3050), `SESSION_SECRET`, `ALLOW_SIGNUP`, `TRUST_FORWARDED_FOR`, `GOOGLE_CLIENT_ID/SECRET`,
`GITHUB_CLIENT_ID/SECRET`,
`SYSTEM_PROMPT`, `TEMPERATURE`, `MAX_OUTPUT_TOKENS`, `CONTEXT_WINDOW_OVERRIDE`, `PRICING_FILE`,
`LOG_JSON`, `STATIC_DIR`.

## Admins

Signing up never makes an admin (D26). Grant and revoke with the CLI, against the same database:

```sh
docker compose -f deploy/compose.yaml exec chatlpt chatlpt make-admin you@example.com
docker compose -f deploy/compose.yaml exec chatlpt chatlpt revoke-admin you@example.com
```

`make-admin` refuses an account whose email nobody has proven (a password-only signup); have the
owner sign in with Google or GitHub first, or pass `--allow-unverified` if you know who it is.

Signup is open by default (`CHATLPT_ALLOW_SIGNUP=true`). **Close it for a public deployment**, unless
you want strangers spending the shared allocation.

## Sign in with Google and GitHub

Each button appears when its client id and secret are set. The callback URL is built from
`CHATLPT_PUBLIC_BASE_URL`, and each provider accepts only the exact URL registered with it. On start,
the app logs the URLs to register (`auth.oauth_redirects`), for example:

```text
https://chat.example.com/api/auth/oauth/google/callback
https://chat.example.com/api/auth/oauth/github/callback
```

- **Google:** Google Cloud console → APIs & Services → Credentials → OAuth client ID (Web
  application). Add the callback under "Authorized redirect URIs". Scopes: `openid email profile`.
- **GitHub:** Settings → Developer settings → OAuth Apps → New OAuth App. Set "Authorization
  callback URL" to the GitHub callback.

With a provider configured, the app refuses to start unless `CHATLPT_PUBLIC_BASE_URL` is `https` (or
`http` on localhost). Behind TLS also set `CHATLPT_SECURE_COOKIES=true`. A failed sign-in returns to
the login page with a reason (`?error=cancelled`, `expired`, `mismatch`, `provider_error`,
`unverified_email`, `disabled`, `signup_closed`); the log line `auth.oauth_failed` has the detail.

## Use from MCP apps

ChatLPT serves MCP at `/mcp` for Claude Code, ChatGPT and other MCP apps (D39). It needs an OpenID Connect
issuer that sends RFC 9068 access tokens (`at+jwt`) and gives a person **the same `sub` in every client**: the
account is connected with ChatLPT's client and used with the MCP app's. Keycloak does both, and is the only one
tried. Microsoft Entra ID does not: its `sub` differs for each application.

| Setting | Value |
| --- | --- |
| `CHATLPT_MCP_ENABLED` | `true` |
| `LPB_AUTH` | `jwt` alone |
| `LPB_JWT_ISSUER` | the issuer, exactly as its tokens name it |
| `LPB_JWT_AUDIENCE` | any value that is not the MCP address; the engine requires one for its own REST API, which ChatLPT does not serve |
| `LPB_JWT_TENANT_ID` | the same as `CHATLPT_TENANT_ID` |
| `LPB_MCP_RESOURCE` | `CHATLPT_PUBLIC_BASE_URL` + `/mcp`; the audience MCP tokens must carry |
| `CHATLPT_ISSUER_CLIENT_ID`, `CHATLPT_ISSUER_CLIENT_SECRET` | ChatLPT's own client at the issuer |

At the issuer, register two clients: ChatLPT's, confidential, with the callback the app logs at start
(`mcp.redirect`, for example `https://chat.example.com/api/connect/callback`) and the scopes `openid email`; and
one for the MCP app, whose tokens carry the MCP address as audience and the scopes `discover`, `jobs.run`,
`jobs.read` and `costs.read`. With a setting missing or not matching, the app does not start and names it.

Each person then opens **Use in other apps** in the profile menu, connects their company account, and gives the
app the address shown there.

### On the Hickory preview

The preview does not run `deploy/keycloak/`. It uses the Keycloak already at
`https://issuer.eliteencoder.net/realms/livepeer` (the host root answers 403; the realm is the issuer).
That realm sends RFC 9068 access tokens, keeps one subject per person across clients, and already has the
scopes `openid`, `email`, `discover`, `jobs.run`, `jobs.read` and `costs.read`. Plan 11 is already in the
branch the preview builds (`tasks/qwen38-chat`, which contains #18). These settings turn that endpoint on
for the preview. They are not in `platform.yaml`.

`platformctl variables set` replaces the whole public map, so the object has to keep every variable the
preview already has. Add these, with `CHATLPT_PUBLIC_BASE_URL` already set to the preview's own https
address:

| Setting | Preview value |
| --- | --- |
| `CHATLPT_MCP_ENABLED` | `true` |
| `CHATLPT_ISSUER_CLIENT_ID` | the confidential client below |
| `LPB_AUTH` | `jwt` |
| `LPB_JWT_ISSUER` | `https://issuer.eliteencoder.net/realms/livepeer` |
| `LPB_JWT_AUDIENCE` | the preview's origin, with no path. Not `https://app.eliteencoder.net`, and not the MCP address |
| `LPB_MCP_RESOURCE` | `CHATLPT_PUBLIC_BASE_URL` + `/mcp` |

`CHATLPT_ISSUER_CLIENT_SECRET` and `LPB_JWT_TENANT_ID` are secrets (`platformctl secret set`). The tenant
id is the same value as `CHATLPT_TENANT_ID`. Do not set `LPB_JWT_ALLOW_HTTP`.

In the `livepeer` realm, add two clients and leave each subject's type public (a pairwise subject is a
different person in each client, so the Connect page link never matches):

1. ChatLPT's confidential client. Callback `CHATLPT_PUBLIC_BASE_URL` + `/api/connect/callback`. Scopes
   `openid` and `email`.
2. A public client for the MCP app, PKCE, audience mapper set to `LPB_MCP_RESOURCE` only, scopes
   `discover`, `jobs.run`, `jobs.read` and `costs.read`.

Turn the flag on only after both clients exist. A half-configured endpoint refuses to start, and the
preview then fails its health check. A redeploy still wipes the connected-account rows with the rest of
SQLite, so each person connects again afterwards.

To try it on one machine, `deploy/keycloak/` adds a local Keycloak with the test users `alice` and `bob`. Set
`DEMO_PASSWORD` (theirs) and `CHATLPT_ISSUER_CLIENT_SECRET` in `deploy/.env`, then:

```sh
cd deploy
docker compose -f compose.yaml -f keycloak/compose.yaml up -d
claude mcp add --transport http --client-id claude-code --callback-port 33418 chatlpt http://localhost:3050/mcp
claude mcp login chatlpt
```

## Health

- `GET /healthz`: the process is up.
- `GET /readyz`: the app database migrated, the engine started, discovery not stale, at least one
  ready chat runner. Reports each check; degraded states are named, never hidden.

## Data

Two SQLite files on the `/data` volume: `chatlpt.db` and `livepeer-builder.db`, both in WAL mode.
The network book lives only in `livepeer-builder.db` (D29): back both up together, and keep the
engine's retention (`LPB_RETENTION_*`) off, or old replies lose their network cost.
Back up by copying both while stopped, or with `sqlite3 .backup`. Alembic migrations run at startup
(`CHATLPT_AUTO_MIGRATE`, default on) or explicitly with `chatlpt migrate`.

### Upgrading the engine

Before moving the builder-core pin across engine migrations (to `releases/m4`: `0007` to `0022`), with
the app stopped:

1. `lpb backup /data/livepeer-builder.pre-<rev>.db` and copy `chatlpt.db` beside it.
2. `lpb verify /data/livepeer-builder.pre-<rev>.db` must print the old revision.
3. Start the new image; migrations run at startup. `lpb revision` must say `up_to_date: true`.
4. To roll back: stop the app, run the old image's `lpb restore --yes <backup>`, put the old `chatlpt.db`
   back, and start the old image.

Rehearsed on 8 December 2026 at builder-core `012a5e6`, on a copy of a dev database at `0006` with 47
jobs: `0006` → `0022` kept every job and attempt; the backup verified at `0006` and restored to `0006`.
The pin's migration head is still `0022`.

## Failure modes a user can see

| What happened | What the UI says |
| --- | --- |
| No ready runner | "The model is not available right now." Retry later. |
| Payment refused everywhere (allowance exhausted) | "The service's network allowance is exhausted." Admin funds the allocation. |
| Timeout after payment | The reply is marked uncertain and the user is not charged; what the network charged counts as failed network spend on the admin page. |
| The engine's database was reset | Old replies show "network unknown", never $0 (D29). |
| Voice: the runner is on another call (capacity 1) | "The voice agent is busy with another call." The call ends `busy`. Nothing is paid when discovery shows the slot taken. Its list can lag by about 10 s, and an open tried in that time can be paid for and then refused. |
| Voice: a renewal is refused mid-call | The call ends `funding_stopped` (the engine's ending). Seen live on 2026-12-08 once, from the dev signer's chain observation. |
| Voice: the call reaches its cap, or today's voice time | Ends `max_duration` or `quota`; silence counts. |
| Voice: the user hangs up while the call connects | Ends `hangup`. Before the session is asked for, nothing is paid; while it opens, it is closed as soon as it is open. |
| Voice: the runner reports an error | Logged as `voice.runner_error` with its code; its text is not sent to the browser, as it can name the runner's address. The call goes on. |
| Voice: the browser drops | Ends `disconnected`; the session is closed at once, so funding stops. |
| Voice: the user talks over a reply, or hangs up while one is spoken | The page cuts the reply at what was heard, measured in the reply's own audio, also in the silence between a slow runner's bursts; the heard part is kept, marked `interrupted`. A hang-up waits up to 3 s for the runner's answer to that cut; an error about anything else does not end the wait. A reply still being spoken when the cap, the day's voice time, a dropped browser or a restart ends the call is not kept. |
| Voice: ChatLPT restarts | On a clean stop uvicorn closes every browser socket with `1012` before the app's shutdown runs; the relay reads `1012` as the server's own stop, ends the call `engine_stopped` and closes its session. The browser gets no `chatlpt.ended` frame and shows the ending from the close code. A crash leaves the row `live`; the next start ends it `abandoned` (billed from live to the restart, at most the cap, T11), and the engine recovers the session as `interrupted`. Both seen live on 2026-12-08. A session close that fails is logged and the call still ends, so the user is never left `busy`. |
| Engine not configured (dev without the stack) | `/readyz` degraded; chat disabled with a banner. |

## Per-worktree boot

`make dev` picks a free port and a database path under the worktree, so agents can run one instance
per change and drive it (DevTools or Playwright) without colliding.
