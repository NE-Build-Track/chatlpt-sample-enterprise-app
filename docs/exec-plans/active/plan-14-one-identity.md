# Plan 14 — One identity for each way of signing in

## Goal

A ChatLPT is deployed with its own accounts or with a company's, never both, and a person has one id
everywhere. With a company's accounts that id is the issuer's subject, which is also the engine's actor id, so
nothing maps one to the other. The owner decided this on 21 December 2026, while reviewing the open threads on
builder-core #106. It amends D39 and D43.

Every deployment is taken to be new and to follow these rules, so nothing here carries an earlier database or
an earlier setting over (the owner, 21 December).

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
- **The engine is unchanged,** and so is its pin (D2).

Out of scope:

- MCP for local users. It needs something that issues tokens for them: ChatLPT as its own issuer, personal
  access tokens, or an issuer shipped with the deployment. It goes on the tech-debt tracker, for a later
  release.
- A deployment or a database from before this plan. There is no way up from one: it starts again.
- Squashing the revisions into one script. That comes after the M4 work, for ChatLPT as for builder-core,
  and the `downgrade` functions go with it.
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
   - `users.id` and the seven `user_id` columns hold 200 characters, where they held 36.
   - A local id is still a UUID that ChatLPT makes, written as text.
   - A structure test refuses `user_id: UUID` in `src/`, and says to use `UserId`.
3. **`LPB_AUTH` chooses the accounts.**
   - `Settings.sign_in` goes. `jwt` in the engine's `LPB_AUTH` means a company's accounts; the checks of
     `runtime/company.py` still require it alone, with the issuer, the tenant and ChatLPT's client.
   - Refused at start, each naming what to set:
     - a company setting (`LPB_JWT_*`, `CHATLPT_ISSUER_CLIENT_*`) without `LPB_AUTH=jwt`;
     - `CHATLPT_MCP_ENABLED` without `LPB_AUTH=jwt`.
   - The start-up log says which accounts the deployment has (`auth.accounts`).
   - What `both` needed goes: the check on each request that a user still has a way in, and the rule about a
     link that is somebody's only way in.
4. **A company account is its subject.**
   - The first sign-in makes a user whose id is the subject. Later ones read the user by that id.
   - The email the issuer sends moves from `issuer_links` to a new `users.company_email`. `users.email` keeps
     a placeholder, now `company+<SHA-256 of the subject>@invalid`. The store lower-cases every email and keeps
     it unique, so with the subject itself in it, two that differ only in case would be one, and the second
     person could not sign in. Tested in the store's contract suite with two such subjects: the in-memory fake
     does not lower-case an email when it keeps a user, so a test on it alone would miss this.
   - The allotment (`adapters/engine_actors.py`) takes any subject a sign-in takes. Its `operation_ref` becomes
     `chatlpt-allot-<SHA-256 of the user's id>-<amount>`, and its `label` is cut to 200 characters. The engine
     refuses either above 200, which a subject of more than 181 characters would pass. `actor_id` stays the
     subject itself. Tested with a subject of 200 characters, and with two that differ only at the end: each
     has its own reference, and the same one when asked again.
   - `issuer_links`, `IssuerLinkStore`, `services/links.py` and their fakes go.
   - A subject longer than 200 characters, or with a control character, is refused at sign-in.
5. **One revision for the schema.** `0101` makes the schema changes of steps 2, 4 and 6. It moves no row and
   has no `downgrade`.
6. **A database is one deployment's.** A one-row table records the accounts (`local` or `company`) and, for a
   company, the issuer. The row is written at the first start. A start that finds another refuses, changes
   nothing and says to use a new database.
7. **MCP without the translation.**
   - The wrapper around the engine's token check keeps the engine's actor as it is. It still refuses a token
     of another tenant, one without `jobs.run`, and a disabled account, and it still gives the actor no
     permission in the engine (D39).
   - A person who uses MCP before the website gets their account then, as on the website.
   - The "not connected" actor and what the tools said about connecting go.
8. **The Connect page goes:** its routes, its page, its link in the sidebar and its client code.
9. **Docs.**
   - `docs/guides/enterprise-sign-in.md`: the settings, who a person is, what happens to a database, what an
     issuer must issue.
   - `docs/RELIABILITY.md`, `docs/SECURITY.md`, `docs/product-specs/chatlpt.md`, `README.md`,
     `deploy/.env.example` and `deploy/keycloak/compose.yaml`.
   - `docs/generated/` (`chatlpt gen-docs`).
   - The tech-debt tracker: MCP for local users, with the three ways to offer it and what would make us pay it.
10. **A free run against the local Keycloak.** `scripts/verify_access.py` loses its Connect checks and gains
    these:
    - a person's id on the website and over MCP is their subject;
    - two people see only their own conversations and jobs;
    - another tenant's person gets nothing;
    - a deployment with its own accounts refuses to start with MCP on.
11. **Two paid jobs, on the owner's go-ahead** (see Money). As one person: a reply on the website and a
    `chatlpt_ask` over MCP. Both are paid from one allocation, whose actor is the subject.
12. **The owner's review of D46.**

## Money

- **Steps 1 to 10 pay nothing.**
- **Step 11 pays for two jobs.** On 16 December a reply cost $0.0003095 retail and $0.000139 to the network.
  Expect about $0.0003 to the network for the two, and stop at $0.05.
- **Step 11 also moves money without spending it.** The person's first paid call allots them
  `CHATLPT_USER_ALLOTMENT_USD` from the grant ($0.25 by default). It stays in their allocation.

## Acceptance

- No setting names the accounts but `LPB_AUTH`. `CHATLPT_SIGN_IN` is read nowhere.
- With a company's accounts, a person's ChatLPT id, the engine's actor id on the website and the engine's actor
  id over MCP are one string: the subject of their token.
- A reply on the website and a `chatlpt_ask` over MCP by one person are paid from one allocation.
- Whoever can sign in can be allotted, also with a subject of 200 characters. Two people whose subjects differ
  only in case each have an account and an allocation of their own.
- No table, route, page or module maps a company account to a user. `issuer_links` and the Connect page are
  gone.
- With its own accounts, a deployment has sign-up, password, Google and GitHub, and each user is paid for
  from their own allocation. With `CHATLPT_MCP_ENABLED` it does not start.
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

2026-12-21 — **No way up from an earlier deployment** (the owner). Out of the plan: the refusal of a set
`CHATLPT_SIGN_IN`, the row a database from before was given at its first start, and a migration that kept
earlier accounts. Three proposed choices are left for review.

2026-12-21 — **Batteries starts on a new database too** (the owner). Out of the plan: the step that listed
and revoked the allocations of earlier test accounts.

2026-12-21 — **The squash comes after the M4 work** (the owner), so it is out of this plan. Step 5 is one new
revision, `0005`, without a `downgrade`.

2026-12-21 — **Two gaps closed in step 4** (the owner), found by reading the plan against the code: a long
subject could sign in and never pay, and two subjects that differ only in case shared one placeholder email.

2026-12-22 — **The squash is done, before this plan** (D47). The first revision is `0100`, so step 5's is `0101`.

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
- **Every deployment is new.** That holds for builder-core, ChatLPT and the inference gateway alike, so no
  database, setting or account from before is carried over. The company accounts there are today are test
  accounts, and start again. Batteries starts on a new database too, so no allocation from before is there
  to move or to revoke.
- **The revisions are squashed after the M4 work, not in this plan.** Then one script makes the database,
  for ChatLPT as for builder-core, and the downgrade code goes. From the M5 release on, a schema change is a
  new revision, written and tested with care.
- **The allotment's reference and the placeholder email carry a hash of the subject** (step 4). The reference
  has to be the same for one person and amount and different for any other, and the placeholder has to be unique;
  neither has to be read. The other choice for the first, refusing a subject of more than 181 characters at
  sign-in, would turn good accounts away, at a limit that moves with the amount.
- **Now, and not after M5.** The evidence for company sign-in is run again on this plan (steps 10 and 11).

Proposed here, for the owner's review:

- **A database records its accounts and its issuer** (step 6). A subject is the person's only within one
  issuer. Pointed at another issuer, a database would give an account, with its history and its allocation, to
  whoever has the same subject there. This guards a new deployment whose issuer is changed later; it is not
  there for an earlier one.
- **An account at the first use over MCP** (step 7). The other choice is to tell the person to open the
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
