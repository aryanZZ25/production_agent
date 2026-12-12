# Pluto — AI Daily Reflection & Accountability Coach

A local-first conversational AI coach that guides you through a daily reflection, tracks what you committed to, and turns your history into measured, grounded insights.

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?style=flat&logo=python&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-UI-FF4B4B?style=flat&logo=streamlit&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-conversation%20graph-1C3C3C?style=flat)
![Gemini](https://img.shields.io/badge/Gemini-2.5%20Flash-4285F4?style=flat&logo=googlegemini&logoColor=white)
![Pydantic](https://img.shields.io/badge/Pydantic-v2-E92063?style=flat)
![SQLite](https://img.shields.io/badge/SQLite-local--first-003B57?style=flat&logo=sqlite&logoColor=white)

---

## Overview

Pluto is built with **Python 3.10+**, **Streamlit**, **LangGraph**, **LangChain Google GenAI (Gemini)**, **Pydantic**, and **SQLite**. Your reflections, commitments, and memory live in local SQLite files; the only network call is to the Gemini API.

What makes it different from a prompt wrapped around a chat box:

- **Structured conversational state.** Every turn updates a typed `JournalState` (accomplishments, priorities, challenges, learnings, commitments) instead of relying on raw chat history.
- **Transactional memory and commitment tracking.** Reflections, commitments, and long-term memory items are reconciled in SQLite transactions, with idempotent saves.
- **Deterministic analytics.** Streaks, completion rates, and postponement patterns are computed in code, not guessed by the model.
- **Quota-aware Gemini calls.** A SQLite-backed admission controller enforces token and request budgets across processes before any request is sent.

---

## Core Features

| Area | What it does | Where |
|---|---|---|
| **Guided daily reflection** | Multi-turn LangGraph + Gemini chat (`retrieve_context → process_turn → update_state`). Tracks state in `JournalState`, caps a session at 10 turns and 8 questions, and generates a structured `DailyReflectionReport`. The `factual_reflection` is assembled deterministically from state. API failures preserve state and allow retry. | `app.py`, `llm.py`, `models.py` |
| **History & commitments** | Browse, edit, or delete past reflections. Add and manage commitments (`pending`, `partial`, `completed`, `postponed`, `dropped`) and long-term memory items, reconciled transactionally. | `pages/history.py`, `database.py` |
| **Analytics & AI insights** | Unique reflection days, current and longest streaks, last-7 vs previous-7 activity, commitment completion rates, and repeated postponements. A "Generate weekly review" action produces a grounded `InsightsSynthesis` from your history. | `analytics.py`, `pages/insights.py` |
| **Gemini budget control** | Transactional admission controller enforcing TPM / RPM / RPD / TPD budgets, a utilization margin, a reflection token reserve, and `Retry-After` backoff, shared across processes. | `gemini_budget.py` |
| **Local persistence** | Backward-compatible SQLite schema with idempotent `submission_id` saves and provenance-aware memory retrieval. | `database.py` |

---

## Project Structure

```
production_agent/
├── app.py                  # Streamlit entry point: guided reflection chat
├── llm.py                  # LangGraph conversation graph, Gemini calls, reports, insights
├── gemini_budget.py        # SQLite-backed rate-limit / quota admission control
├── database.py             # SQLite schema, migrations, reflections, commitments, memory
├── analytics.py            # Deterministic streak, completion, postponement analytics
├── models.py               # Pydantic models (JournalState, DailyReflectionReport, ...)
├── theme.py                # Shared Streamlit styling
├── pages/
│   ├── history.py          # Reflection history, commitments, memory management
│   └── insights.py         # Analytics dashboard and weekly AI review
├── tests/
│   ├── test_gemini_budget.py
│   ├── test_pluto_core.py
│   ├── test_streamlit_ui.py
│   ├── live_eval.py              # Live end-to-end quality evaluation (calls Gemini)
│   └── live_15turn_benchmark.py  # Live 15-turn benchmark (calls Gemini)
├── test.py                 # Budgeted synthetic Gemini smoke test (temp database)
├── .env.example
└── .gitignore
```

There is no `requirements.txt` in the repository; see [Quick Start](#quick-start) for the dependency list.

---

## Quick Start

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

```bash
pip install streamlit langgraph langchain-google-genai langchain-core pydantic python-dotenv httpx
```

`httpx` is only imported by `tests/test_gemini_budget.py`.

**4. Configure**

```bash
cp .env.example .env      # Windows: copy .env.example .env
```

Set your key in `.env` (get one from [Google AI Studio](https://aistudio.google.com/)):

```env
GEMINI_API_KEY=your_api_key_here
```

**5. Run**

```bash
streamlit run app.py
```

The History and Insights pages appear in Streamlit's sidebar navigation.

---

## Configuration

All settings are read from `.env` (see `.env.example` for the full list and defaults).

### Required

| Variable | Description |
|---|---|
| `GEMINI_API_KEY` | Gemini API key. `GOOGLE_API_KEY` is accepted as a fallback. |

### Model & generation

| Variable | Default | Description |
|---|---|---|
| `GEMINI_MODEL` | `gemini-2.5-flash` | Model name (a `models/` prefix is stripped). |
| `GEMINI_REASONING_EFFORT` | `low` | Reasoning effort for Gemini 2.5 / 3 models. `none`, `off`, or empty disables it. |
| `GEMINI_CHAT_OUTPUT_TOKENS` | `768` | Max output tokens per chat turn. |
| `GEMINI_REFLECTION_OUTPUT_TOKENS` | `960` | Max output tokens for the reflection report. |
| `GEMINI_INSIGHTS_OUTPUT_TOKENS` | `800` | Max output tokens for the weekly review. |
| `GEMINI_TEMPERATURE` | model default (commented out) | Optional temperature override. |
| `GEMINI_TIMEOUT` | `25` | Per-request timeout in seconds. |
| `GEMINI_MAX_RETRIES` | `2` | Retries after the first attempt. |

### Quota & budget tuning

Defaults are a starting profile; check Google AI Studio / Cloud quotas for your project.

| Variable | Default | Description |
|---|---|---|
| `GEMINI_TPM_LIMIT` | `250000` | Tokens per minute. |
| `GEMINI_RPM_LIMIT` | `15` | Requests per minute. |
| `GEMINI_RPD_LIMIT` | `1000` | Requests per day. |
| `GEMINI_TPD_LIMIT` | `none` | Tokens per day. |
| `GEMINI_BUDGET_UTILIZATION` | `0.80` | Fraction of each limit Pluto will use, leaving headroom. |
| `GEMINI_REFLECTION_RESERVE` | `1400` | Tokens reserved so the final reflection can still be generated. |
| `GEMINI_WAIT_TIMEOUT` | `180` | Max seconds to wait for budget to free up. |
| `GEMINI_BUDGET_DB` | `gemini_budget.sqlite3` next to the code | Shared budget file. Point every Pluto process on the host at the same file. |
| `PLUTO_DIAGNOSTICS` | `0` | Set to `1` / `true` / `yes` to show call diagnostics in the app. |

Also supported: `GEMINI_ITPM_LIMIT` / `GEMINI_OTPM_LIMIT` (separate input/output token limits), `GEMINI_CONTEXT_LIMIT`, `GEMINI_MODEL_OUTPUT_LIMIT`, and `GEMINI_CONTEXT_BUDGET`.

---

## Testing

```bash
python -m unittest discover -s tests -v
```

The unit tests (`test_gemini_budget.py`, `test_pluto_core.py`, `test_streamlit_ui.py`) use synthetic data, temporary databases, and simulated clocks. They make no live API calls.

> **Streamlit version note:** `test_streamlit_ui.py` loads `app.py` through Streamlit's `AppTest`. This suite passes on Streamlit 1.45.1. On newer releases (verified failing on 1.68.0), `AppTest.from_file("app.py")` resolves the path relative to the test file and the five UI tests error with `FileNotFoundError`. The other tests are unaffected.

Live scripts that **do** call Gemini (and spend quota):

| Script | Purpose |
|---|---|
| `tests/live_eval.py` | End-to-end conversational quality evaluation. |
| `tests/live_15turn_benchmark.py` | 15-turn conversation and reflection benchmark with diagnostics. |
| `test.py` | Single budgeted smoke test against a temporary database. |

---

## Database & Privacy

Everything Pluto stores stays on your machine:

| File | Contents |
|---|---|
| `reflections.db` | Reflections, commitments, memory items, and reflection–memory links (tables `reflections`, `commitments`, `memory_items`, `reflection_memory_links`). |
| `gemini_budget.sqlite3` | Local quota accounting for Gemini requests. |
| `.env` | Your API key and settings. |

All three are excluded via `.gitignore`. Conversation content is sent to the Gemini API to generate replies, reports, and insights; nothing else leaves your machine.

---

## Roadmap

- [x] Guided reflection chat with structured `JournalState`
- [x] Reflection history with edit and delete
- [x] Commitments tracker and long-term memory
- [x] Streak and commitment-completion analytics
- [x] Weekly AI review grounded in history
- [x] Gemini rate-limit and quota budget control
- [ ] Voice input
- [ ] Monthly summaries
- [ ] Export reflections (PDF / Markdown)
- [ ] `requirements.txt` with pinned versions

---

## Author

**Aryan Zinge**
[github.com/aryanZZ25](https://github.com/aryanZZ25)
