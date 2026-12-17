"""One tab's conversation. Only the server can advance turns or assemble saved facts."""
from dataclasses import dataclass, field
from datetime import datetime
import time
from uuid import uuid4

import database as db
import llm
from models import DailyReflectionReport, InsightsSynthesis, JournalState, items_match


@dataclass
class Reflection:
    messages: list
    state: JournalState = field(default_factory=JournalState)
    submission: str = field(default_factory=lambda: uuid4().hex)
    diagnostics: llm.DiagnosticsTracker = field(default_factory=llm.DiagnosticsTracker)
    report: DailyReflectionReport | None = None
    saved_id: int | None = None
    review: InsightsSynthesis | None = None
    ready: bool = False
    busy: str = ""
    error: str = ""
    failed: str = ""
    revision: int = 0
    touched: float = field(default_factory=time.monotonic)

    @classmethod
    def start(cls, path):
        return cls([{"role": "assistant", "content": llm.generate_opening_message(path)}])

    @property
    def version(self):
        return f"{self.submission}-{self.revision}"

    def snapshot(self):
        if self.busy:
            return {"busy": self.busy}
        s = self.state
        return {
            "messages": self.messages.copy(), "turns": s.turns_completed,
            "limit": llm.MAX_CONVERSATION_TURNS, "ready": self.ready, "saved": self.saved_id,
            "revision": self.version, "review": self.review,
            "failed": self.failed, "error": self.error,
            "done": len(s.completed_tasks), "ongoing": len(s.incomplete_tasks),
            "challenges": len(s.blockers) + len(s.distractions),
            "planned": bool(s.priorities_tomorrow or s.commitments_made), "rest": s.day_type == "rest",
        }

    def allows(self, action):
        if action == "review":
            return self.failed in ("", "review")
        if self.saved_id:
            return action == "new"
        if self.failed == "save":
            return action == "save"
        if self.failed == "reply":
            return action in ("retry", "finish")
        if self.failed == "report":
            return action in ("finish", "factual") or (
                action == "continue" and self.state.turns_completed < llm.MAX_CONVERSATION_TURNS
            )
        return (action == "send" and self.state.turns_completed < llm.MAX_CONVERSATION_TURNS) or (
            action == "finish" and len(self.messages) > 1
        )

    def wait(self, seconds):
        self.busy = f"Waiting for AI capacity. Checking again within {seconds} seconds."

    def run(self, action, text, path, weekly_data=None):
        # Keep the last successful step so retries never replay a completed model call.
        step = "review" if action == "review" else "reply"
        self.failed = self.error = ""
        try:
            with llm.request_status(self.wait, self.diagnostics):
                if action == "review":
                    self.review = llm.generate_historical_insights(*weekly_data)
                    return
                if action == "continue":
                    return
                if action == "send":
                    self.messages.append({"role": "user", "content": text})
                if action in ("send", "retry") and not self.reply(path):
                    return
                step = "report"
                self.busy = "Writing your reflection and action plan…"
                if action == "factual":
                    self.report = llm.factual_reflection(self.state)
                elif not self.report:
                    self.report = llm.generate_reflection_report(
                        self.messages, self.state, db_path=path,
                        on_recovered_state=lambda state: setattr(self, "state", state),
                    )
                step = "save"
                self.save(path)
        except Exception as exc:
            self.failed = step
            self.error = str(exc) if isinstance(exc, llm.LLMServiceError) else {
                "reply": "Pluto couldn’t complete this reply.",
                "report": "Pluto couldn’t generate your reflection.",
                "save": "Your reflection is ready but couldn’t be saved. Retry saving.",
                "review": "Pluto couldn’t generate your weekly review.",
            }[step]
        finally:
            self.revision += 1
            self.busy = ""

    def reply(self, path):
        turn, self.state, _ = llm.run_chat_turn(self.messages, self.state, db_path=path)
        if turn.intent == "out_of_scope":
            self.messages[-1]["intent"] = "out_of_scope"
        else:
            self.ready = turn.ready_to_wrap_up
        if turn.assistant_reply.strip():
            self.messages.append({"role": "assistant", "content": turn.assistant_reply.strip()})
        return turn.intent == "explicit_finish" or self.state.turns_completed >= llm.MAX_CONVERSATION_TURNS

    def save(self, path):
        transcript = "\n\n".join(
            f"{'You' if m['role'] == 'user' else 'Pluto'}: {m['content']}" for m in self.messages
        )
        responses = {"conversation": transcript, "messages": self.messages,
                     "state": self.state.model_dump(), "report": self.report.model_dump()}
        self.saved_id, _ = db.save_reflection_with_memory(
            date=datetime.now().isoformat(), responses=responses, state=self.state,
            report=self.report, submission_id=self.submission, db_path=path,
            **llm.report_to_legacy_fields(self.report),
        )


def edit_entry(path, entry, changes):
    """Update both the legacy columns and the structured source used by memory."""
    responses = entry["responses"]
    if not isinstance(responses.get("report"), dict):
        db.update_reflection(entry["id"], db_path=path, **{
            key: changes[key].strip() or entry[key] for key in ("summary", "wins", "challenges", "focus")
        })
        return

    def lines(key):
        return [line for raw in changes[key].splitlines() if (line := raw.strip().lstrip("-• "))]

    report = DailyReflectionReport.model_validate(responses["report"])
    report.daily_overview = changes["summary"].strip() or report.daily_overview
    report.actual_accomplishments = lines("wins")
    report.work_in_progress = lines("progress")
    report.challenges_and_distractions = lines("challenges")
    report.commitments_to_track = lines("focus")
    state = JournalState.model_validate(responses.get("state") or {})
    state.completed_tasks = report.actual_accomplishments
    state.incomplete_tasks = report.work_in_progress
    state.commitments_made = state.priorities_tomorrow = report.commitments_to_track
    issues = report.challenges_and_distractions
    state.distractions = [d for d in state.distractions if any(items_match(d, c) for c in issues)]
    state.blockers = [b for b in state.blockers if any(items_match(b, c) for c in issues)]
    for issue in issues:
        if not any(items_match(issue, old) for old in state.distractions + state.blockers):
            state.blockers.append(issue)
    responses.update(report=report.model_dump(), state=state.model_dump())
    db.update_reflection_with_memory(
        entry["id"], responses=responses, state=state, report=report, db_path=path,
        **llm.report_to_legacy_fields(report),
    )
