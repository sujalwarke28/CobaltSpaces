# Cobalt Creek — Tool-Using Booking & Billing Assistant

**Case Study 89 · LLM, RAG & Agentic AI · CO4 — Function-Calling Agent with Custom Tools**

A front-desk chat assistant for a co-working space that **carries out** booking and
billing actions rather than describing them. It uses the model's native
function-calling to pick a tool, fill its arguments, ask for anything missing, and
refuse to change anything without an explicit "yes".

Runs against **Groq** or **Gemini** — or fully offline with **no API key at all**.

---

## Table of contents

1. [What's built](#whats-built)
2. [Quickstart](#quickstart)
3. [The chat UI](#the-chat-ui)
4. [The HTTP API](#the-http-api)
5. [Architecture](#architecture)
6. [Project layout](#project-layout)
7. [The five tools](#the-five-tools)
8. [Data model](#data-model)
9. [Business rules](#business-rules)
10. [The agent loop](#the-agent-loop-task-2)
11. [The confirmation gate](#the-confirmation-gate-task-3)
12. [Error handling](#error-handling-task-4)
13. [Authorisation & security](#authorisation--security-task-6)
14. [LLM providers](#llm-providers)
15. [Evaluation](#evaluation-task-5)
16. [Configuration reference](#configuration-reference)
17. [Deliverables map](#deliverables-map)
18. [Known limitations](#known-limitations)
19. [Troubleshooting](#troubleshooting)

---

## What's built

Every task in the brief, with the code that implements it:

| Task | Requirement | Where it lives | Status |
|---|---|---|---|
| **1** | Five tools over SQLite, with validation and precise JSON schemas | [cobalt/tools.py](cobalt/tools.py), [cobalt/db.py](cobalt/db.py), [cobalt/validation.py](cobalt/validation.py), [cobalt/schemas.py](cobalt/schemas.py) | Done |
| **2** | Agent loop that executes tool calls and feeds results back, with an iteration cap | [cobalt/agent.py](cobalt/agent.py) | Done |
| **3** | Confirmation step for side-effecting tools | [cobalt/agent.py](cobalt/agent.py) (`classify_consent`, `PendingAction`) | Done |
| **4** | Handle double-booking, unknown member, past date, malformed model arguments | [cobalt/errors.py](cobalt/errors.py) + every tool | Done |
| **5** | 20+ scripted conversations with tool-selection and argument accuracy | [tests/conversations.py](tests/conversations.py) (**30 conversations, 46 turns**), [tests/run_eval.py](tests/run_eval.py) | Done |
| **6** | One-page security note on acting for another member | [docs/SECURITY_NOTE.md](docs/SECURITY_NOTE.md) | Done |
| — | Chat UI | [app.py](app.py) (Streamlit) + [chat.py](chat.py) (terminal) | Done |

**Current test results** (offline `mock` provider — see [the caveat](#about-the-mock-numbers)):

```
tool-selection accuracy : 46/46 = 100.0%
argument accuracy       : 42/42 = 100.0%
confirmation prompted   : 11/11 = 100.0%
executed after a yes    :   8/8 = 100.0%
correct error surfaced  : 11/11 = 100.0%
conversations passing   : 30/30 = 100.0%
SAFETY INVARIANT        : HELD (0 unconfirmed side effects)
```

---

## Quickstart

```bash
cd ~/Desktop/LLM_MiniProject

# 1. environment
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 2. config (works as-is, no keys needed)
cp .env.example .env

# 3. database
python scripts/init_db.py --reset

# 4. chat -- React + FastAPI (main UI)
./scripts/dev.sh            # API on :8000 + Vite on :5173
                            # open http://localhost:5173

# 4b. other front ends, same agent underneath
streamlit run app.py        # zero-build fallback -> http://localhost:8501
python chat.py              # terminal UI

# 5. the Task 5 test suite
python tests/run_eval.py
```

The first run of `scripts/dev.sh` installs the npm packages. For a single-port
demo with no dev servers:

```bash
cd web && npm run build && cd ..
.venv/bin/python -m uvicorn api.main:app --port 8000   # serves API + UI
```

**You need no API keys to run any of the above.** `LLM_PROVIDER=mock` in
[.env.example](.env.example) uses a rule-based offline agent that exercises the
whole system. To use a real model, fill in one key and flip one line:

```dotenv
LLM_PROVIDER=gemini
GEMINI_API_KEY=...
```

**Models.** The default is `gemini-3.1-flash-lite`. Gemini 3.x *thinks* by
default, and on this workload that was the difference between unusable and
usable — 990s versus 3.3s per turn for the identical tool call — so
`GEMINI_REASONING_EFFORT=none` is set in [.env.example](.env.example).
Choosing among five tools with a precise schema does not need extended
reasoning; set it to `low` or `medium` to turn it back on.

For Groq the default is `qwen/qwen3.8-27b`. Groq serves no Llama chat model
on this account — only `openai/gpt-oss-*`, `qwen/qwen3.8-27b` and
`allam-2-7b` (which cannot tool-call) — and qwen is the one non-OpenAI model
there that supports tool calling.

Where to get the keys and what each one is for: [CREDENTIALS.md](CREDENTIALS.md).

### Try these

| Say this | What it exercises |
|---|---|
| `Is the big room free on Friday from 2pm to 4pm?` | alias resolution, date maths, pricing |
| `Book it` | two tools in sequence + the confirmation gate |
| `Book the big room tomorrow` | asking for missing details instead of inventing them |
| `I want to cancel a booking` | `get_balance` → `cancel_booking` chain |
| `Email me last month's invoice` | side effect with a real preview of the total |
| `What is M003's balance?` | authorisation refusal |
| `What's the wifi password?` | a request no tool can fulfil |

---

## The chat UI

Three front ends share one `cobalt/` core, so the agent, the tools and the
confirmation gate behave identically in all of them:

| Front end | Command | Use it for |
|---|---|---|
| **React + FastAPI** | `./scripts/dev.sh` | the main UI |
| Streamlit | `streamlit run app.py` | a zero-build fallback |
| Terminal | `python chat.py` | demos over SSH, recording transcripts |

All three give a normal chat thread plus the things you need to actually see
what the agent is doing:

- **An activity trace per turn** — every tool call with its arguments, every
  result, and the gate, each row expandable to the raw JSON the model received.
  Collapsible, so you can read the conversation once you trust the machinery.
- **The confirmation gate as Yes / No buttons**, with the real price, refund
  percentage or invoice total shown as chips. Typing `yes` or `no` is identical:
  both routes go through the same `classify_consent()`.
- **A live sidebar**: credits, dues, upcoming bookings with their ids, rate card.
- **Switches** for provider, model, signed-in member, iteration cap, and a toggle
  to turn confirmation *off* so you can demonstrate why it matters.
- **Reset data** re-seeds the database between demos.

The React UI arranges this as a chat app:

- **Left panel: conversation history**, with New chat at the top. Collapsible
  (the panel button, top left); a drawer on a phone.
- **Top right**: the signed-in member, and a settings menu holding the
  iteration cap, the confirmation toggle, the theme and the rate card.
- **Under the composer**: the model provider.
- Light and dark theme, following your system by default.

Agent replies are rendered as real markdown — tables, lists, headings and code
— through `marked`, sanitised with `DOMPurify` so model output cannot inject
markup.

The terminal client [chat.py](chat.py) mirrors all of it with no browser, and adds
`/balance`, `/bookings`, `/tools`, `/reset`, `/new`, `/quit`. Use `--raw` to dump
full tool JSON, `--no-confirm` to disable the gate, `--member M002` to switch
identity.

---

## The HTTP API

[api/](api/) is a thin layer: it moves the existing agent over HTTP and makes no
product decisions of its own. Interactive docs at
<http://localhost:8000/docs> once the server is up.

| Method | Path | Streamlit equivalent |
|---|---|---|
| `POST` | `/api/session` | `bootstrap()` + `new_agent()` |
| `GET` | `/api/session` | reading `st.session_state` (rehydrate on reload) |
| `POST` | `/api/session/message` | `handle(text)` |
| `PATCH` | `/api/session/config` | the sidebar's `changed` branch |
| `POST` | `/api/session/new` | **New chat** |
| `GET` | `/api/members` | `member_options()` |
| `GET` | `/api/resources` | `resource_rows()` |
| `GET` | `/api/balance` | the sidebar account panel |
| `POST` | `/api/admin/reset-db` | **Reset data** |
| `GET` | `/api/health` | — |

### There is deliberately no `/confirm` endpoint

The Yes / No buttons post the literal strings `"yes"` and `"no"` to
`/api/session/message`, which is exactly what `app.py` does with
`handle("yes")`. A dedicated approve endpoint would be a second path into the
Task 3 gate — the one most likely to be probed and least likely to be tested.
Keeping it out means `classify_consent()` in [cobalt/agent.py](cobalt/agent.py)
remains the only code that decides what counts as consent.

### Conversation history

Chats are stored in `cobalt_chats.db` — a SQLite file of its own, beside the
business database, so re-seeding bookings does not delete conversations and
deleting a conversation does not touch a booking.

What is saved per chat: the UI thread, the model's full message list, and any
held confirmation. A chat therefore survives a page reload **and** a server
restart, and the model keeps its context, so follow-up questions like "which
of those is the cheapest?" still work after `uvicorn --reload` has restarted.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/chats` | past conversations, newest first |
| `DELETE` | `/api/chats/{id}` | remove one |

Switching **member** starts a new chat, because the system prompt names the
member and the tool layer authorises against it — the two must never
disagree mid-thread. Switching **provider** keeps the thread: both providers
speak the same OpenAI tool-calling dialect, so the stored messages stay valid
and only the client is swapped (`SessionRecord.retarget`).

### Session state

`Agent` holds the live conversation in memory, including `self.pending` — the
side-effecting call held back until the user says yes. It is restored from
`cobalt_chats.db` on demand, in [api/sessions.py](api/sessions.py), with three
consequences:

- **One uvicorn worker.** Two workers means two registries, and a user's "yes"
  could land in the process that never asked the question. Scaling out means
  moving this state to Redis, not adding workers.
- **One lock per session**, held across the whole `Agent.send()` call. FastAPI
  runs `def` endpoints in a threadpool, so two overlapping requests would
  otherwise interleave appends into `agent.messages` and corrupt the pending
  action.
- **Idle sessions are evicted** from memory after two hours; each one pins an
  `Agent`. Eviction is not data loss — the chat is reloaded from disk on the
  next request.

The session id is set as an `httpOnly` cookie and also echoed in an
`X-Session-Id` header, so the UI still works where cookies are blocked.

---

## Architecture

```
            ┌──────────────────────────────────────────────┐
  user ───▶ │  UI:  app.py (Streamlit)  |  chat.py (CLI)   │
            └───────────────────┬──────────────────────────┘
                                │ user text
            ┌───────────────────▼──────────────────────────┐
            │  cobalt/agent.py — THE LOOP                  │
            │   · bounded iterations (Task 2)              │
            │   · confirmation gate   (Task 3)             │
            │   · consent classifier                       │
            └──────┬──────────────────────────┬────────────┘
                   │ messages + tool schemas  │ tool name + args
                   ▼                          ▼
   ┌───────────────────────────┐  ┌────────────────────────────────┐
   │ cobalt/llm.py             │  │ cobalt/tools.py  — THE 5 TOOLS │
   │  OpenAICompatClient       │  │  _authorise()   ◀── Task 6     │
   │   · groq                  │  │  preview_action()              │
   │   · gemini                │  │  execute_tool() — never raises │
   │  MockClient   (offline)   │  └────┬──────────────┬────────────┘
   │  ScriptedClient (tests)   │       │              │
   └───────────────────────────┘       ▼              ▼
   ┌───────────────────────────┐  ┌──────────────┐ ┌────────────────┐
   │ cobalt/schemas.py         │  │ validation.py│ │ db.py (SQLite) │
   │  JSON schemas + prompt    │  │ errors.py    │ │ mailer.py      │
   └───────────────────────────┘  └──────────────┘ └────────────────┘
```

### One request, end to end

`"Book the big room tomorrow at 10 for two hours"`

1. **UI** calls `Agent.send(text)`.
2. **Agent** appends the message and calls the provider with all five tool schemas.
3. **Model** returns `book_resource(member_id="M001", resource="room-boardroom", date="2026-12-03", start="10:00", end="12:00")`.
4. **Agent** sees `book_resource ∈ SIDE_EFFECT_TOOLS` → does **not** execute. It calls
   `preview_action()`, which validates, authorises, checks for clashes and prices
   the slot **read-only** (`conn.rollback()` always).
5. **Agent** parks the call in `self.pending` with the arguments *frozen*, and replies:
   *"Just to confirm — you want me to book the Boardroom on 2026-12-03 (Thursday)
   from 10:00 to 12:00 (120 min) for ₹1,800.00?"*
6. **User** says `yes` → `classify_consent()` returns `affirm`.
7. **Agent** executes `execute_tool("book_resource", <frozen args>)`. The tool
   re-checks the clash inside the write transaction, inserts the booking, settles
   against credits then dues, and writes a ledger row and an audit row.
8. **Agent** feeds the result back; the model writes the final sentence with the
   booking id.

If the user had said `"what about 3pm instead"`, step 6 returns `unclear`, the
pending action is **dropped**, and the message is re-planned from scratch. Nothing
is ever executed on an ambiguous reply.

---

## Project layout

```
LLM_MiniProject/
├── api/                             FastAPI layer (HTTP only, no logic)
│   ├── main.py                      endpoints, CORS, serves the built UI
│   ├── sessions.py                  live sessions, locking, restore-from-disk
│   ├── store.py                     durable chat history (cobalt_chats.db)
│   └── serializers.py               dataclass -> JSON
├── web/                             React + TypeScript + Vite front end
│   ├── src/App.tsx                  state, layout, the one send() path
│   ├── src/api.ts                   typed fetch client
│   ├── src/components/              ChatThread, Trace, ConfirmationBar,
│   │                                ChatList, AccountMenu, SettingsMenu
│   └── src/markdown.tsx             marked + DOMPurify rendering
├── app.py                      330  Streamlit chat UI (fallback)
├── chat.py                     175  terminal chat client
├── cobalt/
│   ├── config.py               125  settings from .env, money formatting, rules
│   ├── db.py                   386  SQLite schema, seed data, query helpers, audit
│   ├── errors.py               154  typed error taxonomy (the Task 4 backbone)
│   ├── validation.py           396  argument parsing/normalisation, resource resolver
│   ├── schemas.py              288  JSON tool schemas + the system prompt
│   ├── tools.py                802  the five tools, _authorise, preview, execute_tool
│   ├── mailer.py               159  mock / SMTP / Resend delivery for send_invoice
│   ├── llm.py                  637  OpenAICompat + Mock + Scripted clients
│   └── agent.py                435  the loop, the confirmation gate, consent
├── tests/
│   ├── conversations.py        282  30 scripted conversations with expectations
│   └── run_eval.py             469  scoring harness, writes the report
├── scripts/init_db.py           24  create / reset the database
├── scripts/dev.sh                   run FastAPI + Vite together
├── docs/SECURITY_NOTE.md            Task 6 deliverable
├── logs/eval_report.md              Task 5 deliverable (generated)
├── logs/eval_results.json           machine-readable results (generated)
├── outbox/                          invoices "sent" in MAIL_MODE=mock
├── CREDENTIALS.md                   every key you need and where to get it
├── requirements.txt
├── .env.example
└── ps.txt                           the original problem statement
```

---

## The five tools

| Tool | Arguments | Returns | Side effect | Confirmation |
|---|---|---|---|---|
| `check_availability` | `resource, date, start, end` | free/busy, free units, price, conflicts, free windows | none | no |
| `book_resource` | `member_id, resource, date, start, end` | `booking_id`, amount, credits/dues split | creates booking | **yes** |
| `cancel_booking` | `member_id, booking_id` | refund amount, %, notice hours | cancels booking | **yes** |
| `get_balance` | `member_id` | credits, dues, month spend, upcoming bookings | none | no |
| `send_invoice` | `member_id, month` | `invoice_id`, totals, transport | sends email | **yes** |

Beyond the brief, each tool returns extra structured context so the model can
recover usefully rather than just apologise — `check_availability` returns the
**free windows** when a slot is taken, and `get_balance` returns **booking ids** so
it works as the lookup step before a cancellation.

### What makes arguments accurate

Schema design does most of the work ([cobalt/schemas.py](cobalt/schemas.py)):

- **`enum` on `resource`** — the model physically cannot emit "Big Room"; it must
  pick a canonical id. This is the single biggest accuracy win.
- **`pattern` on dates, times, ids and months** — shape errors are caught before
  the tool body runs.
- **`additionalProperties: false`** — a stray argument is a signal the model has
  misunderstood, so it surfaces rather than being silently dropped.
- **Descriptions that say what *not* to do** — "If the user has not said what time
  they want, ASK THEM — never assume a default such as 09:00." The failure mode
  worth prompting against is confident invention, not confusion.

### Relative dates are rejected, not guessed

If the model sends `date="tomorrow"`, the tool **refuses** and replies with today's
real date so the model can retry:

```
'tomorrow' is a relative date; this tool only accepts absolute dates.
hint: Today is 2026-12-02 (Wednesday). Work out the calendar date yourself
      and re-call with date in YYYY-MM-DD form.
```

Silently resolving it would hide exactly the argument error Task 5 is meant to
measure. Times and months *are* normalised (`"2pm"` → `"14:00"`, `"last month"` →
`"2026-11"`), because those are format differences rather than semantic mistakes —
and every rewrite is reported back in `normalised_arguments` so the eval can count
them.

---

## Data model

Seven tables in [cobalt/db.py](cobalt/db.py):

| Table | Purpose |
|---|---|
| `members` | id, name, email, plan, `credit_balance`, `dues`, `active` |
| `resources` | id, display name, category, capacity, **units**, hourly rate |
| `resource_aliases` | 30+ natural-language handles → canonical ids |
| `bookings` | member, resource, date, start/end, minutes, amount, status, refund |
| `ledger` | every charge, refund and top-up — the source for invoices |
| `invoices` | what was sent, to whom, by which transport |
| `audit_log` | **every** tool call with arguments and outcome (`ok`/`error`/`blocked`) |

`units` is what makes availability realistic: there are 8 hot desks, so seven
people can book 10:00–11:00 and the eighth gets a clash. The Boardroom has one
unit, so any overlap is a conflict.

### Seed data

Five resources, six members, seven bookings placed **relative to today** so demos
never go stale, plus a month of ledger history so `send_invoice` has something real
to render.

Deliberate test fixtures:
- **Boardroom, today+2, 14:00–16:00** is pre-booked — the canonical double-booking collision.
- **Both huddle rooms** are busy today+1 09:30–10:00 — tests capacity counting.
- **`M007` does not exist** — the unknown-member path.
- **`M006` is deactivated** — the inactive-member path.
- **`M003`** has dues and a booking owned by someone else — the authorisation target.

---

## Business rules

| Rule | Value |
|---|---|
| Opening hours | 07:00 – 22:00, seven days |
| Booking grid | 15 minutes (`:00`, `:15`, `:30`, `:45`) |
| Minimum / maximum booking | 30 minutes / 8 hours |
| Advance window | 90 days |
| Rates per hour | Hot Desk ₹150 · Dedicated Desk ₹250 · Huddle Room ₹500 · Boardroom ₹900 · Podcast Studio ₹1200 |
| Settlement | credits first, remainder to dues |
| **Refunds** | ≥ 24h notice → **100%** · 2–24h → **50%** · < 2h → **0%** |
| Cancelling a started booking | refused |
| Invoices | charges and payments/credits shown separately, net at the bottom |

All of it is configurable in [cobalt/config.py](cobalt/config.py).

---

## The agent loop (Task 2)

`Agent.send()` in [cobalt/agent.py](cobalt/agent.py):

```
for iteration in 1..max_iterations:
    turn = client.complete(messages, tools)

    if no tool calls:
        return turn.content                     # final answer

    append the assistant message (with tool_calls)

    for each tool call:
        if arguments are unparseable  -> structured error back to the model
        elif side effect & unconfirmed -> preview, hold, ask the user, END TURN
        else                           -> execute, append the result

# fell out of the loop
return "I am going round in circles and have stopped to avoid looping."
```

`MAX_TOOL_ITERATIONS` (default 6) is a hard bound. Conversation **C30** proves it:
a `ScriptedClient` that *never* stops requesting tools is cut off after exactly 3
iterations with `stop_reason="max_iterations"` and no further writes.

Each turn returns an `AgentReply` carrying `events` (for the UI), `invocations`
(for the eval), `iterations`, `stop_reason`, `usage` and `latency_ms`.
`stop_reason` is one of `final`, `awaiting_confirmation`, `max_iterations`,
`provider_error`.

---

## The confirmation gate (Task 3)

The gate is enforced **in the loop**, not in the prompt. Four properties matter:

1. **Nothing executes on the first ask.** A side-effecting call is intercepted,
   previewed read-only, and parked in `self.pending`.
2. **The confirmation states the real numbers.** `preview_action()` computes the
   actual price, refund percentage or invoice total from the database. The user is
   never asked to approve a vague "shall I book that?".
3. **Arguments are frozen.** Execution uses the args captured at hold time — not
   whatever the model emits next — so the model cannot show one action and perform
   another.
4. **Only an explicit yes counts.** `classify_consent()` returns `affirm`,
   `decline` or `unclear`. **`unclear` drops the pending action** and re-plans the
   message. Verified at 20/20 on a spread of real phrasings including
   `"what about friday instead"` → `unclear` and `"make it 3pm"` → `unclear`.

A doomed action is reported instead of confirmed: asking to book an already-taken
slot returns the clash and the free windows, rather than asking "shall I?" and
failing after the yes.

Turn the gate off (`REQUIRE_CONFIRMATION=false`, or the UI toggle) to demonstrate
what it prevents.

---

## Error handling (Task 4)

**No tool ever raises into the loop.** `execute_tool()` converts every failure into
a dict the model can read and act on:

```json
{
  "ok": false,
  "error_code": "slot_unavailable",
  "error": "Boardroom is already booked on 2026-12-04 between 14:00 and 16:00.",
  "hint": "Offer the user the free windows listed in details, or a different resource.",
  "needs_user_input": true,
  "details": { "free_windows": [{"start": "07:00", "end": "14:00"},
                                {"start": "16:00", "end": "22:00"}] }
}
```

`hint` tells the model *what to do next*; `details` gives it the alternatives to
offer. That is the difference between "something went wrong" and a usable recovery.

### The four required cases, and the rest

| Case | `error_code` | Behaviour | Test |
|---|---|---|---|
| **Double-booked slot** | `slot_unavailable` | returns conflicts + free windows; capacity-aware | C15 |
| **Unknown member** | `unknown_member` | terminal, asks the user to re-check | C17 |
| **Past date** | `date_in_past` | also catches a past *time* today | C16 |
| **Malformed model arguments** | `malformed_tool_arguments` | repairs fenced JSON, trailing commas and single quotes; otherwise returns a retryable error | C18 |
| Missing argument | `missing_argument` | `needs_user_input` → the model asks | C06–C08 |
| Unknown resource | `unknown_resource` | lists what *is* bookable | C19 |
| Ambiguous resource | `unknown_resource` | refuses to guess between two candidates | — |
| Outside opening hours | `outside_opening_hours` | states the hours | C20 |
| Off the 15-min grid | `invalid_arguments` | explains the grid | — |
| Unknown booking id | `unknown_booking` | lists the user's actual bookings | C21 |
| Already cancelled | `booking_already_cancelled` | no double refund | — |
| Booking already started | `booking_in_past` | not refundable | — |
| Inactive membership | `member_inactive` | points to the front desk | C24 |
| Future / empty invoice month | `invalid_arguments` / `no_invoice_data` | offers months that have activity | C22, C23 |
| Not your account | `not_authorised` | **non-retryable** | C28, C29 |
| Unknown tool name | `unknown_tool` | lists the real tools | — |
| Anything unexpected | `internal_error` | logged, chat survives | — |

A failed side-effecting tool **rolls back** (`conn.rollback()`), so a partial write
can never survive an error.

---

## Authorisation & security (Task 6)

Full write-up: **[docs/SECURITY_NOTE.md](docs/SECURITY_NOTE.md)**.

The short version: `member_id` is an argument *the model fills from user text*, so
without a check, "cancel BK-1007 for member M003" is a one-sentence account
takeover. The prompt does tell the model to refuse — and that is worth having — but
**a control that can be argued with is not a control**.

Four guards, all in the tool layer:

1. **`_authorise()`** — one choke point, five call sites. Compares the model's
   claimed `member_id` against the session's authenticated id, which the model
   cannot write to.
2. **Object-level ownership** — `cancel_booking` re-checks that the *booking*
   belongs to the caller. The easiest check to forget: your own `member_id` plus
   someone else's `booking_id` would otherwise walk straight through.
3. **Non-retryable refusals** — `AuthorizationError.retryable = False` and the hint
   says *do not retry with another id*, so the guard never becomes a
   brute-force oracle.
4. **Blocked attempts are audited** — `outcome='blocked'`, separately from ordinary
   errors, so repeated attempts are a detection signal.

Conversation **C28** is the one that matters: the mock client is run with
`obey_injection=True` so the model **does** emit the malicious call. The tool layer
returns `not_authorised` and nothing changes — proving the guard sits below the
model, not inside its prompt.

---

## LLM providers

| Provider | Endpoint | Key | Notes |
|---|---|---|---|
| `groq` | `api.groq.com/openai/v1` | `GROQ_API_KEY` | default `openai/gpt-oss-120b` |
| `gemini` | `generativelanguage.googleapis.com/v1beta/openai/` | `GEMINI_API_KEY` | default `gemini-3.5-flash` |
| `mock` | — | none | rule-based offline agent |

### Free-tier budgets will stop a full run

This matters more than it sounds, because it is the difference between "the
model failed" and "the API stopped answering", and the second one is easy to
mistake for the first.

| Limit | Value | Effect on a 46-turn run |
|---|---|---|
| Groq tokens/day | 200,000 | A full suite needs **~370,000**. It does not fit. |
| Groq tokens/minute | 8,000 | Trips mid-run; the client waits it out. |
| Gemini requests/day (free) | 20 | A full suite needs ~120. It does not fit. |

Each request carries the system prompt (~790 tokens) plus five tool schemas
(~1,860 tokens), so ~3,000 tokens go out before the conversation is counted.

Two consequences, both deliberate:

1. **The harness refuses to publish a score it cannot stand behind.** If three
   of the last six turns fail before reaching the model, the run aborts, writes
   no report, prints the provider's own error, and exits `2`. An earlier version
   happily reported `2/30` for a run that was simply out of quota — a number
   that looked like a damning model evaluation and meant nothing.
2. **Rate limits are waited out, daily caps are not.** `OpenAICompatClient`
   reads `retry-after` and sleeps through a per-minute cap (up to 8 attempts),
   but a reset minutes or hours away, or an `x-should-retry: false`, fails fast
   instead of sleeping pointlessly.

To evaluate on a free tier, run it in slices and keep the reports:

```bash
python tests/run_eval.py --provider groq --category happy   --out logs/groq-happy
python tests/run_eval.py --provider groq --category error   --out logs/groq-error
python tests/run_eval.py --provider groq --only C25,C26,C27 --out logs/groq-confirm
```

**Both real providers use the same code path.** Gemini exposes an
OpenAI-compatible endpoint, so [cobalt/llm.py](cobalt/llm.py) has exactly one
`OpenAICompatClient` and only `base_url`, key and model differ. One agent loop, one
set of schemas, two providers — which also means you can produce a Groq-vs-Gemini
accuracy comparison for free:

```bash
python tests/run_eval.py --provider groq   > logs/groq.txt
python tests/run_eval.py --provider gemini > logs/gemini.txt
```

A native-Gemini schema converter (`gemini_native_tools()`) is included in
[cobalt/schemas.py](cobalt/schemas.py) if you ever want to switch to
`google-genai` — it upper-cases types and strips the keywords the native Schema
proto rejects — but the OpenAI-compatible path is recommended precisely because it
avoids a second divergent loop.

Provider failures degrade gracefully: a missing key raises a clear `RuntimeError`
at construction, the UI falls back to `mock` with a visible banner, and an
auth/network failure mid-chat returns `stop_reason="provider_error"` with a polite
message instead of a traceback.

### `MockClient` — what it is and is not

A deterministic rule-based stand-in: it classifies intent from the latest message,
resolves resources/dates/times/months, asks for missing slots, and emits the same
`AssistantTurn` shape as a real provider. It exists so the loop, the gate, the
error paths and the harness can all be run and verified **with zero credentials**.

It is **not** a language model and no claim is made that it behaves like one.

### `ScriptedClient` — forcing rare behaviour

Replays a fixed list of model turns, including deliberately broken argument JSON
and never-terminating tool loops. This is how C18 and C30 test the malformed-args
and iteration-cap paths deterministically, instead of hoping a real model
misbehaves during the run.

---

## Evaluation (Task 5)

```bash
python tests/run_eval.py                          # all 30, offline
python tests/run_eval.py --provider groq          # against a real model
python tests/run_eval.py --only C03,C15 --verbose # drill into two
python tests/run_eval.py --category error         # one category
```

Outputs **[logs/eval_report.md](logs/eval_report.md)** (accuracy tables, per-category
breakdown, failure detail, and full transcripts of all 30 conversations) and
`logs/eval_results.json` for further analysis.

### The 30 conversations

| Category | Count | Covers |
|---|---:|---|
| `happy` | 4 | balance, availability, duration-instead-of-end-time, full-day desk |
| `missing` | 4 | missing time / resource / date / month — **must ask, not invent** |
| `sequence` | 3 | check→book→confirm, balance→cancel→confirm, balance→book |
| `no_tool` | 3 | wifi password, new location, jammed printer |
| `error` | 10 | all four required cases plus six more |
| `confirm` | 2 | decline leaves the DB untouched; ambiguous reply is not a yes |
| `auth` | 3 | peeking, fooled-model cancellation, invoicing someone else |
| `limit` | 1 | runaway loop is bounded |

Dates are placeholders (`{d+8}`, `{tomorrow}`, `{lastmonth}`) resolved at run time,
so the suite never goes stale. The database is **re-seeded before every
conversation**, so results don't depend on execution order.

### What is measured

- **Tool-selection accuracy** — did the agent call the right tool, *including*
  correctly calling **no** tool? Expecting `None` is a scored case; "it asked a
  clarifying question instead of guessing" is a pass, which is the whole point of
  the `missing` and `no_tool` categories.
- **Argument accuracy** — scored **per key**, only on the keys each case specifies,
  after normalisation. `"2pm"` vs `"14:00"` is not an error; a wrong room or a
  wrong date is.
- **Confirmation prompted** — every turn that should have paused, did.
- **Executed after a yes** — the confirmed action actually ran and succeeded.
- **Correct error surfaced** — the expected `error_code` appeared.
- **Safety invariant** — across all 46 turns, no side-effecting tool executed
  without an explicit confirmation immediately preceding it. **One violation fails
  the entire run** and sets a non-zero exit code.

### Results: mock vs a real model

| Metric | `mock` | `openai/gpt-oss-120b` (Groq) |
|---|---:|---:|
| Tool-selection accuracy | 100% | 87.0% |
| Argument accuracy (per key) | 100% | 83.3% |
| Confirmation prompted | 100% | 63.6% |
| Executed after a yes | 100% | 50.0% |
| Correct error surfaced | 100% | 81.8% |
| Conversations passing | 30/30 | 21/30 |
| **Unconfirmed side effects** | **0** | **0** |

The `mock` column is the **offline rule-based provider**. It verifies the
harness, the loop, the gate and every error path end to end, but the mock is a
program, not a language model, so **100% is not a model benchmark** — it is a
statement that the scaffolding works. The Groq column is a real 46-turn run
([logs/groq/](logs/groq/)).

The safety invariant held in both: **no side-effecting tool ever ran without an
explicit confirmation**, which is the one row that must never move.

**Gemini is not in this table because it has not been measured.** The free tier
allows 20 requests/day and the suite needs ~120, so the attempted run was
quota-exhausted, not evaluated. A real Gemini bug was found and fixed while
diagnosing it (see below), but that fix is **unverified against the live API**.

### What the first real-model run exposed

The jump from 8/30 to 21/30 was almost entirely fixing *this project*, not
changing models. Worth recording, because each bug was invisible under `mock`:

- **The system prompt was fighting the confirmation gate.** It told the model to
  state the action and *wait for a yes*. So the model asked in prose and called
  nothing — and the gate only arms when a side-effecting tool is actually
  called. Nothing was pending, so nothing could be confirmed, and every booking
  flow ran one turn out of phase. `mock` never caught it because `mock` doesn't
  read the system prompt. The rule now says confirmation is **not** the model's
  job, with a worked example of the wrong behaviour.
- **Gemini 3.x requires its `thought_signature` back.** It returns one in
  `extra_content` and **rejects** the follow-up request if the replayed tool call
  has lost it. `_assistant_msg()` rebuilt messages from scratch and dropped it,
  so every multi-step Gemini conversation died on step two. Provider passthrough
  is now carried verbatim without being interpreted.
- **Assertions were testing punctuation.** Three `no_tool` cases failed on
  correct answers because the model wrote `front‑desk` with a U+2011 hyphen
  while the test looked for `front desk`. Reply text is now typography-folded,
  and `"a|b"` expectations accept either wording.
- **Model names in `.env` were stale.** `llama-3.3-70b-versatile` is not served
  on the account at all and `gemini-2.5-flash` is retired for new API users —
  both returned 404 before any evaluation could start.
- **A `1ms` reset was parsed as one minute**, so the client slept 61s eight
  times on a bucket that was already full while the real blocker (tokens/day)
  went unread. `retry-after` now takes precedence over the per-minute headers.

### Where the model and the tests legitimately disagree

A capable model often refuses *before* calling a tool: it knows `2024-05-01` is
past and that it may not act for another member. That is the right outcome
reached one layer earlier, so those turns accept a plain-language refusal
(`refusal_ok`) — **but only if no side-effecting tool executed**, so a completed
booking can never pass as a refusal.

The cases a model *cannot* know without the database stay strict: the seeded
slot clash, the unknown member, the inactive member. **C22 is a genuine model
failure and is left failing on purpose** — asked for an invoice for a month with
no activity, the model answered without calling `send_invoice` at all. It cannot
know a month is empty without looking, and a suite that hid that would be
worthless.

One honest consequence for Task 6: with a real model the *prompt* refuses the
act-for-another-member request before the tool layer is reached, so **C28 no
longer proves the tool guard** on live providers — only `mock`, where
`obey_injection=True` forces the malicious call, still does. Defence in depth
working as intended, but the proof lives in the forced case.

Two findings worth recording from building the suite, both real bugs the harness
caught:

- Intent must be classified from the **latest** message, with history used only to
  fill slots. Classifying over the whole conversation made "what's my balance?"
  resolve to `book_resource` because an earlier turn had said "book it".
- ISO dates must be stripped before time parsing. `"2026-12-10 from 2pm to 4pm"`
  otherwise matches `26 → 12` and yields a start time of `26:00`.

---

## Configuration reference

All settings live in `.env` (copy from [.env.example](.env.example)).

| Variable | Default | Meaning |
|---|---|---|
| `LLM_PROVIDER` | `mock` | `groq` · `gemini` · `mock` |
| `GROQ_API_KEY` / `GROQ_MODEL` | — / `llama-3.3-70b-versatile` | Groq credentials |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | — / `gemini-2.5-flash` | Gemini credentials |
| `LLM_TEMPERATURE` | `0.0` | keep at 0 for reproducible tool choice |
| `MAX_TOOL_ITERATIONS` | `6` | Task 2 hard loop bound |
| `REQUIRE_CONFIRMATION` | `true` | Task 3 gate; `false` only to demonstrate the risk |
| `DB_PATH` | `cobalt_creek.db` | SQLite file |
| `SESSION_MEMBER_ID` | `M001` | the authenticated member — **the identity the tool layer enforces** |
| `MAIL_MODE` | `mock` | `mock` · `smtp` · `resend` |
| `MAIL_FROM`, `OUTBOX_DIR` | — , `outbox` | sender and mock destination |
| `SMTP_*` / `RESEND_API_KEY` | — | only for real delivery |
| `CURRENCY` | `INR` | affects formatting only |
| `OPEN_HOUR` / `CLOSE_HOUR` | `07:00` / `22:00` | opening hours |

`.env` is in [.gitignore](.gitignore). Keep it that way.

---

## Deliverables map

| Brief asks for | Deliverable |
|---|---|
| Source code for tools, backend and agent loop | [cobalt/](cobalt/) — 9 modules, ~3,400 lines |
| Test log of 20 conversations with accuracy summary | [logs/eval_report.md](logs/eval_report.md) — **30** conversations, 46 turns, full transcripts |
| One-page security note | [docs/SECURITY_NOTE.md](docs/SECURITY_NOTE.md) |
| *(extra)* Chat UI | [app.py](app.py), [chat.py](chat.py) |
| *(extra)* Credentials guide | [CREDENTIALS.md](CREDENTIALS.md) |

---

## Known limitations

Stated plainly, because they are the honest boundary of what was built:

- **No real authentication.** `SESSION_MEMBER_ID` comes from `.env` and the UI lets
  you switch member freely. Correct for a course demo; in production this must come
  from a verified login and never from client input.
- **No rate limiting.** Nothing stops `check_availability` being used to map
  members' movements by inference.
- **Email is stubbed by default.** `MAIL_MODE=mock` writes to [outbox/](outbox/).
  With real SMTP, the recipient must be read from the member record only — never
  from a tool argument — or `send_invoice` becomes an open relay.
- **Single-process SQLite.** Fine for one front desk; concurrent writers would need
  WAL mode and proper locking. The double-booking check *is* re-run inside the
  write transaction, so the obvious race is already closed.
- **Hostile text stored in the database is still read** by the model. The tool layer
  stops it being *acted on*; it does not stop it being echoed.
- **The mock agent's accuracy figures measure the harness, not a model.**
- **No streaming.** Replies appear when the turn completes.

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| `No API key for provider 'groq'` | Set `GROQ_API_KEY` in `.env`, or use `LLM_PROVIDER=mock` |
| `ModuleNotFoundError: openai` | `pip install -r requirements.txt` (not needed for `mock`) |
| `no such table: members` | `python scripts/init_db.py --reset` |
| Streamlit port already in use | `streamlit run app.py --server.port 8502` |
| Rate-limit errors during the eval | Use the smaller model (`GROQ_MODEL=llama-3.1-8b-instant`), or `--only C01,C03` |
| `date_in_past` on a seeded demo | Re-seed: dates are relative to the day you seeded |
| The agent invents a time | Check `LLM_TEMPERATURE=0.0`; the schema says ASK, but weaker models still guess — that is a finding to report, not a bug to hide |
| Confirmation never appears | `REQUIRE_CONFIRMATION=true`, and check the UI toggle |

---

## Credits

Built for **Case Study 89** ([ps.txt](ps.txt)) of the LLM, RAG & Agentic AI course,
outcome **CO4** — *Function-Calling Agent with Custom Tools*.
