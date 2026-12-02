# Credentials & Accounts Checklist

Everything you need to sign up for before writing code for **Case Study 89 — Cobalt Creek
Co-working Space** (function-calling booking & billing agent).

Legend: **[REQUIRED]** = project won't run without it · **[OPTIONAL]** = nice to have / only
needed if you implement that feature for real.

---

## 1. LLM provider keys

### 1a. Groq — [REQUIRED] (primary recommendation)

| Field | Value |
|---|---|
| Sign up | https://console.groq.com |
| Where to get key | Console → API Keys → *Create API Key* |
| Key format | `gsk_...` |
| Env var | `GROQ_API_KEY` |
| Base URL | `https://api.groq.com/openai/v1` |
| Cost | Free tier available (rate-limited per minute/day — check the Limits page in the console) |
| Payment info needed? | No |

Suggested models (confirm live names on the console's Models page before hardcoding):
- `llama-3.3-70b-versatile` — best tool-calling quality on the free tier
- `llama-3.1-8b-instant` — much faster, use it for the 20-conversation test runs
- Groq also serves Qwen / Kimi / GPT-OSS models that support tools

> Important: Groq's API is **OpenAI-compatible**, so you use the `openai` Python SDK and point
> `base_url` at Groq. Tool calls come back in the standard `message.tool_calls` shape.

### 1b. Google Gemini — [REQUIRED] (second provider / fallback)

| Field | Value |
|---|---|
| Sign up | https://aistudio.google.com/apikey (Google account is enough) |
| Where to get key | AI Studio → *Get API key* → Create API key |
| Key format | `AIza...` |
| Env var | `GEMINI_API_KEY` (the SDK also reads `GOOGLE_API_KEY`) |
| Native SDK | `pip install google-genai` |
| OpenAI-compatible URL | `https://generativelanguage.googleapis.com/v1beta/openai/` |
| Cost | Free tier on AI Studio keys (Flash models); paid tier needs billing |
| Payment info needed? | No, for the free tier |

Suggested models: `gemini-2.5-flash` (default), `gemini-2.5-flash-lite` (cheap/fast bulk testing),
`gemini-2.5-pro` (only if you need the extra reasoning).

> Note: Gemini's **native** API names things differently — `functionDeclarations`,
> `functionCall` / `functionResponse` parts instead of `tools` / `tool_calls`, and
> `OBJECT`/`STRING` uppercase types in the schema. Its **OpenAI-compatible** endpoint hides that.
> See §6 for why that matters.

### 1c. Others — [OPTIONAL], only if your two keys die mid-demo

- **OpenRouter** — https://openrouter.ai/keys · `OPENROUTER_API_KEY` (`sk-or-v1-...`) ·
  base URL `https://openrouter.ai/api/v1` · one key, many models, some free
- **Together AI** — https://api.together.xyz · `TOGETHER_API_KEY` · free starter credit
- **Ollama** (fully local, zero keys) — `ollama serve`, base URL `http://localhost:11434/v1`.
  Good insurance for an offline demo; tool calling works but is weaker.

---

## 2. Email credentials — for `send_invoice` (side effect: "sends email")

Pick **one** of these three. For a course project, option A is the correct default.

### Option A — Mock / dry-run mailer — [REQUIRED fallback, recommended]
No credentials at all. Write the "sent" invoice to `outbox/invoice_<member>_<month>.txt`
(or a `sent_emails` SQLite table) and return a confirmation. Gate it with:

```
MAIL_MODE=mock          # mock | smtp | api
```

This keeps the grader's run reproducible and avoids spamming anyone during your 20 test
conversations. Your security note (Task 6) can mention that email is stubbed deliberately.

### Option B — Gmail SMTP — [OPTIONAL]
| Field | Value |
|---|---|
| Requirement | 2-Step Verification must be ON for the Google account |
| Where to get it | Google Account → Security → *App passwords* → generate for "Mail" |
| Credential | 16-character app password (**not** your Google password) |
| Env vars | `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, `SMTP_USER=<you@gmail.com>`, `SMTP_PASSWORD=<app password>`, `MAIL_FROM=<you@gmail.com>` |
| Cost | Free, ~500 messages/day |

### Option C — Transactional email API — [OPTIONAL, cleanest for a real demo]
- **Resend** — https://resend.com/api-keys · `RESEND_API_KEY` (`re_...`) · free tier ~100/day ·
  can send from `onboarding@resend.dev` without owning a domain
- **Mailtrap Sandbox** — https://mailtrap.io · `MAILTRAP_API_TOKEN` or SMTP creds · captures mail
  in a fake inbox so nothing reaches a real person. Best of both worlds for a viva demo.
- **SendGrid** — https://app.sendgrid.com · `SENDGRID_API_KEY` (`SG....`) · needs sender verification

---

## 3. Database — [NO CREDENTIALS NEEDED]

SQLite, as the problem statement allows. Just a file path:

```
DATABASE_URL=sqlite:///cobalt_creek.db
```

No server, no username, no password. Do **not** reach for Postgres/Supabase here — it adds
credentials and buys you nothing for this case study.

---

## 4. Observability / tracing — [OPTIONAL but genuinely useful for Task 5]

Task 5 asks you to record tool-selection accuracy and argument accuracy across 20
conversations. You can do that with plain JSON logs, but a tracing tool makes the
report much easier to produce.

- **Langfuse** (self-host or cloud free tier) — https://cloud.langfuse.com →
  `LANGFUSE_PUBLIC_KEY` (`pk-lf-...`), `LANGFUSE_SECRET_KEY` (`sk-lf-...`), `LANGFUSE_HOST`
- **LangSmith** — https://smith.langchain.com → `LANGSMITH_API_KEY` (`lsv2_...`),
  `LANGSMITH_TRACING=true`, `LANGSMITH_PROJECT=cobalt-creek`

Skip both if you'd rather just append to `logs/transcript_<n>.jsonl` — honestly, for 20
scripted conversations a JSONL file plus a small scoring script is enough, and it's less to
explain in your report.

---

## 5. UI / hosting — [OPTIONAL]

| Thing | Credentials |
|---|---|
| Streamlit or Gradio locally | none |
| Streamlit Community Cloud | GitHub account; keys go in *Secrets*, not in the repo |
| Hugging Face Spaces | HF account + `HF_TOKEN`; keys go in Space *Settings → Secrets* |
| FastAPI locally | none |

Also worth having: a **GitHub account** for the deliverable repo (source code, test log,
security note).

---

## 6. `.env` template

Create `.env` in the project root and add `.env` to `.gitignore` **before** your first commit.
Commit a `.env.example` with the keys blank instead.

```dotenv
# ---------- LLM providers ----------
LLM_PROVIDER=groq                 # groq | gemini
GROQ_API_KEY=
GROQ_MODEL=llama-3.3-70b-versatile

GEMINI_API_KEY=
GEMINI_MODEL=gemini-2.5-flash

# ---------- Agent loop ----------
MAX_TOOL_ITERATIONS=6             # Task 2: hard cap on the loop
REQUIRE_CONFIRMATION=true         # Task 3: gate book_resource / cancel_booking / send_invoice

# ---------- Database ----------
DATABASE_URL=sqlite:///cobalt_creek.db

# ---------- Email (send_invoice) ----------
MAIL_MODE=mock                    # mock | smtp | api
MAIL_FROM=frontdesk@cobaltcreek.example
SMTP_HOST=
SMTP_PORT=587
SMTP_USER=
SMTP_PASSWORD=
RESEND_API_KEY=

# ---------- Identity (Task 6: security) ----------
SESSION_MEMBER_ID=                # the authenticated member for this session
                                  # NEVER take member_id from the model's tool args

# ---------- Tracing (optional) ----------
LANGFUSE_PUBLIC_KEY=
LANGFUSE_SECRET_KEY=
LANGFUSE_HOST=https://cloud.langfuse.com
```

That `SESSION_MEMBER_ID` line is not boilerplate — it's the core of Task 6. See below.

---

## 7. Security hygiene for the credentials themselves

1. `.gitignore` must contain `.env`, `*.db`, `outbox/`, `logs/` before the first commit.
2. Never paste a key into a notebook cell, a screenshot, or your report PDF. If you demo
   live, `export` the key in the shell beforehand.
3. If you leak one: Groq console → delete key; AI Studio → delete key. Both are instant and free
   to regenerate.
4. **Do not let the LLM see any credential.** Keys live in the tool layer; the model only ever
   sees tool *schemas* and tool *results*.
5. **`member_id` is a credential, not a tool argument.** The model should not be the one deciding
   whose account to act on. Either drop `member_id` from the schemas the model sees and inject
   the session's authenticated id server-side, or keep it in the schema (as the case study
   specifies) and have the tool layer reject any call where
   `args.member_id != session.member_id`. Otherwise "cancel booking 1042 for member M003"
   becomes a one-sentence account takeover — which is exactly the attack Task 6 asks you to
   write about.

---

## 8. Five-minute setup

```bash
cd ~/Desktop/LLM_MiniProject
python3 -m venv .venv && source .venv/bin/activate
pip install openai google-genai python-dotenv  # + streamlit / fastapi if you build a UI
printf '.env\n*.db\noutbox/\nlogs/\n.venv/\n__pycache__/\n' > .gitignore
# paste the template from §6 into .env, then fill in the two keys
```

Smoke test both keys before you build anything:

```bash
curl -s https://api.groq.com/openai/v1/models \
  -H "Authorization: Bearer $GROQ_API_KEY" | head -c 300

curl -s "https://generativelanguage.googleapis.com/v1beta/models?key=$GEMINI_API_KEY" \
  | head -c 300
```

---

## Summary: the minimum to get moving

| # | Credential | Required? | Cost |
|---|---|---|---|
| 1 | `GROQ_API_KEY` | Yes | Free tier |
| 2 | `GEMINI_API_KEY` | Yes (2nd provider / comparison) | Free tier |
| 3 | Email creds | No — use `MAIL_MODE=mock` | — |
| 4 | SQLite | No credentials | Free |
| 5 | Tracing keys | No | Free tier |
| 6 | GitHub account | For submission | Free |

Two free API keys and about ten minutes of signup is the whole credential surface for this project.
