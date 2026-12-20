# Every live check again on `main`, 20 December 2026

After #37 and #38 merged, ChatLPT's live checks were run again on `main` at `c679768`, with builder-core `v0.4.0`
and the payment stack of D9 (Batteries `3ce0471`, livepeer/node `7fafb26`), with real payments. Everything passed.
The network was paid $0.040330.

The stack was `deploy/compose.yaml` with `deploy/keycloak/compose.yaml`, compose project `chatlpt`, on its
existing volumes; no other signer used the wallet at the time.

## Free checks

| Check | Result |
| --- | --- |
| `scripts/verify_access.py`, with only `chatlpt` and `keycloak` started | 31 of 31: [the table](2026-12-20-company-sign-in.md) |
| `lpb payments check` | Exit 0: the signer and Batteries |
| `lpb costs verify` | Exit 0 before the paid checks (24 jobs, 36 usage rows) and after them (29 jobs, 41 rows); no difference, nothing set aside |
| `/readyz` | Ready: database, chat and images |
| Discovery | `blueclaw/chat/qwen3.8-27b` on `orch-eu-central.open-pool.com` at $0.0000139 a second, four slots free; `text-to-image` on `ai3.eliteencoder.net` at $0.02, one free; `live/voice-agent` on none |

## Paid checks, as alice

| Check | What was seen | Network cost |
| --- | --- | --- |
| `pnpm e2e:draw` ("Draw a red kite flying over a quiet beach") | The reply streamed (`text/event-stream`); one picture rendered; no console or page error. Alice was shown $0.04 for the picture and $0.0004125 for the reply | $0.020235 (two chat jobs and the picture) |
| A background picture, then `docker compose restart chatlpt` at once | Asked at 17:20:49.907; the stop began 0.1 seconds later; up again at 17:20:54.189, and `background.ended` `succeeded` 0.1 seconds after. One ask, one engine job, paid once (`delivered`), charged once ($0.04), a 512×512 PNG | $0.019956 |
| A question from Claude Code 2.1.353 over MCP, signed in through Keycloak | `chatlpt_ask` and `chatlpt_usage` only; "The capital of France is Paris.", $0.000318 to alice | $0.000139 |
| The admin page's figures | Alice made an admin for one read, then not (403 again): this month, 9 replies and 6 pictures, $0.1033 retail, $0.1214 network cost, $0.0599 of it for failed jobs, nothing pending | $0 |

The restart also restarted Keycloak, which shares ChatLPT's network namespace in the overlay: a sign-in in progress
at that moment has to start again.

`pnpm e2e:draw` needs Playwright's Chromium, which Playwright 1.58 does not build for Ubuntu 26.04. The 24.04 build
runs there: `PLAYWRIGHT_HOST_PLATFORM_OVERRIDE=ubuntu24.04-x64 pnpm exec playwright install chromium`. On this
machine the installer stopped while unpacking (Node 26), and the zips it had downloaded were unpacked by hand.

## Not covered

Voice: no orchestrator offered `live/voice-agent`. The Railway worker. builder-core's matrix ran ChatLPT as a
payment clearinghouse's worker the same day (its row G).
