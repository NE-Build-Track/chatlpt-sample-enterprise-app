# 2026-12-08: voice calls through builder-core's embedded sessions (plan 09, D32)

Observed on 2026-12-08 (UTC 2026-12-09 01:39 to 02:36) on a local run: ChatLPT on `:3050` from the plan 09
working tree, builder-core's dev stack (Batteries, the node remote signer, `livepeer-discovery` reading
ChatLPT's `config/discovery.toml`), the demo account `voice-demo@example.com` with its own $0.25
allocation from the dev grant (D31). Payment references are shortened here.

## Pins

| What | Value |
| --- | --- |
| builder-core | `releases/m4` at `012a5e6495d2df721f0898a4c4a2c22349b2ce35`; installed as `livepeer-builder 0.3.0rc2.dev917+g012a5e64` (its `direct_url.json` names the same commit) |
| The deploy image | `docker build -f deploy/Dockerfile` resolves the same `livepeer-builder 0.3.0rc2.dev917+g012a5e64`, `direct_url.json` commit `012a5e6495d2df721f0898a4c4a2c22349b2ce35`; `websockets` 17.4 |
| livepeer-gateway (the engine's) | `7dc2a072` |
| Signer and discovery | livepeer/node `eee09c4` (v1.0.7) |
| The offering | `live/voice-agent` on `ai1.eliteencoder.net:8936`: persistent, capacity 1, 193594 wei/s; STT large-v3-turbo, LLM `Qwen/Qwen2.5-7B-Instruct-AWQ`, TTS kokoro-v1.0; voice `af_heart` from its inventory |

## Step 1: the engine's session, no ChatLPT routes

`sessions.open` → `forward(POST /session)` → `connect(GET /realtime)` with the subprotocol secret, then
`close`, for the demo user's actor (scratch script, the same engine construction as the app).

- Session `4a6e5a6c-…`: open 0.579 s, mint to socket 0.105 s, subprotocol `realtime`, keepalive
  `/healthz`, relay `verbatim`.
- A text turn made the runner say "What is the capital of France?" (first audio 3.97 s); that audio,
  sent back as the microphone, was heard as "What is the capital of France?" and answered "The capital
  of France is Paris."
- Held silent 45 s, closed: ending `closed`. Job mode `session`, succeeded, paid from the user's
  allocation `AaJYcq…`; payment session `AaJYdT…` matched; network cost $3.87e-9 over 2 usage rows.

## Through ChatLPT: start, the same-origin socket, the relay

A Python client acting as the browser (session cookie, `Origin: http://127.0.0.1:3050`), microphone
audio from WAVs the runner's own TTS spoke, 100 ms frames in real time (live run 3, call
`7baf2be9-…`, session and job `b4e7b0f5-e212-4474-8121-d53158691c9e`):

| Check | Result |
| --- | --- |
| A repeated start | the same call id |
| An upgrade with `Origin: https://evil.example` | refused 403 before accept; nothing opened |
| Start to live (open, mint, upgrade) | 0.463 s |
| Turn 1 "What is the capital of France?" | first audio 0.98 s after the end of speech (VAD included); "The capital of France is Paris." |
| Turn 2 "Please draw a picture of a red fox sitting in the snow." | `generate_image` ran once (`text-to-image`, PNG 512x512, 315 KB, job `efa9c704-…`); image on the socket 25.7 s after speech; spoken caption "I drew a red fox sitting in the snow during sunset with soft lighting." |
| Turn 3 "Tell me a long story …", truncated at 1500 ms | `conversation.item.truncated`, then `conversation.item.retrieved`; the bubble keeps "Once upon a time, there was" (27 characters), marked interrupted, 0.10 s after the truncate |
| Hang up (`POST /end`) | `chatlpt.ended` 0.22 s later, ending `hangup`, close 1000; live 86.1 s; retail $0.086 at $0.06/min |
| Bubbles | 7 messages, all marked with the call; a reload returns the same ids |
| A second call whose socket is aborted (no close frame) | first try `busy` (capacity 1, 10 s after the release); next try live, then ending `disconnected` after 3 s; retail $0.003 |

The engine's record, read after ChatLPT stopped (a second engine on the same database while a call is
live would end it `interrupted`):

| | call `7baf2be9-…` | call `050700a0-…` (aborted) |
| --- | --- | --- |
| Session = job id | `b4e7b0f5-e212-4474-8121-d53158691c9e` | `54304cec-bd3d-4680-99eb-df5fb968b935` |
| Tenant, actor | the dev grant, the user's id | same |
| Job | mode `session`, `succeeded`, operation ref `chatlpt-voice-7baf2be9-…` | mode `session`, `succeeded` |
| Session | `max_duration_s` 180 (150 + 30), `idle_timeout_s` 30, keepalive `/healthz`, relay `verbatim`; ending `closed`, open 02:09:18.08 to 02:10:44.39 | same caps; ending `closed`, 3.4 s |
| Attempts | 1, succeeded, payment sent, allocation `AaJYcq…` | same |
| Payment session | manifest `session_orq3…`, payment session `AaJYj_…`, `matched`, `paid` | `session_ff3j…`, `AaJYkZ…`, `matched`, `paid` |
| Batteries usage rows | 2, applied (02:09:18, 02:09:21), $3.89e-9 | 2, applied (02:11:05, 02:11:08), $3.89e-9 |
| Another actor reads the session, the job | `NotFound`, `NotFound` | same |
| The same `operation_ref` and request again | the same session, `closed`, nothing reserved | same |
| Network cost (`costs.for_job`) | observed, delivered, $3.89e-9 | same |

The two image jobs of these runs are Batteries rows of $0.01998 each, `fixed` pipeline, from the same
allocation. The user's allowance after the runs: $0.25 granted, $0.0799 spent, $0.1701 available.

The engine records `closed` where ChatLPT records `hangup` or `disconnected`: ChatLPT closed the session
itself (T12).

## In a browser

`web/e2e/voice-smoke.mjs`, headless Chromium with `--use-file-for-fake-audio-capture` playing a looped
WAV (the question, silence, the story request, silence): **Start voice chat** on a new chat, two spoken
turns, then the loop speaks over the long answer.

- Live 0.87 s after the click; states listening and speaking; 248 audio frames sent; 40.8 s of reply
  audio received. These first two runs launched Chromium with `--autoplay-policy=no-user-gesture-required`.
- A third run without that override, as a real user's browser starts audio (from the **Start voice chat**
  click): live 0.88 s, 35.8 s of reply audio received, and the barge-in's truncate carried
  `audio_end_ms` 7269. That figure is the player's own clock, so the page played 7.3 s of the answer
  before the user spoke over it (to the headless audio output; no one listened).
- Barge-in: the page sent one `conversation.item.truncate`; the answer's bubble keeps what was heard
  and says "interrupted: this is what you heard".
- Hang up: ending `hangup`. After a reload each of the 4 messages is shown exactly once. No console
  errors.

![The conversation after the call](2026-12-08-voice-call.png)

The picture drawn from the spoken request:

![A red fox in the snow](2026-12-08-voice-fox.png)

## What went wrong, and what it shows

- **A renewal was refused once.** Live run 1 ended `funding_stopped` after 78 s: the signer logged
  "signer payer chain observation failed" at its precheck and answered `payer funds unavailable`; the
  engine stopped the session and ChatLPT passed the ending through. Runs 2 and 3 stayed funded past
  that point (128 s and 86 s).
- **What a renewal shows.** Every session has two Batteries rows: the open's payment and one exactly
  3.0 s later, both `applied`. The gateway's payment loop sends its first renewal one interval after the
  open (`PAYMENT_INTERVAL_S` = 3 s), so the second row is a paid renewal. Later ticks leave no row. The
  signer may skip a cycle (HTTP 482) while the session's credit covers it, and the gateway logs a skip
  only at debug level, so this run does not show whether later ticks were skipped or issued nothing.
  What it shows: one paid renewal per session, and sessions that stayed funded to 128 s and 86 s.
- **The image runner refused a short prompt.** "a red fox sitting in the snow" got HTTP 400 "Unsupported
  or invalid input" twice; "a red fox sitting in the snow during winter" was drawn. The voice prompt now
  asks for a detailed prompt (T13).
- **Capacity 1.** A call 10 s after another's release was refused `busy`; nothing was paid for it.

## Stopping and killing the server mid-call

`voice_signal.py` (scratch): a silent call goes live, then the server process gets a signal.

| | SIGTERM (a clean stop) | SIGKILL, then a restart |
| --- | --- | --- |
| Call, session | `c074b1e2`, `68815a47` | `7247e089`, `90c22114` |
| The browser's socket | closed `1012` by uvicorn before the app's shutdown; no `chatlpt.ended` frame | dropped, no close frame |
| ChatLPT's row | `engine_stopped` (the relay reads the server's `1012` as its own stop), 8 s, written before the process exited | `live` until the restart, then `abandoned`: 10 s billed (live to the restart), $0.01 |
| The engine's record | session `closed`, ending `closed`, job `succeeded` (ChatLPT closed it during the stop) | the engine recovered it at its start ("recovered interrupted sessions": 1): ending `interrupted`, job `uncertain`, its attempt `in_flight` with payment sent |
| Afterwards | | the same user's next call `0fe786f5` (session `025085c1`) went live 0.43 s after start, not `busy`; hung up, `hangup`, engine `closed` |

ChatLPT's close of the killed call's session met a session the engine had already ended and returned
quietly. Another actor's readback of all three sessions is `NotFound`, `NotFound`, and a repeat of each
`operation_ref` with the same request returned the same session. The first SIGTERM run, before the
`1012` mapping, ended its call `disconnected`: that is what the mapping fixes.

## Not checked here

- A typed image prompt: paid text chat has no usable runner on 2026-12-08 (the only chat offering is
  priced in tokens, which the m4 signer refuses).
- A human listening check of the voice, its intelligibility and a clean interruption.
