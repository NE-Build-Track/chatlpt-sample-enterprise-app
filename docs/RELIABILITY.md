# Reliability

## Configuration

All settings come from the environment. `deploy/.env.example` lists every variable with its default.

| Prefix | Read by | Documented in |
| --- | --- | --- |
| `CHATLPT_*` | `src/chatlpt/config.py` | this file and `.env.example` |
| `LPB_*` | the embedded engine | builder-core `docs/RELIABILITY.md`; summary in [payment-stack](references/payment-stack.md) |

Key `CHATLPT_*` settings: `DATABASE_URL` (SQLite), `PUBLIC_BASE_URL`, `HTTP_HOST`, `HTTP_PORT`
(3050), `SESSION_SECRET`, `SIGN_IN`, `ALLOW_SIGNUP`, `TRUST_FORWARDED_FOR`, `GOOGLE_CLIENT_ID/SECRET`,
`GITHUB_CLIENT_ID/SECRET`, `ISSUER_CLIENT_ID/SECRET`,
`SYSTEM_PROMPT`, `TEMPERATURE`, `MAX_OUTPUT_TOKENS`, `CONTEXT_WINDOW_OVERRIDE`, `PRICING_FILE`,
`LOG_JSON`, `STATIC_DIR`. `TRUSTED_PROXY_HOPS` is [below](#behind-a-proxy).

## Admins

Signing up never makes an admin (D26). Grant and revoke with the CLI, against the same database:

```sh
docker compose -f deploy/compose.yaml exec chatlpt chatlpt make-admin you@example.com
docker compose -f deploy/compose.yaml exec chatlpt chatlpt revoke-admin you@example.com
```

`make-admin` refuses an account whose email nobody has proven (a password-only signup); have the
owner sign in with Google or GitHub first, or pass `--allow-unverified` if you know who it is.

An account made by company sign-in has no email of its own (D43): name it by its user id, which its first
sign-in logs (`auth.company_user`, with the person's subject at the issuer):

```sh
docker compose -f deploy/compose.yaml exec chatlpt chatlpt make-admin 0b6c6b0e-5c1f-4b5e-9a57-0f8f8f3d6d21
```

Signup is open by default (`CHATLPT_ALLOW_SIGNUP=true`). **Close it for a public deployment**, unless
you want strangers spending ChatLPT's grant: each new account is allotted `CHATLPT_USER_ALLOTMENT_USD` from it (D31).

## Behind a proxy

Attempts to sign in are limited by client address as well as by email (D26). Behind a reverse proxy every request comes
from the proxy, so set:

| Setting | Value |
| --- | --- |
| `CHATLPT_TRUST_FORWARDED_FOR` | `true`: read the address from `X-Forwarded-For` |
| `CHATLPT_TRUSTED_PROXY_HOPS` | how many proxies of yours a request passes, each adding the address it was called from on the right (1 to 10, default 1: one TLS proxy in front) |

The address used is that many entries from the right. Entries further left came with the request and can be made up, so a
count that is too high lets a client choose its address; one that is too low makes everybody share one of your proxies'. A
request with fewer entries than the count is counted under the address it came from. Leave both alone with no proxy.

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

## Sign in with a company's accounts

`CHATLPT_SIGN_IN=company` lets people in with their company's own accounts at any OpenID Connect issuer, and
no other way; `both` keeps ChatLPT's own accounts beside them (D43). The issuer is the engine's `LPB_JWT_*`,
as for MCP below, and ChatLPT's client there is `CHATLPT_ISSUER_CLIENT_ID/SECRET`. Register the callback the
app logs at start (`auth.company_redirect`), for example `https://chat.example.com/api/auth/company/callback`.
With a setting missing or not matching, the app does not start and names it. Every setting, the exact rules,
what the issuer must issue, what happens to open sessions when the setting changes, and how to check it are in
the [guide](guides/enterprise-sign-in.md).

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
| `LPB_JWT_TENANT_ID` | the same as `CHATLPT_TENANT_ID`; or, when the issuer serves several companies, `LPB_JWT_TENANT_CLAIM` in its place: the claim naming each token's tenant, which must be `CHATLPT_TENANT_ID` |
| `LPB_MCP_RESOURCE` | `CHATLPT_PUBLIC_BASE_URL` + `/mcp`; the audience MCP tokens must carry |
| `CHATLPT_ISSUER_CLIENT_ID`, `CHATLPT_ISSUER_CLIENT_SECRET` | ChatLPT's own client at the issuer |

At the issuer, register two clients: ChatLPT's, confidential, with the callback the app logs at start
(`mcp.redirect`, for example `https://chat.example.com/api/connect/callback`) and the scopes `openid email profile`; and
one for the MCP app, whose tokens carry the MCP address as audience and the scopes `discover`, `jobs.run`,
`jobs.read` and `costs.read`. With a setting missing or not matching, the app does not start and names it.

Each person then opens **Use in other apps** in the profile menu, connects their company account, and gives the
app the address shown there.

To try it on one machine, `deploy/keycloak/` adds a local Keycloak with the test users `alice` and `bob`, and
`dave` of another company, whom ChatLPT refuses. It also signs the website in with Keycloak
(`CHATLPT_SIGN_IN=company`, unless `deploy/.env` says otherwise). Set `DEMO_PASSWORD` (theirs) and
`CHATLPT_ISSUER_CLIENT_SECRET` in `deploy/.env`, then:

```sh
cd deploy
docker compose -f compose.yaml -f keycloak/compose.yaml up -d
claude mcp add --transport http --client-id claude-code --callback-port 33418 chatlpt http://localhost:3050/mcp
claude mcp login chatlpt
```

## Health

- `GET /healthz`: the process is up.
- `GET /readyz`: 200 when the app database answers, else 503. It also reports chat (the engine started,
  discovery not stale, at least one ready chat runner), images and, with voice on, voice, each with why it
  is not ready. Those degrade the app without changing the status code: degraded states are named, never
  hidden.

## Data

Two SQLite files on the `/data` volume: `chatlpt.db` and `livepeer-builder.db`, both in WAL mode.
Deleting a chat deletes its pictures' files from `/data/images` after its rows. A file that could not be deleted is logged
(`images.delete_failed`) and stays: retention finds files by their rows. So do the files of chats deleted before 16 December
2026, when only the rows went.
The network book lives only in `livepeer-builder.db` (D29): back both up together, and keep the
engine's retention (`LPB_RETENTION_*`) off, or old replies lose their network cost. The exception is
`LPB_RETENTION_RESULTS_DAYS` (default 7): how long the engine keeps a background picture's answer. ChatLPT
collects it within seconds, so it matters only when ChatLPT is down for longer than that.
Back up by copying both while stopped, or with `sqlite3 .backup`. Alembic migrations run at startup
(`CHATLPT_AUTO_MIGRATE`, default on) or explicitly with `chatlpt migrate`.

### Upgrading the engine

Before moving the builder-core pin across engine migrations (`v0.4.0` migrates up to `0027`), with
the app stopped:

1. `lpb backup /data/livepeer-builder.pre-<rev>.db` and copy `chatlpt.db` beside it.
2. `lpb verify /data/livepeer-builder.pre-<rev>.db` must print the old revision.
3. Start the new image; migrations run at startup. `lpb revision` must say `up_to_date: true`.
4. To roll back: stop the app, run the old image's `lpb restore --yes <backup>`, put the old `chatlpt.db`
   back, and start the old image.

Rehearsed on 8 December 2026 at builder-core `012a5e6`, on a copy of a dev database at `0006` with 47
jobs: `0006` → `0022` kept every job and attempt; the backup verified at `0006` and restored to `0006`.
The pin's migration head is `0027` since `v0.4.0` (2026-12-19); no rehearsal of `0022` to `0027` is recorded here.

### Background pictures and restarts

A background picture (D44) is settled by a loop that works only from ChatLPT's row and the engine's job. What a
stop or a crash leaves, and what the next start does:

| Stopped | Left behind | At the next start | Paid to the network | Charged to the user |
| --- | --- | --- | --- | --- |
| before the engine was asked | a row with no job id, and nothing at the engine | it is asked for now | once | once |
| after the engine took it, before ChatLPT kept the job's id | the same row, and a job under its reference | the job is found by the reference, not asked for again | once | once |
| while it waited or was drawn | both records | the engine goes on with a waiting job. One that was being drawn ends `uncertain` if it may have been paid for, and is never drawn again | at most once | only if it succeeded |
| after it was drawn, before the file was written | the engine's stored result | the result is read and stored | once | once |
| after the file was written, before the charge | a file, and an open row | the same file is written again, then it is charged | once | once |
| after the charge | an ended row and its ledger row, written together | nothing: an ended row is never looked at again | once | once |

"Once" is per ask: the default picture app refuses some first requests (T13), and is then asked once more. Both are
paid to the network, and the user is charged for one picture.

Log events: `background.asked`, `background.waiting` (the engine could not take it; asked again for ten minutes),
`background.asked_again`, `background.ended`, and `background.settle_failed` (ChatLPT's own failure, such as a full
disk; tried again every 30 seconds until it works).

A stop: compose gives ChatLPT 200 seconds (`stop_grace_period`). ChatLPT's own waits come first, 67 seconds at most: 5 for
open connections, then 62 for replies and, beside them, 10 for voice calls. Whatever is left is ended `uncertain` with what is
known of it, and not charged. The engine's follow: 30 for streams, 10 for sessions and 60 for a picture being drawn in the
background (`LPB_ASYNC_DRAIN_TIMEOUT_S`; its default of 30 was half a second from too short on 16 December 2026). Give any
other host that setting and more than the sum, 167. Work still running when that time is up is cut off, as above.

## Failure modes a user can see

| What happened | What the UI says |
| --- | --- |
| No ready runner | "The model is not available right now." Retry later. |
| Payment refused everywhere (allowance exhausted) | "Your network allowance is used up. An admin needs to top it up." Fund the user's allocation (T10). |
| A user's allocation could not be made before their first paid call (D31) | "Your network allowance could not be set up": "try again in a few minutes" when the clearinghouse did not answer, "contact an admin" when it refused. The log (`engine.allot_failed`) has its reason, and for a 409 what to do (`mend`). After `CHATLPT_USER_ALLOTMENT_USD` is changed, a user whose first allotment was made but never confirmed needs the old amount once more. |
| Timeout after payment | The reply is marked uncertain and the user is not charged; what the network charged counts as failed network spend on the admin page. |
| The engine's database was reset | Nothing: a user never sees the network's charges (D42). The admin page's network totals no longer hold the old jobs, and `billing.network_unknown` is logged for a reply of the last hour. |
| The chat price file is for another model than the one discovery names (D41) | Known at the start: ChatLPT does not start, and says which settings to mend. Known later, as discovery was silent: "the chat model and its price do not match", chat is off, and `billing.price_model_mismatch` is logged. It comes back by itself when they match. A runner that names no model is not a mismatch. |
| **Stop** is pressed, or the page is reloaded, while a reply is written | "This reply is still being written." The server finishes it, charges for it and the page shows it when it is done. |
| ChatLPT stops while a reply is being written, and cannot finish it | The reply is marked uncertain with the text that had arrived, and is not charged: at the stop (`chat.stopped`), or after a crash at the next start (`chat.cut_off`). |
| A background picture fails | Its page says what it was about, what that means and what to do, from the engine's `category` and `recovery`. It is not charged. |
| The orchestrator would not be paid ("quote cannot be paid within ticket EV and funding limits") | "It could not be paid for", and to tell an admin. Nothing was paid or charged, and it is not asked again. Check the payer's deposit and reserve, and ask the orchestrator's operator about its ticket limits. |
| A background picture's result is gone | "The result was lost." It is not charged; what the network charged counts as network spend on the admin page. |
| Voice: the runner is on another call (capacity 1) | "The voice agent is busy with another call." The call ends `busy`. Nothing is paid when discovery shows the slot taken. Its list can lag by about 10 s, and an open tried in that time can be paid for and then refused. |
| Voice: a renewal is refused mid-call | The call ends `funding_stopped` (the engine's ending). Seen live on 2026-12-08 once, from the dev signer's chain observation. |
| Voice: the call reaches its cap, or today's voice time | Ends `max_duration` or `quota`; silence counts. |
| Voice: the user hangs up while the call connects | Ends `hangup`. Before the session is asked for, nothing is paid; while it opens, it is closed as soon as it is open. |
| Voice: the runner reports an error | Logged as `voice.runner_error` with its code; its text is not sent to the browser, as it can name the runner's address. The call goes on. |
| Voice: the browser drops | Ends `disconnected`; the session is closed at once, so funding stops. |
| Voice: the user talks over a reply, or hangs up while one is spoken | The page cuts the reply at what was heard, measured in the reply's own audio, also in the silence between a slow runner's bursts; the heard part is kept, marked `interrupted`. A hang-up waits up to 3 s for the runner's answer to that cut; an error about anything else does not end the wait. A reply still being spoken when the cap, the day's voice time, a dropped browser or a restart ends the call is not kept. |
| Voice: ChatLPT restarts | On a clean stop uvicorn closes every browser socket with `1012` before the app's shutdown runs; the relay reads `1012` as the server's own stop, ends the call `engine_stopped` and closes its session. The browser gets no `chatlpt.ended` frame and shows the ending from the close code. A crash leaves the row `live`; the next start ends it `abandoned`, for which the customer pays nothing and uses none of their daily time (D32), and the engine recovers the session as `interrupted`. Both seen live on 2026-12-08. A session close that fails is logged and the call still ends, so the user is never left `busy`. |
| Engine not configured (dev without the stack) | `/readyz` degraded; chat disabled with a banner. |
| The company's issuer does not answer | "Your company's sign-in is not answering." on the login page; people already signed in carry on. |
| A person of another company signs in | "Your company account may not use this ChatLPT." No account is made. |

## Per-worktree boot

`make dev` derives a port from the worktree's folder name (3100 to 3899; `PORT=` overrides it) and puts the
database under the worktree's `.local/`, so agents can run one instance per change and drive it (DevTools or
Playwright) without colliding.
