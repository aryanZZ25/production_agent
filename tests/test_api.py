"""Offline HTTP regressions. Keep LangGraph and the real storage code in the loop."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

import requests
from fastapi.testclient import TestClient

import api
import auth
import database as db
import llm
from models import InsightsSynthesis, ReflectionGuidance, StatePatch, TurnUnderstandingAndReply


class ApiTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(auth, "DATA_DIR", Path(folder)))
        self.enterContext(patch.dict(os.environ, {"PLUTO_STORAGE": "local", "GEMINI_API_KEY": "mock"}, clear=True))
        self.enterContext(patch.object(llm, "create_gemini_llm"))
        self.provider = self.enterContext(patch.object(llm, "_invoke_structured", side_effect=self.respond))
        self.client = TestClient(api.app, headers={"X-Pluto": str(uuid4())})
        self.addCleanup(api.drafts.clear)
        self.login("alice")
        self.path = auth.journal_path(1)

    def respond(self, schema, **kwargs):
        if schema is TurnUnderstandingAndReply:
            return schema(assistant_reply="What helped?", ready_to_wrap_up=True,
                          state_patch=StatePatch(add_completed_tasks=["Finished report"],
                                                 add_commitments_made=["Publish report"]))
        if schema is InsightsSynthesis:
            return schema(executive_summary="Weekly summary")
        return ReflectionGuidance()

    def login(self, name):
        response = self.client.post("/api/login", json={
            "username": name, "password": "secure test password", "signup": True,
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("HttpOnly", response.headers["set-cookie"])

    def chat(self):
        return self.client.get("/api/reflection").json()

    def act(self, action, text=""):
        result = self.client.post("/api/reflection", json={
            "revision": self.chat()["revision"], "action": action, "text": text,
        })
        self.assertEqual(result.status_code, 200, result.text)
        return self.chat()

    def test_limits_replay_and_corrections(self):
        start = self.chat()
        self.assertEqual(start["turns"], 0)
        self.provider.assert_not_called()
        for i in range(8):
            chat = self.act("send", "Finished report " + str(i))
            self.assertEqual(chat["turns"], i + 1)
        self.assertEqual(chat["saved"], 1, chat)
        self.assertEqual(self.provider.call_count, 9)
        stale = self.client.post("/api/reflection", json={"revision": start["revision"], "action": "finish"})
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(len(db.get_all_reflections(self.path)), 1)
        edited = self.client.put("/api/entries/1", json={
            "summary": "Corrected", "wins": "Reviewed", "progress": "Editing",
            "challenges": "Noise", "focus": "Submit draft",
        }).json()
        self.assertEqual(edited["responses"]["state"]["completed_tasks"], ["Reviewed"])
        self.assertEqual({c["text"] for c in db.get_open_commitments(db_path=self.path)}, {"Submit draft", "Editing"})
        self.assertEqual(self.act("new")["turns"], 0)
        self.client.delete("/api/entries/1")
        self.assertFalse(db.get_all_reflections(self.path))

    def test_retries_and_factual_fallback(self):
        self.provider.side_effect = llm.LLMServiceError("Busy")
        self.assertEqual(self.act("send", "Finished report")["failed"], "reply")
        self.provider.side_effect = self.respond
        self.assertEqual(self.act("retry")["turns"], 1)
        self.provider.side_effect = llm.LLMServiceError("Busy")
        self.assertEqual(self.act("finish")["failed"], "report")
        self.assertEqual(self.act("factual")["saved"], 1)
        self.assertEqual(self.provider.call_count, 3)
        self.assertEqual(len(db.get_reflection_by_id(1, self.path)["responses"]["messages"]), 3)

    def test_save_retry_does_not_call_model(self):
        self.act("send", "Finished report")
        with patch.object(db, "save_reflection_with_memory", side_effect=OSError):
            self.assertEqual(self.act("finish")["failed"], "save")
        self.assertEqual(self.act("save")["saved"], 1)
        self.assertEqual(self.provider.call_count, 2)

    def test_journal_isolation_goals_and_legacy(self):
        self.client.post("/api/commitments", json={"kind": "goal", "text": "Read book"})
        self.client.patch("/api/commitments/1", json={"status": "postponed"})
        self.assertEqual(self.client.get("/api/journal").json()["commitments"][0]["postponed_count"], 1)
        self.client.delete("/api/memory/1")
        self.assertFalse(self.client.get("/api/journal").json()["stats"]["active_goals"])
        db.save_reflection("2025-01-01", {}, "Old", "Wins", "Busy", "Rest", db_path=self.path)
        result = self.client.put("/api/entries/1", json={"summary": "New", "wins": "", "challenges": "", "focus": ""})
        self.assertEqual(result.json()["wins"], "Wins")
        cookie = self.client.cookies.get("pluto_local_session")
        self.client.post("/api/logout")
        self.client.cookies.set("pluto_local_session", cookie)
        self.assertEqual(self.client.get("/api/journal").status_code, 401)
        self.client.cookies.clear()
        self.login("bob")
        self.assertEqual(self.client.get("/api/entries/1").status_code, 404)
        self.assertEqual(self.client.get("/api/journal").json()["commitments"], [])
        self.assertEqual(TestClient(api.app).post("/api/logout").status_code, 422)

    def test_early_finish_report_retry_and_session_cleanup(self):
        self.act("send", "Finished report")
        self.provider.side_effect = llm.LLMServiceError("Report unavailable")
        self.assertEqual(self.act("finish")["failed"], "report")
        self.provider.side_effect = self.respond
        saved = self.act("finish")
        self.assertEqual(saved["turns"], 1)
        self.assertEqual(saved["saved"], 1)
        self.assertEqual(self.provider.call_count, 3)
        self.client.post("/api/logout")
        self.assertFalse(api.drafts)

    def test_hosted_cookie_and_bad_inputs(self):
        with patch.dict(os.environ, {"SUPABASE_URL": "https://example.supabase.co",
                                     "SUPABASE_PUBLISHABLE_KEY": "test", "SUPABASE_DB_URL": "mock",
                                     "RENDER": "true"}), patch("supabase_backend.auth_request") as provider:
            client = TestClient(api.app, base_url="https://example.test", headers={"X-Pluto": str(uuid4())})
            form = {"username": "invalid", "password": "secret", "signup": True, "remember": False}
            self.assertEqual(client.post("/api/login", json=form).status_code, 422)
            form.update(username="reader@example.com", password="short")
            self.assertEqual(client.post("/api/login", json=form).status_code, 422)
            provider.assert_not_called()
            provider.side_effect = [{"access_token": "token", "refresh_token": "refresh", "expires_in": 3600},
                                    {"id": str(uuid4()), "email": form["username"]}]
            form.update(password="longer password")
            cookie = client.post("/api/login", json=form).headers["set-cookie"]
            self.assertIn("__Host-pluto_session", cookie)
            self.assertIn("Secure", cookie)
            self.assertIn("HttpOnly", cookie)
            self.assertNotIn("Max-Age", cookie)

    def test_weekly_review_gate(self):
        db.save_reflection("2025-01-01", {}, "First", "", "", "", db_path=self.path)
        blocked = self.client.post("/api/reflection", json={"action": "review", "revision": self.chat()["revision"]})
        self.assertEqual(blocked.status_code, 409)
        self.provider.assert_not_called()
        db.save_reflection("2025-01-02", {}, "Second", "", "", "", db_path=self.path)
        self.assertEqual(self.act("review")["review"]["executive_summary"], "Weekly summary")

    def test_supabase_confirmation_refresh_and_revocation(self):
        os.environ["SUPABASE_URL"] = "https://example.supabase.co"
        self.assertEqual(self.client.get("/api/session").status_code, 503)
        os.environ.update(SUPABASE_PUBLISHABLE_KEY="test", SUPABASE_DB_URL="mock")
        user = {"id": str(uuid4()), "email": "a@example.com"}
        form = {"username": user["email"], "password": "testing", "signup": True}
        token = {"access_token": "private", "refresh_token": "refresh", "expires_in": 1}
        response = requests.Response()
        response.status_code = 401
        with patch("supabase_backend.auth_request", side_effect=[
            {}, token, user, dict(token, access_token="renewed", expires_in=3600), user,
            requests.HTTPError(response=response),
        ]) as provider:
            self.assertIn("notice", self.client.post("/api/login", json=form).json())
            form["signup"] = False
            login = self.client.post("/api/login", json=form)
            self.assertNotIn("private", login.text)
            self.assertEqual(self.client.get("/api/session").json()["user"], user["email"])
            provider.assert_called_with("user", token="renewed")
            self.assertEqual(self.client.get("/api/journal").status_code, 401)
            self.assertEqual(self.client.get("/api/journal").status_code, 401)
