import os
import unittest
import requests
from unittest.mock import patch
from uuid import uuid4


class SupabaseTests(unittest.TestCase):
    def test_auth_error_messages(self):
        from auth import account_error
        for status, code, expected in [
            (422, "weak_password", "stronger password"),
            (400, "email_not_confirmed", "Confirm your email"),
            (429, "over_email_send_rate_limit", "Wait"),
            (400, "invalid_credentials", "Sign-in failed"),
            (503, "unexpected_failure", "unavailable"),
        ]:
            with self.subTest(code=code):
                response = requests.Response()
                response.status_code = status
                response._content = ('{"error_code":"' + code + '"}').encode()
                error = requests.HTTPError(response=response)
                self.assertIn(expected, account_error(error, signup=code == "weak_password"))

    def test_supabase_connection_pooling_and_stale_recovery(self):
        import psycopg
        import supabase_backend as sb

        class FakeConn:
            def __init__(self, fail_first_reuse=False):
                self.closed = False
                self.broken = False
                self.fail_first_reuse = fail_first_reuse
                self.calls = 0
                self.executed = []
                self.rollbacks = 0
                self.real_closed = False
                self._pool_dsn = None

            def execute(self, query, params=()):
                self.calls += 1
                if self.fail_first_reuse and self.calls > 1:
                    raise psycopg.OperationalError("stale pooled socket")
                self.executed.append((query, params))
                return self

            def rollback(self):
                self.rollbacks += 1

            def _real_close(self):
                self.closed = True
                self.real_closed = True

            def close(self):
                dsn = self._pool_dsn
                self.rollback()
                with sb._POOL_LOCK:
                    sb._POOL.setdefault(dsn, []).append(self)

        created = [FakeConn(fail_first_reuse=True), FakeConn()]

        def fake_connect(dsn, **kwargs):
            conn = created.pop(0)
            conn._pool_dsn = dsn
            return conn

        uid = str(uuid4())
        with patch.dict(os.environ, {"SUPABASE_DB_URL": "postgresql://pool-test"}), \
             patch.dict(sb._POOL, {}, clear=True), \
             patch.object(sb.JournalConnection, "connect", side_effect=fake_connect) as connect_mock:
            c1 = sb.connect_journal(uid, lock=False)
            self.assertEqual(connect_mock.call_count, 1)
            self.assertNotIn("pg_advisory_xact_lock", c1.executed[-1][0])
            c1.close()

            # Reusing pooled c1 hits OperationalError once, discards it, and opens fresh connection.
            c2 = sb.connect_journal(uid, lock=True)
            self.assertEqual(connect_mock.call_count, 2)
            self.assertIn("pg_advisory_xact_lock", c2.executed[-1][0])
            c2.close()

            # Healthy pooled connection c2 is reused without calling connect() again.
            c3 = sb.connect_journal(uid, lock=False)
            self.assertIs(c3, c2)
            self.assertEqual(connect_mock.call_count, 2)
            c3.close()

    def test_journal_session_shares_read_connection(self):
        import sqlite3
        import tempfile
        import database as db
        import supabase_backend as sb

        with tempfile.TemporaryDirectory() as tmp:
            db_file = os.path.join(tmp, "session.sqlite3")
            db.init_db(db_file)
            real_open = db._open_connection
            opens = []

            def spy_open(target, *, lock=True):
                opens.append(lock)
                return real_open(target, lock=lock)

            with patch("database._open_connection", side_effect=spy_open):
                with db.journal_session(db_file):
                    db.get_reflection_count(db_file)
                    db.get_open_commitments(db_path=db_file)
                    db.get_all_reflections(db_path=db_file)
                    db.get_all_commitments(db_path=db_file)
                    db.get_memory_items(db_path=db_file)
                self.assertEqual([x for x in opens if not x], [False])

        mem = sqlite3.connect(":memory:")
        mem.row_factory = sqlite3.Row
        mem.executescript("""
            CREATE TABLE reflections (id INTEGER PRIMARY KEY, date TEXT, responses TEXT, summary TEXT, wins TEXT, challenges TEXT, focus TEXT, created_at TEXT, submission_id TEXT);
            CREATE TABLE commitments (id INTEGER PRIMARY KEY, reflection_id INTEGER, text TEXT, normalized_key TEXT, source TEXT, status TEXT, postponed_count INTEGER, note TEXT, created_at TEXT, updated_at TEXT);
            CREATE TABLE memory_items (id INTEGER PRIMARY KEY, kind TEXT, content TEXT, normalized_key TEXT, source TEXT, mention_count INTEGER, first_seen TEXT, last_seen TEXT, active INTEGER);
            CREATE TABLE reflection_memory_links (id INTEGER PRIMARY KEY, reflection_id INTEGER, memory_item_id INTEGER, created_at TEXT);
        """)

        class MemWrapper:
            def __init__(self, conn):
                self._c = conn
                self.closed_calls = 0

            def execute(self, q, p=()):
                return self._c.execute(q, p)

            def commit(self):
                self._c.commit()

            def rollback(self):
                self._c.rollback()

            def close(self):
                self.closed_calls += 1

        supa_calls = []

        def fake_connect_journal(uid, *, lock=True):
            supa_calls.append(lock)
            return MemWrapper(mem)

        supa_path = "supabase:" + str(uuid4())
        with patch.object(sb, "connect_journal", side_effect=fake_connect_journal):
            with db.journal_session(supa_path):
                db.get_reflection_count(supa_path)
                db.get_open_commitments(db_path=supa_path)
                db.get_all_reflections(db_path=supa_path)
                db.get_all_commitments(db_path=supa_path)
                db.get_memory_items(db_path=supa_path)
            self.assertEqual(supa_calls, [False])
            with db.journal_session(supa_path):
                db.add_commitment("Test commitment", db_path=supa_path)
                db.get_open_commitments(db_path=supa_path)
            self.assertEqual(supa_calls, [False, True, False])
        mem.close()
