"""Opt-in test against a disposable, empty PostgreSQL 15+ cluster with TLS."""
import os
from pathlib import Path
import secrets
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from tempfile import TemporaryDirectory
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import api
import auth
import database as db
from models import JournalState


class HostedJournalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dsn = os.environ["PLUTO_TEST_DATABASE_URL"]
        options = conninfo_to_dict(dsn)
        if options.get("host") != "127.0.0.1" or options.get("dbname") != "pluto_test":
            raise ValueError("Use a fresh loopback database named pluto_test.")
        cls.alice, cls.bob = str(uuid4()), str(uuid4())
        password = secrets.token_hex(32)
        with psycopg.connect(dsn, autocommit=True) as admin:
            # Emulate only the auth objects supplied by Supabase itself.
            admin.execute("""
                create role anon;
                create role authenticated;
                create schema auth;
                create table auth.users(id uuid primary key);
                grant usage on schema auth to authenticated;
                create function auth.uid() returns uuid language sql stable as $$
                    select (current_setting('request.jwt.claims',true)::jsonb ->> 'sub')::uuid
                $$;
            """)
            for path in sorted((ROOT / "supabase/migrations").glob("*.sql")):
                admin.execute(path.read_text(encoding="utf8"))
            admin.execute(psycopg.sql.SQL("alter role pluto_app login password {}").format(
                psycopg.sql.Literal(password)))
            admin.execute("insert into auth.users values (%s), (%s)", (cls.alice, cls.bob))
        settings = {"SUPABASE_URL": "https://example.supabase.co", "SUPABASE_PUBLISHABLE_KEY": "test",
                    "SUPABASE_DB_URL": make_conninfo(dsn, user="pluto_app", password=password),
                    "GEMINI_API_KEY": "test"}
        env = patch.dict(os.environ, settings)
        env.start()
        cls.addClassCleanup(env.stop)

    def test_journal(self):
        a, b = "supabase:" + self.alice, "supabase:" + self.bob

        def save(path, text):
            state = JournalState(ongoing_projects=["catalog"], commitments_made=[text])
            return db.save_reflection_with_memory("2026-12-16", {}, text, "", "", "", state,
                                                  None, submission_id="same", db_path=path)

        aid, created = save(a, "Draft")
        self.assertTrue(created)
        self.assertEqual(save(a, "Repeated"), (aid, False))
        bid, created = save(b, "Review")
        self.assertTrue(created)
        self.assertNotEqual(aid, bid)
        self.assertIsNone(db.get_reflection_by_id(aid, db_path=b))
        self.assertEqual(len(db.get_all_reflections(db_path=a)), 1)
        self.assertEqual(db.get_open_commitments(db_path=b)[0]["text"], "Review")
        self.assertEqual(db.get_memory_items(db_path=b)[0]["linked_reflections"], 1)
        db.update_reflection(aid, "Hidden", "", "", "", db_path=b)
        db.delete_reflection(aid, db_path=b)
        self.assertEqual(db.get_reflection_by_id(aid, db_path=a)["summary"], "Draft")
        db.update_reflection_with_memory(aid, "Edited", "", "", "",
            state=JournalState(ongoing_projects=["catalog"]), db_path=a)
        self.assertEqual(db.get_memory_items(db_path=a)[0]["mention_count"], 1)
        db.delete_reflection(aid, db_path=a)
        self.assertFalse(db.get_memory_items(db_path=a))
        self.assertEqual(db.get_reflection_count(db_path=b), 1)
        self.assertEqual(db.retrieve_relevant_memory("", db_path=b)["recent_reflections"][0]["summary"], "Review")

    def test_hosted_pages(self):
        def provider(endpoint, payload=None, token=None):
            if endpoint.startswith("token?"):
                return {"access_token": "test", "refresh_token": "test", "expires_in": 3600}
            return {"id": self.bob, "email": "reader@example.com"}

        with TemporaryDirectory() as tmp, patch.object(auth, "DATA_DIR", Path(tmp)), \
                patch("supabase_backend.auth_request", side_effect=provider):
            client = TestClient(api.app, headers={"X-Pluto": str(uuid4())})
            result = client.post("/api/login", json={"username": "reader@example.com", "password": "test password"})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(client.get("/api/reflection").json()["turns"], 0)
            self.assertEqual(client.get("/api/journal").status_code, 200)
            self.assertEqual(client.post("/api/logout").status_code, 200)
            self.assertEqual(client.get("/api/journal").status_code, 401)


if __name__ == "__main__":
    unittest.main()
