# Approved orchestrators (D8)

Approval is by host. A runner priced per token is never used, on any host (D33).

| Orchestrator | Chat app observed | Certificate (system trust store, 26 October) |
| --- | --- | --- |
| `https://orch-us-central.xodeapp.xyz:18935` | yes (2026-10-14; before the SDK enforced TLS) | self-signed: left out by discovery |
| `https://us-central-metrics.speedybird.xyz:28935` | yes (2026-10-14, 2026-10-19; before the SDK enforced TLS) | self-signed: left out by discovery |
| `https://orch-eu-central.open-pool.com:443` | **yes, since 2026-12-15: `blueclaw/chat/qwen3.8-27b` (262144 tokens of context) at $0.0000138889 per second** (D40) | trusted on 2026-12-15 (self-signed before) |
| `https://hky.eliteencoder.net:8936` | **yes: carried chat from the SDK pin `76a1a1c`, which enforced TLS (22 October)**; on 2026-12-15 it offered only `blueclaw/chat/qwen4-35b-a3b`, priced per token, which is never used (D33) | trusted |
| `https://ai1.eliteencoder.net:8936` | **yes, on 2026-12-15: `chat` (Qwen2.5-7B, 16384 tokens of context) at a fixed $0.00012 per reply**, whose server was stopped by accident the same day (D40). Added 2026-10-19 for model-driven images; it no longer offered `text-to-image` on 2026-12-19. The host of `live/voice-agent` in the voice evidence (8 and 14 December) | trusted |
| `https://ai3.eliteencoder.net:8936` | no. Added 2026-12-19 for `text-to-image`, which only it offered that day | trusted (Let's Encrypt, 2026-12-19) |

livepeer/node's `livepeer-discovery` collects them (`Nodes` in `deploy/config/discovery.toml`,
builder-core D63) and the app's discovery wrapper refuses any runner whose URL's host is not on
`CHATLPT_APPROVED_ORCHESTRATORS`. The signer only signs. The engine calls runners over verified TLS, so
orchestrators whose certificate the system trust store rejects cannot be used, and `livepeer-discovery`
leaves them out; nothing is pinned (T3 closed). It also leaves out a runner with no `observed_at`, and
so does the engine's reader.

**2026-11-13**, `livepeer-discovery --dump` built from node `f45d83f` over this list: only `ai1` answered
(20 runners, no `comfystream/fal-flux-schnell`). `hky` serves `blueclaw/chat/qwen3.8-27b` without
`observed_at`, so its runner is skipped; `speedybird` and `open-pool` failed TLS; `orch-us-central`
timed out. No approved host then offered the chat app to builder-core `v0.2.0`.

**2026-11-18**, the same dump from node `eee09c4` (v1.0.7): again only `ai1` answered, with 20 runners.
It offers `text-to-image` (FLUX.2 [klein] 4B, OpenAI's image request), which the app can use with
`CHATLPT_IMAGE_API=openai` (D30), and no chat app. The chat model was on the network as app `chat` on
`https://livepeer-ai.xodeapp.xyz:38935`, which is not on the approved list; a paid reply through it
worked in a test run with that host added and `CHATLPT_CHAT_APP=chat` set for the run only.

The same day an image drawn through `text-to-image` on `ai1` worked end to end (512×512 PNG, 17.8 s for
the whole reply, $0.02 wholesale). Its runner answers 400 `Unsupported or invalid input` to a request
that names `response_format`, though the profile lists `b64_json` as an allowed value, and the refused
request is still charged. The app therefore leaves that field out.

It also refused `size: 1024x768` (the console's funded journey, 14:27 UTC), a size it drew on
9 November and that the profile allows. `512x512` worked three times. The app therefore sends
`512x512` for every preset of the image tool; the picture is square whatever shape the model asked
for, and retail is charged for what was drawn. What else the runner accepts is not known: each try,
refused or not, costs $0.02.

**2026-12-15**, `ai1` began to offer a text model: app `chat`, `qwen2.5-7b-instruct`, the server its voice
agent also uses. `CHATLPT_CHAT_APP=chat` selects it. Before any payment, the preview clearinghouse's list
carried it, ChatLPT's filter kept it, and `ai1` quoted the preview's wallet instead of refusing it, as
`ai.nullworks.xyz` had. ChatLPT started with it: chat and images available, the thinking menu hidden (D35).
`hky` now offers only `blueclaw/chat/qwen4-35b-a3b`, priced per token (D33).
The same day `chat` and `text-to-image` became the app's defaults (D36, D37). Later that day the owner reported
that the Qwen2.5-7B server had been stopped by accident, while the clearinghouse's list still offered `chat`; the
default went back to `blueclaw/chat/qwen3.8-27b`, now on `open-pool` (D40).
One paid reply for each of two tenants followed ([evidence](evidence/2026-12-14-enterprise-worker.md#chat-ran-on-15-december)).

**2026-12-16**, a paid chat reply ran on `open-pool` ($0.000139). `ai1` refused two `text-to-image` requests from a payer
with a deposit of 0.2188 ETH and a reserve of 0.12 ETH, before payment: 400 `quote cannot be paid within ticket EV and
funding limits`, which livepeer/node has answered since v1.0.11. Whether its ticket limits or the reserve it could still count on
was the reason is only in its own configuration.
At 23:07 UTC it quoted the same payer again. Of three pictures then asked for, the first was refused with 400 `Unsupported or
invalid input` and drawn at the second ask (T13), in 33 seconds. The other two, at 23:13 and 23:15, ended after 10 to 13 seconds with
502 `Model execution failed`: paid for, not asked again, not charged to the user, and shown as uncertain.

**2026-12-19**, `ai1` no longer offered `text-to-image`. The only runner of it was on `ai3.eliteencoder.net:8936`
(`eliteprd3-4090a-flux-image`, an RTX 4090, the same model), so `ai3` is approved for pictures (D8). Its certificate
verifies with the system trust store. Through builder-core's paid dev stack, three requests in the app's shape (the
model named, `512x512`) were each paid, and answered 502 `Model execution failed` after 14.7 to 14.8 seconds: no
picture was drawn. Two earlier requests that left out `model` were answered 400 `Unsupported or invalid input` at
once; whether for the missing model or as a refused first request (T13) is not known.

Later on **2026-12-19** a new build of `ai3`'s runner was deployed, and it drew at the first ask: builder-core's
matrix at 20:46 UTC, and the eight first requests T13 records. On **2026-12-20** it drew both of ChatLPT's pictures
at their first ask, in about 1.5 seconds ([the rerun](evidence/2026-12-20-live-rerun.md)).
