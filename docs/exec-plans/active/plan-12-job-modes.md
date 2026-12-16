# Plan 12 — A job in every execution mode

## Goal

ChatLPT runs a job in each of the engine's three modes (immediate, async and persistent), and its user can see
each one's state, result, failure and cost, now and later (ISS-34, D44). The ticket's guide in builder-core
(`docs/design-docs/m4-guides/iss-34-reference-app-coverage.md`) was written for the builder console. On 15 December
the owner made ChatLPT the reference app instead, so this plan follows its intent and not its screens.

## Scope

- An async job: a picture drawn in the background with the configured picture app.
- A Jobs page with the user's own work in all three modes, and a page for each job.
- Failures in the user's words, from the engine's `category` and `recovery`.
- Out of scope: other async work, admin pages for single jobs, background pictures over MCP, quotas.

## Steps

1. The table, the one list over every mode, and migration `0004`. Done.
2. The adapter over `jobs.submit`, `get`, `result`, `cancel` and `list_jobs`. Done.
3. The settler, with a test for each point where a process can stop. Done.
4. The routes and the pages. Done.
5. The owner's review of D44. Done: accepted 2026-12-16.
6. One paid background picture on the dev stack, with a restart while it is drawn (needs the owner's OK: $0.02 to
   $0.04 to the network, and $0.005 retail). Done 2026-12-16.

## Acceptance

- Immediate, async and persistent jobs are in one list, each with its mode, state and cost, and each has a page that
  survives a reload.
- Asking for a picture in the background answers at once. Closing the tab or restarting ChatLPT loses nothing.
- A stored picture is charged once, at the price shown when it was asked for. A failed, uncertain or cancelled one is not.
- A job with no result says why. An open job's cost is pending, never $0. A reply with no usage says so.
- A failure says what it was about and what to do. A category or recovery ChatLPT does not know shows the engine's
  message.
- No page, API body or MCP tool gives a user anything the network charged (D42).
- Another user's job is 404, and a write without the CSRF header is 401.

## Progress

2026-12-15 — **Steps 1 to 4 done, nothing paid and nothing run live.** The settler's tests restart it at each point in
[RELIABILITY](../../RELIABILITY.md#background-pictures-and-restarts), on the in-memory store and with two settlers on
one SQLite file. One test stops builder-core's real engine after the ask and has a new one draw the picture, over its scripted
transport. `test_what_the_network_charges_is_on_the_admin_page_and_nowhere_else` now reads the job bodies too, for
an async job that succeeded and for one that failed with each recovery.

Not done: a browser test. The scripts in `web/e2e` drive a deployed app and spend money, and there is no scripted server
to point them at, so a free one is new work. The pages are tested with Vitest over scripted answers.

2026-12-16 — **The pages were walked in a browser,** by hand, over the real app, store and web build with scripted
backends: no engine, nothing paid, at desktop and phone width. A picture was asked for, drawn, refused, left uncertain
and cancelled, and a reply and a call were read back. Three things came out of it and are fixed: an uncertain picture said that
it could not be paid for and that it may have run; a phone showed neither the state nor the cost; prices ended in zeros.

2026-12-16 — **Step 6 was tried and is still open: the picture was refused before it was paid for.** On the real network,
with a grant of $1, one chat reply was paid ($0.000139 to the network, $0.0003095 retail). `ai1`, the one orchestrator with
the picture app, then answered both asks with 400 `quote cannot be paid within ticket EV and funding limits`. Nothing was
paid or charged. So a paid picture, and a restart while one is drawn, are not shown yet: `ai1`'s operator has to look at
its ticket limits for this payer first. Two things are fixed: the page told the user to change the request, and now says
that it could not be paid for and needs an admin, without asking again; and Docker killed ChatLPT 10 seconds into a stop, where
the engine gives a picture 30 (`stop_grace_period`).

2026-12-16, later — **Step 6 done: a paid picture, with a restart while it was drawn.** `ai1` quoted this payer again. At `0c0c273`
the first ask was refused with T13's 400 and the second drew a 512×512 picture in 33 seconds. ChatLPT was told to stop 3 seconds
into it, waited 29.5 for it, and after the start stored it and charged alice once, $0.005. Each ask cost the network $0.02. The
engine would have waited half a second more, so it now gets 60 seconds (`LPB_ASYNC_DRAIN_TIMEOUT_S`), and compose 120.

## Decision log

- **The form is on the Jobs page, not a tool of the model's.** It is the plainest way to ask for something and leave.
  In the chat, the model would have to judge when the user wants to wait. D25 says no image button; this is the one
  exception, and D44 asks the owner for it.
- **A table of its own, not the `images` table.** That one belongs to a message: its rows go with their chat, and a
  background picture has none. The ledger's `conversation_id` may be empty for the same reason.
- **The row is kept before the engine is asked.** The other order would lose track of a paid job if ChatLPT stopped in between.
- **Look up first, then ask.** A repeated `operation_ref` is safe at the engine, but it is refused when the request
  differs, and the model's name in it comes from discovery, which may have changed. So a row with no job id is first
  looked up by its reference.
- **The price is fixed when the user asks.** It is the one they were shown.
- **A picture that cannot be collected ends uncharged.** The customer got nothing, so ChatLPT bears the network's cost, as
  for any paid work without a usable result.
- **The engine is asked again for ten minutes when it cannot take a job, and not at all when only an admin can help.** Once
  it has the job, its own queue limit applies (`LPB_ASYNC_QUEUE_TTL_S`, an hour).
- **A failure's category and recovery are kept with the record.** The page then needs no engine, and says the same after the
  engine's jobs are purged. The network's cost is still never copied (D29).
- **The list is one query over the tables that exist.** A jobs table would be a second copy of every reply and call.
