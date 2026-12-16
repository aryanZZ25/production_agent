import os
import unittest
import requests
from unittest.mock import patch
from uuid import uuid4

from streamlit.testing.v1 import AppTest


class SupabaseGateTests(unittest.TestCase):
    def test_registration_validation_and_retry(self):
        settings = {"SUPABASE_URL": "https://example.supabase.co", "SUPABASE_PUBLISHABLE_KEY": "public",
                    "SUPABASE_DB_URL": "unused", "GEMINI_API_KEY": "synthetic"}
        with patch.dict(os.environ, settings), patch("supabase_backend.auth_request") as provider:
            app = AppTest.from_file("app.py", default_timeout=15).run()
            app.radio[0].set_value("Register").run()
            app.button[0].click().run()
            self.assertIn("email address", app.error[0].value)
            app.text_input[0].set_value("reader@example.com")
            app.text_input[1].set_value("short")
            app.button[0].click().run()
            self.assertIn("at least 6", app.error[0].value)
            self.assertEqual(app.text_input[0].value, "reader@example.com")
            self.assertEqual(app.text_input[1].value, "")
            provider.assert_not_called()

            response = requests.Response()
            response.status_code = 400
            response._content = b'{"error_code":"email_address_not_authorized","msg":"private details"}'
            provider.side_effect = [requests.HTTPError(response=response), {"id": str(uuid4())}]
            app.text_input[1].set_value("long test password")
            app.button[0].click().run()
            self.assertIn("confirmation emails", app.error[0].value)
            self.assertNotIn("private details", app.error[0].value)
            self.assertEqual(app.text_input[0].value, "reader@example.com")
            self.assertEqual(app.text_input[1].value, "")
            app.text_input[1].set_value("long test password")
            app.button[0].click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.error)
            self.assertIn("confirm", app.info[0].value)
            self.assertEqual(app.text_input[1].value, "")

    def test_auth_error_messages(self):
        from accounts import account_error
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

    def test_hosted_launch_requires_all_secrets(self):
        settings = dict.fromkeys(("SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY",
                                  "SUPABASE_DB_URL", "GEMINI_API_KEY"), "")
        settings["PLUTO_STORAGE"] = ""
        with patch.dict(os.environ, settings):
            app = AppTest.from_file("app.py", default_timeout=15).run()
            for page in ("app.py", "pages/history.py", "pages/insights.py"):
                app.switch_page(page).run()
                self.assertFalse(app.exception)
                self.assertIn("SUPABASE_DB_URL", app.error[0].value)
                self.assertFalse(app.text_input)

    def test_hosted_launch_uses_email(self):
        settings = {"SUPABASE_URL": "https://example.supabase.co", "SUPABASE_PUBLISHABLE_KEY": "public",
                    "SUPABASE_DB_URL": "unused", "GEMINI_API_KEY": "synthetic"}
        with patch.dict(os.environ, settings):
            app = AppTest.from_file("app.py", default_timeout=15).run()
            self.assertFalse(app.exception)
            self.assertEqual(app.text_input[0].label, "Email")

    def test_confirmation_refresh_and_verified_journal(self):
        user_id = str(uuid4())
        settings = {"SUPABASE_URL": "https://example.supabase.co", "SUPABASE_PUBLISHABLE_KEY": "public",
                    "SUPABASE_DB_URL": "unused", "GEMINI_API_KEY": "synthetic"}
        user = {"id": user_id, "email": "reader@example.com"}
        def provider(endpoint, payload=None, token=None):
            if endpoint == "signup":
                return user
            if endpoint.startswith("token?"):
                return {"access_token": "access", "refresh_token": "refresh", "expires_in": 3600}
            if endpoint == "user":
                self.assertEqual(token, "access")
                return user
            return {}

        with patch.dict(os.environ, settings), patch("supabase_backend.auth_request", side_effect=provider) as auth:
            app = AppTest.from_string(
                "import streamlit as st\nfrom accounts import require_account, sign_out\n"
                "from database import journal_context\nrequire_account()\n"
                "st.text(journal_context.get())\nst.button('Sign out', on_click=sign_out)"
            ).run()
            app.radio[0].set_value("Register").run()
            app.text_input[0].set_value(user["email"])
            app.text_input[1].set_value("example password")
            app.button[0].click().run()
            self.assertIn("confirm", app.info[0].value)
            self.assertFalse(app.text)
            app.radio[0].set_value("Sign in").run()
            app.text_input[0].set_value(user["email"])
            app.text_input[1].set_value("example password")
            app.button[0].click().run()
            self.assertEqual(app.text[0].value, "supabase:" + user_id)
            user_calls_after_login = sum(1 for c in auth.call_args_list if c.args[0] == "user")
            app.run()
            self.assertEqual(sum(1 for c in auth.call_args_list if c.args[0] == "user"), user_calls_after_login)
            app.session_state["cloud_session"]["expires"] = 0
            app.run()
            auth.assert_any_call("token?grant_type=refresh_token", {"refresh_token": "refresh"})
            app.button[0].click().run()
            self.assertFalse(app.text)
            auth.assert_any_call("logout?scope=local", {}, "access")

    def test_partial_configuration_blocks_local_fallback(self):
        with patch.dict(os.environ, {"SUPABASE_URL": "https://example.supabase.co",
                                     "SUPABASE_PUBLISHABLE_KEY": "", "SUPABASE_DB_URL": ""}):
            app = AppTest.from_file("app.py").run()
            self.assertTrue(app.error)
            self.assertFalse(app.chat_input)
            self.assertFalse(app.text_input)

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
