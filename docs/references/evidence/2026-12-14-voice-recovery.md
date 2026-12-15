# 2026-12-14: voice calls, a clean stop and a crash, on builder-core v0.3.0rc3 (plan 09)

Observed on 2026-12-14 (UTC 2026-12-15 01:18 to 01:21) on a local run, the same setup as
[8 December](2026-12-08-voice-calls.md) apart from the pins below. ChatLPT ran on `:3050` from #12's head,
against builder-core's dev stack (Batteries, the node remote signer, `livepeer-discovery`). The caller was
a new account, `voice-check@example.com`, with its own $0.25 allocation from the dev grant (D31).
Each call was a silent Python client acting as the browser: the session cookie, ChatLPT's `Origin`, and
no microphone audio. Payment references are shortened here.

## Pins

| What | Value |
| --- | --- |
| ChatLPT | `tasks/plan-09-network-voice` at `5ea0487` |
| builder-core | `livepeer-builder 0.3.0rc3`, `direct_url.json` commit `c180610f8ca7d3bfbe6ff21b97c874b8e767dcfa` (tag `v0.3.0rc3`); `websockets` 17.4 |
| Dev stack | Batteries `3ce0471`; signer and discovery livepeer/node `cafa3ce` (v1.0.11) |
| The offering | `live/voice-agent` on `ai1.eliteencoder.net:8936`: persistent, capacity 1, 200231 wei/s; STT large-v3-turbo, LLM `Qwen4-35B-A3B`, TTS `Qwen3-TTS-12Hz-1.7B-CustomVoice` |
| Voice | `serena` (`CHATLPT_VOICE_NAME`); the runner's inventory is `alloy` and `serena` |

## The default voice no longer exists on the runner

The first call used ChatLPT's default voice, `af_heart`, a Kokoro voice from the runner of 8 December.
The runner now speaks with Qwen3-TTS (its inventory has been `alloy` and `serena` since
[9 December](https://github.com/NE-Build-Track/livepeer-builder-core/blob/releases/m4/docs/references/evidence/2026-12-09-iss-27-live-sessions.md)).
The session opened and was paid, but `POST /session` was refused with 400. ChatLPT closed the session and
ended the call `setup_failed`. ChatLPT logs only the status code, not the runner's reason. Every later
call set `CHATLPT_VOICE_NAME=serena`.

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

## Cost

The network was paid $1.449e-8 for the five sessions: seven Batteries rows, all `applied`. The refused
setup has one row, its open's. As on 8 December, each of the next three calls has its open's row and one
renewal 3 s later. The last call's rows were not yet synced when the server stopped. ChatLPT's retail for the four calls that went live was $0.034, at its
placeholder price of $0.001 per live second.

## Not checked here

- A spoken turn, a barge-in and a spoken picture. The speech files of 8 December are gone. New ones
  were to be spoken by the runner itself, but the dev stack's signer was stopped by a parallel paid run
  (builder-core ISS-32's clearinghouse proof) before they were made.
- A refused open whose recovery is `retry` ("busy") and a setup refused after payment (`setup_failed`)
  are covered by unit tests. The `setup_failed` path ran live above, from the runner's 400.
