# Plan 14 — One identity for each way of signing in

## Goal

A ChatLPT is deployed with its own accounts or with a company's, never both, and a person has one id
everywhere. With a company's accounts that id is the issuer's subject, which is also the engine's actor id, so
nothing maps one to the other. The owner decided this on 21 December 2026, while reviewing the open threads on
builder-core #106. It amends D39 and D43.

| | Own accounts (local) | A company's accounts |
| --- | --- | --- |
| Chosen by | `LPB_AUTH` without `jwt` | `LPB_AUTH=jwt` |
| A user's id | Made by ChatLPT | The issuer's subject |
| The engine's actor id | The user's id | The same subject, from the engine's own token check |
| MCP | Not offered | With `CHATLPT_MCP_ENABLED` |

## Scope

- **The setting `CHATLPT_SIGN_IN` and its value `both` are removed.** The engine's `LPB_AUTH` says which
  accounts a deployment has.
- **A user's id is a string.** It is no longer a UUID in ChatLPT's contracts, routes, session cookie and tables.
- **With a company's accounts, a user's id is the subject.** The `issuer_links` table, the lookups through it
  and the wrapper's translation of the actor go.
- **MCP needs a company's accounts.** The Connect page goes with it, because it only linked a local user to a
  company account.
- **A database is made for one way of signing in and one issuer.** It refuses to start for another.
- **The engine is unchanged,** and so is its pin (`v0.4.0`).

Out of scope:

- MCP for local users. It needs something that issues tokens for them: ChatLPT as its own issuer, personal
  access tokens, or an issuer shipped with the deployment. It goes on the tech-debt tracker, for a later
  release.
- Carrying existing company accounts over. They start again (the owner, 21 December).
- An issuer that gives a person another subject in each client, such as Microsoft Entra ID. `LPB_JWT_ACTOR_CLAIM`
  stays `sub`.

## Steps

Each step is a commit, with its test written first.

1. **Record the decision.** D46 in `docs/design-docs/decisions.md`, with D39 and D43 marked as amended by it.
   Plan 11's scope and its fourth step (the Connect page) say that this plan replaces them.
2. **A user's id is a string.**
   - One type, `UserId`, in `contracts/`, used wherever `user_id: UUID` is today (117 places in 23 files when
     this plan was written).
   - The session cookie, the admin routes that take a user's id in the path, and `chatlpt make-admin` take the
     string. A path takes it percent-encoded: a subject with `/`, `|`, `%` or a character outside ASCII is
     tested.
   - A migration widens `users.id` and the seven `user_id` columns from 36 characters to 200.
   - Local ids are still made as UUIDs, so nothing a local deployment stores changes.
   - A structure test refuses `user_id: UUID` in `src/`, and says to use `UserId`.
3. **`LPB_AUTH` chooses the accounts.**
   - `Settings.sign_in` goes. `jwt` in the engine's `LPB_AUTH` means a company's accounts; the checks of
     `runtime/company.py` still require it alone, with the issuer, the tenant and ChatLPT's client.
   - Refused at start, each naming what to set:
     - `CHATLPT_SIGN_IN` set at all (it would be ignored, and an old `local` beside `LPB_AUTH=jwt` would
       turn into a company deployment without a word);
     - a company setting (`LPB_JWT_*`, `CHATLPT_ISSUER_CLIENT_*`) without `LPB_AUTH=jwt`;
     - `CHATLPT_MCP_ENABLED` without `LPB_AUTH=jwt`.
   - The start-up log says which accounts the deployment has (`auth.accounts`).
   - What `both` needed goes: the check on each request that a user still has a way in, and the rule about a
     link that is somebody's only way in.
4. **A company account is its subject.**
   - The first sign-in makes a user whose id is the subject. Later ones read the user by that id.
   - The email the issuer sends moves from `issuer_links` to a new `users.company_email`. `users.email` keeps
     its placeholder, `company+<id>@invalid`.
   - `issuer_links`, `IssuerLinkStore`, `services/links.py` and their fakes go. A migration drops the table
     and deletes no user, conversation or usage record.
   - A subject longer than 200 characters, or with a control character, is refused at sign-in.
5. **A database is one deployment's.** A one-row table records the accounts (`local` or `company`) and, for a
   company, the issuer. A start that finds another refuses, changes nothing and says to use a new database. A
   database from before this plan is given its row at the first start.
6. **MCP without the translation.**
   - The wrapper around the engine's token check keeps the engine's actor as it is. It still refuses a token
     of another tenant, one without `jobs.run`, and a disabled account, and it still gives the actor no
     permission in the engine (D39).
   - A person who uses MCP before the website gets their account then, as on the website.
   - The "not connected" actor and what the tools said about connecting go.
7. **The Connect page goes:** its routes, its page, its link in the sidebar and its client code.
8. **Docs.**
   - `docs/guides/enterprise-sign-in.md`: the settings, who a person is, what happens to a database, what an
     issuer must issue.
   - `docs/RELIABILITY.md`, `docs/SECURITY.md`, `docs/product-specs/chatlpt.md`, `README.md`,
     `deploy/.env.example` and `deploy/keycloak/compose.yaml`.
   - `docs/generated/` (`chatlpt gen-docs`).
   - The tech-debt tracker: MCP for local users, with the three ways to offer it and what would make us pay it.
9. **A free run against the local Keycloak.** `scripts/verify_access.py` loses its Connect checks and gains
   these:
   - a person's id on the website and over MCP is their subject;
   - two people see only their own conversations and jobs;
   - another tenant's person gets nothing;
   - a deployment with its own accounts refuses to start with MCP on.
10. **Two paid jobs, on the owner's go-ahead** (see Money). As one person: a reply on the website and a
    `chatlpt_ask` over MCP. Both are paid from one allocation, whose actor is the subject.
11. **The earlier company accounts' allocations.** List them with what each has left, show the owner, and
    revoke those the owner names.
12. **The owner's review of D46.**

## Money

- **Steps 1 to 9 pay nothing.**
- **Step 10 pays for two jobs.** On 16 December a reply cost $0.0003095 retail and $0.000139 to the network.
  Expect about $0.0003 to the network for the two, and stop at $0.05.
- **Step 10 also moves money without spending it.** The person's first paid call allots them
  `CHATLPT_USER_ALLOTMENT_USD` from the grant ($0.25 by default). It stays in their allocation.
- **Step 11 moves money back.** Revoking an allocation returns what is left in it to the grant. Nothing is
  revoked before the owner has seen the list.

## Acceptance

- No setting names the accounts but `LPB_AUTH`. A deployment that still sets `CHATLPT_SIGN_IN` does not start,
  and the message names `LPB_AUTH`.
- With a company's accounts, a person's ChatLPT id, the engine's actor id on the website and the engine's actor
  id over MCP are one string: the subject of their token.
- A reply on the website and a `chatlpt_ask` over MCP by one person are paid from one allocation.
- No table, route, page or module maps a company account to a user. `issuer_links` and the Connect page are
  gone.
- With its own accounts, a deployment works as before this plan: the same ids, the same allocations, sign-up,
  password, Google and GitHub. With `CHATLPT_MCP_ENABLED` it does not start.
- A database made for one issuer does not start with another, nor with the other kind of accounts.
- A person of another tenant gets no account, no session, nothing on the website and nothing over MCP.
- A user sees no field that names a network cost (D42), and admin rights come only from `chatlpt make-admin`
  (D26).
- The engine's source and its pin are unchanged.
- The free run is committed. The paid run is committed with its cost.
- The checks of `AGENTS.md` pass: tests with coverage, ruff, mypy, `check_docs.py`, `gen-docs --check` and the
  web checks.

## Progress

2026-12-21 — **Plan written, nothing built.** The owner's decisions of the day are in the decision log. Five
choices of this plan are not the owner's yet and are listed there for review.

## Decision log

The owner's, 21 December 2026:

- **With a company's accounts the actor is the issuer's subject,** from the engine's own token check, with no
  second id beside it. One person, one allocation, and nothing to keep in step.
- **A user's id is that subject.** With the id and the actor the same string, the link table has nothing left
  to say.
- **Own accounts or a company's, never both in one deployment.** `both` goes, and `CHATLPT_SIGN_IN` with it:
  `LPB_AUTH` already says whether the engine checks an issuer's tokens.
- **MCP needs a company's accounts.** An MCP app signs a person in at an issuer, and a local account has none.
  MCP for local users is written down and left for a later release.
- **Existing company accounts start again.** They are test accounts; moving their rows and their allocations
  would cost more than it keeps.
- **Now, and not after M5.** The evidence for company sign-in is run again on this plan (steps 9 and 10).

Proposed here, for the owner's review:

- **A set `CHATLPT_SIGN_IN` refuses the start.** Ignoring it would turn a deployment that has `local` beside
  `LPB_AUTH=jwt` (own accounts, with MCP) into a company deployment, with its local users shut out and nothing
  said.
- **A database records its accounts and its issuer** (step 5). A subject is the person's only within one
  issuer. Pointed at another issuer, a database would give an account, with its history and its allocation, to
  whoever has the same subject there.
- **The migration deletes nothing.** A company account from before stays in an upgraded database, with its
  conversations and its usage records, and nobody can sign in to it. The usage records are the retail books.
  The guide says to give a company deployment a new database.
- **An account at the first use over MCP** (step 6). The other choice is to tell the person to open the
  website first, which is the "not connected" answer this plan removes.
- **The wrapper stays, without the translation.** The engine does not know a disabled ChatLPT account, and its
  own permissions would let a token spend with no charge in ChatLPT's books (D39).

Notes for the work:

- **Why the engine needs no change.** At `v0.4.0` an actor id is any string of one character or more, and the
  token check takes it from `sub`. ChatLPT wraps that check through `decorate`, which the start-up refusal
  planned for builder-core #106 (authenticators supplied in place of the engine's own, with
  `LPB_MCP_RESOURCE`) does not meet.
- **Earlier evidence stays a record of its commit.** The runs of 16 and 20 December name the commits they were
  made on. Plan 13 is completed and is not rewritten.
