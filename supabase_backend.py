"""Server-side Supabase Auth and transaction-scoped PostgreSQL connections."""
import json
import os
import threading
from uuid import UUID

import psycopg
import requests
from psycopg.rows import dict_row


SETTINGS = ("SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY", "SUPABASE_DB_URL")
_POOL_LOCK = threading.Lock()
_POOL: dict[str, list["JournalConnection"]] = {}
_MAX_POOL_PER_DSN = 6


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

    def _real_close(self):
        super().close()

    def close(self):
        dsn = getattr(self, "_pool_dsn", None)
        if not dsn or self.closed or self.broken:
            super().close()
            return
        try:
            self.rollback()
        except psycopg.Error:
            super().close()
            return
        with _POOL_LOCK:
            bucket = _POOL.setdefault(dsn, [])
            if len(bucket) < _MAX_POOL_PER_DSN and not self.closed and not self.broken:
                bucket.append(self)
                return
        super().close()


def _borrow_connection(dsn):
    with _POOL_LOCK:
        bucket = _POOL.get(dsn)
        while bucket:
            conn = bucket.pop()
            if not conn.closed and not conn.broken:
                return conn, True
    conn = JournalConnection.connect(dsn, row_factory=dict_row,
                                     sslmode="require", connect_timeout=8, prepare_threshold=None,
                                     application_name="pluto")
    conn._pool_dsn = dsn
    return conn, False


def _prepare_transaction(conn, owner, *, lock):
    claims = json.dumps({"sub": owner, "role": "authenticated"})
    if lock:
        conn.execute(
            "SELECT set_config('role', 'authenticated', true), "
            "set_config('statement_timeout', '12s', true), "
            "set_config('lock_timeout', '5s', true), "
            "set_config('search_path', 'pluto, pg_catalog', true), "
            "set_config('request.jwt.claims', ?, true), "
            "pg_advisory_xact_lock(hashtextextended(?, 0))",
            (claims, owner),
        )
    else:
        conn.execute(
            "SELECT set_config('role', 'authenticated', true), "
            "set_config('statement_timeout', '12s', true), "
            "set_config('lock_timeout', '5s', true), "
            "set_config('search_path', 'pluto, pg_catalog', true), "
            "set_config('request.jwt.claims', ?, true)",
            (claims,),
        )


def connect_journal(user_id, *, lock=True):
    owner = str(UUID(user_id))
    dsn = os.environ["SUPABASE_DB_URL"]
    for attempt in range(2):
        conn, from_pool = _borrow_connection(dsn)
        try:
            _prepare_transaction(conn, owner, lock=lock)
            return conn
        except (psycopg.OperationalError, psycopg.InterfaceError):
            conn._real_close()
            if not from_pool or attempt == 1:
                raise
        except Exception:
            conn._real_close()
            raise
