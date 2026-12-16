# 2026-12-14: voice calls, a clean stop, a crash and a spoken picture, on builder-core v0.3.0rc3 (plan 09)

Observed on 2026-12-14 (UTC 2026-12-15 01:18 to 01:21) on a local run, the same setup as
[8 December](2026-12-08-voice-calls.md) apart from the pins below. ChatLPT ran on `:3050` from #12's head,
against builder-core's dev stack (Batteries, the node remote signer, `livepeer-discovery`). The caller was
a new account, `voice-check@example.com`, with its own $0.25 allocation from the dev grant (D31).
Each call was a silent Python client acting as the browser: the session cookie, ChatLPT's `Origin`, and
no microphone audio. Payment references are shortened here.

## Pins

| What | Value |
| --- | --- |
| ChatLPT | `tasks/plan-09-network-voice` at `5ea0487` (the recovery calls), `9c5770f` (the browser call) |
| builder-core | `livepeer-builder 0.3.0rc3`, `direct_url.json` commit `c180610f8ca7d3bfbe6ff21b97c874b8e767dcfa` (tag `v0.3.0rc3`); `websockets` 17.4 |
| Dev stack | Batteries `3ce0471`; signer and discovery livepeer/node `cafa3ce` (v1.0.11) |
| The offering | `live/voice-agent` on `ai1.eliteencoder.net:8936`: persistent, capacity 1, 200231 wei/s; STT large-v3-turbo, LLM `Qwen4-35B-A3B`, TTS `Qwen3-TTS-12Hz-1.7B-CustomVoice` |
| Voice | `serena` for the recovery calls (`CHATLPT_VOICE_NAME`), the new default `alloy` for the browser call; the runner's inventory is `alloy` and `serena` |

## The default voice no longer exists on the runner

The first call used ChatLPT's default voice, `af_heart`, a Kokoro voice from the runner of 8 December.
The runner now speaks with Qwen3-TTS (its inventory has been `alloy` and `serena` since
[9 December](https://github.com/NE-Build-Track/livepeer-builder-core/blob/releases/m4/docs/references/evidence/2026-12-09-iss-27-live-sessions.md)).
The session opened and was paid, but `POST /session` was refused with 400. ChatLPT closed the session and
ended the call `setup_failed`. ChatLPT logged only the status code, not the runner's reason. The
recovery calls below set `CHATLPT_VOICE_NAME=serena`.

The runner's source explains the 400. ComfyStream's `feat/voice-agent-runner` at `85d79f6` refuses a
voice outside its list ("voice must be one of …"). Its default is `alloy` (`VOICE_DEFAULT_VOICE`), an
OpenAI voice name it maps onto either speech engine: Kokoro's `af_alloy`, or Qwen3's one speaker,
`serena`. `af_heart` was a Kokoro voice id. ChatLPT's default is now `alloy` (`9c5770f`), and a refused
setup logs the runner's reason beside its status.

## A hang-up, a clean stop, a crash

| | Hang-up | SIGTERM (a clean stop) | SIGKILL, then a restart | The next call |
| --- | --- | --- | --- | --- |
| Call, session | `18edd7fa`, `aea2a7b6` | `ef169a66`, `fe1b93cf` | `40722ffd`, `6ecf490d` | `a331686e`, `4fd66272` |
| Start to live | 0.56 s | 0.46 s | 0.47 s | 0.46 s, after the restart |
| The browser's socket | `1000 hangup` after `POST /end`, with the `chatlpt.ended` frame | closed `1012` by uvicorn, no `chatlpt.ended` frame | dropped, no close frame (`1006`) | `1000 hangup` |
| ChatLPT's row | `hangup`, 5 s, $0.005 retail | `engine_stopped`, 9 s, $0.009, written 0.31 s after the signal and before the app's own shutdown began | `live` until the restart, then `abandoned` at its start: 15 s, $0.015 | `hangup`, 5 s, $0.005 |
| The engine's record | `closed`, ending `closed`, job `succeeded` | `closed`, ending `closed`, job `succeeded` (ChatLPT closed it during the stop) | recovered at the engine's start ("recovered interrupted sessions": 1): ending `interrupted`, job `uncertain`, its attempt `in_flight` | `closed`, ending `closed`, job `succeeded` |

The clean stop's order, from the server's log: uvicorn's "Shutting down" (01:19:58.685), the engine's
session ended (58.851), the call ended `engine_stopped` (58.854), then "Waiting for application
shutdown", the engine stopped, and the process finished (58.891). The process exited 143: uvicorn
re-raises the signal after a graceful shutdown.

The restart after the crash ended the killed call `abandoned` before it served anything. The same user's
next call went live 0.46 s after its start, not `busy`: the runner's one slot was free.

## What the recovery calls cost

The network was paid $1.449e-8 for the five sessions: seven Batteries rows, all `applied`. The refused
setup has one row, its open's. As on 8 December, each of the next three calls has its open's row and one
renewal 3 s later. The last call's rows were not yet synced when the server stopped. ChatLPT's
retail for the four calls that went live was $0.034, at its placeholder price of $0.001 per live second.

## A spoken picture and a barge-in, in the browser

The speech was spoken by the runner itself in one session (`70f34c82`). ChatLPT's `EngineVoice` opened
it for the same user, each phrase was sent as a text turn, and the spoken reply was saved as a WAV. All
three came back word for word. `web/e2e/voice-smoke.mjs` then ran in headless Chromium against them,
with the default voice `alloy` and the microphone a loop of three phrases with pauses: "What is the
capital of France?" (10 s pause), "Please draw a picture of a red fox sitting in the snow during winter."
(25 s), and "Tell me a long story about the history of Paris, with lots of detail." (15 s).

| Check | Result |
| --- | --- |
| Call | `3aacb5c3`, session `5cf42b5d`: live 0.86 s after the click, ended `hangup` after 75 s, $0.075 retail |
| The picture | the runner called `generate_image` once, with its own detailed prompt. The image runner refused the first job with 400 "Unsupported or invalid input" (paid, as on 8 December); ChatLPT asked again, and the second job drew in 33 s. One `chatlpt.image` reached the page |
| The barge-in | the loop's next phrase cut the reply "Paris, same as" at 1909 ms of played audio; stored `interrupted`, and the page shows "interrupted: this is what you heard" |
| After a reload | every stored message shown exactly once; no console errors |

![The call's conversation after the reload: the fox, the story and the repeated question with no reply between them, and the interrupted reply](2026-12-14-voice-picture.png)

**Spoken replies were lost, since fixed below.** The conversation kept five user turns, the picture's tool call and the
interrupted reply, but not the three other spoken replies. The runner streamed their transcripts (1514
deltas), but never sent their `response.audio_transcript.done`, so ChatLPT kept nothing of them. The
new speech engine is slow and speaks a reply in sentence-sized bursts. One spoken turn through the relay
(`f5e89036`) finished its two-sentence answer 10.5 s after the question, and a long story was still
being spoken 30 s after it was asked (`0f2d9ab4`). A reply the user talks over in a gap between bursts,
or that is still being spoken when the call ends, is therefore lost even though part of it was heard.
The page truncated a reply only while audio was playing, and a hang-up truncated nothing. With Kokoro on
8 December, replies finished before the next turn.

## The lost replies, fixed and checked live

Fixed in `c4a0512`. The page now cuts the reply heard last when the user speaks or hangs up, if it is
still playing or the runner had not finished it. It measures what was heard in the reply's own audio,
because the runner refuses a truncate more than 200 ms past the audio it sent, and time since the
reply began would count the silences between bursts too. At hang-up, the relay waits up to 3 s for the
runner's answer to that cut before it ends the call.

One call in headless Chromium, on the new build: `d43a07d7`, session `a12d5243`, 69 s, ended
`hangup`. Its speech was the capital question, the long story, the capital question again in the middle
of the story, the story again, then a hang-up 68 s into the call. No runner or page errors.

| Cut | Heard, of the audio received | Kept |
| --- | --- | --- |
| By the repeated question, while the story played | 9717 ms of 13680 ms | `interrupted`: "Let me take you back, … There was a tribe called the Parisii, and they lived" |
| By the second story request, in a silence between bursts | 2480 ms of 2480 ms | `interrupted`: "Paris is the capital of France." |
| By the hang-up, in a silence between bursts | 3520 ms of 3520 ms | `interrupted`: "Alright, let me tell it properly, from the beginning." The call ended 0.34 s after the hang-up |

Before the fix, the last two would have been lost. The first answer was heard to its end and kept
whole. The network cost was $3.9e-9.

## Cost

| | Network |
| --- | --- |
| The recovery calls above | $1.449e-8 |
| The speech session, the browser call, two probe calls | $1.55e-8 |
| Two image jobs, the refused one and the drawn one | $0.0399 |

Five more voice jobs failed while the dev signer was stopped by a parallel run (builder-core ISS-32's
clearinghouse proof); the signer refused them before payment.

## Not checked here

- A human listening check of the new voice.
- A refused open whose recovery is `retry` ("busy") and a setup refused after payment (`setup_failed`)
  are covered by unit tests. The `setup_failed` path ran live above, from the runner's 400.
