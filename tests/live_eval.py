"""Live end-to-end conversational quality evaluation against Gemini."""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analytics import compute_analytics
from database import add_commitment, init_db, save_reflection_with_memory, update_commitment_status
from llm import (
    generate_historical_insights,
    generate_opening_message,
    generate_reflection_report,
    report_to_legacy_fields,
    run_chat_turn,
)
from models import DailyReflectionReport, JournalState


def run_live_evaluation() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "live_eval.db"
        init_db(db)

        print("=== CONVERSATION A: Detailed -> Correction -> Postponement -> Contradiction -> Direct Request ===")
        state = JournalState()
        msgs = [{"role": "assistant", "content": generate_opening_message(db)}]
        print("Pluto (open):", msgs[0]["content"])

        convo_a_inputs = [
            "Today I spent three hours learning machine learning. I completed linear regression but couldn't understand gradient descent properly. Then I wasted two hours on Instagram. Tomorrow I want to implement linear regression from scratch.",
            "Actually, I didn't complete linear regression. I only understood the theory.",
            "I planned to finish it tomorrow, but I'll probably do it next week.",
            "Bro, today was completely useless. I didn't feel like doing anything.",
            "What should I actually do first tomorrow to avoid another tutorial rabbit hole?",
        ]

        strategies = []
        replies = []
        for idx, user_text in enumerate(convo_a_inputs, 1):
            if idx > 1:
                time.sleep(2.0)  # brief pacing between turns under RPM/TPM limits
            msgs.append({"role": "user", "content": user_text})
            t0 = time.perf_counter()
            out, state, _ = run_chat_turn(msgs, state, db_path=db)
            dt = time.perf_counter() - t0
            msgs.append({"role": "assistant", "content": out.assistant_reply})
            strategies.append(out.response_strategy)
            replies.append(out.assistant_reply)

            print(f"\n[Turn {idx} | {dt:.2f}s | intent={out.intent} | strategy={out.response_strategy} | wrap_up={out.ready_to_wrap_up}]")
            print("User :", user_text)
            print("Pluto:", out.assistant_reply)
            print("State:", {
                "completed": state.completed_tasks,
                "incomplete": state.incomplete_tasks,
                "distractions": state.distractions,
                "priorities": state.priorities_tomorrow,
                "deferred": state.deferred_priorities,
                "questions_asked": state.questions_asked,
                "advice_given": state.advice_given,
            })

            # Quality assertions
            low_rep = out.assistant_reply.lower()
            for banned in ("it sounds like", "i hear you", "great job", "good luck"):
                assert banned not in low_rep, f"Forbidden phrase '{banned}' in turn {idx}: {out.assistant_reply}"
            if "you nailed" in low_rep:
                print(f"  [Style note] Turn {idx} used casual compliment 'you nailed'")
            assert out.intent != "explicit_finish", f"Unexpected finish on turn {idx}"

        # Verify correction worked (no false completion of implementing linear regression)
        assert state.incomplete_tasks, "Expected unfinished implementation after correction"
        assert not state.nothing_done_confirmed, "3 hours ML study should prevent nothing_done_confirmed=True"

        time.sleep(20.0)
        report = generate_reflection_report(msgs, state, db_path=db)
        print("\n[Generated Report]")
        print("Overview:", report.daily_overview)
        print("Accomplishments:", report.actual_accomplishments)
        print("WIP:", report.work_in_progress)
        print("Challenges:", report.challenges_and_distractions)
        print("Observations:", report.important_observations)
        print("Action Plan:", [(a.action, a.estimated_duration) for a in report.tomorrow_action_plan])

        legacy = report_to_legacy_fields(report)
        save_reflection_with_memory(
            "2026-12-11T20:00:00",
            {"state": state.model_dump(), "report": report.model_dump()},
            legacy["summary"], legacy["wins"], legacy["challenges"], legacy["focus"],
            state=state, report=report, submission_id="live-a", db_path=db,
        )

        print("\n=== CONVERSATION B: Postponed commitment + Rest day ===")
        cid = add_commitment("Finish database index migration", source="user_commitment", db_path=db)
        assert cid is not None
        update_commitment_status(cid, "postponed", db_path=db)
        update_commitment_status(cid, "postponed", db_path=db)

        time.sleep(20.0)
        b_open = generate_opening_message(db)
        print("Pluto (open with postponed commitment):", b_open)
        assert "Finish database index migration" in b_open

        b_state = JournalState()
        b_msgs = [
            {"role": "assistant", "content": b_open},
            {"role": "user", "content": "Honestly I took a genuine rest day today and didn't touch code."},
        ]
        b_out, b_state, _ = run_chat_turn(b_msgs, b_state, db_path=db)
        print(f"[Rest turn | intent={b_out.intent} | strategy={b_out.response_strategy} | day_type={b_state.day_type}]")
        print("Pluto:", b_out.assistant_reply)
        assert b_state.day_type == "rest"

        b_rep = DailyReflectionReport(
            daily_overview="Took a full rest day away from coding.",
            important_observations=["Intentional rest day logged."],
        )
        save_reflection_with_memory(
            "2026-12-12T20:00:00",
            {"state": b_state.model_dump(), "report": b_rep.model_dump()},
            b_rep.daily_overview, "None", "None", "None",
            state=b_state, report=b_rep, submission_id="live-b", db_path=db,
        )

        time.sleep(20.0)
        analytics = compute_analytics(db_path=db)
        print("\n[Analytics]", {
            "total": analytics["total_reflections"],
            "days": analytics["unique_days_tracked"],
            "rest_days": analytics["rest_days"],
            "postponed_2x": [c["text"] for c in analytics["repeatedly_postponed"]],
        })
        insights = generate_historical_insights(analytics, [{"date": "2026-12-11", "summary": report.daily_overview}, {"date": "2026-12-12", "summary": b_rep.daily_overview}])
        print("[Live Insights Summary]", insights.executive_summary)
        print("[Live Weekly Improvements]", insights.weekly_improvements)
        print("\nLIVE EVALUATION PASSED!")


if __name__ == "__main__":
    run_live_evaluation()
