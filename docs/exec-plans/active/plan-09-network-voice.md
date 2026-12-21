# Plan 09 — Conversational voice over the Livepeer network

## Goal

A signed-in ChatLPT user can start a voice conversation from the composer, see the conversation open, speak two or more turns, hear the network agent reply, interrupt it, and hang up. Spoken tool requests can produce an inline image and a spoken acknowledgement in the same conversation. The sample owns authentication, conversation history and spending limits. The voice path reaches the persistent ComfyStream offering through the embedded engine's sessions, with the enterprise's discovery, signer and each user's allocation.

## Scope

Target ChatLPT main at cf62b5e. Today FastAPI serves the React client and embeds builder-core for text and images. The backlog describes editable dictation. Add an explicitly labelled **Start voice chat** action because continuous conversation sends speech automatically. Keep the current text, image and sign-in flows usable when voice is unavailable. Voice uses the network runner's STT, deployed language model and TTS. Select a warm female voice from the actual runner inventory and verify by listening. Record the deployed model from operator metadata when available. The runner ignores a client-supplied model name.

### 0. Upgrade the embedded builder-core pin to upstream releases/m4

ChatLPT currently declares revision `719378fef583a70f2321f0de5dcf8553df978667` in pyproject.toml. The upstream releases/m4 head verified on 2026-12-08 is `012a5e6495d2df721f0898a4c4a2c22349b2ce35`. At implementation time resolve the branch again, review any intervening changes, pin the full upstream commit and regenerate uv.lock. Verify a clean locked install and the built application image resolve that same commit. Update current-version references in the README and deployment documentation.

Land this upgrade as an independently testable first change. Audit the embedded engine construction, discovery decorator, actor API, streaming and image adapters, payment configuration and schema migrations against the pinned revision. Exercise migration on a copy of an existing database, then verify startup, paid text streaming, an image result and attribution in both books. Record a backup and restore procedure before production migration. Evaluate the public embedded m4 session API for reusable discovery, payment and lifecycle operations. Keep the browser on ChatLPT-owned routes and preserve the direct network voice constraint.

### 1. Prove the reservation through builder-core's embedded sessions before building the UI

ChatLPT reaches the voice runner through the embedded engine's persistent-session service at the pinned `releases/m4` head (builder-core ISS-27, D70; `src/livepeer_builder/services/sessions.py`). It adds no gateway SDK and no second path to the network:

- `sessions.open(actor, SessionRequest)` reserves and pays for the `live/voice-agent` runner from the user's own allocation (D31). Its `operation_ref` is derived from the call's id, so a repeated start returns the same session.
- `sessions.forward(actor, id, request)` sends the runner's `POST /session`, which mints the single-use client secret.
- `sessions.connect(actor, id, request)` opens the `GET /realtime` WebSocket, with the secret in the OpenAI browser subprotocol (the proxy drops `Authorization`). The relay is `verbatim`: the engine adds no start or end frame.
- `sessions.close(actor, id)` hangs up: funding stops and the orchestrator is told.

Discovery (ChatLPT's filtered, approved-orchestrator source), the signer's price ceiling, renewal, the keepalive and stopping the runner all come from builder-core; ChatLPT rebuilds none of them. The runner's addresses never leave the engine.

Use a funded dev allocation for a bounded smoke test: open, mint, connect, capture one transcription and one spoken reply, hold through a funding renewal, then close. Record the pinned commit, the session and job ids, the offering, the observed formats, timings, the ending and redacted payment references.

### 2. Give FastAPI ownership of calls and spending

Define a typed voice port in src/chatlpt/protocols, implement it under adapters by wrapping the engine's session calls above (no gateway SDK), and wire it in the runtime composition root. Add ChatLPT-owned start, same-origin WebSocket and end operations scoped to a conversation. Start authenticates the user, verifies conversation ownership, checks quota and allocates one idempotent call ID. Enforce one active call per user initially. Bind the upgrade to the signed-in session, allowed Origin and call owner. Keep upstream URLs, signer material and runner subprotocol credentials server-side. Bound frame size and queues in both directions.

Persist call ownership, state, limits and payment correlation before acknowledging start. ChatLPT owns login, conversation ownership, one active call per user, its own spending limits (a per-call wall-clock cap and each user's daily voice time, including silence) and the browser-facing WebSocket. It passes the session's `max_duration_s` and `idle_timeout_s` to the engine as hard caps behind its own; renewal and the runner's health check are the engine's timers. User-facing endings follow the engine's (`closed`, `idle`, `max_duration`, `released`, `funding_stopped`, `engine_stopped`, `interrupted`), passed through as the engine names them. ChatLPT adds only what the engine cannot know: hangup, a dropped browser socket, its own quota, a refused open (busy, allowance exhausted, no offering), a failed mint or upgrade, a call never connected, and one abandoned by a restart. Explicit hangup, WebSocket loss, startup failure and process shutdown share an idempotent cleanup path that closes the session. Reconcile abandoned calls on restart. The runner may stop its own reservation on disconnect, so a reconnect starts a new bounded call after cleanup and reuses the conversation.

### 3. Stream audio and persist the conversation

Use a React voice controller and AudioWorklet. The engine's relay can wrap the runner's events in a `start` frame first and an `end` frame last; ChatLPT opens its sessions with the `verbatim` relay, so none reach it, and the browser sees only the runner events ChatLPT forwards plus its own `chatlpt.*` events. Request the mic from a user gesture, navigate to the conversation and show connecting, listening, speaking and ended states. Resample to mono 24 kHz PCM16, send input_audio_buffer.append, and rely on server VAD. Play response.audio.delta through a bounded playback queue. On speech_started, immediately flush playback, discard late chunks from the interrupted response and truncate the assistant item at the audio actually heard. Release tracks and audio resources on hangup, navigation or permission failure.

Create the user bubble from the completed input transcript and update the assistant bubble from response.audio_transcript events. Persist final items once using call and item IDs. Mark interrupted answers and preserve the heard portion. Seed the runner with bounded conversation context so switching from typing to speaking works. Use one reply producer per turn. Do not resubmit every transcript as a paid text chat.

### 4. Connect supported tools and account for usage

Advertise only capabilities that current network discovery and ChatLPT permissions support. Start with ChatLPT's existing image action. Validate function-call arguments on the server, authorize the conversation, enforce the image budget and deduplicate by call_id. Invoke the existing in-process image service, attach the result through the usual conversation image renderer, send a function_call_output, then request the spoken continuation. Show an unavailable action clearly when, for example, a user asks to make a video and ChatLPT has no executable video tool.

Extend the existing wholesale and retail books for voice. Reconcile network fees by allocation, manifest and payment session, including renewals. Define and disclose a dated retail per-second rate before enabling paid voice. The realtime completion currently supplies no token usage. Keep image tool charges attributable separately. Log durations, ending reasons, first-audio latency and payment correlation. Exclude raw microphone audio, transcripts and credentials from operational logs.

## Acceptance

- The upstream commit, lockfile and deployed package revision agree. The migration rehearsal and the existing embedded-engine text, image and billing checks pass before enabling voice.

- Fake discovery, signer, runner and ledger tests cover capacity, price caps, duplicate starts, ownership, mid-call funding failure, interruption, retry and cleanup. An outbound traffic assertion checks that a voice call's network traffic is the engine's own session traffic (open, forward, connect, close) and nothing else.
- A browser test with deterministic microphone audio opens one conversation, completes two turns, plays nonempty audio, interrupts mid-reply, then hangs up. Reload shows the same bubbles exactly once. A human listening check confirms the selected voice, intelligibility and clean interruption.
- Spoken and typed image prompts each produce an actual decodable image inline. Duplicate tool events produce one image job. Existing text streaming and image regression tests pass with voice enabled and disabled.
- A capped live run against the discovered persistent offering lasts through a renewal. Capture build pins (the exact pinned `releases/m4` commit), first audio and interruption timings, the session and job ids, the `operation_ref` repeat returning the same session, the job of mode `session`, the owner's and another actor's readbacks, the payment reference and the Batteries ledger rows, the ending, and final spend. Confirm capacity returns and funding stops after hangup and after an abrupt disconnect.
- Roll out behind an operator-controlled voice flag, for every signed-in user. Disabling the flag rejects new calls and drains active ones within their original caps.

## Progress

2026-12-08 — Reviewed the sample app, its voice backlog, the Livepeer WebSocket client and ComfyStream protocol.

2026-12-08 — **Step 0 done.** Pinned `releases/m4` at `012a5e6`; the lock and the installed package agree. The m4 audit found `per_application` gone (builder-core D82), so each user now pays from their own allocation, allotted from the grant (D31, the owner's choice). The engine migration `0006` to `0022` was rehearsed on a copy (47 jobs kept), verified and restored with `lpb backup/verify/restore`; [RELIABILITY](../../RELIABILITY.md#upgrading-the-engine) records the procedure. ChatLPT's `0002` (voice) was rehearsed on a copy of the local database: 62 messages kept.

2026-12-08 — **Step 1 done** through the engine's sessions, not a gateway adapter (D32): open, mint, upgrade, one transcription and one spoken reply, held 45 s, closed. [Evidence](../../references/evidence/2026-12-08-voice-calls.md).

2026-12-08 — **Steps 2 to 4 built and run live.** Backend: `contracts/voice.py`, the `VoiceBackend` port, `adapters/engine_voice.py`, `services/voice.py` (calls, limits, one cleanup path, reconcile and drain), `services/voice_relay.py` (the relay, transcripts once per item, interruption, the image tool once per call id), `services/voice_prompt.py` (the seeded conversation), `http/routes_voice.py` (availability, start, the socket, end, read), migration `0002`, a dated rate in `config/pricing/voice-agent.json`. Browser: `features/voice` (the controller, the AudioWorklet microphone at 24 kHz PCM16, a bounded playback queue, barge-in truncation, the voice bar). Live through ChatLPT's own routes: three turns with a spoken picture and an interruption, hang up, a dropped browser, a busy runner, the engine's readbacks, and a headless-browser call with a file as the microphone. A renewal was refused once by the dev signer (`funding_stopped`, passed through).

2026-12-08 — **Stop, crash and playback checked live.** A clean stop (SIGTERM) closes the browser's socket with `1012` before the app's shutdown runs, so the relay now reads `1012` as the server's own stop: the call ends `engine_stopped` and the browser shows "ChatLPT is restarting". A crash (SIGKILL) leaves the row `live` until the next start, which ends it `abandoned`, while the engine recovers the session as `interrupted`; the user's next call goes live. Ending a call no longer waits on its session close: a close that fails is logged and the row still ends. A spoken picture that fails tells the model and the browser a fixed message, not the runner's error. A browser run without the autoplay override played 7.3 s of an answer before the barge-in (`audio_end_ms` 7269). On renewal: each session shows one paid renewal (a Batteries row 3.0 s after the open), and the sessions stayed funded to 128 s; later ticks leave no row (see the evidence). The deploy image resolves `012a5e6`.

2026-12-14 — **The engine's recovery, and the coverage floors again.** #14 moved `main` to builder-core `releases/m4` `c180610` (tagged `v0.3.0rc3`; still pinned by commit, D2) and #13 made the voice adapter read the job's `recovery` (builder-core ISS-28). That left `services` at 94.23% and the total at 94.70%, under their 95% floors. Nine relay behaviours with no test now have one (malformed frames from either side, a failing side, a hang-up while the session opens, a picture finished or given up after the call, odd tool calls, the three-picture cap, an answer cut after its transcript): `services` 97.33%, total 95.63%, 755 tests.

2026-12-14 — **Stop and crash checked again on `v0.3.0rc3`.** On the dev stack, four calls went live in under 0.6 s. A hang-up ended `hangup`. SIGTERM ended the call `engine_stopped` 0.31 s after the signal, with the engine's session closed. After SIGKILL the engine recovered the session as `interrupted`, ChatLPT's restart ended the call `abandoned`, and the same user's next call went live. The network cost $1.449e-8. The runner's TTS is now Qwen3-TTS (voices `alloy`, `serena`), so the default `af_heart` failed setup with the runner's 400 (`setup_failed`). The default is now `alloy`, the runner's own default, which it maps onto either speech engine, and a refused setup logs the runner's reason. In the browser, a spoken picture was drawn and a barge-in cut its reply at what was heard, but three other spoken replies were not stored: the new engine speaks slowly, in bursts, and a reply talked over between bursts, or still being spoken at hang-up, was never truncated, so nothing of it was kept. Now the page cuts such a reply at what was heard, measured in the reply's audio, and a hang-up waits up to 3 s for the runner's answer; in a live call every reply was kept, with one cut while playing, one in a gap and one by the hang-up. [Evidence](../../references/evidence/2026-12-14-voice-recovery.md).

Open: a typed image prompt (no paid text runner on the network today), a human listening check, and the rollout itself (`CHATLPT_VOICE_ENABLED`, `CHATLPT_VOICE_USERS`; changing them needs a restart, which drains open calls).

2026-12-15 — **Review fixes.** A hang-up, the never-connected watchdog or a shutdown that met a socket just connecting ended the call's row while the session still opened and ran, unbilled and untracked. A socket now claims its call, and the call goes live, under the call's lock on a fresh read, and only the claiming run ends the call; a test runs the two sides at every distance from each other. A hang-up asked for before the session opens no longer pays for one. The call's ending and its retail ledger row are one transaction. At hang-up only the runner's answer to that cut ends the wait: each cut carries an `event_id`, which the runner's errors name (read from its source at `4ee87dec`, not yet seen live). The runner's errors are logged by code and no longer reach the browser.

2026-12-15 — **The owner's price, and crashed calls.** A minute costs $0.08, in place of the $0.06 placeholder. A call that a crash cut off was billed from going live to the restart, up to its cap, however briefly it ran; it now costs nothing and takes nothing off the user's daily voice time (D32), which closes T11.

2026-12-21 — **`CHATLPT_VOICE_USERS` is removed** (the owner). The open rollout is now `CHATLPT_VOICE_ENABLED` alone.

## Decision log

2026-12-21 — No list of who may call (the owner). It chose the one funded account of the first rollout, and matched emails, which a company account does not have (D43). The flag, a call's cap, the daily voice time and each user's own allocation stay.

Use one same-origin browser socket relayed by ChatLPT. This keeps the paid reservation and the runner's ephemeral secret inside the enterprise backend and gives the server authority over tool execution and spend. Use the runner-native spoken response pipeline. The upstream m4 pin is a required prerequisite for this release.

2026-12-08 — Voice through builder-core's embedded sessions (replaces the direct network voice constraint). The m4 pin's session service (ISS-27) reserves, funds, renews, keeps alive and relays a persistent runner for an actor, so a direct gateway adapter would duplicate discovery, signing and renewal outside the engine and its books. Calls go through `sessions.open/forward/connect/close` instead, paid from each user's allocation (D31), and this makes ChatLPT's run real ISS-27 evidence.

References include the [ComfyStream protocol](https://github.com/eliteprox/comfystream/blob/feat/voice-agent-runner/docs/voice-agent.md), the [voice client handoff and direct gateway reference](https://github.com/eliteprox/comfystream/blob/feat/voice-agent-runner/docs/handoffs/voice-agent-aquareum-client.md), and [ChatLPT's payment stack](../../references/payment-stack.md).
