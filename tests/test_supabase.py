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
