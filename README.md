# Pluto

Pluto is a Streamlit journal for reviewing your day, tracking commitments, and identifying recurring distractions and blockers. A conversation lasts up to eight user turns. You can finish early, correct details, edit or delete saved reflections, and review insights after two distinct days.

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

## Author

[Aryan Zinge](https://github.com/aryanZZ25)
