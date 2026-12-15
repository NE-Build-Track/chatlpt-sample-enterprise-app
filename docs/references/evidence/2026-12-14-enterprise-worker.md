# 2026-12-14: two tenants as enterprise workers on a remote clearinghouse (plan 10)

Observed on 2026-12-14 (UTC 2026-12-15 02:29 to 02:39). Two ChatLPT processes ran locally with
`LPB_ROLE=work`, each as its own tenant of the Railway `builder-engine` preview clearinghouse, which
neither of them operates. Payment references are shortened. The whole run cost **$0.0799**.

## Pins

| What | Value |
| --- | --- |
| ChatLPT | `tasks/plan-10-enterprise-worker` at `7f21300` for the first two voice calls, `241c57a` after the restart |
| builder-core in ChatLPT | `c180610` (`v0.3.0rc3`) |
| Clearinghouse | builder-core `884004ad` (1 December), `clearinghouse-preview.up.railway.app` |
| Signer | livepeer/node `f45d83f` (17 November), `signer-preview.up.railway.app` |
| Its wallet on Arbitrum One | deposit 0.01281 ETH, reserve 0.0496 ETH, no withdrawal pending |
| Tenants | `chatlpt-a` and `chatlpt-b`, a $0.50 grant each; one user each, allotted $0.25 |

## What ran

| | Tenant A | Tenant B |
| --- | --- | --- |
| Spoken question, spoken answer | `39a7a242`, 12 s, first audio 2.96 s | `dd8bb5a0`, 12 s, first audio 3.06 s |
| Picture asked for by voice | `072862ae`, 512×512 drawn | `d0334b71`, 512×512 drawn |
| Chat reply | **none** (below) | not tried |
| Paid image requests | 2: one refused with 400, one drawn | 2: one refused with 400, one drawn |
| Spend at the clearinghouse | $0.03994025913410853 | $0.03994025913410853 |

Signing took 1.5 to 1.7 s on every paid call. Each picture cost $0.04 because the runner refused the first
paid request and drew the second (T13), both times.

Tenant B's picture call was refused `busy` twice, unpaid, within a minute of tenant A's call ending. The engine
refused both itself ("every runner for 'live/voice-agent' is busy"), from its copy of the runner list and
without calling the runner, which takes one call at a time. The third try, 65 s after the second, was answered.

## Checks

- **Usage matches the jobs.** For each tenant the delivered ($0.019970133727509525) and failed
  ($0.019970125406599005) network cost in ChatLPT adds up to exactly what the clearinghouse charged.
- **Isolation.** Each key lists one actor, its own user, and four payment sessions; the two tenants' sets
  share nothing. Before the run, each key was refused (404) the other's key record.
- **Restart.** Both processes were stopped and started again. Grants, actors and usage were identical
  before and after, and the next paid call repeated the allotment under its reference without moving money:
  each grant still had $0.25 unallocated.

## Chat did not run on 14 December

It ran on 15 December, on another model ([below](#chat-ran-on-15-december)).

The preview's runner list offers two text models.

- `blueclaw/chat/qwen4-35b-a3b` on `hky` is priced per token. The pinned SDK cannot pay that
  (`unsupported runner price unit 'tokens'; expected fixed, seconds`), and ChatLPT now never offers such a
  runner to the engine (D33). Over the live list, read by the engine's own reader, the filter dropped that
  runner and no other.
- `anlivepeer/chat/gemma4-26b` on `ai.nullworks.xyz` costs $0.00012 a request. That host is not an approved
  orchestrator; it was allowed for this run only. It refuses this wallet before any payment:
  `quote cannot be paid within ticket EV and funding limits`, three times over five minutes. `ai1` took
  payments from the same wallet throughout (its node version was not checked). Run with this price and
  stock limits, livepeer/node v1.0.13's sizing function gives a quote until the collateral available to the
  provider is down to 0.000012 ETH, far below this wallet's reserve. So the cause is either that provider's
  own limits or what it counts as already owed by this wallet. Neither can be read from outside.

  Its runner also publishes its context window as `limits.context_tokens`, not `max_context`, so ChatLPT
  would need `CHATLPT_CONTEXT_WINDOW_OVERRIDE=28672`.

## Chat ran on 15 December

`ai1` began to offer `chat`, Qwen2.5-7B at a fixed $0.00012 per reply
([orchestrators](../orchestrators.md)). At 06:38 UTC each tenant sent one message, "In one short sentence, what
is the capital of France?", from ChatLPT at `ddf6770` with `CHATLPT_CHAT_APP=chat` and the image tool off. The
clearinghouse and signer pins were not read again.

| | Tenant A | Tenant B |
| --- | --- | --- |
| Reply | "The capital of France is Paris." | the same |
| Job | `a6acfd40`, one paid call | `8400c955`, one paid call |
| Whole reply | 2.82 s, of which signing 1.67 s | 2.71 s, of which signing 1.50 s |
| Tokens | 54 in, 8 out | 54 in, 8 out |
| Network cost | $0.000119915193289519 | $0.000119915193289519 |
| Spend at the clearinghouse, whole grant | $0.040060174327398049 | $0.040060174327398049 |

- **Cost:** $0.00024 for both. The price is fixed: 62 tokens cost the same as a long reply would.
- **Usage matches the jobs.** Each tenant's delivered and failed network cost in ChatLPT still adds up to exactly
  what the clearinghouse charged. Each key saw one new row, its own.
- **No new allotment.** Each grant still had $0.25 unallocated, after another restart.
- **Retail was below cost.** ChatLPT charged $0.000051 for this reply, at Qwen3.8-27B's list price per million
  tokens, which is not this model's. The network cost is $0.00012 however short the reply is.

### A picture asked for in chat

At 06:51 UTC tenant A's user sent "Draw a watercolor lighthouse at sunset.", from ChatLPT at `7339c3a` on its
default apps (D36, D37). The test launcher allowed two paid picture requests at most; one was made.

| | |
| --- | --- |
| Model's choice | called `generate_image` once, with its own longer prompt, after 3.7 s |
| Picture | 512×512 PNG, 492 KB, drawn on the first request; the runner took 29.6 s. The model had asked for `landscape_16_9` |
| Caption | three sentences that describe the picture, no link or Markdown image |
| Whole turn | 38.1 s |
| Network cost | $0.020175342762957506 for the picture, $0.0001210520565782 for each of the two replies; $0.0204 in all |
| Retail | $0.005 for the picture, $0.0006903 for the two replies |
| Spend at the clearinghouse, whole grant | $0.060477621203511955, equal to ChatLPT's delivered plus failed cost |

The runner did not refuse the first request, as it had in both voice calls (T13). Why is not known.

Not tested here: a long conversation, several users at once.

### After the clearinghouse's upgrade

The preview clearinghouse moved to builder-core `c180610` (`v0.3.0rc3`) on 15 December. At 15:26 UTC tenant A's
user sent the question about France again, from ChatLPT at `aa3ce08` with `CHATLPT_CHAT_APP=chat` and the image
tool off. The signer was not changed.

| | |
| --- | --- |
| Reply | "The capital of France is Paris." |
| Job | `881129b1`, one paid call, one usage row |
| Whole reply | 2.9 s, of which signing 1.63 s |
| Tokens | 54 in, 8 out |
| Network cost | $0.00011868979248954 |
| Retail | $0.0003 |
| Spend at the clearinghouse, whole grant | $0.060596310996001495, equal to ChatLPT's delivered plus failed cost |

- **No new allotment.** The restart replayed the user's allotment: the grant still had $0.25 unallocated.
- **Tenant B was not touched.** Its spend is still $0.040060174327398049.
- **Not covered:** a picture or a call since the upgrade, tenant B's own chat, and the preview's separate `engine`
  service. ChatLPT brings its own engine, so this job did not pass through that one.
