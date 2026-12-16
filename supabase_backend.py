"""Server-side Supabase Auth and transaction-scoped PostgreSQL connections."""
import json
import os
from uuid import UUID

import psycopg
import requests
from psycopg.rows import dict_row


SETTINGS = ("SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY", "SUPABASE_DB_URL")


def configured():
    return any(os.getenv(key) for key in SETTINGS)


def auth_request(endpoint, payload=None, token=None):
    headers = {"apikey": os.environ["SUPABASE_PUBLISHABLE_KEY"]}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    response = requests.request(
        "GET" if payload is None else "POST",
        os.environ["SUPABASE_URL"].rstrip("/") + "/auth/v1/" + endpoint,
        json=payload, headers=headers, timeout=12, allow_redirects=False,
    )
    response.raise_for_status()
    return response.json() if response.content else {}


class JournalConnection(psycopg.Connection):
    """Use the same parameterized journal queries as the SQLite repository."""

    def execute(self, query, params=(), **kwargs):
        return super().execute(query.replace("?", "%s"), params, **kwargs)


def connect_journal(user_id):
    owner = str(UUID(user_id))
    conn = JournalConnection.connect(os.environ["SUPABASE_DB_URL"], row_factory=dict_row,
                                     sslmode="require", connect_timeout=8, prepare_threshold=None,
                                     application_name="pluto")
    try:
        conn.execute("SET LOCAL ROLE authenticated")
        conn.execute("SET LOCAL statement_timeout = '12s'")
        conn.execute("SET LOCAL lock_timeout = '5s'")
        conn.execute("SET LOCAL search_path TO pluto, pg_catalog")
        conn.execute("SELECT set_config('request.jwt.claims', ?, true)",
                     (json.dumps({"sub": owner, "role": "authenticated"}),))
        # Serialize each user's read/modify/write operations, including duplicate submissions.
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (owner,))
        return conn
    except Exception:
        conn.close()
        raise
