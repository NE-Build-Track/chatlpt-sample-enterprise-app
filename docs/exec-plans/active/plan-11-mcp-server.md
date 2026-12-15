# Plan 11 — ChatLPT as an MCP server

## Goal

A person uses ChatLPT from Claude Code, ChatGPT or another MCP app, signed in as themselves with their
company account. Their questions are normal ChatLPT replies: saved in their conversations, charged at the
retail price and paid from their own allocation (D39).

## Scope

- The engine's MCP server (builder-core ISS-30), mounted in ChatLPT's app over the embedded engine, with only
  ChatLPT's tools on it: `chatlpt_ask`, `chatlpt_conversations` and `chatlpt_usage`.
- Connecting a company account to a ChatLPT user, on a page of the website.
- Off by default (`CHATLPT_MCP_ENABLED`). A local company sign-in for trying it (`deploy/keycloak/`).
- Out of scope: ChatLPT calling other MCP servers (the next plan), and voice over MCP.

## Steps

1. Link a company account (issuer and subject) to a user, with a round trip to the issuer. Done.
2. Resolve each MCP access token to that user; refuse a half-configured endpoint at start. Done.
3. Mount the engine's MCP server, take its tools off and add ours. Done.
4. The Connect page. Done.
5. A free local run: Keycloak, the website and Claude Code's own sign-in. Done.
6. One paid question from Claude Code, with the picture tool off. Done.
7. ChatGPT as a connector (needs the owner's OK). ChatGPT's servers must reach both ChatLPT and the issuer
   over public https, and the issuer needs a client for ChatGPT.

## Acceptance

- No token is 401 and names where to sign in; a token for another service is 401.
- A question asked there is the website user's: in their conversations, paid from their one allocation.
- None of the engine's tools is served: they show what the network charges, and `run_job` would spend with no
  charge in ChatLPT's books.
- `chatlpt_usage` shows a user what they paid and nothing of the network's; an admin sees both.
- `chatlpt_ask` lands in that user's conversations with its retail charge; another user's conversation is not
  found.
- A company account that is not connected can spend nothing and is told where to connect it.
- Claude Code asks one paid question, and the reply and its price show on the website, and both costs on the admin page.

## Progress

2026-12-15 — **Steps 1 to 4 done.** `tests/http/test_mcp.py` runs the engine's own token check, gate and tools
with the MCP SDK's client; only the issuer and the chat model are stand-ins.

2026-12-15 — **Step 5 done, nothing paid.** ChatLPT ran on `localhost:3050` with the Keycloak realm of
`deploy/keycloak/`. Claude Code 2.1.347 found the issuer from the endpoint, signed the test user in
(`claude mcp login`) and connected. Before the account was connected, `chatlpt_conversations` answered with
the Connect page's address; after it, `whoami` gave the website user's id and `run_job` was refused
(`permission jobs.run required`). Not run: the compose overlay as a whole (its files were used one by one),
`chatlpt_ask` against the network, and a real Google or GitHub sign-in since `adapters/oauth.py` moved to
`httpx2` (their tests pass).

2026-12-15 — **Step 6 done: one paid question from Claude Code.** At 15:35 UTC, from ChatLPT at `85c8588`, running
locally as test tenant A's worker on the upgraded preview clearinghouse ([plan 10](plan-10-enterprise-worker.md)).
The tenant's existing user connected the Keycloak test account, so nothing new was allotted.

| | |
| --- | --- |
| Asked | Claude Code 2.1.347 called `chatlpt_ask` once: "In one short sentence, what is the capital of Italy?" |
| Reply | "The capital of Italy is Rome.", with `cost_usd` 0.0003 |
| Job | `9790852b`, one paid call, 54 tokens in, 8 out |
| Network cost | $0.00011868979248954, the same at the clearinghouse and in ChatLPT |
| On the website | the same conversation, with retail $0.0003000 and network $0.0001187 |

- **Sign-in and question ran in two profiles.** `claude mcp login` worked in a separate test profile, which has no
  Claude login to run a prompt with. The question ran in the normal one, with an access token from the same
  Keycloak client passed as a header.
- **The test server allowed one reply in all,** because the model decides how often it calls a tool.
- **Disconnecting worked at once.** With a token already issued, `chatlpt_conversations` answered before, and gave the
  Connect page's address right after.

Still not run: ChatGPT (step 7), a picture through `chatlpt_ask`, the compose overlay as a whole, and a real Google or
GitHub sign-in.

2026-12-15 — **The Hickory preview can use the issuer it already has.** The preview's branch already contains
this plan and `platform.yaml`. `https://issuer.eliteencoder.net/realms/livepeer` is Keycloak, sends the token
type this plan requires, and already publishes the scopes. The settings are written in
[RELIABILITY](../../RELIABILITY.md#on-the-hickory-preview). They are not applied: the realm does not yet have
ChatLPT's two clients, and `CHATLPT_MCP_ENABLED` without them makes the process refuse to start.

## Decision log

- **The link is (issuer, subject), proved by a round trip, never an email.** Matching emails would hand an
  account to whoever can set that address at the issuer, or had signed up here with it first.
- **Its own table, not `identities`.** That table's `provider` is a fixed short name. If the issuer is changed,
  an old link must not match another person who has the same subject at the new one.
- **An account that is not connected is let in with no permission.** The approved plan said 401. Claude Code
  answers both a 401 and a 403 with "Needs authentication" and keeps our message in its debug log, so the
  person signs in again and again. Let in, they get the address of the Connect page from the tool.
- **A disabled user, and a token without `jobs.run`, are still refused at the gate (403),** so Claude Code shows
  them "Needs authentication" without the reason. Neither is fixed by the person alone.
- **The engine's tools are taken off (the owner, 15 December).** A user must never see what the network charges,
  and the engine's tools show offerings, rates and network costs. `mount_mcp`'s `tools=` hook runs after they are
  added, so it removes them by name. `run_job` and `cancel_job` had been listed and refused. The actor no longer
  holds the engine's read permissions either, so a tool left there by mistake would show nothing of a job or a
  cost.
- **One usage tool, not one for admins (the owner, 15 December).** What it shows depends on who asks.
- **The server's instructions are set through a private attribute.** The engine's tell a model to call the tools
  that are gone, and neither `mount_mcp` nor the MCP SDK has a public way to replace them (T14).
- **A token without `jobs.run` is refused whole,** though our tools do not need the engine's permission:
  otherwise a sign-in that was asked for reading only could spend through `chatlpt_ask`.
- **The Hickory preview uses the existing `livepeer` realm, not a Keycloak of its own.** That realm already
  serves the production engine. ChatLPT adds two clients there and does not reuse the console's audience.
- **`mount_mcp` and `actor_of` are used although builder-core's public modules do not export them.** Its
  `docs/contracts/mcp.md` tells an embedder to import them from where they are; the structure test allows
  exactly those two names. Exporting them there first, as that test's rule asks, is a follow-up for builder-core.
