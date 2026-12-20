<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/banner-light.svg">
    <img alt="Pluto — AI daily reflection and accountability coach" src="docs/assets/banner-dark.svg" width="100%">
  </picture>
</p>

<h3 align="center">Talk through your day. Track what actually happens.</h3>

<p align="center">
  <b>Pluto</b> is a local-first AI reflection and accountability coach that turns short daily conversations<br>
  into structured reflections, tracked commitments, and honest multi-day analytics.<br>
  <i>Everything stays on your machine — only the model call leaves.</i>
</p>

<p align="center">
  <img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white">
  <img alt="Streamlit" src="https://img.shields.io/badge/Streamlit-UI-FF4B4B?style=for-the-badge&logo=streamlit&logoColor=white">
  <img alt="LangGraph" src="https://img.shields.io/badge/LangGraph-Orchestration-1C3C3C?style=for-the-badge&logo=langchain&logoColor=white">
  <img alt="Gemini" src="https://img.shields.io/badge/Gemini-LLM-4285F4?style=for-the-badge&logo=googlegemini&logoColor=white">
  <img alt="SQLite" src="https://img.shields.io/badge/SQLite-Local_DB-003B57?style=for-the-badge&logo=sqlite&logoColor=white">
</p>

<p align="center">
  <a href="#-why-pluto">Why Pluto</a> &nbsp;·&nbsp;
  <a href="#-features">Features</a> &nbsp;·&nbsp;
  <a href="#-architecture">Architecture</a> &nbsp;·&nbsp;
  <a href="#-engineering-highlights">Engineering</a> &nbsp;·&nbsp;
  <a href="#-quick-start">Quick Start</a> &nbsp;·&nbsp;
  <a href="#-configuration">Configuration</a> &nbsp;·&nbsp;
  <a href="#-testing">Testing</a>
</p>

---

## 💡 Why Pluto?

Free-form AI chats make terrible systems of record. What you promised on Tuesday is buried in scrollback by Friday, and the model is free to hallucinate facts about your week. Fixed forms solve that—but feel like filling out a timesheet.

Pluto keeps the natural conversation and puts a **deterministic ledger** underneath it.

> [!IMPORTANT]
> **Core Principle — The LLM interprets and writes; Python owns the facts.**
> Every message updates a typed `JournalState`. Commitments, memory, streaks, and quota accounting live in SQLite—never in prompt memory.

| Responsibility | Owner | Implementation |
| :--- | :--- | :--- |
| Intent classification, reply drafting, sparse `StatePatch` | **Gemini** | Single structured call per turn |
| Patch merging, deduplication, conflict resolution, turn/question caps | **Python** | `apply_state_patch` in `llm.py` |
| Factual report sections (wins, WIP, challenges, lessons) | **Python** | Assembled directly from `JournalState` |
| Daily overview, observations, and tomorrow's plan | **Gemini** | Narrative layer grounded on facts |
| Streaks, completion rates, repeated postponements | **Python** | `analytics.py` |
| Grounded weekly review prose | **Gemini** | Generated from computed stats + recent logs |
| Request admission, RPM/TPM/RPD/TPD pacing | **SQLite** | Cross-process controller (`gemini_budget.py`) |

---

## ✨ Features

| Feature | What It Does | Module |
| :--- | :--- | :--- |
| **Guided Daily Reflection** | Multi-turn chat that captures accomplishments, priorities, distractions, learnings, and commitments into a structured `DailyReflectionReport`. | `app.py`, `llm.py` |
| **History & Commitments** | Browse, edit, or delete past reflections. Track commitments across states (`pending`, `partial`, `completed`, `postponed`, `dropped`) and manage long-term memory items. | `pages/history.py` |
| **Honest Analytics & Weekly Review** | Tracks distinct reflection days, current/longest streaks, 7-day rolling trends, commitment completion, repeated postponements, and AI-synthesized weekly reviews. | `analytics.py`, `pages/insights.py` |
| **Quota-Aware Gemini Calls** | Cross-process SQLite admission controller enforcing TPM, RPM, RPD, and TPD limits with utilization margins and `Retry-After` handling. | `gemini_budget.py` |
| **Local-First Persistence** | SQLite storage with idempotent transactional saves, in-place schema migrations, and provenance-aware memory retrieval. | `database.py` |

---

## 🏗️ Architecture

```mermaid
flowchart LR
  subgraph UI["Streamlit UI"]
    A["app.py<br/>Reflection Chat"]
    H["pages/history.py<br/>History, Commitments, Memory"]
    I["pages/insights.py<br/>Analytics & Weekly Review"]
  end

  subgraph ENGINE["llm.py"]
    G["LangGraph Pipeline<br/>retrieve_context → process_turn → update_state"]
    R["Report Synthesis"]
    W["Weekly Insights"]
  end

  AN["analytics.py<br/>Deterministic Stats"]
  DB[("reflections.db<br/>reflections, commitments,<br/>memory_items, links")]
  B["gemini_budget.py<br/>Admission Control"]
  BQ[("gemini_budget.sqlite3<br/>Usage & Quota Ledger")]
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

Shared Pydantic schemas live in `models.py` (`JournalState`, `StatePatch`, `TurnUnderstandingAndReply`, `DailyReflectionReport`, `InsightsSynthesis`). Custom Streamlit styling lives in `theme.py`.

### 🔄 How a Turn Works

Each chat turn runs a three-node LangGraph graph with **exactly one model call**:

```mermaid
sequenceDiagram
  autonumber
  actor U as You
  participant UI as app.py
  participant G as LangGraph
  participant DB as reflections.db
  participant B as Budget Controller
  participant M as Gemini

  U->>UI: Send message
  UI->>G: Messages + JournalState
  G->>DB: retrieve_context (bounded, keyword-ranked)
  DB-->>G: Open commitments, goals, recurring patterns
  G->>B: acquire (up to 3 prompt variants + output cap)
  B-->>G: Reservation for richest prompt that fits
  G->>M: process_turn (1 structured call)
  M-->>G: TurnUnderstandingAndReply
  G->>B: settle with measured token usage
  G->>G: update_state (apply patch, enforce caps)
  G-->>UI: Reply + updated JournalState
```

When you finish, `generate_reflection_report` makes a second call strictly for the narrative layer—the factual sections are assembled directly from `JournalState`. The raw transcript is attached only if state is missing facts (e.g., after an API failure on the final turn).

<details>
<summary><b>📄 See what a saved reflection contains</b></summary>

<br>

| Report Field | Source of Truth |
| :--- | :--- |
| `actual_accomplishments`, `work_in_progress`, `challenges_and_distractions`, `lessons_learned`, `time_spent` | `JournalState` — merged and de-conflicted in Python |
| `commitments_to_track` | Only commitments/priorities explicitly stated or accepted by the user (unaccepted AI suggestions are excluded) |
| `daily_overview`, `important_observations`, `previous_commitment_review` | Gemini (`ReportNarrative`) |
| `tomorrow_action_plan` | Gemini (durations are explicitly labeled as estimates in code) |

Reflections are stored with the full `report` and `state` JSON in `responses`, alongside flattened `summary`, `wins`, `challenges`, and `focus` columns for fast querying.

</details>

---

## ⚙️ Engineering Highlights

- **One Structured Call per Turn** — Intent, response strategy, a sparse `StatePatch`, and the user reply return in a single `TurnUnderstandingAndReply`. State never depends on the LLM re-reading its own transcript.
- **Guardrails in Code, Not Prompts** — The 10-turn limit, 8-question cap, trailing-question stripping, and wrap-up flags are enforced post-response in Python. Off-topic or injection-style inputs are classified `out_of_scope`—counting toward the turn cap while leaving state and memory untouched.
- **Bounded Context & Memory** — Prompts receive a compact state projection, the last 4 messages, and at most 1 relevant older message. Memory retrieval is strictly capped (≤ 4 open commitments, ≤ 2 keyword-matched goals/projects, recurring patterns seen on ≥ 2 distinct days, ≤ 2 reflections).
- **Schema-First Fallbacks** — Structured outputs cascade through `json_schema` → `function_calling` → `json_mode` on format/validation errors. Rate limits back off via provider hints; transient errors retry exponentially; failures surface as user-safe `LLMServiceError` exceptions.
- **Zero Lost Work on Failure** — If a turn fails, the conversation and `JournalState` stay intact for retry. If report synthesis fails, you can retry, keep chatting, or save a deterministic `factual_reflection` built purely from state.
- **Idempotent Transactional Saves** — `save_reflection_with_memory` executes under `BEGIN IMMEDIATE` keyed by a per-session `submission_id`. Replayed saves return the existing row; edits reconcile commitments and memory in place without duplicates.
- **Honest Analytics** — Streaks count distinct calendar days (multiple logs in one day cannot inflate them). Rest days count only when no work is logged. Commitment completion uses user-stated commitments as the denominator, and multi-day patterns require ≥ 2 distinct days.

<details>
<summary><b>🚦 Deep Dive: SQLite Admission Control for Gemini Quotas</b></summary>

<br>

Before any request leaves your machine, `RateLimitController.acquire` runs inside a `BEGIN IMMEDIATE` SQLite transaction so concurrent Pluto processes sharing one budget file cannot overspend.

```mermaid
flowchart TD
  A["acquire: prompt variants + output cap"] --> B{"BEGIN IMMEDIATE<br/>read usage & quota"}
  B --> C{"Daily request or<br/>token quota left?"}
  C -- No --> X["DailyQuotaError"]
  C -- Yes --> D{"A prompt variant fits within<br/>TPM × utilization − reserve,<br/>RPM, and cooldown?"}
  D -- No --> E["Wait for earliest window<br/>(on_wait callback updates UI)"]
  E --> B
  E -- "Exceeded GEMINI_WAIT_TIMEOUT" --> T["LLMServiceError<br/>(conversation preserved)"]
  D -- Yes --> F["Insert reservation row<br/>pick richest fitting prompt"]
  F --> G["Request guard: verify model &<br/>maxOutputTokens match reservation"]
  G --> H["Gemini API Call"]
  H --> I["settle: replace estimate<br/>with measured token usage"]
  H -- "HTTP 429" --> J["penalize: set cooldown / daily_until,<br/>honor Retry-After"]
```

- **Final-report reserve:** Chat turns hold back `GEMINI_REFLECTION_RESERVE` tokens so the end-of-session report can still be admitted.
- **Crash-safe leases:** Reservations expire automatically if the owning process dies.
- **Header reconciliation:** `x-ratelimit-*` and `Retry-After` response headers reconcile local balances automatically.
- **Built-in model profiles:** Ships with defaults for `gemini-2.5-flash`, `-flash-lite`, `-pro`, `gemini-2.0-flash`, and `-latest` aliases—all overridable via `.env`.

</details>

<details>
<summary><b>🗄️ Deep Dive: SQLite Data Model</b></summary>

<br>

```mermaid
erDiagram
  reflections ||--o{ commitments : "reflection_id (SET NULL on delete)"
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

`init_db` handles in-place migrations for older databases, automatically adding `submission_id` and its partial unique index if absent.

</details>

---

## 🚀 Quick Start

### 1. Clone the repository

```bash
git clone [https://github.com/aryanZZ25/production_agent.git](https://github.com/aryanZZ25/production_agent.git)
cd production_agent
```

### 2. Create and activate a virtual environment

```bash
# macOS / Linux
python3 -m venv .venv && source .venv/bin/activate

# Windows (PowerShell)
python -m venv .venv
.venv\Scripts\activate
```

### 3. Install dependencies

> [!NOTE]
> This repository does not currently include a `requirements.txt`—install the packages directly:

```bash
pip install streamlit langgraph langchain-google-genai langchain-core pydantic python-dotenv httpx
```

*(Note: `httpx` is only required for running `tests/test_gemini_budget.py`.)*

### 4. Configure your API key

```bash
cp .env.example .env      # Windows: copy .env.example .env
```

Get an API key from [Google AI Studio](https://aistudio.google.com/) and add it to `.env`:

```env
GEMINI_API_KEY=your_api_key_here
```

### 5. Launch Pluto

```bash
streamlit run app.py
```

Navigate between **Reflection Chat**, **History**, and **Insights** using the Streamlit sidebar.

---

## 🔧 Configuration

All settings are loaded from `.env` (see [`.env.example`](.env.example) for the complete reference).

| Variable | Default | Description |
| :--- | :--- | :--- |
| `GEMINI_API_KEY` | *(required)* | Gemini API key (`GOOGLE_API_KEY` accepted as fallback) |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Target Gemini model |
| `GEMINI_REASONING_EFFORT` | `low` | Reasoning effort for Gemini 2.5/3 (`none`/`off`/empty disables) |
| `GEMINI_CHAT_OUTPUT_TOKENS` | `768` | Max output tokens per chat turn |
| `GEMINI_REFLECTION_OUTPUT_TOKENS` | `960` | Max output tokens for daily reflection reports |
| `GEMINI_INSIGHTS_OUTPUT_TOKENS` | `800` | Max output tokens for weekly reviews |
| `GEMINI_TPM_LIMIT` / `RPM` / `RPD` / `TPD` | `250000` / `15` / `1000` / `none` | Quota limits matching your AI Studio or Cloud project |
| `GEMINI_BUDGET_UTILIZATION` | `0.80` | Safety fraction of each limit Pluto is allowed to consume |
| `GEMINI_REFLECTION_RESERVE` | `1400` | Token reserve held back for the final reflection report |
| `GEMINI_TIMEOUT` / `WAIT_TIMEOUT` / `MAX_RETRIES` | `25` / `180` / `2` | Request timeout (s), max budget wait (s), retry count |
| `GEMINI_BUDGET_DB` | `gemini_budget.sqlite3` | Shared budget ledger path for multi-process runs on one host |
| `PLUTO_DIAGNOSTICS` | `0` | Set to `1`, `true`, or `yes` to surface per-call telemetry in the UI |

<details>
<summary><b>Additional supported overrides</b></summary>

`GEMINI_TEMPERATURE`, `GEMINI_ITPM_LIMIT`, `GEMINI_OTPM_LIMIT`, `GEMINI_CONTEXT_LIMIT`, `GEMINI_MODEL_OUTPUT_LIMIT`, `GEMINI_CONTEXT_BUDGET`

</details>

---

## 🧪 Testing

Run the offline unit and UI test suite (synthetic data, temporary SQLite DBs, simulated clocks—**zero API calls**):

```bash
python -m unittest discover -s tests -v
```

> [!WARNING]
> **Streamlit Version Note:** The full suite passes on **Python 3.12 + Streamlit 1.45.1**. On **Streamlit 1.68.0**, the 5 tests in `tests/test_streamlit_ui.py` fail with `FileNotFoundError` because `AppTest.from_file("app.py")` resolves paths relative to the test file. All core and budget tests remain unaffected.

**Live evaluation scripts** *(these call the Gemini API and consume quota)*:

| Script | Purpose |
| :--- | :--- |
| `tests/live_eval.py` | End-to-end conversational quality evaluation |
| `tests/live_15turn_benchmark.py` | 15-turn reflection benchmark with per-call diagnostics |
| `test.py` | Single budgeted smoke test against a temporary database |

---

## 📁 Project Structure

```text
production_agent/
├── app.py                        # Streamlit entry point (daily reflection chat)
├── llm.py                        # LangGraph graph, structured Gemini calls, reports & insights
├── gemini_budget.py              # Cross-process SQLite admission controller
├── database.py                   # Schema, migrations, reflections, commitments, memory
├── analytics.py                  # Deterministic streaks, completion & postponement stats
├── models.py                     # Pydantic schemas & state-patch logic
├── theme.py                      # Custom Streamlit styling
├── pages/
│   ├── history.py                # Reflection history, commitments & memory manager
│   └── insights.py               # Analytics dashboard & weekly review
├── tests/
│   ├── test_gemini_budget.py     # Admission controller & rate-limit tests
│   ├── test_pluto_core.py        # State patch, DB, and analytics tests
│   ├── test_streamlit_ui.py      # Streamlit AppTest UI suite
│   ├── live_eval.py              # Live conversational quality eval
│   └── live_15turn_benchmark.py  # Live 15-turn benchmark
├── test.py                       # Budgeted Gemini smoke test
├── docs/assets/                  # Light & dark SVG README banners
├── .env.example
└── .gitignore
```

---

## 🔒 Privacy & Known Limitations

**Privacy:** `reflections.db`, `gemini_budget.sqlite3`, and `.env` stay strictly local and are excluded via `.gitignore`. The budget ledger stores only token counts and timestamps. Only conversation text is sent to the Gemini API to generate replies, reports, and reviews.

**Current Limitations:**
- **Single local user** — No auth or multi-user mode; budget sharing works across processes on one host, not across machines.
- **Gemini-only** — Model integration, quota profiles, and rate-limit handling specifically target Gemini.
- **Keyword-based memory retrieval** — Uses token overlap rather than vector embeddings, so paraphrased references to older topics can be missed.
- **Bounded sessions** — Reflections are capped at 10 turns and 8 questions.
- **Estimated pre-flight tokens** — Reservations use estimates and reconcile with measured usage post-call.
- **Packaging & media** — No `requirements.txt`, `LICENSE`, or UI screenshots are bundled yet.

---

## 🗺️ Roadmap

- [ ] Voice input for hands-free daily reflections
- [ ] Monthly summaries *(weekly reviews already shipped)*
- [ ] Export reflections to PDF

---

<p align="center">
  Built by <b>Aryan Zinge</b> · <a href="https://github.com/aryanZZ25">github.com/aryanZZ25</a>
</p>
