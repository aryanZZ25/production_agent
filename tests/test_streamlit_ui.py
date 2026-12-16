"""End-to-end Streamlit AppTest suite for app.py, pages/history.py, and pages/insights.py."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

import database
import accounts
from models import (
    ActionItem,
    DailyReflectionReport,
    InsightsSynthesis,
    StatePatch,
    TurnUnderstandingAndReply,
)


class TestStreamlitUI(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(patch.stopall)
        patch.dict("os.environ", {"PLUTO_STORAGE": "local", "SUPABASE_URL": "",
                                  "SUPABASE_DB_URL": "", "SUPABASE_PUBLISHABLE_KEY": ""}).start()
        patch.object(accounts, "DATA_DIR", Path(self.tmpdir.name)).start()
        self.identity = accounts.register("journal_user", "my test password")
        self.db_path = accounts.journal_path(self.identity[0])
        self.orig_db_path = database.DB_PATH
        database.DB_PATH = str(self.db_path)
        database.init_db()

    def tearDown(self) -> None:
        database.DB_PATH = self.orig_db_path
        self.tmpdir.cleanup()

    def signed_in_app(self):
        app = AppTest.from_file("app.py", default_timeout=10)
        app.session_state["account_identity"] = self.identity
        return app.run()

    def test_account_gate_and_private_journal(self):
        app = AppTest.from_file("app.py", default_timeout=10).run()
        self.assertFalse(app.chat_input)
        for page in ("pages/history.py", "pages/insights.py"):
            app.switch_page(page).run()
            self.assertEqual(app.text_input[0].label, "Username")
        app.switch_page("app.py").run()
        app.radio[0].set_value("Register").run()
        app.text_input[0].set_value("second_user")
        app.text_input[1].set_value("another test password")
        app.button[0].click().run()
        self.assertTrue(app.chat_input)
        self.assertNotEqual(app.session_state["account_identity"], self.identity)
        self.assertTrue(accounts.journal_path(app.session_state["account_identity"][0]).exists())
        next(b for b in app.button if b.label == "Sign out").click().run()
        self.assertFalse(app.chat_input)
        app.text_input[0].set_value("journal_user")
        app.text_input[1].set_value("incorrect password")
        app.button[0].click().run()
        self.assertFalse(app.chat_input)
        app.text_input[0].set_value("JOURNAL_USER")
        app.text_input[1].set_value("my test password")
        app.button[0].click().run()
        self.assertEqual(app.session_state["account_identity"], self.identity)
        self.assertTrue(app.chat_input)

    def test_chat_reruns_wrapup_flip_editing_reconciliation_and_new_reflection(self) -> None:
        turn_replies = [
            TurnUnderstandingAndReply(
                intent="reflection_input",
                response_strategy="suggest_wrap_up",
                state_patch=StatePatch(
                    add_tasks_worked_on=["ML decision trees"],
                    add_completed_tasks=["ML tutorial notes"],
                    add_time_spent=["2 hours on ML"],
                    add_distractions=["Instagram"],
                    add_priorities_tomorrow=["Implement decision tree classifier"],
                    add_commitments_made=["Implement decision tree classifier"],
                ),
                topic_addressed="ML study & Instagram",
                ready_to_wrap_up=True,
                assistant_reply="You covered the theory, though implementation is still open. Ready to wrap up whenever you want.",
            ),
            # User changes mind / adds a correction -> ready_to_wrap_up flips back to False!
            TurnUnderstandingAndReply(
                intent="correction",
                response_strategy="clarify",
                state_patch=StatePatch(
                    remove_items=["ML tutorial notes"],
                    add_incomplete_tasks=["ML tutorial notes"],
                ),
                topic_addressed="Correction on notes",
                question_asked="Do you want to keep notes on tomorrow's list?",
                ready_to_wrap_up=False,
                assistant_reply="Updated that to in-progress. Do you want to finish the notes tomorrow before coding?",
            ),
            TurnUnderstandingAndReply(
                intent="explicit_finish",
                response_strategy="suggest_wrap_up",
                state_patch=StatePatch(
                    add_priorities_tomorrow=["Implement decision tree classifier"],
                ),
                ready_to_wrap_up=True,
                assistant_reply="Got it, pulling together your reflection.",
            ),
        ]
        sample_report = DailyReflectionReport(
            daily_overview="You spent two hours on ML, with tutorial notes and implementation still open while Instagram cut into coding time.",
            actual_accomplishments=[],
            work_in_progress=["ML tutorial notes", "Decision tree classifier"],
            challenges_and_distractions=["Instagram"],
            important_observations=["Shifting from passive study to a short coding block will help close the gap."],
            tomorrow_action_plan=[
                ActionItem(
                    action="Implement decision tree classifier",
                    rationale="Turns reading into working code.",
                    estimated_duration="~30 min (estimate)",
                )
            ],
            commitments_to_track=["Implement decision tree classifier"],
        )

        with patch("llm.create_gemini_llm") as mock_factory, patch(
            "llm._invoke_structured"
        ) as mock_invoke:
            mock_factory.return_value = object()
            mock_invoke.side_effect = [turn_replies[0], turn_replies[1], turn_replies[2], sample_report]

            at = self.signed_in_app()
            self.assertFalse(at.exception)
            self.assertEqual(at.session_state["phase"], "chat")

            # Turn 1 sets ready_to_wrap_up = True
            at.chat_input[0].set_value("Studied ML 2h, finished notes, scrolled Instagram, tomorrow I'll code classifier.").run()
            self.assertTrue(at.session_state["ready_to_wrap_up"])

            # Rerun mid-chat must not duplicate messages or re-call LLM
            at.run()
            self.assertEqual(mock_invoke.call_count, 1)
            self.assertEqual(len(at.session_state["messages"]), 3)

            # Turn 2 flips ready_to_wrap_up back to False
            at.chat_input[0].set_value("Wait, I actually didn't finish the tutorial notes.").run()
            self.assertFalse(at.session_state["ready_to_wrap_up"])
            self.assertEqual(at.session_state["journal_state"].completed_tasks, [])
            self.assertEqual(at.session_state["journal_state"].incomplete_tasks, ["ML tutorial notes"])

            # Turn 3 triggers explicit finish -> result saved
            at.chat_input[0].set_value("Wrap up now.").run()
            self.assertFalse(at.exception)
            self.assertEqual(at.session_state["phase"], "result")
            self.assertEqual(database.get_reflection_count(), 1)
            self.assertEqual(database.get_memory_items(kind="distraction")[0]["mention_count"], 1)

            # Rerun on result page must not duplicate DB row or inflate mention_count
            at.run()
            self.assertEqual(database.get_reflection_count(), 1)
            self.assertEqual(database.get_memory_items(kind="distraction")[0]["mention_count"], 1)

            # Edit reflection to remove Instagram and change commitment -> reconciles DB cleanly
            at.text_area[0].set_value("Edited overview for today.")
            at.text_area[3].set_value("")  # remove Instagram
            at.text_area[4].set_value("Write decision tree tests")
            save_btn = [b for b in at.button if b.label == "Save changes"][0]
            save_btn.click().run()
            self.assertFalse(at.exception)
            self.assertEqual(database.get_all_reflections()[0]["summary"], "Edited overview for today.")
            self.assertEqual(len(database.get_memory_items(kind="distraction")), 0)
            uc = [c["text"] for c in database.get_all_commitments() if c["source"] == "user_commitment"]
            self.assertEqual(uc, ["Write decision tree tests"])

            # Start a new reflection -> resets state and references edited commitment
            new_btn = [b for b in at.button if b.label == "Start a new reflection"][0]
            new_btn.click().run()
            self.assertEqual(at.session_state["phase"], "chat")
            self.assertEqual(len(at.session_state["messages"]), 1)
            self.assertIn("Write decision tree tests", at.session_state["messages"][0]["content"])

    def test_chat_api_failure_preserves_state_and_allows_retry(self) -> None:
        recovered_turn = TurnUnderstandingAndReply(
            intent="reflection_input",
            response_strategy="coach",
            state_patch=StatePatch(add_tasks_worked_on=["API testing"]),
            ready_to_wrap_up=False,
            assistant_reply="Which endpoint gave you trouble?",
        )
        with patch("llm.create_gemini_llm") as mock_factory, patch(
            "llm._invoke_structured"
        ) as mock_invoke:
            mock_factory.return_value = object()
            mock_invoke.side_effect = [RuntimeError("Temporary outage"), recovered_turn]

            at = self.signed_in_app()
            at.chat_input[0].set_value("Worked on API testing").run()
            self.assertFalse(at.exception)
            self.assertTrue(at.session_state["pending_retry"])
            self.assertFalse(at.session_state["ready_to_wrap_up"])

            retry_btn = [b for b in at.button if b.label == "Retry last reply"][0]
            retry_btn.click().run()
            self.assertFalse(at.exception)
            self.assertFalse(at.session_state["pending_retry"])
            self.assertEqual(at.session_state["messages"][-1]["content"], "Which endpoint gave you trouble?")

    def test_reflection_failure_preserves_state_and_retries_without_replaying_chat(self) -> None:
        turn1 = TurnUnderstandingAndReply(
            intent="reflection_input",
            response_strategy="coach",
            state_patch=StatePatch(add_completed_tasks=["Built feature X"]),
            ready_to_wrap_up=True,
            assistant_reply="Ready whenever you want to generate.",
        )
        report_ok = DailyReflectionReport(
            daily_overview="You built feature X.",
            actual_accomplishments=["Built feature X"],
        )
        with patch("llm.create_gemini_llm", return_value=object()), patch(
            "llm._invoke_structured",
            side_effect=[turn1, RuntimeError("429 Rate limit"), report_ok],
        ) as mock_invoke:
            at = self.signed_in_app()
            at.chat_input[0].set_value("Built feature X today.").run()
            self.assertEqual(mock_invoke.call_count, 1)

            finish_btn = [b for b in at.button if "generate reflection" in b.label.lower()][0]
            finish_btn.click().run()
            # Reflection failed: stayed in chat, preserved messages + state, showed Retry reflection generation
            self.assertTrue(at.session_state["reflection_failed"])
            self.assertEqual(at.session_state["phase"], "chat")
            self.assertEqual(at.session_state["journal_state"].completed_tasks, ["Built feature X"])
            self.assertEqual(mock_invoke.call_count, 2)

            retry_ref_btn = [b for b in at.button if b.label == "Retry reflection generation"][0]
            retry_ref_btn.click().run()
            self.assertFalse(at.exception)
            self.assertEqual(at.session_state["phase"], "result")
            # Exactly 1 more call (reflection only, NO repeated chat calls!)
            self.assertEqual(mock_invoke.call_count, 3)

    def test_history_and_insights_pages_render_and_work(self) -> None:
        s1 = database.save_reflection(
            "2026-12-11T19:00:00",
            {"conversation": "Studied ML"},
            "Day 1 overview",
            "- Studied decision trees",
            "- Instagram distraction",
            "- Implement decision tree",
        )
        database.save_reflection(
            "2026-12-12T19:00:00",
            {"conversation": "Implemented API"},
            "Day 2 overview",
            "- Shipped auth route",
            "- Instagram distraction",
            "- Write tests",
        )
        database.add_commitment("Implement decision tree", reflection_id=s1)
        database.upsert_memory_item("distraction", "Instagram", reflection_id=s1)
        database.upsert_memory_item("distraction", "Instagram", reflection_id=s1 + 1)

        hist = self.signed_in_app()
        hist.switch_page("pages/history.py").run()
        self.assertFalse(hist.exception)
        done_btn = [b for b in hist.button if b.label == "Done"][0]
        done_btn.click().run()
        self.assertFalse(hist.exception)
        self.assertEqual(len(database.get_open_commitments()), 0)

        synth = InsightsSynthesis(
            executive_summary="Two distinct reflection days logged with 1/1 resolved user commitment completed.",
            recurring_bottlenecks=["Instagram distractions appeared on 2 distinct days."],
            weekly_improvements=["Keep phone outside the study room during coding blocks."],
        )
        with patch("llm.create_gemini_llm") as mock_factory, patch(
            "llm._invoke_structured", return_value=synth
        ):
            mock_factory.return_value = object()
            ins = self.signed_in_app()
            ins.switch_page("pages/insights.py").run()
            self.assertFalse(ins.exception)
            gen_btn = [b for b in ins.button if "Generate weekly review" in b.label][0]
            gen_btn.click().run()
            self.assertFalse(ins.exception)
            self.assertIsNotNone(ins.session_state["insights_synthesis"])

    def test_turn_limit_auto_generates_reflection_and_retries_do_not_double_count(self) -> None:
        side_effects: list[object] = [
            RuntimeError("Transient failure"),  # Failed turn 1 must NOT increment turns_completed
        ]
        for idx in range(8):
            is_off_topic = idx == 4
            side_effects.append(
                TurnUnderstandingAndReply(
                    intent="out_of_scope" if is_off_topic else "reflection_input",
                    response_strategy="coach",
                    state_patch=StatePatch() if is_off_topic else StatePatch(add_tasks_worked_on=[f"Task {idx}"]),
                    ready_to_wrap_up=False,
                    assistant_reply="Let's stick to your work and habits." if is_off_topic else f"Captured {idx}.",
                )
            )
        side_effects.append(
            DailyReflectionReport(
                daily_overview="Completed a full reflection across 7 work turns.",
                actual_accomplishments=["Task 0"],
            )
        )

        with patch("llm.create_gemini_llm", return_value=object()), patch(
            "llm._invoke_structured", side_effect=side_effects
        ) as invoke:
            at = self.signed_in_app()

            # Turn 1 fails -> turns_completed stays 0, retry recovers to 1
            at.chat_input[0].set_value("Turn 0").run()
            self.assertTrue(at.session_state["pending_retry"])
            self.assertEqual(at.session_state["journal_state"].turns_completed, 0)

            retry_btn = [b for b in at.button if b.label == "Retry last reply"][0]
            retry_btn.click().run()
            self.assertEqual(at.session_state["journal_state"].turns_completed, 1)

            # Plain Streamlit rerun must NOT increment turns_completed
            at.run()
            self.assertEqual(at.session_state["journal_state"].turns_completed, 1)

            # Turns 2..8 (including 1 out_of_scope turn) reach hard limit -> auto-generates reflection
            for idx in range(1, 8):
                at.chat_input[0].set_value(f"Turn {idx}").run()

            self.assertFalse(at.exception)
            self.assertEqual(at.session_state["journal_state"].turns_completed, 8)
            self.assertEqual(at.session_state["phase"], "result")
            self.assertEqual(database.get_reflection_count(), 1)
            self.assertEqual(sum(call.kwargs["operation"] == "chat_turn"
                                 for call in invoke.call_args_list), 9)
            self.assertEqual(invoke.call_args.kwargs["operation"], "reflection_report")
            at.run()
            self.assertEqual(len(at.chat_input), 0)
            self.assertEqual(invoke.call_count, 10)
            self.assertNotIn("Task 4", at.session_state["journal_state"].tasks_worked_on)
            rejected = [m["content"] for m in at.session_state["messages"] if m.get("intent") == "out_of_scope"]
            self.assertEqual(rejected, ["Turn 4"])


if __name__ == "__main__":
    unittest.main()
