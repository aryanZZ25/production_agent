"""Opt-in Gemini check using only synthetic entries in a temporary journal."""
from datetime import date, timedelta
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from analytics import compute_analytics
from database import get_all_reflections, save_reflection_with_memory
from llm import (LLMServiceError, generate_historical_insights, generate_reflection_report,
                 get_configured_model, report_to_legacy_fields, run_chat_turn)
from models import DailyReflectionReport, JournalState


def smoke():
    with tempfile.TemporaryDirectory() as temp:
        db = Path(temp) / "synthetic.db"
        print("Testing", get_configured_model())
        messages = [{"role": "user", "content": "I finished the library catalog today. "
                     "Tomorrow I will review the index. Please wrap up."}]
        turn, state, _ = run_chat_turn(messages, JournalState(), db_path=db)
        if not turn.assistant_reply.strip():
            raise RuntimeError("Empty chat response")
        print("Chat passed")
        messages.append({"role": "assistant", "content": turn.assistant_reply})
        report = generate_reflection_report(messages, state, db_path=db)
        if not report.daily_overview.strip():
            raise RuntimeError("Empty reflection")
        print("Reflection passed")
        for offset, entry, facts in [
            (1, DailyReflectionReport(daily_overview="Drafted the library catalog."), JournalState()),
            (0, report, state),
        ]:
            fields = report_to_legacy_fields(entry)
            save_reflection_with_memory(
                (date.today() - timedelta(days=offset)).isoformat(),
                {"state": facts.model_dump(), "report": entry.model_dump()},
                fields["summary"], fields["wins"], fields["challenges"], fields["focus"],
                state=facts, report=entry, db_path=db,
            )
        analytics = compute_analytics(db_path=db)
        if not analytics["has_sufficient_data"]:
            raise RuntimeError("Missing saved reflections")
        insights = generate_historical_insights(analytics, get_all_reflections(db_path=db))
        if not insights.executive_summary.strip():
            raise RuntimeError("Empty insights")
        print("History and insights passed")


if __name__ == "__main__":
    try:
        smoke()
    except LLMServiceError as exc:
        sys.exit(str(exc))
