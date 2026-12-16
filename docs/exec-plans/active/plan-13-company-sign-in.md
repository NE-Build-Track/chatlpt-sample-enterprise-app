# Plan 13 — Sign in with a company's own accounts

## Goal

A company's people sign in to ChatLPT's website with the accounts they already have, at any OpenID Connect
issuer, through the engine's access contract, without a change to the engine and without ChatLPT's own
sign-up, password, Google or GitHub (ISS-33, D43). The ticket's guide in builder-core
(`docs/design-docs/m4-guides/iss-33-access-flow-replacement.md`) was written for the builder console. On 15
December the owner made ChatLPT the reference app instead, so this plan follows its intent: the app's default
enrollment replaced by an enterprise's issuer, catalogue, rates and isolation checked under it, written up as
an example and not a policy.

## Scope

- `CHATLPT_SIGN_IN`: `local`, `company` or `both`. The issuer is the engine's (`LPB_JWT_*`); ChatLPT adds its
  client.
- A person is the (issuer, subject) of a checked ID token: the link MCP uses (D39). One tenant per
  deployment; another tenant's person is refused everywhere.
- The login page offers what is on. With `company`, the service refuses every other way in.
- A local Keycloak with a person of another company, and a probe that signs in through its login form.
- Out of scope: signing out at the issuer, admin rights from the issuer's roles, a second issuer at once,
  several tenants in one deployment, and any provider other than the local Keycloak.

## Steps

1. Company sign-in on the website: the round trip, the ID token and its nonce, the tenant claim. Done.
2. Default enrollment off in the service, and the login page. Done.
3. Dave of another company in the realm; `scripts/verify_access.py`; the first run. Done.
4. A security review, with fixes. Done.
5. The guide, this plan, D43 for the owner's review. Done.
6. On top of ISS-34: the jobs pages for a company account, and a second run. Done.
7. The owner's review of D43. Done: accepted 2026-12-16.

## Acceptance

- With `CHATLPT_SIGN_IN=company`, a person of the company signs in at the issuer and lands where they began;
  sign-up, password, Google, GitHub and the claim prompt answer 404 whatever asks.
- A person is found by (issuer, subject) alone. An account with the same email is neither taken nor in the way.
- A person of another tenant gets no account, no session, nothing on the website and nothing over MCP.
- Two people of the company see only their own conversations and jobs, on the website and over MCP.
- A user sees the chat app and its retail price, what they paid, and no field that names a network cost (D42).
- Admin rights come only from `chatlpt make-admin`.
- The engine's source is unchanged: the issuer is described by its own settings.
- The run against the local Keycloak is committed, and pays nothing.

## Progress

2026-12-16 — **Steps 1 to 3 done, nothing paid.** `scripts/verify_access.py` ran against ChatLPT and the
local Keycloak in Docker (services `chatlpt` and `keycloak` only, no signer, clearinghouse or discovery) at
`d87fc3b`: 29 of 29 checks ([evidence](../../references/evidence/2026-12-16-company-sign-in.md)).

2026-12-16 — **Step 4 done: a security review, and three fixes, test first.** Checked and sound: the ID
token's signature, algorithm, issuer, audience, `azp`, times, subject and nonce; state, nonce and PKCE bound
to the browser that began, once; `next` a local path only; a new session cookie at each sign-in, and the
round trip's cookie deleted; no email ever matched, also not by Google or GitHub; default enrollment refused
by the service; another tenant refused at sign-in, at the Connect page and over MCP; no secret, code or token
in logs (uvicorn's access log is off). Fixed:

- An account company sign-in made kept its session for up to 14 days after that sign-in was turned off or
  moved to another issuer. It is now refused at the next request, and over MCP.
- Where only the company's accounts sign in, a password account from before the switch could have its link
  moved to another user, or swap it for another person's account. A link that is somebody's only way in is
  now neither moved nor swapped.
- A password account named `company+…@example.com` counted as a company account, so `make-admin` skipped its
  unverified check. Only the placeholder `company+<id>@invalid`, which sign-up refuses, counts now.

ID tokens also take the engine's `LPB_JWT_LEEWAY_S` now.

2026-12-16 — **Step 5 done.** The [guide](../../guides/enterprise-sign-in.md) has the settings, the exact
rules, what an issuer must issue, and how to check it.

2026-12-16 — **Step 6: rebased onto ISS-34 (plan 12, `4b02ee7`).** No migration of ours: the email of a company
account is read with the user from `issuer_links` (`0003`), so `0004_background_pictures` stays the head. A test
signs in with the company account and uses every jobs route, a colleague gets 404 for each of the person's jobs,
and another tenant's person gets 401 from all of them and no account. `scripts/verify_access.py` also opens the
jobs page and its picture form as alice, and the jobs page as dave.

2026-12-16 — **Step 6 done: the second run, 31 of 31, nothing paid.** At `7324139`, the image built from that tree,
in compose project `chatlpt-iss33` with the services `chatlpt` and `keycloak` alone
([evidence](../../references/evidence/2026-12-16-company-sign-in-on-iss-34.md)). Then, by hand on the same stack,
alice's session cookie across the setting: with `company` her account, jobs and conversations answered 200; with
`local` all three answered 401 ("this account signs in with a company account, not offered here now"); with
`both`, and with `company` again, 200. The stack, its volumes and the image were removed afterwards.

2026-12-16 — **A paid reply from a company account.** With the branch at `8fbeee6` and the local Keycloak, alice signed in through
a browser and one chat reply was paid on the real network: $0.0003095 retail, and $0.000139 to the network, shown only on the
admin page. ChatLPT now also asks the issuer for the `profile` scope, as most send the person's name only then; before that
run, `verify_access.py` passed 31 of 31 with it at `a8d23d3`. A paid `chatlpt_ask` over MCP was not tried.

## Decision log

- **The issuer is the engine's.** ChatLPT reads `LPB_JWT_*`, which the engine already checks, and adds only its
  client. A second set of settings could name another issuer than the one MCP's tokens come from.
- **The ID token is the proof, not userinfo.** Its nonce ties it to the browser that began, and its tenant claim
  is the same one the engine reads from access tokens. Userinfo carries neither for certain.
- **A person is (issuer, subject), never an email.** Matching emails would hand an account to whoever can set an
  address at the issuer, or signed up here with it first. Someone who wants their old account's history connects
  the company account while signed in to it.
- **A company account gets a placeholder email.** The `users` table needs a unique email, and every other way in
  goes by email; `company+<id>@invalid` is one none of them can reach. No migration: the email the issuer sends
  is kept with the link, which existed for MCP.
- **Refused in the service, not only hidden.** With `company`, sign-up, password, Google, GitHub and claims raise
  in `AuthService`, so no route or later route can bring them back.
- **A session lasts while its user still has a way in,** checked on each request: it is how a change of the
  setting takes effect without a restart of every browser. A tenant claim added later is not checked against
  sessions already open: the guide says to change the session secret.
- **A link that is somebody's only way in stays.** Moving it would shut its account out, and swapping it would
  hand the account's history to another person.
- **`make-admin` takes a user's id.** A company account's email proves nothing; the issuer's roles make nobody an
  admin, so admin rights stay ChatLPT's own (D26).
- **One tenant per deployment.** ChatLPT's books, allocation and admin page are one tenant's (D31), so a second
  company needs a second ChatLPT.
- **Keycloak only.** The guide lists what any issuer must issue instead of promising more providers.
