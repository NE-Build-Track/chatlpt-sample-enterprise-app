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
5. A live run for each tenant: one chat, one image, one short voice call. Done: voice and images on 14 December
   ($0.0799), chat on 15 December ($0.00024).
6. Evidence, a section in [payment-stack](../../references/payment-stack.md) and a decision entry. Done.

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

2026-12-14 — **Step 5 done for voice and images, step 6 done.** Each tenant had a spoken answer and a
picture, usage matches the jobs to the last digit, neither key sees the other's actor or usage, and a
restart moved no money ([evidence](../../references/evidence/2026-12-14-enterprise-worker.md)). Chat has not
run on either tenant: `qwen4-35b-a3b` is priced per token and now excluded (D33), and the one other text
model, `anlivepeer/chat/gemma4-26b`, refuses the preview's wallet before payment. A text model on an
approved host, priced per request or per second, would close it.

2026-12-14 — **A chat model is prepared, not deployed:** Qwen2.5-7B on `ai1` as its own app, `chat`, with a
fixed price per reply. The setup comes from the inference gateway's runner bundle and is in
`.local/plan-10/qwen25-runner/` (git-ignored). It ran on a local RTX 3090 Ti behind an off-chain node v1.0.13,
with no engine and no payment; v1.0.6 also listed it and passed one chat. Off-chain nodes list no price, so the
price is untested. Through v1.0.13 ChatLPT's own pipeline answered at every thinking level, offered the image tool
(used in 24 of 24 requests for a picture, left alone in 24 of 24 others) and captioned the result. The run
found three things ChatLPT had to learn: the standard's context limit, a model that does not think (D35), and
an error reported inside a stream. Deploying it is for the operators of `ai1`. Still to settle: the wholesale
price, the retail table (no vendor lists this model any more, so there is no sourced price, D4), and a paid
run, which needs its own go-ahead.

2026-12-14 — **One copy of that model, not two.** `ai1` already runs Qwen2.5-7B beside the voice agent
(`voice-llm`), so that server becomes the `chat` app and the voice agent goes back to calling it on the host,
instead of Qwen4. This replaces the separate setup in `.local/plan-10/qwen25-runner/`. The change is in
`eliteprox/comfystream`, branch `feat/voice-llm-chat-app` (`ebdfad31`), not deployed yet. Tested the same way, with
no payment: ChatLPT used the image tool in 22 of 24 requests for a picture and left it alone in 23 of 24 others.
The voice agent's model client got its first word in 25 ms with four chats running, against 17 ms idle.

2026-12-15 — **The chat model is live on `ai1`**, deployed from `eliteprox/comfystream` `4ee87dec` with its
[record of changes](https://github.com/eliteprox/comfystream/blob/feat/voice-llm-chat-app/docs/handoffs/voice-llm-chat-app.md):
app `chat`, a fixed $0.00012 per reply, at most four at once. The voice agent uses the same server in place of
Qwen4, and the owner's spoken call worked. A free quote and a start of ChatLPT both passed
([orchestrators](../../references/orchestrators.md)). Then one paid reply
for each tenant worked, for $0.00024 in all ([evidence](../../references/evidence/2026-12-14-enterprise-worker.md#chat-ran-on-15-december)),
which finishes step 5.

2026-12-15 — **The preview now runs builder-core `v0.3.0rc3` (`c180610`), the commit ChatLPT pins.** The
clearinghouse (from `884004ad`) and the preview's own `engine` (from a 25 November build) were deployed with the
deployments repo's Deploy workflow. Both databases went from revision 0016 to 0022, each after a Railway backup
named "before v0.3.0rc3". The engine was stopped first: Railway migrates while the old version still serves, and
0017 must not run beside an engine that syncs costs. It was away for two minutes; the clearinghouse was not.
The migration set no row aside. Both tenants' grants, allocations and usage read the same to the last digit,
`lpb payments check` passes for each and for the engine, and each key reads its own user's allocation (200) and
not the other tenant's (404). One paid chat for tenant A has worked since
([evidence](../../references/evidence/2026-12-14-enterprise-worker.md#after-the-clearinghouses-upgrade)). The
signer is unchanged, so the voice renewal risk of step 1 stands.

2026-12-15 — **The production clearinghouse now runs `v0.3.0rc3` too.** It went from a 25 November build to
`c180610` (Deploy run 49498049764, Railway deployment `6d585837`, replacing `91e3b9c1`), after the backup "before v0.3.0rc3 (production clearinghouse, revision
0016)", `2cb2f79c`. Its database went from 0016 to 0022 with the same rows; it held no usage or cost rows to
set aside. It answered all 75 checks made during the rollout, and `lpb payments check` reads the same as before.
Its one regular caller stopped on 4 December, so these checks, not live traffic, are the evidence.

2026-12-15 — **The production `engine` followed, on the owner's go-ahead.** It is not a worker but a `both` engine
on Batteries. It went from a 24 November build to `c180610` (Deploy run 49565931056, Railway deployment
`782a7b71`, replacing `f23d95c7`), after the backup "before builder-core v0.3.0rc3", `d5ea8b89`. `v0.3.0rc3` refuses
its old settings, so two were added first: `LPB_JWT_TENANT_ID` (`default`, the old default) and
`LPB_BATTERIES_GRANTS_TOKEN`, a Railway reference to the existing `LPB_BATTERIES_OPERATOR_TOKEN`. The old engine
was idle and was stopped first; the address was away for two minutes and a quarter. The database went from 0013
to 0022 with every row kept (3,887 usage rows, 416 jobs, 25 access keys, 12 actors) and the same fees to the last
digit. The access keys differ only in the name of one kind, `admin`, now `clearinghouse_admin`. `lpb payments check`
passes for the signer, Batteries and its grants. No signed-in call and no paid job has been tried; its newest job is
from 3 November. Its `/v1/admin/*` routes are gone (now `/v1/clearinghouse/*`), and `application_id` reads
`tenant_id`. To roll back, restore that backup and roll Railway back to `f23d95c7`, which it still offers; the old build
cannot run on the new database. ChatLPT uses neither production service.

2026-12-15 — **Review fixes.** An `.env` that named the fal picture app and no price file would have charged
the new default's price once compose stopped forcing the file. The picture app, its format and its price file
are now checked against each other at the start. The page names no model while no runner offers the app. The
docs now say that the start-up tenant check compares two settings and not the token, and that a worker runs
outside `deploy/compose.yaml`, which has not been tried with one.

## Decision log

2026-12-14 — An allotment refused as `AlreadyAllotted` stays "pays as it is" in the worker role too. The
engine raises it only for an actor in its own store, whose key it holds. An allocation made elsewhere comes
back from the clearinghouse as a 409 `ProviderError`, which was already `ChatUnavailable`; a test now pins
that.

2026-12-15 — **Users stay charged per token** (the owner's decision). The rule against per-token billing is about
what ChatLPT pays the network (D33), not what it charges its users (D4). The two are separate: a reply on `chat`
costs a fixed $0.00012, and the user pays by tokens at Qwen3.8-27B's list price. Only a very short reply is
charged less than it cost: with the 54 prompt tokens of the paid test, one under 31 output tokens.

2026-12-15 — **`chat` is the default chat app** (D36, the owner's decision). Pricing is unchanged.

2026-12-15 — **`text-to-image` is the default picture app** (D37, the owner's decision). Its retail price is unchanged
and below its cost: $0.005 against $0.02, or $0.04 when the runner refuses the first request (T13). One picture asked for in a paid chat
worked on the default apps, for $0.0204 in all
([evidence](../../references/evidence/2026-12-14-enterprise-worker.md#a-picture-asked-for-in-chat)).

2026-12-15 — **A customer always pays more than the network asks** (D38, the owner's instruction). A picture is $0.05, a
text reply at least $0.0003, and a runner priced too close to either is not used. This replaces the last sentence of
the per-token entry above and the picture price of the one before.

2026-12-15 — **D38 superseded the same day** (#20). Retail is pure tokens × model price with no minimum; pictures
are fal's list price; the discovery filter no longer drops runners over price. Keeping retail above wholesale is
the operator's job, not enforced by the app. This entry's picture price ($0.05) and minimum ($0.0003) are gone, and
the filter's price-coverage check with them.
