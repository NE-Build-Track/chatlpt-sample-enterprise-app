# Architecture

ChatLPT is one process. It authenticates users, keeps conversations, embeds the livepeer-builder
engine, and serves the UI. The engine answers **what the network did and what it cost**. ChatLPT
answers **who the user is, what they said, what tokens they used, and what that is worth**.

```mermaid
flowchart TB
    Browser["React UI (static, served by the app)"]
    subgraph App["chatlpt (one container)"]
        HTTP["http: FastAPI routes, SSE, static mount"]
        RT["runtime: wiring"]
        SVC["services: auth, conversations, chat, context, billing, admin"]
        PROV["protocols (ports)"]
        AD["adapters: engine, oauth, passwords, pricing"]
        ST["store: SQLite (chatlpt.db)"]
        subgraph Engine["livepeer-builder (embedded, releases/m4)"]
            ENG["BuilderEngine: discovery, jobs, payments, costs"]
            EST["store: SQLite (livepeer-builder.db)"]
        end
    end
    Signer["node remote signer"]
    Bat["Clearinghouse Batteries"]
    Orch["Orchestrators running the chat app"]
    IdP["Google (OIDC) / GitHub (OAuth 2.0) / the company's issuer (OIDC)"]
    Browser -->|"session cookie"| HTTP --> RT --> SVC --> PROV
    AD -.implements.-> PROV
    ST -.implements.-> PROV
    AD -->|"ActorContext + JobRequest"| ENG
    ENG --> Signer -->|"webhook"| Bat
    ENG -->|"paid HTTP"| Orch
    ENG -->|"management API, usage"| Bat
    AD --> IdP
```

## Layers

Code depends only "forward" through these layers. `tests/structure/test_layers.py` enforces every
edge and prints how to fix a violation.

| Layer | Package | May import |
| --- | --- | --- |
| Utils | `utils.py` | nothing internal |
| Types | `contracts/` | nothing internal |
| Errors | `errors.py` | contracts |
| Providers | `protocols/` | contracts, errors |
| Config | `config.py` | contracts, errors |
| Service | `services/` | contracts, errors, protocols, config, utils |
| Repo | `store/` | contracts, errors, protocols, config, utils |
| Adapters | `adapters/` | contracts, errors, protocols, config, utils |
| Test doubles | `testing/` | contracts, errors, protocols, utils |
| App wiring | `runtime/` | everything above |
| UI | `http/` | runtime, contracts, errors, config |
| Entry points | `cli.py`, `docs_gen.py`, `__init__.py` | anything |

Services never touch a database, the engine, an identity provider or HTTP directly. They receive
protocol implementations from the runtime. That is what lets the engine adapter change from buffered
to streaming without touching a service.

## Third-party boundaries

Each third-party package is confined to one module (enforced by `tests/structure/test_layers.py`):

| Package | Only in |
| --- | --- |
| `livepeer_builder` | `adapters/engine*.py`, `adapters/discovery.py`, `runtime/` (the composition root), `http/mcp.py` (mounts its MCP endpoint) |
| `mcp`, `mcp_types` | `http/mcp.py` |
| `livepeer_gateway` | nowhere: the engine owns the SDK; discovery decorates the engine's source |
| `authlib`, `joserfc` | `adapters/oauth.py` |
| `httpx` | `adapters/images.py` |
| `httpx2` | `adapters/oauth.py` (the client `authlib` uses) |
| `argon2` | `adapters/passwords.py` |
| `sqlalchemy`, `alembic`, `aiosqlite` | `store/` |
| `fastapi`, `starlette`, `itsdangerous` | `http/` |

## Domains

| Domain | Service | Spec |
| --- | --- | --- |
| Identity | `services/auth.py`, `services/company.py`, `services/links.py`, `adapters/oauth.py`, `adapters/passwords.py`, `runtime/company.py` | [chatlpt.md#accounts](docs/product-specs/chatlpt.md#accounts), [enterprise sign-in](docs/guides/enterprise-sign-in.md) |
| Conversations | `services/conversations.py` | [chatlpt.md#chat](docs/product-specs/chatlpt.md#chat) |
| Chat (a reply) | `services/chat.py`, `services/reply_tasks.py`, `adapters/engine.py` | [chatlpt.md#chat](docs/product-specs/chatlpt.md#chat), [streaming](docs/design-docs/streaming-through-the-engine.md) |
| Context window | `services/context.py` | [decisions D14](docs/design-docs/decisions.md) |
| Billing (two books) | `services/billing.py`, `adapters/pricing.py`, `runtime/price_check.py` | [chatlpt.md#usage-and-cost](docs/product-specs/chatlpt.md#usage-and-cost) |
| Images (model-driven) | `services/images.py`, `adapters/engine.py` (`EngineImages`), `adapters/images.py` | [decisions D25](docs/design-docs/decisions.md) |
| Jobs in every mode | `services/background.py` (async pictures), `services/jobs.py` (the history), `services/failures.py`, `adapters/engine_jobs.py`, `store/jobs.py` | [chatlpt.md#jobs](docs/product-specs/chatlpt.md#jobs) |
| MCP apps | `http/mcp.py`, `adapters/engine_auth.py`, `services/links.py` | [chatlpt.md#other-apps](docs/product-specs/chatlpt.md#other-apps) |
| Admin | `services/admin.py` | [chatlpt.md#admin](docs/product-specs/chatlpt.md#admin) |

## The engine boundary

- The runtime builds one `BuilderEngine` from `LPB_*` settings at startup and stops it at shutdown.
- Each signed-in user maps to an `ActorContext(actor_id=<user id>, tenant_id=<CHATLPT_TENANT_ID>)`
  with the permissions `discover`, `jobs.run`, `jobs.read`, `costs.read`. The engine's own
  `DefaultPolicy` still applies.
- Payment is per actor (builder-core D82, D31 here): each user has their own allocation, allotted from
  ChatLPT's grant (`CHATLPT_TENANT_ID`, the tenant's id) by `adapters/engine_actors.py` before the user's
  first paid call. The signer enforces each user's spend.
  Jobs still record the actor, so wholesale cost is attributable per user.
- The engine's discovery source is decorated: `FilteredDiscovery` wraps the engine's own source (which
  reads livepeer/node's `livepeer-discovery` at `LPB_DISCOVERY_URL`, builder-core D63), keeps runners
  advertising our apps whose URL is on an approved orchestrator's host, and remembers each runner's
  `metadata` (the model's name and context limit, read by `adapters/runner_metadata.py`) for the context window.
- A voice call is one engine session (`sessions.open/forward/connect/close`, builder-core ISS-27, D32),
  wrapped by `adapters/engine_voice.py` behind the `VoiceBackend` port; no other engine call carries it.
- A reply is `jobs.streaming.stream` (D2, plan-06): SSE bytes as the runner produces them. Before 19 October it
  was `jobs.run` in immediate mode (one buffered body); only `adapters/engine.py` changed.

## A reply, end to end

1. The route authenticates the session and loads the conversation.
2. `services/chat.py` builds the message list: system prompt, then the newest turns that fit the
   budget from `services/context.py` (the runner's `max_model_len` minus the output reserve).
3. It asks the `ChatBackend` port for a reply stream. The adapter runs the engine job with
   `stream_options.include_usage` so the final chunk carries token counts.
4. Chunks are forwarded to the browser as server-sent events **and** accumulated. If the browser
   disconnects, the service keeps consuming so the paid reply is still saved.
5. On completion the assistant message is stored with the job id, token counts and the retail cost
   computed from the price table, in one step that a shutdown does not cut. A failed reply keeps its job id and
   its tokens too, and is not charged. `services/reply_tasks.py` owns the replies' tasks: a stop gives them
   60 s, then 2 s more to end the rest `uncertain` with what is known of them. The engine is
   told the token counts through `report_usage`.
6. Network cost is never stored, and never sent to a user. `services/network.py` reads it from the engine:
   `costs.summary` per user for the admin page and an admin's `chatlpt_usage`, and `costs.for_job` for each reply
   of the last hour, every five minutes, to log a warning when one cost more than its price (D29, D41, D42).
   What a user is sent has no field for it: `Message`, `GeneratedImage` and `UsageTotals` are retail, and
   `BothBooks` is for admins.

When the model answers with a `generate_image` tool call instead of text, the same pipeline branches:
the assistant message becomes a `tool_call` message, `services/images.py` runs the image app through the
engine, fetches the bytes from the runner's temporary URL onto the volume and writes the image's own
ledger row, and a second model call with the tool result produces the caption as a separate message.

## A background picture, end to end

Plan 12, D44. The one job ChatLPT runs in the engine's async mode.

1. `POST /api/jobs/pictures`: `services/background.py` keeps a `background_pictures` row with the price shown to the
   user, then asks the `PictureJobs` port for an async job. `adapters/engine_jobs.py` calls `jobs.submit` for the
   user's own actor, under an `operation_ref` made from the row's id. The engine stores the job and answers; so does
   the route, with 202 and the job's page.
2. The engine's worker runs the job and keeps the result in its own database. No connection of the browser's is
   involved.
3. The service's loop looks at each open row every two seconds. A row with no job id, left by a process that stopped
   while asking, is looked up by its reference and asked for again only if the engine has nothing under it. With no
   open row the loop sleeps until the next ask.
4. When the job succeeded, the loop reads the result, writes the file, and then **in one transaction** ends the row and writes
   the ledger row. The update applies only to a row that has not ended, so a picture is charged once, also after a
   restart or with two settlers. A job that gave nothing ends the row without a ledger row.
5. The Jobs pages read one list over `messages`, `images`, `background_pictures`, `voice_calls` and, for chats since
   deleted, `usage_records` (`store/jobs.py`). The contracts they answer with have no field for the network's cost.

## A company sign-in, end to end

Plan 13, D43. `CHATLPT_SIGN_IN` is `company` or `both`; the issuer is the engine's (`LPB_JWT_*`).

1. `GET /api/auth/company/start` (`http/routes_company.py`) checks `next`, and `adapters/oauth.py` builds the
   issuer's authorization URL with PKCE and a nonce derived from the verifier. State, verifier and `next` go in
   a signed cookie.
2. The callback checks the cookie, trades the code, and checks the ID token: signature, issuer, audience,
   times, nonce and, with `LPB_JWT_TENANT_CLAIM`, the tenant. Another tenant's person stops here.
3. `services/company.py` finds the user by (issuer, subject) in `issuer_links`, the table MCP reads, or makes one
   with a placeholder email. It never looks at an email.
4. Each later request goes through `AuthService.current`, which refuses a user who has lost their way in. With
   `company`, `AuthService` refuses sign-up, password, Google, GitHub and claims.

## A question from an MCP app, end to end

Plan 11, D39. `create_app` mounts the engine's MCP server (`mount_mcp`) when `CHATLPT_MCP_ENABLED` is set.

1. The app finds the company's issuer at `/.well-known/oauth-protected-resource/mcp` and signs the person in there.
2. Each request passes the engine's gate. Its token check is wrapped by `adapters/engine_auth.py`, which looks up
   the token's (issuer, subject) in `issuer_links` and answers the website's actor for that user, with no
   permission in the engine. `runtime/engine.py` installs the wrapper through the engine's `decorate` hook.
3. `chatlpt_ask` (`http/mcp.py`) takes only the user's id from that actor and starts a normal reply with
   `services/chat.py`, which pays with the user's own actor as on the website. It waits for the end and returns
   the text, links to any pictures and what the user pays. If the app hangs up, the reply is finished and saved.
4. The engine's own tools are taken off the server, because they show what the network charges. `chatlpt_usage`
   answers a user from the retail book alone, and an admin from both.

## A voice call, end to end

Plan 09, D32. The browser never sees the runner, the engine session or the runner's secret.

1. `POST /api/conversations/{id}/voice`: `services/voice.py` checks the operator's flag, the
   conversation's owner, one active call per user and today's voice time, and keeps the call as
   `starting`. Nothing is paid yet; a repeat returns the same call.
2. The browser opens `/api/voice/calls/{id}/socket`. `http/routes_voice.py` refuses it before accepting
   unless the cookie, the `Origin` and the call's owner all match.
3. The service builds the session's setup (`services/voice_prompt.py`: the spoken prompt, the
   conversation so far, the image tool) and asks the `VoiceBackend` port to open. `adapters/engine_voice.py`
   calls `sessions.open` for the user's actor (paid from their allocation, D31), `sessions.forward` for the
   runner's `POST /session`, and `sessions.connect` for `GET /realtime`. The engine reserves through the
   approved discovery, signs within the price ceiling, renews, keeps the runner alive and relays.
4. `services/voice_relay.py` relays both ways: the browser's audio and its few allowed events to the
   runner, the runner's audio, transcript and turn events back. It keeps each transcript as a message once
   (its id derives from the call and the runner's item), keeps what was heard of an interrupted reply,
   and runs `generate_image` once per runner call id through `services/images.py`.
5. The first ending wins: hangup, the browser leaving, the call's cap or the user's daily time, or the
   engine's own ending. `_finish` closes the session (funding stops) and keeps the ending, the live
   seconds and the call's retail ledger row in one transaction, once. Only a call's own run ends it once
   its socket has claimed it: a hang-up, the watchdog or a shutdown asks that run to stop, and ends the
   row itself only while the call still waits for a socket. The call's lock tells the two apart. At
   startup, calls a crash left are closed and ended `abandoned`; at shutdown, open calls end before the
   engine stops.

Class and sequence diagrams of all of this, with the builder-core classes on the other side of the
boundary, are in [docs/design-docs/builder-core-in-chatlpt.md](docs/design-docs/builder-core-in-chatlpt.md).
