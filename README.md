# Pluto

Pluto is a Streamlit journal for reviewing your day, tracking commitments, and identifying recurring distractions and blockers. A conversation lasts up to eight user turns. You can finish early, correct details, edit or delete saved reflections, and review insights after two distinct days.

[Local setup](#run-locally) · [Deployment](#deploy-with-supabase-and-streamlit) · [Tests](#tests) · [Architecture](#architecture)

## Key capabilities

| Capability | What it does | Code |
|---|---|---|
| **Guided daily reflection** | Multi-turn chat that tracks accomplishments, priorities, challenges, learnings, and commitments. Produces a structured `DailyReflectionReport`. | `app.py` `llm.py` |
| **History and commitments** | Browse, edit, or delete past reflections. Manage commitments (`pending`, `partial`, `completed`, `postponed`, `dropped`) and long-term memory items. | `pages/history.py` |
| **Analytics and weekly review** | Distinct reflection days, current and longest streaks, last-7 vs previous-7 activity, commitment completion, repeated postponements, and a grounded weekly review. | `analytics.py` `pages/insights.py` |
| **Quota-aware Gemini calls** | Cross-process admission control for TPM, RPM, RPD, and TPD limits with a utilization margin and `Retry-After` handling. | `gemini_budget.py` |
| **Account storage** | Supabase Auth and PostgreSQL for hosted journals, or username accounts with per-user SQLite files for local development. | `accounts.py` `database.py` `supabase_backend.py` |

## Run locally

Use Python 3.12–3.14 and create a virtual environment.

```sh
python -m venv .venv
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
# macOS or Linux
# source .venv/bin/activate
python -m pip install -r requirements.txt
```

Copy `.env.example` to `.env` if you do not already have one. Add your [Gemini API key](https://aistudio.google.com/apikey) and set `PLUTO_STORAGE=local` for local accounts. Leave the Supabase settings unset for this mode.

```sh
python -m streamlit run app.py
```

Local accounts and journals are stored under `.pluto-accounts/`. A legacy `reflections.db` stays separate. Back up local files before moving machines. Existing records are never automatically assigned to a new account.

## Deploy with Supabase and Streamlit

### Prepare a new database

Use a dedicated [Supabase project](https://supabase.com/dashboard) running PostgreSQL 15 or later. Skip these setup steps if this project already has the journal tables and the app login.

1. Apply [001_journal.sql](supabase/migrations/001_journal.sql) followed by [002_app_role.sql](supabase/migrations/002_app_role.sql) once in the SQL Editor. The first creates four private tables with row-level security. The second creates a dedicated login role with permission to assume the authenticated role.
2. Assign a unique random password to `pluto_app` and enable LOGIN using a secure database administration session. For example, in psql as the database administrator, run `\password pluto_app`, then `ALTER ROLE pluto_app LOGIN;`. Keep this credential on the server. The app verifies identity with Supabase Auth before setting the transaction's user ID. Anyone holding the database credential can set that ID.
3. In **Connect**, select **Session pooler**. Use the exact host shown. For the username use `pluto_app.PROJECT_REF` and URL-encode the password. See [Supabase connection methods](https://supabase.com/docs/guides/database/connecting-to-postgres).
4. Enable email and password authentication with email confirmation. Set **Authentication → URL Configuration → Site URL** to the final app URL and test the confirmation link. For public registration, configure [custom SMTP](https://supabase.com/docs/guides/auth/auth-smtp). Supabase's default sender is limited to project team members.

### Configure the host

Deploy the release branch with `app.py` as the main file and `requirements.txt` in the repository root. In Streamlit Community Cloud, use **Advanced settings → Secrets**. Supply top-level TOML values. Keep local storage disabled on hosted deployments.

```toml
SUPABASE_URL = "https://PROJECT_REF.supabase.co"
SUPABASE_PUBLISHABLE_KEY = "sb_publishable_REPLACE_ME"
SUPABASE_DB_URL = "postgresql://pluto_app.PROJECT_REF:ENCODED_PASSWORD@SESSION_POOLER_HOST:5432/postgres"
GEMINI_API_KEY = "REPLACE_ME"
GEMINI_MODEL = "gemini-3.5-flash-lite"
```

Never commit real values. If you have a private `.env.hosted` file formatted as TOML, its values can be used as the hosting secrets. To run against these settings locally, put them in the ignored `.streamlit/secrets.toml` and restart Streamlit. Supabase settings take precedence over local storage. Missing or partial hosted settings stop sign-in on all pages. To switch back to local storage, remove the hosted settings from the active environment and restart.

### Verify before opening registration

- Confirm `/_stcore/health` returns `ok`. Sign in as two separate test users and save a unique reflection in each journal. Verify that history, insights, and edits stay separate after signing out and back in.
- Check that chat, reflection generation, and weekly insights work with the selected Gemini project. Review the [project's quotas](https://aistudio.google.com/rate-limit) and adjust the local limits in [.env.example](.env.example) to match. The defaults are application caps. Older configurations naming `gemini-2.5-flash` resolve to `gemini-3.5-flash-lite`.
- Use one instance with writable storage for Gemini quota accounting. The SQLite usage ledger contains counts and timestamps and can reset on ephemeral hosts. Independent replicas do not coordinate their quotas. Set provider-side limits, monitor spending, and verify your database backup and recovery plan.
- Explain data handling to users. Chat, selected journal context and summaries are sent to Gemini for processing, including in local mode. See [Gemini API terms](https://ai.google.dev/gemini-api/terms). Hosted journals persist in Supabase. Unsaved conversations are held in the Streamlit session.

## Tests

```sh
python -m unittest discover -s tests -p "test_*.py"
python -m pip check
```

The default tests use simulated external services. To exercise Gemini with synthetic journal data, run `python tests/live_smoke.py`. This consumes API quota. The longer evaluations in `tests/live_eval.py` and `tests/live_15turn_benchmark.py` are optional.

Run `python tests/postgres_integration.py` only on a disposable, empty PostgreSQL cluster with TLS. Set `PLUTO_TEST_DATABASE_URL` to an administrative connection on `127.0.0.1` with database name `pluto_test`. The test creates a minimal local substitute for the Supabase Auth schema, roles and users, runs both migrations, and exercises the application as `pluto_app`. Discard the test cluster after the run.

## Architecture

```mermaid
flowchart LR
  subgraph UI["Streamlit UI"]
    A["app.py<br/>reflection chat"]
    H["pages/history.py<br/>history, commitments, memory"]
    I["pages/insights.py<br/>analytics, weekly review"]
  end

  subgraph ENGINE["llm.py"]
    G["LangGraph conversation graph<br/>retrieve_context, process_turn, update_state"]
    R["Report synthesis"]
    W["Weekly insights"]
  end

  AN["analytics.py<br/>deterministic statistics"]
  DB[("Journal database<br/>reflections, commitments,<br/>memory_items, links")]
  B["gemini_budget.py<br/>admission control"]
  BQ[("gemini_budget.sqlite3<br/>usage, quota")]
  GEM(["Gemini API"])

  UI --> AUTH["accounts.py<br/>Supabase Auth or local sign-in"]
  AUTH --> DB
  A --> G
  A --> R
  A -->|"save_reflection_with_memory"| DB
  H --> DB
  I --> AN
  I --> W
  AN --> DB
  G -->|"retrieve_relevant_memory"| DB
  R -->|"retrieve_relevant_memory"| DB
  G --> B
  R --> B
  W --> B
  B <--> BQ
  B --> GEM
```

`models.py` holds the Pydantic schemas shared by every layer (`JournalState`, `StatePatch`, `TurnUnderstandingAndReply`, `DailyReflectionReport`, `InsightsSynthesis`). `theme.py` provides the Streamlit styling.

---

## How a turn works

Each chat turn is a three-node LangGraph run with one structured model call under normal conditions.

```mermaid
sequenceDiagram
  autonumber
  actor U as You
  participant UI as app.py
  participant G as LangGraph
  participant DB as Journal database
  participant B as Budget controller
  participant M as Gemini

  U->>UI: message
  UI->>G: messages and JournalState
  G->>DB: retrieve_context (bounded, keyword-ranked memory)
  DB-->>G: open commitments, goals, recurring patterns
  G->>B: acquire (up to 3 prompt variants, output cap)
  B-->>G: reservation for the richest prompt that fits
  G->>M: process_turn (one structured call)
  M-->>G: TurnUnderstandingAndReply
  G->>B: settle with measured token usage
  G->>G: update_state (apply patch, enforce caps)
  G-->>UI: reply and updated JournalState
```

When you finish, Pluto asks Gemini for suggested next steps. It also checks corrections against earlier messages when needed. Python assembles the overview, commitments and factual sections from the updated `JournalState`. If generation fails, you can retry or save a factual reflection from the recorded state.

## Technical highlights

- **Transactional saves.** Duplicate submissions reuse the first saved reflection for that account. SQLite uses `BEGIN IMMEDIATE` and PostgreSQL takes a per-user transaction lock. Memory and commitments are reconciled in the same transaction.
- **Bounded sessions.** Python enforces an eight-turn limit and a seven-question limit. Keyword matching brings relevant commitments and earlier work into the conversation.
- **Analytics.** Streaks count distinct calendar days. A rest day counts only if no work was logged that day. Commitment completion tracks stated commitments separately from unfinished tasks.
- **Structured output.** If a response fails validation, Pluto can retry with a different output format. A failed chat turn leaves the conversation available for retry.

<details>
<summary><b>Gemini admission control, in detail</b></summary>

<br>

Before any request is sent, `RateLimitController.acquire` runs inside a `BEGIN IMMEDIATE` SQLite transaction, so concurrent Pluto processes sharing one budget file cannot overspend.

```mermaid
flowchart TD
  A["acquire: prompt variants and output cap"] --> B{"BEGIN IMMEDIATE<br/>read usage and quota"}
  B --> C{"Daily request or<br/>token quota left?"}
  C -- no --> X["DailyQuotaError"]
  C -- yes --> D{"A prompt variant fits within<br/>TPM x utilization minus reserve,<br/>RPM, and cooldown?"}
  D -- no --> E["Wait for the earliest window to free<br/>(on_wait callback updates the UI)"]
  E --> B
  E -- "waited past GEMINI_WAIT_TIMEOUT" --> T["LLMServiceError<br/>conversation preserved"]
  D -- yes --> F["Insert reservation row<br/>choose richest fitting prompt"]
  F --> G["Request guard: model and<br/>maxOutputTokens must match reservation"]
  G --> H["Gemini call"]
  H --> I["settle: replace the estimate<br/>with measured usage"]
  H -- "HTTP 429" --> J["penalize: set cooldown or daily_until,<br/>honour Retry-After"]
```

- Chat turns hold back `GEMINI_REFLECTION_RESERVE` tokens so the final report can still be admitted. The report call itself skips that reserve.
- Each reservation is held through a lease based on the request timeout. If the owning process has died, the lease is not extended and the row ages out like ordinary usage.
- When a response carries `x-ratelimit-*` or `Retry-After` headers, the controller reconciles its local balances with them, holding back overlapping in-flight calls.

</details>

<details>
<summary><b>Data model</b></summary>

<br>

```mermaid
erDiagram
  reflections ||--o{ commitments : "reflection_id, SET NULL on delete"
  reflections ||--o{ reflection_memory_links : "CASCADE on delete"
  memory_items ||--o{ reflection_memory_links : "CASCADE on delete"

  reflections {
    int id PK
    text date
    text responses
    text summary
    text submission_id
  }
  commitments {
    int id PK
    int reflection_id FK
    text status
    int postponed_count
    text source
  }
  memory_items {
    int id PK
    text kind
    int mention_count
    int active
  }
  reflection_memory_links {
    int reflection_id FK
    int memory_item_id FK
  }
```

The hosted schema adds an owner ID to every table and makes submission IDs unique within each account. Local databases use a separate file per account.

</details>

## Roadmap

- [ ] Voice input
- [ ] Monthly summaries (weekly reviews are implemented)
- [ ] Export reflections as PDF

---

## Author

**Aryan Zinge** · [github.com/aryanZZ25](https://github.com/aryanZZ25)
