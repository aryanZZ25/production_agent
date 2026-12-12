<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/banner-light.svg">
    <img alt="Pluto: AI daily reflection and accountability coach" src="docs/assets/banner-dark.svg" width="100%">
  </picture>
</p>

<p align="center">
  <b>Pluto</b> turns a short daily conversation into a structured reflection, then tracks<br>
  your commitments, streaks, and postponements across days. It runs locally; only the model call leaves your machine.
</p>

<p align="center">
  <img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-9fd3e6?style=flat-square&labelColor=181a2c">
  <img alt="Streamlit" src="https://img.shields.io/badge/UI-Streamlit-9fd3e6?style=flat-square&labelColor=181a2c">
  <img alt="LangGraph" src="https://img.shields.io/badge/Orchestration-LangGraph-9fd3e6?style=flat-square&labelColor=181a2c">
  <img alt="Gemini" src="https://img.shields.io/badge/LLM-Gemini-9fd3e6?style=flat-square&labelColor=181a2c">
  <img alt="SQLite" src="https://img.shields.io/badge/Storage-SQLite-9fd3e6?style=flat-square&labelColor=181a2c">
</p>

<p align="center">
  <a href="#why-pluto">Why Pluto</a> &nbsp;·&nbsp;
  <a href="#architecture">Architecture</a> &nbsp;·&nbsp;
  <a href="#how-a-turn-works">How a turn works</a> &nbsp;·&nbsp;
  <a href="#technical-highlights">Technical highlights</a> &nbsp;·&nbsp;
  <a href="#quick-start">Quick start</a> &nbsp;·&nbsp;
  <a href="#configuration">Configuration</a> &nbsp;·&nbsp;
  <a href="#testing">Testing</a> &nbsp;·&nbsp;
  <a href="#limitations">Limitations</a>
</p>

---

## Why Pluto

A free-form AI chat is a poor system of record. What you promised on Tuesday is buried in scrollback by Friday, and the model is free to improvise facts about your day. A fixed form avoids that but feels like filling in a timesheet.

Pluto keeps the conversation and adds a ledger underneath it. Each message updates a typed `JournalState`. Commitments, memory, and analytics live in SQLite. The model interprets and writes; Python owns the facts.

| Concern | Owner |
|---|---|
| Reading a message, classifying intent, drafting a reply, proposing a sparse state patch | **Gemini**, one structured call per turn |
| Merging the patch, de-duplicating, resolving corrections, enforcing the 10-turn and 8-question caps | **Python** (`apply_state_patch`, `llm.py`) |
| Accomplishments, work in progress, challenges, and lessons in the final report | **Python**, assembled from `JournalState` |
| Overview, observations, and tomorrow's action plan | **Gemini**, as a narrative layer over the facts |
| Streaks, completion rates, repeated postponements | **Python** (`analytics.py`) |
| Weekly review prose | **Gemini**, given computed statistics and recent reflections |
| Whether a Gemini request may be sent right now | **SQLite admission controller** (`gemini_budget.py`) |

---

## Key capabilities

| Capability | What it does | Code |
|---|---|---|
| **Guided daily reflection** | Multi-turn chat that tracks accomplishments, priorities, challenges, learnings, and commitments. Produces a structured `DailyReflectionReport`. | `app.py` `llm.py` |
| **History and commitments** | Browse, edit, or delete past reflections. Manage commitments (`pending`, `partial`, `completed`, `postponed`, `dropped`) and long-term memory items. | `pages/history.py` |
| **Analytics and weekly review** | Distinct reflection days, current and longest streaks, last-7 vs previous-7 activity, commitment completion, repeated postponements, and a grounded weekly review. | `analytics.py` `pages/insights.py` |
| **Quota-aware Gemini calls** | Cross-process admission control for TPM, RPM, RPD, and TPD limits with a utilization margin and `Retry-After` handling. | `gemini_budget.py` |
| **Local persistence** | SQLite with idempotent saves and provenance-aware memory retrieval. | `database.py` |

---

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
  DB[("reflections.db<br/>reflections, commitments,<br/>memory_items, links")]
  B["gemini_budget.py<br/>admission control"]
  BQ[("gemini_budget.sqlite3<br/>usage, quota")]
  GEM(["Gemini API"])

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

Each chat turn is a three-node LangGraph run with exactly one model call.

```mermaid
sequenceDiagram
  autonumber
  actor U as You
  participant UI as app.py
  participant G as LangGraph
  participant DB as reflections.db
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

When you finish, a second call (`generate_reflection_report`) writes only the narrative parts. The factual sections are assembled from `JournalState`. The transcript is attached to that call only when the state is missing facts, for example when the last message was never processed because the API failed.

<details>
<summary><b>What a saved reflection contains</b></summary>

<br>

| Report field | Source |
|---|---|
| `actual_accomplishments`, `work_in_progress`, `challenges_and_distractions`, `lessons_learned`, `time_spent` | `JournalState`, merged and de-conflicted in Python |
| `commitments_to_track` | Only commitments and priorities the user stated or accepted; unaccepted suggestions are excluded |
| `daily_overview`, `important_observations`, `previous_commitment_review` | Gemini (`ReportNarrative`) |
| `tomorrow_action_plan` | Gemini; durations are labelled as estimates in code |

Reflections are stored with the full `report` and `state` as JSON in `responses`, plus flattened `summary`, `wins`, `challenges`, and `focus` columns.

</details>

---

## Technical highlights

**One structured call per turn.** Intent, response strategy, a sparse `StatePatch`, and the reply come back in a single `TurnUnderstandingAndReply`. Python applies the patch deterministically, so state never depends on the model re-reading its own transcript.

**Limits enforced in code, not in the prompt.** The 10-turn and 8-question caps, trailing-question stripping, and wrap-up flags are applied after the model responds. Prompt drift cannot exceed them. Off-topic or injection-style messages are classified `out_of_scope`: they count toward the turn cap but leave state and memory untouched.

**Bounded prompts.** The model sees a compact projection of state, the last four messages, and at most one older user message when it is relevant to the current one. Memory retrieval is capped: up to 4 open commitments, up to 2 keyword-matched projects and goals, recurring distractions and challenges seen on at least 2 distinct days, and at most 2 reflections.

**Schema-first output with fallbacks.** Structured calls try `json_schema`, then `function_calling`, then `json_mode`, stepping down on validation or format errors. Rate-limit errors back off using provider hints; transient server errors retry with exponential delay; everything else surfaces as a user-safe `LLMServiceError`.

**Failure keeps your work.** If a turn fails, the conversation and `JournalState` are preserved and the turn can be retried. If the report call fails, you can retry, keep chatting, or accept a factual reflection that `factual_reflection` builds from state alone.

**Idempotent, transactional saves.** `save_reflection_with_memory` runs under `BEGIN IMMEDIATE`, keyed by a per-session `submission_id`, so a replayed save returns the existing row. Commitments and memory are reconciled in the same transaction; edits re-reconcile instead of duplicating.

**Honest analytics.** Streaks count distinct calendar days, so several reflections on one day do not inflate them. A rest day counts only if no work was logged that day. Commitment completion uses user-stated commitments as its denominator; unfinished tasks are tracked separately. Multi-day patterns require at least two distinct days.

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
- Known model profiles (`gemini-2.5-flash`, `-flash-lite`, `-pro`, `gemini-2.0-flash`, and the `-latest` aliases) ship with default limits; every value can be overridden in `.env`.
- If a request cannot fit even with the most compact prompt, Pluto raises an error that points to the factual-reflection option, and the conversation is preserved.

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
    text submission_id UK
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

`init_db` migrates older databases in place: it adds the `submission_id` column and its partial unique index if they are missing.

</details>

---

## Technology stack

| Layer | Choice | Role |
|---|---|---|
| Language | Python 3.10+ | Application code |
| UI | Streamlit | Chat page, history, insights |
| Orchestration | LangGraph | Three-node conversation graph |
| Model access | LangChain Google GenAI | Gemini client with structured output |
| Schemas | Pydantic | State, patches, reports, telemetry |
| Storage | SQLite (`sqlite3`) | Reflections, commitments, memory, quota accounting |
| Config | `python-dotenv` | `.env` loading |

---

## Quick start

**1. Clone**

```bash
git clone https://github.com/aryanZZ25/production_agent.git
cd production_agent
```

**2. Create a virtual environment**

```bash
# macOS / Linux
python3 -m venv .venv && source .venv/bin/activate

# Windows (PowerShell)
python -m venv .venv
.venv\Scripts\activate
```

**3. Install dependencies**

The repository has no `requirements.txt`, so install the packages directly:

```bash
pip install streamlit langgraph langchain-google-genai langchain-core pydantic python-dotenv httpx
```

`httpx` is only imported by `tests/test_gemini_budget.py`.

**4. Configure**

```bash
cp .env.example .env      # Windows: copy .env.example .env
```

Add a key from [Google AI Studio](https://aistudio.google.com/) to `.env`:

```env
GEMINI_API_KEY=your_api_key_here
```

**5. Run**

```bash
streamlit run app.py
```

The History and Insights pages appear in Streamlit's sidebar.

---

## Configuration

Everything is read from `.env`; [`.env.example`](.env.example) lists every variable with its default.

| Variable | Default | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | none (required) | API key. `GOOGLE_API_KEY` is accepted as a fallback. |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Model name |
| `GEMINI_REASONING_EFFORT` | `low` | Reasoning effort for Gemini 2.5 and 3 models. `none`, `off`, or empty disables it. |
| `GEMINI_CHAT_OUTPUT_TOKENS` | `768` | Output cap per chat turn |
| `GEMINI_REFLECTION_OUTPUT_TOKENS` | `960` | Output cap for the reflection report |
| `GEMINI_INSIGHTS_OUTPUT_TOKENS` | `800` | Output cap for the weekly review |
| `GEMINI_TPM_LIMIT` `GEMINI_RPM_LIMIT` `GEMINI_RPD_LIMIT` `GEMINI_TPD_LIMIT` | `250000` `15` `1000` `none` | Quota profile. Check Google AI Studio or Cloud quotas for your project. |
| `GEMINI_BUDGET_UTILIZATION` | `0.80` | Fraction of each limit Pluto will use |
| `GEMINI_REFLECTION_RESERVE` | `1400` | Tokens held back so the final report can still be admitted |
| `GEMINI_TIMEOUT` `GEMINI_WAIT_TIMEOUT` `GEMINI_MAX_RETRIES` | `25` `180` `2` | Request timeout (s), max wait for budget (s), retries |
| `GEMINI_BUDGET_DB` | `gemini_budget.sqlite3` beside the code | Shared budget file; point all Pluto processes on the host at one file |
| `PLUTO_DIAGNOSTICS` | `0` | `1`, `true`, or `yes` shows per-call diagnostics in the app |

Also supported: `GEMINI_TEMPERATURE`, `GEMINI_ITPM_LIMIT`, `GEMINI_OTPM_LIMIT`, `GEMINI_CONTEXT_LIMIT`, `GEMINI_MODEL_OUTPUT_LIMIT`, `GEMINI_CONTEXT_BUDGET`.

---

## Project structure

```
production_agent/
├── app.py                     # Streamlit entry point: reflection chat
├── llm.py                     # LangGraph graph, structured Gemini calls, report and insights
├── gemini_budget.py           # SQLite admission control and rate-limit handling
├── database.py                # Schema, migrations, reflections, commitments, memory
├── analytics.py               # Deterministic streaks, completion, postponement stats
├── models.py                  # Pydantic schemas and state-patch logic
├── theme.py                   # Streamlit styling
├── pages/
│   ├── history.py             # History, commitments, memory management
│   └── insights.py            # Analytics and weekly review
├── tests/
│   ├── test_gemini_budget.py
│   ├── test_pluto_core.py
│   ├── test_streamlit_ui.py
│   ├── live_eval.py               # live Gemini evaluation
│   └── live_15turn_benchmark.py   # live Gemini 15-turn benchmark
├── test.py                    # budgeted Gemini smoke test on a temporary database
├── docs/assets/               # README banners (light and dark SVG)
├── .env.example
└── .gitignore
```

---

## Testing

```bash
python -m unittest discover -s tests -v
```

The three `test_*.py` modules use synthetic data, temporary databases, and simulated clocks. They make no live API calls.

> **Streamlit version:** the suite passes on Python 3.12 with Streamlit 1.45.1. On Streamlit 1.68.0, the five tests in `test_streamlit_ui.py` fail with `FileNotFoundError`, because `AppTest.from_file("app.py")` resolves the path relative to the test file. The other tests are unaffected.

These scripts **do** call Gemini and spend quota:

| Script | Purpose |
|---|---|
| `tests/live_eval.py` | End-to-end conversational quality evaluation |
| `tests/live_15turn_benchmark.py` | 15-turn conversation and reflection benchmark with diagnostics |
| `test.py` | One budgeted smoke call against a temporary database |

---

## Privacy

`reflections.db`, `gemini_budget.sqlite3`, and `.env` stay on your machine and are excluded by `.gitignore`. The budget database stores counts and timestamps only. Conversation text is sent to the Gemini API to generate replies, reports, and reviews; nothing else leaves your machine.

---

## Limitations

- **Single local user.** There is no authentication or multi-user support. Budget sharing works across processes on one host, not across machines.
- **Gemini only.** The model layer, quota profiles, and rate-limit handling target Gemini.
- **Keyword-based memory retrieval.** Relevance uses token overlap, not embeddings, so paraphrased references to old topics can be missed.
- **Bounded sessions.** A reflection is capped at 10 turns and 8 questions.
- **Pre-flight token counts are estimates.** Reservations are corrected with measured usage after each call.
- **No packaged dependency file or license file** is currently in the repository.
- **No screenshots** are included yet.

---

## Roadmap

- [ ] Voice input
- [ ] Monthly summaries (weekly reviews are implemented)
- [ ] Export reflections as PDF

---

## Author

**Aryan Zinge** · [github.com/aryanZZ25](https://github.com/aryanZZ25)
