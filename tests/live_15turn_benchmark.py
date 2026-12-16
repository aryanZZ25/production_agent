"""Live Gemini conversation and reflection benchmark up to Pluto’s chat limit."""
from __future__ import annotations

import argparse
import json
import sys
import time
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from database import add_commitment, init_db
from llm import (
    LLMServiceError,
    MAX_CONVERSATION_TURNS,
    generate_opening_message,
    generate_reflection_report,
    get_configured_model,
    get_diagnostics_summary,
    get_reasoning_effort,
    reset_diagnostics,
    run_chat_turn,
)
from models import JournalState


TURNS_15 = [
    "Today I spent 3 hours studying machine learning, focusing on linear regression and gradient descent.",
    "I understood linear regression theory, though gradient descent update intuition was still fuzzy.",
    "Actually, I didn't finish coding linear regression at all — only watched tutorials and took notes.",
    "I also got distracted by Instagram for about 2 hours in the afternoon.",
    "Aside from ML, I finished fixing two small CSS bugs in my portfolio project.",
    "Wait, one of those CSS bugs is still broken on mobile, so only one CSS fix is actually done.",
    "I didn't touch the database index migration I planned earlier.",
    "There weren't any technical blockers today — mostly phone distractions and jumping between tutorials.",
    "I learned that passive videos make me feel busy without actually building anything.",
    "Tomorrow I want to implement linear regression from scratch before opening Instagram.",
    "Actually, let's change plans slightly: tomorrow morning I'll do the database index migration first, and code linear regression in the evening.",
    "What is the best 25-minute first step for the linear regression implementation?",
    "Okay, I'll commit to finishing the database index migration first and coding the 25-minute linear regression script.",
    "Also I realized I work much better when my phone is in another room during the morning block.",
    "That covers everything for today — feel free to give a final thought before I generate the reflection.",
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pace-seconds", type=float, default=0,
                        help="User think time between turns. Zero exercises rapid submissions.")
    pace = parser.parse_args().pace_seconds
    if pace < 0:
        parser.error("pace must be nonnegative")
    turns = TURNS_15[:MAX_CONVERSATION_TURNS]
    reset_diagnostics()
    model = get_configured_model()
    effort = get_reasoning_effort(model)
    print(f"Benchmarking model={model}, reasoning_effort={effort}")

    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "bench15.db"
        init_db(db)
        add_commitment("Database index migration", source="user_commitment", db_path=db)

        state = JournalState()
        msgs = [{"role": "assistant", "content": generate_opening_message(db)}]

        for idx, text in enumerate(turns, 1):
            if idx > 1:
                time.sleep(pace)
            msgs.append({"role": "user", "content": text})
            try:
                out, state, _ = run_chat_turn(msgs, state, db_path=db)
            except LLMServiceError as exc:
                print(f"STOPPED at Turn {idx}: {exc}")
                diag = get_diagnostics_summary()
                print("Diagnostics so far:", diag.model_dump(exclude={"calls"}))
                return 2
            msgs.append({"role": "assistant", "content": out.assistant_reply})
            last_call = get_diagnostics_summary().calls[-1]
            print(
                f"Turn {idx:02d} [{out.response_strategy:12s}] "
                f"in={last_call.input_tokens:4d} out={last_call.output_tokens:3d}(r={last_call.reasoning_tokens:3d}) "
                f"tot={last_call.total_tokens:4d} {last_call.latency_ms:6.0f}ms wait={last_call.rate_limit_waited_s:.2f}s retries={last_call.retries}"
            )
            print(f"    estimated_input={last_call.estimated_input_tokens} "
                  f"completion_cap={last_call.output_budget} reserved_rolling={last_call.reserved_rolling}")

        print("\n--- Final JournalState before Reflection ---")
        print("completed:", state.completed_tasks)
        print("incomplete:", state.incomplete_tasks)
        print("distractions:", state.distractions)
        print("priorities_tomorrow:", state.priorities_tomorrow)
        print("commitments_made:", state.commitments_made)
        print("preferences:", state.preferences_noted)

        try:
            time.sleep(pace)
            report = generate_reflection_report(msgs, state, db_path=db)
        except LLMServiceError as exc:
            print(f"FAILED Reflection generation: {exc}")
            return 3

        ref_call = get_diagnostics_summary().calls[-1]
        print(
            f"\nReflection [{ref_call.method}] "
            f"in={ref_call.input_tokens} out={ref_call.output_tokens}(r={ref_call.reasoning_tokens}) "
            f"tot={ref_call.total_tokens} {ref_call.latency_ms:.0f}ms wait={ref_call.rate_limit_waited_s:.2f}s retries={ref_call.retries}"
        )
        print("Overview:", report.daily_overview)
        print("Accomplishments:", report.actual_accomplishments)
        print("WIP:", report.work_in_progress)
        print("Challenges:", report.challenges_and_distractions)
        print("Lessons:", report.lessons_learned)
        print("Commitment review:", report.previous_commitment_review)
        print("Observations:", report.important_observations)
        print("Action plan:", [(a.action, a.estimated_duration) for a in report.tomorrow_action_plan])

        diag = get_diagnostics_summary()
        print(f"\n=== AGGREGATE DIAGNOSTICS ({len(turns)} turns + 1 reflection) ===")
        print(
            f"calls={diag.total_calls} retries={diag.total_retries} "
            f"in={diag.total_input_tokens} out={diag.total_output_tokens} "
            f"reasoning={diag.total_reasoning_tokens} total={diag.total_tokens} "
            f"latency_ms={diag.total_latency_ms:.0f} rate_wait_s={diag.total_rate_limit_wait_s:.2f}"
        )
        chat = [c for c in diag.calls if c.operation == "chat_turn"]
        reflection = [c for c in diag.calls if c.operation == "reflection_report"]
        print("Metrics:", json.dumps({
            "pace_seconds": pace, "turns": len(turns),
            "avg_input_per_turn": sum(c.input_tokens for c in chat)/len(turns),
            "avg_output_per_turn": sum(c.output_tokens for c in chat)/len(turns),
            "avg_turn_ms_including_wait": sum(c.latency_ms for c in chat)/len(turns),
            "reflection_ms_including_wait": sum(c.latency_ms for c in reflection),
            "reflection_input": sum(c.input_tokens for c in reflection),
            "reflection_output": sum(c.output_tokens for c in reflection),
            **diag.model_dump(exclude={"calls", "last_error", "last_rate_limit"})
        }))
        if diag.last_rate_limit:
            print("last_headers:", diag.last_rate_limit.model_dump())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
