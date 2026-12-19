# ChatLPT: a ChatGPT-style chat product on Livepeer

Status: accepted by the owner on 2026-10-19. Decisions are numbered in
[decisions.md](../design-docs/decisions.md).

## Who it is for

An enterprise that wants to give its people a ChatGPT-like assistant while paying the Livepeer
network wholesale for inference, and that needs to know, per user, what the network charged
(wholesale) and what that person was charged (retail).

## Motivation

Public chat products hide two numbers: what the provider paid for the compute and what each
answer costs the customer. ChatLPT shows each person what every reply costs them, and an admin both (D42). It is the reference application
for the livepeer-builder engine in embedded mode, and the reference for building such an app with
coding agents.

## Phase 1

### Accounts

- **Email and password** accounts stored in SQLite. Passwords are hashed with argon2id. Self-signup
  is open (D5).
- **Sign in with Google** (OpenID Connect) and **Sign in with GitHub** (OAuth 2.0; the app reads the
  verified primary email from GitHub's API). Each appears only when its client id and secret are
  configured (D6, D27). A provider sign-in links only into an account whose email a provider
  verified. If a password account already uses that email, the person enters its password to keep
  it, or continues with a new account, which retires the old one (D26).
- **Sign in with the company's own accounts** (plan 13, D43), at any OpenID Connect issuer, when the
  operator sets `CHATLPT_SIGN_IN=company`, in place of all of the above, or `both`, beside it. A person is
  their account at the issuer, never an email: the first sign-in makes a ChatLPT account, and someone who
  wants an existing account's history connects the company account while signed in to it. One deployment
  serves one company; a person of another is refused. It is an example, not a policy
  ([guide](../guides/enterprise-sign-in.md)).
- Sessions are signed, HTTP-only cookies. The browser never holds an engine, payment or admin
  credential.
- Admins are made with `chatlpt make-admin EMAIL`, or the user's id for a company account; signing up or an
  issuer's roles never make an admin (D26).

### Chat

- Looks and behaves like ChatGPT: a conversation sidebar, a composer, Markdown replies with code
  blocks, a stop button (it stops the reading: the server finishes the reply, which is paid for), and a collapsible **Thinking** block when the model returns reasoning (D15).
- One model at a time: the network app `blueclaw/chat/qwen3.8-27b` (Qwen3.8-27B, D40), served by vLLM on an
  approved orchestrator (D8). `CHATLPT_CHAT_APP` selects another. The page names the model its runner
  advertises.
- Replies stream token by token through the engine (D1).
- A reply cut off at the output limit offers **Continue generating** (D24); the continuation is a new
  segment that renders attached to the reply. Each conversation has a **thinking level**, off to high.
  A reply says when earlier turns were left out to fit the model's context.
- The conversation title is the first user message, trimmed. No extra paid call (D16).
- History sent to the model is truncated to fit the runner's context window, derived from the
  model's own `max_model_len` (D14). The system prompt, temperature and output cap are settings.
- **New chat** opens the welcome screen; a conversation is created with its first message.
- Users can rename and delete conversations, one at a time from each chat's "…" menu, or in bulk from
  the profile menu ("Delete chats…": older than 30 days, older than 90 days, or all, by last
  activity, with a confirmation). Deleting removes the messages; usage records remain.
- On a phone the sidebar is a slide-in drawer opened from the header button.

- **Images are model-driven** (D25): the assistant is offered a `generate_image` tool and decides when
  to draw; the app runs `text-to-image` (FLUX.2 [klein] 4B, D37) through the engine, stores the file on the
  volume for `CHATLPT_IMAGE_RETENTION_DAYS`, and the model captions it. Images render inline with
  prompt, size and price (one flat price per picture, D41). No image button in the chat; a picture can be asked
  for in the background on the [Jobs page](#jobs).

- **Voice chat** (plan 09, D32): **Start voice chat** above the composer opens a spoken conversation
  with the network's voice agent (`live/voice-agent`: speech recognition, a language model and speech,
  in one persistent runner). It speaks automatically while on (server voice detection). The user can
  talk over a reply to interrupt it; the reply keeps what was heard and is marked interrupted. Both
  sides' transcripts become the conversation's messages, marked spoken, and the voice continues the
  typed conversation. Asking for a picture runs the same image tool. A call is capped
  (`CHATLPT_VOICE_MAX_CALL_S`) and each user has a daily voice time; the price per minute and its date
  are shown before a call. Hidden unless the operator enabled voice for the account.

### Usage and cost

Every assistant message records:

| Field | Source | Book |
| --- | --- | --- |
| Prompt, completion and reasoning tokens | the runner's `usage` in the final chunk | both |
| **Retail** cost in USD | tokens × Alibaba Cloud Qwen3.8-27B list prices (D4) | retail |
| **Wholesale** (network) cost in USD | the engine's, read by the job id, `pending` until it arrives (D3, D29) | wholesale |

**A user sees tokens and retail, and nothing of wholesale: not on a page, and not in the data behind it. An
admin sees both, on the admin page (D42).**

- The price table lives in the repository with its source URL and the date observed
  ([qwen-pricing](../references/qwen-pricing.md)). Input, cached input, output and thinking-mode
  output are priced separately.
- A conversation shows its running totals. **Usage** in the profile menu shows the user's totals for
  the month: replies, images, tokens and what they cost the user.
- Wholesale is never guessed from retail or the other way around.
- Retail is what the customer pays from the price tables; keeping it above what the network asks is
  the operator's job, not the app's (D38, superseded).

### Jobs

(D44) **Jobs** in the profile menu lists the user's own work, newest first, however it ran:

| How | What | When it ends |
| --- | --- | --- |
| Right away | a chat reply, or a picture the assistant drew | with the reply |
| In the background | a picture asked for on this page | when it is drawn; nobody has to wait |
| Live call | a voice call | when somebody hangs up, or at its limit |

- **A picture in the background:** a form takes the prompt and says the price. It answers at once with the job's
  page. Closing the tab or restarting ChatLPT loses nothing. While it waits it can be cancelled, for nothing.
- **A page for each job**, by its id, which a reload shows again: its state, how and when it ran, its result, what it
  used, what it cost the user, and the engine's reference for support.
- **No result, no guessing.** A job with nothing to show says why: the picture was kept for its time and deleted,
  the chat was deleted, nothing was said in the call, or the model answered with no text.
- **What went wrong** is said in three parts: what it was about, what that means, and what the person can do. The words come from
  the engine's `category` and `recovery`.
- **Cost** is what the user pays, and nothing of the network's (D42). An open job's is "Pending", never $0. Work that gave no
  result is "Not charged". A reply whose runner reported no tokens says so.
- Deleting a chat deletes its text and pictures. Its work stays listed with what it cost.
- Another user's job is not found.

### Other apps

- With MCP on (D39), the profile menu has **Use in other apps**: connect a company account, see which one is
  connected, disconnect it, and copy the address to give Claude Code, ChatGPT or another MCP app.
- `chatlpt_ask(prompt, conversation_id?)` asks a question there, in a new conversation or one of the user's own.
  It answers with the text, links to any pictures (they open in a browser signed in to ChatLPT) and what it cost
  the user. The reply is in the sidebar like any other.
- `chatlpt_conversations()` lists the user's conversations. It is free.
- `chatlpt_usage()` gives the person's own totals for the month, on the website and here, and what they were
  charged. For an admin it adds what the network charged for them. It is free.
- These are the only tools. A user never sees what the network charges.
- Until a company account is connected, every tool answers with the address of the Connect page.
- An account that signs in to the website with its company account is connected already, and the page does
  not disconnect it, or connect it to another account (D43).

### Admin

- A minimal admin page: users, their token totals, retail, network spend (delivered, and failed paid
  work in its own column) and the margin after both (D29).
- Admins can disable a user. There are no quotas in phase 1.

## Phase 2 (not scheduled)

- The agent review loop. (GitHub CI runs since 17 December 2026, D13.)
- Per-user token or dollar quotas.
- File uploads, image input, image editing.
- More models as orchestrators advertise them.

## Constraints

- One container for the app; the payment stack (Clearinghouse Batteries and the node remote signer)
  runs beside it from the same compose file (D10).
- Python 3.12 with uv, FastAPI; React with shadcn/ui served as static files; SQLite for both the app
  and the embedded engine (D11).
- builder-core pinned by commit on its release branch (D2).
