# Plan 10 — ChatLPT as an enterprise worker

## Goal

ChatLPT runs jobs with its own embedded engine and pays through a payment clearinghouse that someone else
operates (`LPB_ROLE=work`, builder-core D84 and D87), as one tenant of it. Two tenants run side by side
without seeing each other.

## Scope

- ChatLPT runs locally; the clearinghouse is the Railway `builder-engine` preview.
- Configuration where possible. No change to how chat, images or voice call the engine.
- Out of scope: hosting ChatLPT, and adopting allocations another engine made (builder-core #242).

## Steps

1. Find out what the preview runs and whether a `c180610` worker can use it. Done.
2. Start-up check: `CHATLPT_TENANT_ID` and `LPB_CLEARINGHOUSE_TENANT_ID` are the same tenant. Done.
3. Two tenants at the clearinghouse, `chatlpt-a` and `chatlpt-b`, each with a $0.50 grant and its own key. Done.
4. `lpb payments check` with each key (free). Done.
5. A live run for each tenant: one chat, one image, one short voice call. Paid, about $0.04 to $0.08 in all.
   Chat uses `anlivepeer/chat/gemma4-26b` ($0.00012 a request): the preview's runner list has no
   `qwen3.8-27b`, and `qwen4-35b-a3b` is priced per token (D33).
6. Evidence, a section in [payment-stack](../../references/payment-stack.md) and a decision entry.

## Acceptance

- `lpb payments check` passes for each tenant, and its usage matches the jobs ChatLPT ran.
- Tenant B's key reads nothing of tenant A's.
- A restart reads each user's allocation again and moves no money.
- ChatLPT refuses to start when its tenant is not the worker's.

## Progress

2026-12-14 — **Step 1 done: the preview can serve a `c180610` worker, from its code.** Nothing was changed
there. It runs builder-core `releases/m4` at `884004ad` (1 December): of 21 candidate commits, only that one
builds a wheel of the size in Railway's build log. Every path the worker calls is there, the answers have
the same fields, and the worker also reads the older error body. The preview's signer is from 17 November
(livepeer/node `f45d83f`), from before node allowed 60 s for a pause in Arbitrum's L1 height, so a voice
renewal may be refused during one. No worker with a key has used the preview yet.

2026-12-14 — **Step 2 done.** `Application.from_settings` raises before it opens anything when the two
tenants differ.

2026-12-14 — **Steps 3 and 4 done: the preview serves a `c180610` worker.** Both tenants were onboarded on the
clearinghouse's private listener, inside its container. `lpb payments check` passes for each: its grant, its
usage, the signer's address and the runner list. Each key lists only its own tenant's grant and keys, the
other tenant's key is 404, and the admin routes are not on the public address. B's key under A's tenant id
fails the check, which says the key belongs to another tenant. No user is allotted yet, so isolation of
allocations and usage is for the live run to show. The preview follows no escrow account, so the wallet
report cannot say whether the signer's deposit covers a payment; `signer.ready` is true. The settings and
keys are in `.local/plan-10/` (git-ignored).

## Decision log

2026-12-14 — An allotment refused as `AlreadyAllotted` stays "pays as it is" in the worker role too. The
engine raises it only for an actor in its own store, whose key it holds. An allocation made elsewhere comes
back from the clearinghouse as a 409 `ProviderError`, which was already `ChatUnavailable`; a test now pins
that.
