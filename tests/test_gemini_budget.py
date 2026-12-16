"""Admission and Gemini integration tests use SQLite, simulated time and synthetic data."""
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from database import init_db
from gemini_budget import DailyQuotaError, Limits, LLMServiceError, RateLimitController
from llm import (
    DiagnosticsTracker, _guard_request, _invoke_structured, _observe_response,
    create_gemini_llm, factual_reflection, generate_reflection_report, request_status,
)
from models import JournalState, ReflectionGuidance


class Clock:
    def __init__(self):
        self.now = 100000.
        self.on_sleep = None

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        if self.on_sleep:
            self.on_sleep()
        self.now += seconds


class BudgetTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"budget.db"
        self.clock = Clock()
        self.limits = Limits(8000, 30, 200000, 1000, 131072, 65536)
        self.manager = self.make_manager()

    def make_manager(self, **kwargs):
        return RateLimitController(limits=self.limits, clock=self.clock, sleep=self.clock.sleep,
                                   path=self.path, **kwargs)

    def call(self, tokens, operation="reflection_report"):
        return self.manager.acquire([tokens-100], 100, operation)

    def test_minute_window_reconciliation_and_wait(self):
        first = self.call(5000)
        self.manager.settle(first, (3000, 200))
        second = self.call(3200)
        self.manager.settle(second, (3000, 200))
        self.assertEqual(second.waited, 0)
        waits = []
        with request_status(waits.append):
            third = self.manager.acquire([200], 100, "reflection_report", waits.append)
        self.assertEqual(third.waited, 60)
        self.assertEqual(waits[0], 60)
        self.assertEqual(waits[-1], 1)

    def test_simultaneous_managers_cannot_double_spend(self):
        participants = 8
        gate = Barrier(participants)

        def reserve(_):
            manager = self.make_manager(max_auto_wait_s=0)
            gate.wait()
            try:
                return manager.acquire([1500], 100, "reflection_report")
            except LLMServiceError:
                return None

        with ThreadPoolExecutor(max_workers=participants) as pool:
            accepted = [r for r in pool.map(reserve, range(participants)) if r]
        self.assertEqual(len(accepted), 4)
        self.assertEqual(max(t.reserved_rolling for t in accepted), 6400)

    def test_late_response_reconciles_at_completion(self):
        ticket = self.call(6400)
        self.clock.sleep(61)
        other = self.make_manager(max_auto_wait_s=0)
        with self.assertRaises(LLMServiceError):
            other.acquire([1000], 100, "reflection_report")
        self.manager.settle(ticket, (350, 50))
        self.assertEqual(other.acquire([5500], 100, "reflection_report").waited, 0)

    def test_reflection_reserve_and_smaller_candidate(self):
        first = self.call(3500, "chat_turn")
        self.manager.settle(first, (3000, 500))
        chat = self.manager.acquire([2600, 1400], 100, "chat_turn")
        self.assertEqual(chat.choice, 1)
        self.assertEqual(chat.waited, 0)
        reflection = self.call(1400)
        self.assertEqual(reflection.waited, 0)
        self.assertEqual(reflection.reserved_rolling, 6400)

    def test_context_limit_and_oversize_are_local_failures(self):
        self.limits = replace(self.limits, context=1000)
        self.manager = self.make_manager()
        with self.assertRaisesRegex(LLMServiceError, "compact context"):
            self.call(1200)
        self.assertEqual(self.manager.acquire([2000, 200], 100, "chat_turn").choice, 1)

    def test_header_units_margin_and_missing_headers(self):
        self.manager.record_headers({"X-RateLimit-Limit-Tokens": "4000",
                                     "X-RateLimit-Remaining-Tokens": "1000",
                                     "X-RateLimit-Reset-Tokens": "35s",
                                     "X-RateLimit-Limit-Requests": "2"})
        self.assertEqual(self.call(300).waited, 35)
        self.assertEqual(self.call(300).waited, 0)
        with self.assertRaises(DailyQuotaError):
            self.call(300)
        self.assertEqual(self.clock.now, 100035)

    def test_separate_rpm_and_daily_tokens(self):
        self.limits = replace(self.limits, rpm=1, tpd=700)
        self.manager = self.make_manager()
        self.manager.settle(self.call(400), (250, 150))
        second = self.call(300)
        self.assertEqual(second.waited, 60)
        self.manager.settle(second, (200, 100))
        with self.assertRaises(DailyQuotaError):
            self.call(150)
        self.clock.sleep(86400)
        self.assertEqual(self.call(150).waited, 0)

    def test_old_and_new_defaults_share_quota_and_accept_overrides(self):
        with patch.dict("os.environ", {}, clear=True):
            current = RateLimitController(path=self.path)
            self.assertEqual(current.model, "gemini-3.5-flash-lite")
            legacy = RateLimitController(model="models/gemini-2.5-flash", path=self.path)
            self.assertEqual(current.model, legacy.model)
            self.assertEqual(current.limits, legacy.limits)
            with patch.dict("os.environ", {"GEMINI_RPM_LIMIT": "7"}):
                self.assertEqual(Limits.configured(current.model).rpm, 7)

    def test_unknown_model_needs_verified_configuration(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(LLMServiceError, "daily limits"):
                Limits.configured("other-model")

    def test_mock_provider_retry_after_and_usage_on_parse_failure(self):
        model = self.manager.model
        sent = []
        answers = [
            (429, {"error": {"code": 429, "message": "minute rate limit", "status": "RESOURCE_EXHAUSTED"}},
             {"retry-after": "37"}),
            (200, self.completion("broken"), {}),
            (200, self.completion('{"tomorrow_action_plan":[{"action":"Finish the draft"}]}', tool=True), {}),
        ]

        def respond(request):
            sent.append((self.clock(), request.read()))
            status, body, headers = answers.pop(0)
            return httpx.Response(status, json=body, headers=headers)

        tracker = DiagnosticsTracker()
        client_args = {
            "transport": httpx.MockTransport(respond),
            "event_hooks": {"request": [_guard_request], "response": [_observe_response]},
        }
        with patch("llm._client_args", return_value=client_args), patch("llm.load_dotenv"), patch.dict(
            "os.environ", {"GEMINI_API_KEY": "synthetic"}, clear=False
        ):
            llm = create_gemini_llm(model)
            with patch("llm.time.sleep"):
                result = _invoke_structured(llm, ReflectionGuidance, "Make a reflection", "Synthetic entry",
                                            operation="reflection_report", rate_limiter=self.manager, tracker=tracker)
        self.assertEqual(result.tomorrow_action_plan[0].action, "Finish the draft")
        self.assertGreaterEqual(sent[1][0]-sent[0][0], 37)
        self.assertEqual(len(sent), 3)
        summary = tracker.snapshot()
        self.assertEqual(summary.http_429_events, 1)
        self.assertEqual(summary.total_retries, 2)
        self.assertEqual(summary.total_tokens, 200)
        self.assertEqual(summary.calls[-1].output_budget, 960)
        with self.manager.transaction() as conn:
            holds = conn.execute("SELECT input+output FROM usage ORDER BY id").fetchall()
        self.assertGreater(holds[0][0], 960)
        self.assertEqual([r[0] for r in holds[1:]], [100, 100])

    @staticmethod
    def completion(content, tool=False):
        import json as _json
        part = (
            {"functionCall": {"name": "ReflectionGuidance", "args": _json.loads(content)}}
            if tool
            else {"text": content}
        )
        return {
            "candidates": [{
                "content": {"role": "model", "parts": [part]},
                "finishReason": "STOP",
            }],
            "usageMetadata": {
                "promptTokenCount": 70,
                "candidatesTokenCount": 30,
                "totalTokenCount": 100,
            },
        }

    def test_daily_response_blocks_dedicated_retry_without_dispatch(self):
        class Provider:
            calls = 0

            def invoke(self, messages):
                self.calls += 1
                raise RuntimeError("Error code: 429 - tokens per day (TPD). Try again in 2h.")

        provider = Provider()
        for _ in range(3):
            with self.assertRaises(DailyQuotaError):
                _invoke_structured(provider, ReflectionGuidance, "Reflect", "Recorded facts",
                                   rate_limiter=self.manager, tracker=DiagnosticsTracker())
        self.assertEqual(provider.calls, 1)
        self.assertEqual(self.clock(), 100000)

    def test_delayed_reflection_keeps_state_and_transcript(self):
        db = self.path.with_name("journal.db")
        init_db(db)
        msgs = [{"role": role, "content": f"Entry {turn}"} for turn in range(15)
                for role in ("user", "assistant")]
        state = JournalState(completed_tasks=["Recorded task"], commitments_made=["Ship draft"],
                             time_spent=["45 minutes on the draft"])
        initial = state.model_dump(), [dict(m) for m in msgs]

        def check_preserved():
            self.assertEqual((state.model_dump(), msgs), initial)

        self.clock.on_sleep = check_preserved
        self.manager.settle(self.call(6400), (6000, 400))
        tracker = DiagnosticsTracker()
        fake = SimpleNamespace(invoke=lambda messages: ReflectionGuidance())
        with patch("llm.get_rate_limit_controller", return_value=self.manager), request_status(lambda _: None, tracker):
            report = generate_reflection_report(msgs, state, db, llm=fake)
        self.assertEqual(tracker.snapshot().total_rate_limit_wait_s, 60)
        self.assertEqual(report.commitments_to_track, ["Ship draft"])
        fallback = factual_reflection(state)
        self.assertEqual(fallback.time_spent, state.time_spent)
        self.assertEqual(fallback.tomorrow_action_plan, [])
        self.assertEqual(fallback.important_observations, [])
        check_preserved()
