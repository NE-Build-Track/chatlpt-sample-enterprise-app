# livepeer-builder (embedded)

Pinned to **`v0.4.3`'s candidate** of `NE-Build-Track/livepeer-builder-core`, `tasks/mz/one-migration` at commit
`1b26324` (2026-12-22; D2). Its database starts empty, at migration `0100`, and it refuses a database an earlier
release made (builder-core D90; [RELIABILITY](../RELIABILITY.md#upgrading)). The pins before it, and what each
changed for ChatLPT, are in D2 ([decisions](../design-docs/decisions.md)). Source of truth: that repository's
`ARCHITECTURE.md`, `docs/contracts/engine.md`, `docs/design-docs/extending-the-engine.md`.

## What we call

| Need | Engine API | Notes |
| --- | --- | --- |
| Build and start | `BuilderEngine.create(engine_settings, decorate=...)`, `await engine.start()` | `engine_settings` is an `EngineSettings` value; the CLI reads it from `LPB_*` ([payment-stack](payment-stack.md)). We type the engine as `ActorApi` |
| Who is calling | `ActorContext(actor_id, tenant_id=CHATLPT_TENANT_ID, permissions={discover, jobs.run, jobs.read, costs.read})` | `adapters/engine_actors.py`; no engine key for users |
| Paying for a user | `engine.payments.allot(tenant_admin, AllotRequest(tenant_id, actor_id, amount, operation_ref="chatlpt-allot-<user>-<amount>"))` | Once, before the user's first paid call; a repeat is answered from the engine's ledger (D31) |
| Offerings | `engine.discovery` snapshot / offerings | Filtered to the chat app on approved orchestrators |
| A reply | `engine.jobs.streaming.stream(actor, JobRequest(app=CHATLPT_CHAT_APP, path="/v1/chat/completions", payload={..., "stream": true, "stream_options": {"include_usage": true}}, operation_ref=..., max_attempts=..., timeout_s=..., idle_timeout_s=...))` | A `JobStream` of SSE bytes. `jobs.streaming` is `None` when the transport cannot stream; then `jobs.run` |
| A picture in the background (D44) | `engine.jobs.submit(actor, JobRequest(..., mode="async", operation_ref="chatlpt-picture-<id>"))`, then `jobs.get`, `jobs.result`, `jobs.cancel`, and `jobs.list_jobs` to find a job by its reference | `adapters/engine_jobs.py`. The engine stores the job before it answers and runs it in its own worker. A repeated reference answers with the job it names. Only a queued job can be cancelled |
| Model limits | the same, `method="GET"`, `path="/v1/models"` | Billed per second (tiny); cached (D14) |
| Token usage | `engine.jobs.report_usage(actor, job_id, {"prompt_tokens": n, ...})` | Once per job, owner only, succeeded jobs only |
| Network cost of a job | `engine.costs.for_job(actor, job_id)`, for each reply of the last hour, every five minutes (D29, D41) | `pending` while the job runs and until Batteries reports, never `none` for a paid job; then `delivered`, `failed_after_payment`, `uncertain`; `none` = the job ended and nothing was paid ($0). A delivered reply shows `billable` (the delivered attempt) and, as `failed`, what the attempts it failed over from cost. Only the log sees it: no page shows one job's network cost (D42) |
| A user's network totals | `engine.costs.summary(actor, start, end)` | By class; `jobs_pending` beside the totals. Running and just-finished jobs count as `pending` straight away; a finished job's cost settles at the engine's read of usage 5 seconds after it ended, or at a later one if the charge was not in yet (5 and 30 minutes, then hourly) |
| Allowance | `engine.payments.allowance(actor)` | The user's own allocation's granted/spent/available |
| A voice call (plan 09, D32) | `engine.sessions.open(actor, SessionRequest(app="live/voice-agent", operation_ref="chatlpt-voice-<call>", max_duration_s, idle_timeout_s, keepalive_path="/healthz", relay="verbatim"))`, then `sessions.forward(actor, id, POST /session)` for the runner's ephemeral secret, `sessions.connect(actor, id, GET /realtime, subprotocols=["realtime", "openai-insecure-api-key.<secret>"])`, and `sessions.close(actor, id)` | `adapters/engine_voice.py`. The engine reserves, funds, renews and keeps the runner alive; the runner's address never leaves it. A repeated `operation_ref` with the same request returns the same session, with another request `OperationConflict`. `sessions.open` needs `jobs.run`; the session's id is its job's (mode `session`), so `costs.for_job` prices it. Endings: `closed`, `idle`, `max_duration`, `released`, `funding_stopped`, `engine_stopped`, `interrupted`, `open_failed` |

## Behavior to design around

- **An immediate job's result is inline only:** it is returned once and not kept. Persist the reply before anything
  else. An async job's is kept (`LPB_RETENTION_RESULTS_DAYS`, 7 days) and read with `jobs.result`.
- **Streaming:** `jobs.streaming.stream` opens the paid call and yields bytes; a stream the app stops reading ends `abandoned` and the job `uncertain` (see [streaming design](../design-docs/streaming-through-the-engine.md)). `Runner` now carries `version`, `metadata` and `gpu`.
- **Stream lifecycle (builder-core D34–D40, from `93756ba`):** the engine records a stream's end in its own task, so a cancelled reply still finishes its job and frees its slot. Deadlines: `timeout_s` from the job's start, `first_byte_timeout_s` (60 s default) to the first chunk, `idle_timeout_s` between chunks (we set it; the engine default is 60 s). `JobStream` supports `async with` and `complete()` (succeeded with the bytes the caller read); a cancelled reader, or `disconnected()`, gets `LPB_STREAM_SETTLE_S` (1 s) for the runner to finish, while closing or dropping the iterator abandons at once (D40). `timeout_s` stops once the runner has finished, and `engine.stop()` waits for final writes. We read every stream to the end in a task the browser connection does not touch, so none of this changes our replies. A shutdown is the exception: a reply that outlasts ChatLPT's 60 s (`DRAIN_S`, `services/reply_tasks.py`) is cancelled, and the engine ends its job.
- **The engine's own paid call (builder-core D53, D54, from `2134e29`):** the engine answers the 402 and signs through the SDK's signer client; it no longer uses the SDK's `on_payment_session`. It stores each manifest before asking the signer (`unknown`), then `paid` or `unpaid`. A signer that gives no answer leaves the job `uncertain` and its cost `pending` until usage settles it, never `none` at $0. Runner TLS is verified with the process trust store: a runner with a self-signed certificate is `unreachable`, unpaid, and the engine fails over. A missing payload is sent as `{}`.
- **Failover, also after payment (builder-core D52, D55).** A runner that refuses (503, 404, 409, or a refused payment) fails over, also after payment, but then only to another orchestrator and at most `LPB_MAX_PAID_ATTEMPTS` (2) times. A charge the reply failed over from is `failed_after_payment`; `JobCost.billable` is the delivered part only. A paid timeout or lost connection leaves the job `uncertain`.
- **Why a payment failed (builder-core D58, from `1514212`).** A `payment` failure carries `Failure.reason`: `allowance_exhausted` (the signer's 402), `not_authorized` (401 or 403), `signer_unavailable` (never reached), or `signer_unknown` on a `payment_unknown` failure, which ends the job `uncertain` because the signer may have charged. `Failure.body` never holds the signer's text. `failure_from` (`adapters/engine_failures.py`) shows the first three in the user's words, saying who can fix it.
- **`per_actor` is the only mode (builder-core D82).** A job for a user with no allocation fails `not_provisioned` before payment; `EngineActors.payer` allots first. `LPB_SECRET_KEY` is required: the engine keeps each user's payment key in its secret store.
- **No grants token.** `LPB_BATTERIES_GRANTS_TOKEN` (`grants.read` and `grants.create`, the
  `grant-desk-token` `deploy/init-secrets.py` writes) only turns on the engine's grant desk; ChatLPT never
  lists or creates grants, so it leaves it unset. `LPB_BATTERIES_OPERATOR_TOKEN` no longer exists.
- **Money is `Decimal`.** A cost status of `none` means no attempt was paid: a settled $0 (D29).
- **One engine process per database.** Fine: one container.
- **Discovery** refreshes every `LPB_DISCOVERY_INTERVAL_S` (5 s in `deploy/compose.yaml`; builder-core's default is 15 s) and is stale after three misses. `livepeer-discovery` refreshes every 5 s too. Advertised capacity is the only way the engine learns a persistent runner is free again: the orchestrator frees a voice slot within a second of a hang-up, and the next call is refused `busy` until both refreshes have seen it, so these two intervals bound that wait (about 10 s).
- **Discovery is livepeer/node's contract (builder-core D63, from `v0.2.0`).** `LPB_DISCOVERY_URL` is
  required to start the engine (`EngineSettings.require_discovery_url`). Without it
  `engine_settings_from_env` (`runtime/engine.py`) returns None and the app runs with chat off, as it does
  without a signer. The stack points it at livepeer/node's
  `livepeer-discovery` (`deploy/config/discovery.toml`). The reader skips a runner with no `observed_at`
  (an orchestrator on node `v1.0.2`), and so does `livepeer-discovery`. `orchestrator_url` is the
  entry's `address` only when it has the runner URL's origin, else None, and the engine pays only the
  runner URL's origin; so `FilteredDiscovery` approves a runner by the host of `Runner.url`.
- **Stored text (builder-core #103, from `v0.2.0`).** `JobRequest.app`, `operation_ref`, `capability`
  and `model` are at most 200 characters with no NUL, refused when the request is built. Ours are the
  configured app names and UUIDs.

## Extension points we use

- **Decorate** `parts.discovery_source` (`FilteredDiscovery`, `adapters/discovery.py`): the engine's configured
  source (`HttpDiscoverySource` on `LPB_DISCOVERY_URL`, the only source since D63), filtered to our apps
  on D8 hosts by the runner URL's host; it reads each `Runner.metadata` for the context window (D14).
- `SelectionPolicy`: the default `MostCapacityFirst` for now.
- Everything else: defaults.
- **Tests** use `livepeer_builder.testing.FakeEngine` (the journey, scripted with `Reply`, `Fails`, `Raises`),
  which builder-core keeps in step with the real engine by a contract test. We import only builder-core's
  public API (`tests/structure/test_engine_api.py`).
