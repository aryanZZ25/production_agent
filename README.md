# Pluto

Pluto turns a short daily conversation into a journal entry, confirmed commitments and an action plan. Weekly reviews unlock after entries on two distinct dates.

## Run locally

Use Python 3.11+ and Node 24. Run these commands from the directory containing `api.py`.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
npm.cmd --prefix frontend ci
```

Set `GEMINI_API_KEY` in the root `.env`. Keep `PLUTO_STORAGE=local` with all Supabase variables unset for local usernames and SQLite. Existing local journals and logins use `.pluto-accounts/`. The legacy `reflections.db` stays separate. To use the existing hosted accounts locally, set all three Supabase variables below. Partial hosted configuration fails closed.

Run each command in its own terminal, then open [localhost:5173](http://localhost:5173).

```powershell
.\.venv\Scripts\python.exe -m uvicorn api:app --reload
npm.cmd --prefix frontend run dev
```

## Deploy on Render

1. Commit and push the project to GitHub. Keep `.env` and `.env.hosted` local.
2. In the Render dashboard, choose **New → Blueprint**, connect the repository, and select the branch you pushed. [render.yaml](render.yaml) builds React and starts FastAPI. The resulting `onrender.com` URL serves both the journal and its API.
3. Enter `GEMINI_API_KEY`, `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, and `SUPABASE_DB_URL` in Render. Use the existing TLS session pooler URL for the restricted `pluto_app` role. Add any Gemini model or budget overrides from [.env.example](.env.example) in the service environment.
4. Set the **Site URL** under **Authentication → URL Configuration** in the existing Supabase project to the Render URL. This sets the destination for email confirmation links. The existing project already has the journal tables and policies.
5. Open the Render URL and sign in with your existing email. Check your history and save a short test reflection. If the site does not load, check `/health` and the Render service logs. For public registration, test email delivery and verify that two accounts see separate journals.

The Blueprint selects a paid Starter instance and a 1 GB [persistent disk](https://render.com/docs/disks) for encrypted browser sessions and the Gemini quota ledger. It runs one worker. Unfinished chats live in memory until a restart or 24 hours of inactivity. Automatic deployments are disabled, so use **Manual Deploy** on the Render service after pushing an update.

## How it works

- `frontend/src/` contains the React screens, API client and plain CSS. `frontend/public/` holds artwork and fonts.
- `api.py` exposes the HTTP routes. `auth.py` verifies Supabase access tokens and handles local accounts. `sessions.py` encrypts revocable sessions. The browser holds an opaque cookie.
- `reflection.py` keeps one conversation per signed-in tab, handles retries, and saves or edits the report. Slow calls run as background tasks. React polls their status.
- `llm.py` runs LangGraph retrieval, understanding and state updates. `models.py` defines validated facts. `gemini_budget.py` enforces quotas and reserves reflection capacity. The opening costs no tokens. The eighth user turn triggers the report.
- `database.py` stores entries and reconciles commitments and memory. `supabase_backend.py` scopes PostgreSQL transactions to the verified owner under row-level security. `analytics.py` calculates trends before Gemini summarizes them.

Chat text, selected journal context and summaries go to Gemini during normal use, including in local mode.

## Offline checks

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
.\.venv\Scripts\python.exe -m pip check
npm.cmd --prefix frontend run build
```

The default suite mocks model responses. The optional `tests/postgres_integration.py` requires `PLUTO_TEST_DATABASE_URL` targeting a fresh disposable TLS-enabled PostgreSQL cluster on 127.0.0.1 with database `pluto_test`. It creates roles and tables. The `tests/live_*.py` scripts and `test.py` consume real API quota when run directly.

**Aryan Zinge** · [github.com/aryanZZ25](https://github.com/aryanZZ25)
