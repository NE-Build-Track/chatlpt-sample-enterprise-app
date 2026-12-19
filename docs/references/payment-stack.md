# Payment stack: Clearinghouse Batteries and the node remote signer

The components of builder-core's `deploy/dev-stack` (its README is the runbook of record for the
components themselves), all built from upstream `livepeer/*`:

| Service | Source | Pin |
| --- | --- | --- |
| `clearinghouse` | `livepeer/clearinghouse-batteries`, `examples/compose/Dockerfile` | `03bc9fb5e15b073e68986ec0261e68d7ecd9598b` (v0.0.3; was `ca09e47`) |
| `signer` | `livepeer/node`, `docker/Dockerfile`, binary `livepeer-signer` | `eee09c41f46d64a34bfd9ed3c9cb649536490f13` (v1.0.7; was `406b248`, v1.0.2) |
| `discovery` | `livepeer/node`, `docker/Dockerfile`, binary `livepeer-discovery`, static mode, list in `deploy/config/discovery.toml` | `eee09c41f46d64a34bfd9ed3c9cb649536490f13` (v1.0.7, the same image as the signer; was `f45d83f`) |

Since 18 November 2026 the signer and discovery run one node image, v1.0.7, and Batteries is v0.0.3: the
versions builder-core's dev stack is being moved to (D9: same pins as builder-core's dev stack). Both
need the `unsafe@` prefix on a bind that is not loopback (`deploy/config/signer.toml`,
`clearinghouse.toml`). The v1.0.7 signer keeps its chain view fresh in the background: about 28 RPC
requests every 5 seconds with no jobs running (measured on builder-core's dev stack), about 480,000 a
day, and no setting changes it. Stop the stack when it is not in use, or size the RPC plan for it.

builder-core has moved on since: at `v0.4.0`, the pin of D2, its dev stack builds node `7fafb26` (v1.0.13)
and Batteries `3ce0471` (v0.0.3 and three commits), per its `docs/references/upstream-baseline.md`. This
stack has not followed: moving its pins is a change to D9, which is the owner's.

`livepeer-discovery` skips a runner with no `observed_at` and an orchestrator whose TLS certificate the
system trust store rejects. On 2026-11-13 that left only `ai1.eliteencoder.net` of the five D8 hosts:
`hky.eliteencoder.net`, the one host advertising `blueclaw/chat/qwen3.8-27b`, serves its runner without
`observed_at` (node older than `v1.0.4`). Check before a paid run: `docker compose exec chatlpt python -c
"import urllib.request; print(urllib.request.urlopen('http://discovery:8939/discovery').read().decode())"`.

## Topology

The signer shares the clearinghouse container's network namespace: the webhook (`:8080`) and
embedded Kafka (`:9092`) stay on loopback; the management API (`:8081`) and the signer (`:8937`) are
reachable by the app on the compose network. Nothing is published to the host except the app.

## Secrets (git-ignored `deploy/secrets/`)

`keystore.json` and `keystore-password` (payer account, from `~/.livepeer/keys/cloud-spe-gateway`),
`rpc-url` (Arbitrum One), plus what `deploy/init-secrets.py` generates: `clearinghouse.toml`
(credentials), `operator-token`, `engine-token`, `grant-desk-token`, `webhook-url`, `webhook-headers`,
`kafka-username`, `kafka-password`.

## Grant bootstrap and per-user allotment (D31)

`deploy/first-run.sh`, once, after `clearinghouse` is healthy:

1. `clearinghouse grant create --name ChatLPT --sponsor ChatLPT --amount-usd <N> --status active`
2. Write the grant's id to `CHATLPT_TENANT_ID` in `deploy/.env`. A tenant's id is its grant's id
   (builder-core D83).

There is no shared key (builder-core D82). Before a user's first paid call the app allots that user an
allocation of `CHATLPT_USER_ALLOTMENT_USD` from the grant, in process, as the tenant's admin
(`adapters/engine_actors.py`); the engine stores the allocation's key under `LPB_SECRET_KEY`, and the
signer enforces each user's own spend. Top up the grant with `clearinghouse grant fund` when it runs low:
an allotment beyond what the grant has left is refused, and that user cannot pay.
Changing `CHATLPT_USER_ALLOTMENT_USD` applies to people who have not paid for anything yet: everyone else
keeps the allocation they were given, and needs a top-up to get more (T10).

The app reads `CHATLPT_TENANT_ID`, `LPB_DISCOVERY_URL=http://discovery:8939/discovery` (set in
`deploy/compose.yaml`), `LPB_SIGNER_URL=http://clearinghouse:8937`,
`LPB_BATTERIES_URL=http://clearinghouse:8081`, `LPB_BATTERIES_TOKEN` (the engine credential, which may
create and fund allocations and keys), `LPB_SECRET_KEY` and
`LPB_DATABASE_URL=sqlite+aiosqlite:////data/livepeer-builder.db`. `LPB_ALLOCATION_MODE`,
`LPB_SHARED_PAYMENT_KEY` and `LPB_SHARED_ALLOCATION_ID` are no longer read; the old shared allocation
stays in Batteries with what it had left.

A deployment bootstrapped before D31 already has a grant: the old `first-run.sh` wrote its id to
`CHATLPT_GRANT_ID`. To upgrade it, back up as in [RELIABILITY](../RELIABILITY.md#upgrading-the-engine),
set `CHATLPT_TENANT_ID` to that id by hand (do not run `first-run.sh` again, which would create a second
grant), and fund the grant: the old bootstrap gave the whole amount to the shared allocation, so the grant
may have nothing left to allot. Without `CHATLPT_TENANT_ID` the app starts with the engine off.

## Running as an enterprise worker (D34)

ChatLPT can pay through a clearinghouse somebody else operates, as one tenant of it, instead of running its
own payment stack. The operator creates the tenant with a funded grant and hands over its admin key. The
settings are the "enterprise worker" block at the end of `deploy/.env.example`:

- `LPB_ROLE=work`, with `LPB_CLEARINGHOUSE_URL`, `LPB_CLEARINGHOUSE_TOKEN` (the tenant's admin key) and
  `LPB_CLEARINGHOUSE_TENANT_ID`; `LPB_SIGNER_URL` is the operator's signer.
- `CHATLPT_TENANT_ID` is the same tenant. ChatLPT refuses to start when the two settings differ. It does not
  ask whose token it was given: the engine refuses another tenant's (403) at the first payment, and the free
  check below says so before that.
- No `LPB_BATTERIES_*`: the worker refuses them. Runners come from the clearinghouse's own list unless
  `LPB_DISCOVERY_URL` is set, and ChatLPT's filter (D8, D33) applies to it as it does anywhere.

Run a worker with `uv run chatlpt serve`, or run the image (`deploy/Dockerfile`) with the same settings and a
volume on `/data`. `deploy/compose.yaml` is not set up for one: it sets `LPB_DISCOVERY_URL` to its own
discovery service, which wins over `.env`, and starts a clearinghouse and a signer the worker would not use.

`platform.yaml` deploys the image as a preview on the Hickory platform, for testing. A preview has no disk,
so every deploy or restart starts empty: accounts, conversations, pictures and the users' payment keys are
gone. What those users had left stays allotted to them until their allocations are revoked at the
clearinghouse, which returns it to the grant, so set `CHATLPT_USER_ALLOTMENT_USD` low there. Not for
production, which starts at two replicas. Leave MCP off there: try it on your own machine, with the local
Keycloak in `deploy/keycloak/` ([Use from MCP apps](../RELIABILITY.md#use-from-mcp-apps)).

`uv run lpb payments check` tests the grant, the usage, the signer and the runner list for free; run it
before the first start. Users are allotted from the tenant's grant as above. A user already allotted by
another engine with its own database cannot pay here (builder-core #242): the app answers that chat is
unavailable. Keep the engine's database with the app.

## Prerequisites

A payer account with a funded TicketBroker deposit and reserve on Arbitrum One, and an RPC URL.
Run **one** signer per payer account at a time (D10).
