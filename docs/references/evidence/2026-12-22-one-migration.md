# Every live check on empty databases, 22 December 2026

ChatLPT's live checks were run again on the change that makes its schema one first migration (D47), at `2dc3c3d`,
with builder-core `1b26324` (`0.4.3.dev2+g1b26324d`, the candidate for `v0.4.3`) and the payment stack of D9
(Batteries `3ce0471`, livepeer/node `7fafb26`), with real payments. Everything passed. The network was paid $0.040339,
and $0.040473 more for Mike's own check in a browser.

The stack was `deploy/compose.yaml` with `deploy/keycloak/compose.yaml`, the image built from the commit, under a
project name of its own, so every volume was new. `first-run.sh` made the grant. No other signer used the wallet at the
time.

## Free checks

| Check | Result |
| --- | --- |
| The first start | `chatlpt revision` and `lpb revision` both give `0100` |
| `scripts/verify_access.py`, with no signer running | 31 of 31: [the table](2026-12-22-company-sign-in.md) |
| `lpb payments check` | Exit 0: the signer and Batteries |
| `lpb costs verify` | No difference before the paid checks (no jobs) and after them (5 jobs, 5 usage rows) |
| `/readyz` | Ready: database, chat and images |

## Paid checks, as alice

| Check | What was seen | Network cost |
| --- | --- | --- |
| `node e2e/draw-smoke.mjs` ("Draw a red kite flying over a quiet beach") | The reply arrived and one picture rendered; no console or page error. Alice was shown $0.04 for the picture and $0.000406 for the reply | $0.020239 (two chat jobs and the picture) |
| A background picture, then `docker compose restart chatlpt` at once | Asked at 14:55:08.167; ready again at 14:55:13.520, and `succeeded` 0.1 seconds later. One ask, one engine job, paid once, a 512×512 PNG | $0.019962 |
| A question from Claude Code 2.1.355 over MCP, signed in through Keycloak | `chatlpt_ask` and `chatlpt_usage` only; "The capital of France is Paris.", $0.0003 to alice | $0.000139 |
| The admin page's figures | Alice made an admin for one read, then not (403 before and after): 3 replies and 2 pictures, $0.0813 retail, $0.0403 network cost, none of it for failed jobs, nothing pending | $0 |

**Mike's own check in a browser,** on the same stack, as alice: the Keycloak sign-in, chat, a picture in a chat and a
background picture all worked. Five jobs, all `succeeded`; `lpb costs verify` then gave 10 jobs, 13 usage rows and no
difference.

builder-core's matrix ran ChatLPT at the same commit as a payment clearinghouse's worker the same day, twice (its row
G), with ChatLPT's own sign-up, in a headless Chromium.

## Not covered

Voice: no orchestrator offered `live/voice-agent`. The Railway worker.
