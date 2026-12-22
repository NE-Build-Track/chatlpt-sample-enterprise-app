# ChatLPT

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![uv](https://img.shields.io/badge/packaging-uv-DE5FE9?logo=uv&logoColor=white)](https://docs.astral.sh/uv/)
[![FastAPI](https://img.shields.io/badge/backend-FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React 19](https://img.shields.io/badge/UI-React%2019-61DAFB?logo=react&logoColor=black)](web/)
[![shadcn/ui](https://img.shields.io/badge/components-shadcn%2Fui-000000)](https://ui.shadcn.com/)
[![TypeScript strict](https://img.shields.io/badge/TypeScript-strict-3178C6?logo=typescript&logoColor=white)](web/tsconfig.json)
[![Docker Compose](https://img.shields.io/badge/deploy-Docker%20Compose-2496ED?logo=docker&logoColor=white)](deploy/compose.yaml)
[![livepeer-builder v0.4.3](https://img.shields.io/badge/livepeer--builder-v0.4.3%20(embedded)-00EB88)](https://github.com/NE-Build-Track/livepeer-builder-core)
[![Model](https://img.shields.io/badge/model-Qwen3.8--27B%20on%20Livepeer-FF6A00)](docs/references/orchestrators.md)
[![Status](https://img.shields.io/badge/status-alpha%20%C2%B7%20streaming%20%2B%20images%20live-orange)](docs/PLANS.md)
[![Agent-first](https://img.shields.io/badge/built-agent--first-8A2BE2)](docs/references/harness-engineering.md)

A ChatGPT-style chat application that runs its model on the **Livepeer network** through the
[livepeer-builder](https://github.com/NE-Build-Track/livepeer-builder-core) engine, pays
orchestrators through a **self-hosted remote signer and Clearinghouse Batteries**, and keeps two
books: what the customer pays (**retail**), shown under every reply, and what the network actually
charged (**wholesale**), shown beside it to admins only (D42).

It is a **sample enterprise application**: a reference for embedding the engine in a Python backend,
and a reference for building such an app agent-first, where the repository is the system of record.

> Status: **alpha; paid, streamed replies and model-driven images work end to end**. See [docs/PLANS.md](docs/PLANS.md) for the order of work.

## Contents

- [Motivation](#motivation)
- [What it does](#what-it-does)
- [Assumptions](#assumptions)
- [Architecture](#architecture)
- [Conventions](#conventions)
- [Build](#build)
- [Run locally](#run-locally)
- [Deploy](#deploy)
- [Configuration](#configuration)
- [Streaming](#streaming)
- [Working in this repository](#working-in-this-repository)

## Motivation

Public chat products hide what inference costs. Enterprises that run on open networks want the
opposite: per user, what the network charged and what the tokens are worth. ChatLPT shows each person
what they pay under every answer, and an admin both books side by side (D42). It also exercises the builder engine in **embedded mode**, where the
application authenticates its own users, builds an `ActorContext`, and lets the engine own
discovery, payment, failover and cost attribution.

The repository is also a demonstration of the
[harness-engineering](docs/references/harness-engineering.md) approach: a short map
([AGENTS.md](AGENTS.md)), a `docs/` tree as the system of record, invariants enforced by tests,
and plans checked in as artifacts.

## What it does

- Sign up with email and password; sign in with Google or GitHub when configured. Or let people in with
  their company's own accounts at any OpenID Connect issuer, in place of these or beside them (D43,
  [guide](docs/guides/enterprise-sign-in.md)).
- Chat with Qwen3.8-27B (the network app `blueclaw/chat/qwen3.8-27b`, D40), served by vLLM on an approved
  Livepeer orchestrator. Markdown replies, code blocks, a stop button, and **Continue generating** when a
  reply hits the output limit. With a model that can think: a collapsible **Thinking** block and a
  per-conversation thinking level (D35).
- **Images, the way ChatGPT does them:** the assistant decides when to draw. It calls a
  `generate_image` tool, the app runs FLUX.2 [klein] 4B (`text-to-image`, D37) through the
  engine, keeps the file, and the model captions the result. Each image shows its retail price
  (one flat price per picture, $0.04, D41).
- Under each reply: prompt, completion and reasoning tokens, and what the user pays, from Alibaba
  Cloud's Qwen list prices.
- Conversation sidebar, rename and delete, per-conversation and per-month totals.
- **From other apps:** ask ChatLPT from Claude Code, ChatGPT or another MCP app, signed in with a company
  account, with the same history and prices (D39, [setup](docs/RELIABILITY.md#use-from-mcp-apps)).
- A minimal admin page: per-user tokens, retail, wholesale and margin.

The full spec, with phase 2, is [docs/product-specs/chatlpt.md](docs/product-specs/chatlpt.md).

## Assumptions

Each is a numbered decision in [docs/design-docs/decisions.md](docs/design-docs/decisions.md).

| Assumption | Decision |
| --- | --- |
| Streaming is required, and is designed generically for builder-core, not patched into this app | D1, D20 |
| builder-core is pinned by commit to `v0.4.3`'s candidate, `1b26324` (one first migration on an empty database; costs found by payment id; persistent sessions and the WebSocket relay, per-actor payment, tenants named by their grant, a job's `recovery`) | D2 |
| Each user is an engine actor with their own allocation, allotted from ChatLPT's grant before their first paid call; the app tracks tokens per user; both books are kept | D31 (supersedes D3) |
| Retail prices are Alibaba Cloud's international list prices for Qwen3.8-27B, recorded in-repo with a date | D4 |
| Email/password accounts in SQLite, self-signup open; Google (OIDC) and GitHub (OAuth 2.0) optional | D5, D6 |
| A deployment may sign people in with its company's issuer instead, through the engine's access contract; one tenant per deployment | D43 |
| One approved orchestrator runs the chat app today | D8, D40 |
| The payment stack runs beside the app from this repository's compose file, one signer per payer key | D9, D10 |
| SQLite for the app and the embedded engine | D11 |
| The context window is read from the model (`max_model_len`), not configured | D14 |
| No beads, no attribution trailers; commit as you go, never push without review | D12 |
| The checks run locally and in GitHub CI | D13 |

## Architecture

One process, one container. Details and the layer rules are in [ARCHITECTURE.md](ARCHITECTURE.md).

```text
Browser ──session cookie──▶ chatlpt (FastAPI + static React)
                              ├─ services: auth, conversations, chat, context, billing, admin
                              ├─ store: SQLite  chatlpt.db
                              └─ embedded livepeer-builder (releases/m4, D2)
                                   ├─ store: SQLite  livepeer-builder.db
                                   ├─▶ node remote signer ──webhook──▶ Clearinghouse Batteries
                                   └─▶ orchestrators running the chat app (vLLM, D40)
```

A reply: the route authenticates the session, the chat service builds the message list within the
derived context window, the engine adapter runs the paid job with `stream_options.include_usage`,
chunks go to the browser as server-sent events and are saved on completion with token counts, the
retail cost is computed from the price table. The network cost stays in the engine and is read when an
admin looks at it (D29, D42); nothing copies it. If the browser leaves mid-reply, the app keeps reading so the paid reply is
not lost.

## Conventions

- **Layers** (`contracts → errors → protocols → config → services | store | adapters → runtime → http`)
  with dependency direction and third-party confinement enforced by `tests/structure/`.
- **Parse at the boundary:** frozen pydantic contracts in Python, zod schemas in TypeScript.
- **Money is `Decimal` with a currency.** Missing cost is `pending`, never zero.
- **Two books, never mixed.** Retail lives in the app's ledger; network cost lives in the engine and is
  read by job id (D29).
- **The browser holds a session cookie and nothing else.**
- **Reserved features answer 501.** Schema changes ship with a migration and regenerated docs.
- **Plans are artifacts** in `docs/exec-plans/` with progress and decision logs.

## Build

Requirements: Python 3.12, [uv](https://docs.astral.sh/uv/), Node 24 with pnpm (via corepack),
Docker with Compose v2.

```sh
uv sync --all-extras                 # backend
(cd web && pnpm install && pnpm build)   # UI → web/dist
scripts/build-images.sh              # clearinghouse, node signer, chatlpt images (never pushes)
```

Checks (the ones `.github/workflows/ci.yml` runs, D13):

```sh
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run python scripts/check_docs.py
uv run chatlpt gen-docs --check
uv run pytest --cov --cov-report=json && uv run python scripts/check_coverage.py
(cd web && pnpm lint && pnpm typecheck && pnpm test && pnpm build)
```

## Run locally

Without the payment stack the app boots in a degraded state: sign-in works, chat is disabled and
`/readyz` says why.

```sh
export CHATLPT_SESSION_SECRET="$(uv run chatlpt gen-secret)"   # a new one signs everybody out
uv run chatlpt serve                  # http://localhost:3050; applies migrations at start
```

ChatLPT reads its settings from the environment. `deploy/.env` is Compose's file: `chatlpt serve` does not
load it, and its `/app/...` paths are the container's.

With the payment stack, see [Deploy](#deploy). Every reply spends real money from the user's own
allocation (D31); the amounts are tiny (about $0.00003 for a short reply) but they are real.

## Deploy

The compose file runs four services: `clearinghouse` (Batteries with embedded Kafka), `signer`
(the node remote signer, sharing the clearinghouse network namespace; it only signs), `discovery`
(livepeer/node's `livepeer-discovery`, collecting the orchestrators in `deploy/config/discovery.toml`) and
`chatlpt`. Only the app is
published, on loopback. Put a TLS proxy in front for anything but local use.

```sh
cd deploy
cp .env.example .env && chmod 600 .env       # Compose reads it for every command below
python3 init-secrets.py                      # Batteries creds, engine token, webhook, Kafka users
# add, mode 0600: secrets/rpc-url, secrets/keystore.json, secrets/keystore-password
# fill in .env: CHATLPT_SESSION_SECRET   uv run chatlpt gen-secret
#               LPB_SECRET_KEY           uv run lpb gen-secret-key (keep it: it seals the users' payment keys)
#               LPB_BATTERIES_TOKEN      the content of secrets/engine-token
docker compose up -d clearinghouse signer discovery
./first-run.sh                               # ChatLPT's grant → CHATLPT_TENANT_ID in .env
docker compose up -d chatlpt
```

Prerequisites: a payer keystore whose account has a funded TicketBroker deposit and reserve on
Arbitrum One, and an Arbitrum One RPC URL. Run one signer per payer account at a time. The
runbook, pins and topology are in [docs/references/payment-stack.md](docs/references/payment-stack.md);
backup and health in [docs/RELIABILITY.md](docs/RELIABILITY.md); trust boundaries in
[docs/SECURITY.md](docs/SECURITY.md).

## Configuration

Everything is an environment variable; `deploy/.env.example` lists each with its default.

| Variable | Purpose |
| --- | --- |
| `CHATLPT_DATABASE_URL`, `CHATLPT_AUTO_MIGRATE` | SQLite URL for the app database; apply its migrations at start (default on; else `chatlpt migrate`) |
| `CHATLPT_PUBLIC_BASE_URL`, `CHATLPT_HTTP_HOST`, `CHATLPT_HTTP_PORT` | Where the app is reached (OAuth callbacks need the base URL) |
| `CHATLPT_STATIC_DIR` | The built UI it serves (`web/dist`) |
| `CHATLPT_SESSION_SECRET`, `CHATLPT_SESSION_TTL_HOURS`, `CHATLPT_SECURE_COOKIES` | Signs session cookies (required to serve); how long a sign-in lasts (two weeks); `true` behind TLS |
| `CHATLPT_SIGN_IN` | Who signs in: `local` (default: email and password, Google, GitHub), `company` (the company's issuer alone) or `both` ([guide](docs/guides/enterprise-sign-in.md)) |
| `CHATLPT_ALLOW_SIGNUP` | Open signup (default on; close it for a public deployment) |
| `CHATLPT_TRUST_FORWARDED_FOR`, `CHATLPT_TRUSTED_PROXY_HOPS` | Rate-limit by `X-Forwarded-For` behind a proxy, and how many proxies of yours add to it ([RELIABILITY](docs/RELIABILITY.md#behind-a-proxy)) |
| `CHATLPT_GOOGLE_CLIENT_ID/SECRET`, `CHATLPT_GITHUB_CLIENT_ID/SECRET` | Enable each sign-in button |
| `CHATLPT_CHAT_APP` | The chat app on the network (`blueclaw/chat/qwen3.8-27b`, D40) |
| `CHATLPT_APPROVED_ORCHESTRATORS` | The orchestrators whose runners are offered to the engine, comma-separated (D8); compose's discovery lists the same ones in `deploy/config/discovery.toml` |
| `CHATLPT_SYSTEM_PROMPT`, `CHATLPT_TEMPERATURE`, `CHATLPT_MAX_OUTPUT_TOKENS` | Model defaults (an empty prompt keeps the built-in one); the output limit covers answer plus thinking |
| `CHATLPT_CHAT_THINKING` | `true` (default). Set `false` for a chat model that cannot think: the thinking menu goes and no reply asks for it (D35) |
| `CHATLPT_DEFAULT_THINKING`, `CHATLPT_THINKING_BUDGET_LOW/MEDIUM/HIGH` | The per-conversation thinking level and its chain-of-thought caps |
| `CHATLPT_TOOLS_ENABLED`, `CHATLPT_IMAGE_APP`, `CHATLPT_IMAGE_API`, `CHATLPT_IMAGE_MODEL`, `CHATLPT_IMAGES_DIR`, `CHATLPT_IMAGE_RETENTION_DAYS`, `CHATLPT_IMAGE_PRICING_FILE` | Model-driven images: the tool, the runner app, the format it speaks (`openai`, the default, for OpenAI's image request, D30; or `fal`), the model that request names (D45), where files live, how long, and the vendor's price table |
| `CHATLPT_REPLY_TIMEOUT_S`, `CHATLPT_REPLY_IDLE_TIMEOUT_S` | The longest a reply may take, and the longest silence inside one |
| `CHATLPT_HISTORY_TURN_LIMIT`, `CHATLPT_MODEL_INFO_TTL_HOURS`, `CHATLPT_CONTEXT_WINDOW_OVERRIDE` | How many earlier turns are sent at most; how long a cached context window is used when discovery is silent; a last-resort override of it |
| `CHATLPT_PRICING_FILE` | The retail price table (`config/pricing/qwen3.8-27b.json`) |
| `CHATLPT_VOICE_ENABLED`, `CHATLPT_VOICE_APP`, `CHATLPT_VOICE_NAME`, `CHATLPT_VOICE_MAX_CALL_S`, `CHATLPT_VOICE_DAILY_SECONDS`, `CHATLPT_VOICE_PRICING_FILE` | Voice chat (D32): the operator's flag, for every signed-in user, the runner app and voice, a call's cap, each user's daily voice time, and the dated retail rate |
| `CHATLPT_MCP_ENABLED`, `CHATLPT_ISSUER_CLIENT_ID/SECRET` | ChatLPT from MCP apps (D39), with the `LPB_JWT_*` and `LPB_MCP_*` settings in [RELIABILITY](docs/RELIABILITY.md#use-from-mcp-apps). The client is also the one company sign-in uses |
| `CHATLPT_TENANT_ID`, `CHATLPT_USER_ALLOTMENT_USD` | ChatLPT's tenant (its grant's id) and what each user is allotted from it before their first paid call (D31) |
| `CHATLPT_LOG_JSON` | One JSON object per log line (default on) |
| `LPB_*` | The embedded engine: signer, Batteries, discovery, secret store, database. See [payment-stack](docs/references/payment-stack.md) |
| `IMAGE_REGISTRY`, `CHATLPT_PORT`, `KEYCLOAK_PORT`, `DEMO_PASSWORD` | Compose's alone, never read by the app: the prefix of the image names, the loopback port the app is published on (3050; change `CHATLPT_PUBLIC_BASE_URL` with it), and the local Keycloak's port (8190) and test users' password |

## Streaming

Replies stream token by token through the engine's `jobs.streaming.stream` (builder-core `v0.2.0` onward)
(the generic design is in
[docs/design-docs/streaming-through-the-engine.md](docs/design-docs/streaming-through-the-engine.md)).
The buffered adapter (`jobs.run`) remains for a transport that cannot stream, where `jobs.streaming` is
`None`; it still needs an engine that accepts
`idle_timeout_s` (the pinned commit onward), so it is not a fallback to `v0.1.0`.

## Working in this repository

Start with [AGENTS.md](AGENTS.md). Humans steer; agents execute; the repository is the only context
an agent has. Run the checks that exist for what you changed and say which ones
you ran; `.github/workflows/ci.yml` runs them all (D13). Commit as you go. Never push without a human review. No attribution trailers.

## License

MIT. See [LICENSE](LICENSE).
