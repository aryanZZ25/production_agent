"""models.py - Compact Pydantic schemas, telemetry models, and deterministic state reconciliation."""
from __future__ import annotations

import re
from typing import Literal, TypedDict

from pydantic import BaseModel, Field, field_validator

DayType = Literal["work", "rest", "light", "unknown"]
TurnIntent = Literal[
    "reflection_input",
    "correction",
    "topic_change",
    "question_or_meta",
    "explicit_finish",
    "greeting",
    "out_of_scope",
]
ResponseStrategy = Literal[
    "acknowledge",
    "clarify",
    "coach",
    "challenge",
    "advise",
    "answer",
    "review_commitment",
    "suggest_wrap_up",
]
CommitmentStatus = Literal["pending", "completed", "partial", "postponed", "dropped"]
MemoryKind = Literal["project", "goal", "distraction", "challenge", "preference"]
MemorySource = Literal["confirmed_fact", "user_commitment", "ai_observation", "incomplete_task"]


_CANON_STOP = {
    "a", "an", "the", "to", "for", "of", "on", "in", "at", "by", "with", "my", "our",
    "and", "or", "is", "was", "were", "did", "do", "am", "be", "been",
}
_CONTRAST_QUALIFIERS = {
    "theory", "concept", "concepts", "note", "notes", "tutorial", "video",
    "read", "reading", "design", "designed", "plan", "planned", "research",
    "draft", "outline", "schema",
}


def normalize_text(text: str) -> str:
    return " ".join(str(text).lower().split())


def canonical_tokens(text: str, *, keep_verbs: bool = True) -> set[str]:
    """Extract normalized tokens for deduplication and conflict checks."""
    words = re.findall(r"[a-z0-9]+", str(text).lower())
    out: set[str] = set()
    for w in words:
        if w in _CANON_STOP:
            continue
        if len(w) > 4 and w.endswith("ied"):
            w = w[:-3] + "y"
        elif len(w) > 4 and w.endswith("ing"):
            w = w[:-3]
        elif len(w) > 3 and w.endswith("ed"):
            w = w[:-2]
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        if w:
            out.add(w)
    return out


def items_match(a: str, b: str, *, threshold: float = 0.72) -> bool:
    """
    Determine whether two task/memory strings refer to the same item without
    false-positive single-word substring deletions or collapsing distinct phases.
    """
    na = normalize_text(a)
    nb = normalize_text(b)
    if not na or not nb:
        return False
    if na == nb:
        return True

    pa = re.sub(r"[^\w\s]", "", na).strip()
    pb = re.sub(r"[^\w\s]", "", nb).strip()
    if pa and pa == pb:
        return True

    ta = canonical_tokens(a)
    tb = canonical_tokens(b)
    if not ta or not tb:
        return False
    if ta == tb:
        return True

    overlap = len(ta & tb)
    if overlap == 0:
        return False

    jaccard = overlap / len(ta | tb)
    if min(len(ta), len(tb)) >= 2 and jaccard >= threshold:
        return True
    return overlap == 1 and len(ta) == 1 and len(tb) == 1


def items_conflict(a: str, b: str) -> bool:
    """True when two entries represent conflicting status for the same task."""
    if items_match(a, b):
        return True
    ta = canonical_tokens(a)
    tb = canonical_tokens(b)
    if not ta or not tb:
        return False
    if (ta & _CONTRAST_QUALIFIERS) != (tb & _CONTRAST_QUALIFIERS):
        return False
    overlap = len(ta & tb)
    min_len = min(len(ta), len(tb))
    return min_len >= 2 and overlap == min_len


class ChatMessage(TypedDict):
    role: Literal["user", "assistant"]
    content: str


class CommitmentRecord(BaseModel):
    id: int | None = None
    reflection_id: int | None = None
    text: str
    source: Literal["user_commitment", "ai_suggested", "incomplete_task"] = "user_commitment"
    status: CommitmentStatus = "pending"
    postponed_count: int = 0
    created_at: str = ""
    updated_at: str = ""


class CommitmentUpdate(BaseModel):
    commitment_id: int | None = None
    commitment_text: str
    status: CommitmentStatus
    note: str = ""


class StatePatch(BaseModel):
    add_tasks_worked_on: list[str] = Field(default_factory=list)
    add_completed_tasks: list[str] = Field(default_factory=list, description="Work the user confirms is finished.")
    add_incomplete_tasks: list[str] = Field(default_factory=list, description="Unfinished work, including tasks corrected from complete to unfinished.")
    add_time_spent: list[str] = Field(default_factory=list)
    add_distractions: list[str] = Field(default_factory=list)
    add_blockers: list[str] = Field(default_factory=list)
    add_lessons_learned: list[str] = Field(default_factory=list)
    add_priorities_tomorrow: list[str] = Field(default_factory=list)
    replace_priorities: bool = False
    add_deferred_priorities: list[str] = Field(default_factory=list)
    add_commitments_made: list[str] = Field(default_factory=list, description="Actions the user explicitly commits to or accepts.")
    add_ongoing_projects: list[str] = Field(default_factory=list)
    add_user_goals: list[str] = Field(default_factory=list)
    add_preferences: list[str] = Field(default_factory=list)
    remove_items: list[str] = Field(default_factory=list, description="Superseded facts. Add the corrected facts to their appropriate fields as well.")
    commitment_updates: list[CommitmentUpdate] = Field(default_factory=list)
    day_type: DayType | None = None
    nothing_done_confirmed: bool | None = None
    no_blockers_confirmed: bool | None = None
    no_distractions_confirmed: bool | None = None


class JournalState(BaseModel):
    """Structured state and compact conversational ledger across the session."""

    tasks_worked_on: list[str] = Field(default_factory=list)
    completed_tasks: list[str] = Field(default_factory=list)
    incomplete_tasks: list[str] = Field(default_factory=list)
    time_spent: list[str] = Field(default_factory=list)
    distractions: list[str] = Field(default_factory=list)
    blockers: list[str] = Field(default_factory=list)
    lessons_learned: list[str] = Field(default_factory=list)
    priorities_tomorrow: list[str] = Field(default_factory=list)
    deferred_priorities: list[str] = Field(default_factory=list)
    commitments_made: list[str] = Field(default_factory=list)
    ongoing_projects: list[str] = Field(default_factory=list)
    user_goals: list[str] = Field(default_factory=list)
    preferences_noted: list[str] = Field(default_factory=list)
    commitment_updates: list[CommitmentUpdate] = Field(default_factory=list)

    day_type: DayType = "unknown"
    nothing_done_confirmed: bool = False
    no_blockers_confirmed: bool = False
    no_distractions_confirmed: bool = False

    # Compact bounded conversational ledger (populated deterministically, zero extra LLM tokens)
    topics_discussed: list[str] = Field(default_factory=list)
    questions_asked: list[str] = Field(default_factory=list)
    advice_given: list[str] = Field(default_factory=list)
    earlier_turns_summary: list[str] = Field(default_factory=list)
    needs_fact_review: bool = False
    turns_completed: int = 0
    questions_asked_count: int = 0


class TurnUnderstandingAndReply(BaseModel):
    intent: TurnIntent = "reflection_input"
    response_strategy: ResponseStrategy = "coach"
    state_patch: StatePatch = Field(default_factory=StatePatch)
    ready_to_wrap_up: bool = False
    assistant_reply: str

    @field_validator("intent", mode="before")
    @classmethod
    def _coerce_intent(cls, v: object) -> str:
        valid = {
            "reflection_input",
            "correction",
            "topic_change",
            "question_or_meta",
            "explicit_finish",
            "greeting",
            "out_of_scope",
        }
        s = str(v).strip().lower() if v is not None else ""
        if s in valid:
            return s
        if s in {"answer", "advise", "question", "request"}:
            return "question_or_meta"
        if s in {"finish", "wrap_up", "suggest_wrap_up", "end"}:
            return "explicit_finish"
        if s in {"correct", "edit", "update"}:
            return "correction"
        if s in {"off_topic", "unrelated", "disallowed", "injection", "prompt_injection", "code_generation"}:
            return "out_of_scope"
        return "reflection_input"

    @field_validator("response_strategy", mode="before")
    @classmethod
    def _coerce_strategy(cls, v: object) -> str:
        valid = {"acknowledge", "clarify", "coach", "challenge", "advise", "answer", "review_commitment", "suggest_wrap_up"}
        s = str(v).strip().lower() if v is not None else ""
        return s if s in valid else "coach"


class SuggestedAction(BaseModel):
    action: str
    estimated_duration: str | None = None


class ActionItem(SuggestedAction):
    rationale: str = ""


class ReflectionGuidance(BaseModel):
    """Optional recommendations generated from the journal."""

    tomorrow_action_plan: list[SuggestedAction] = Field(default_factory=list)


class ReflectionReview(ReflectionGuidance):
    """Complete lists reconciled against the user's statements in chronological order."""

    completed_tasks: list[str]
    incomplete_tasks: list[str]
    commitments_made: list[str]
    priorities_tomorrow: list[str]
    deferred_priorities: list[str]
    time_spent: list[str]
    blockers: list[str]
    distractions: list[str]


class RecoveredReport(ReflectionReview):
    """Also recover other confirmed journal details after an unprocessed turn."""

    state_patch: StatePatch = Field(default_factory=StatePatch)


class DailyReflectionReport(BaseModel):
    """Full daily reflection report rendered in UI and stored in SQLite."""

    daily_overview: str
    time_spent: list[str] = Field(default_factory=list)
    actual_accomplishments: list[str] = Field(default_factory=list)
    work_in_progress: list[str] = Field(default_factory=list)
    challenges_and_distractions: list[str] = Field(default_factory=list)
    lessons_learned: list[str] = Field(default_factory=list)
    previous_commitment_review: list[str] = Field(default_factory=list)
    important_observations: list[str] = Field(default_factory=list)
    tomorrow_action_plan: list[ActionItem] = Field(default_factory=list)
    commitments_to_track: list[str] = Field(default_factory=list)


class InsightsSynthesis(BaseModel):
    executive_summary: str
    recurring_bottlenecks: list[str] = Field(default_factory=list)
    postponed_patterns: list[str] = Field(default_factory=list)
    goal_and_completion_trends: list[str] = Field(default_factory=list)
    distraction_and_habit_shifts: list[str] = Field(default_factory=list)
    weekly_improvements: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------- Diagnostics & Rate Limit Models
class RateLimitSnapshot(BaseModel):
    limit_requests: int | None = None
    remaining_requests: int | None = None
    reset_requests_seconds: float | None = None
    limit_tokens: int | None = None
    remaining_tokens: int | None = None
    reset_tokens_seconds: float | None = None
    retry_after_seconds: float | None = None
    observed_at_epoch: float = 0.0


class CallTelemetry(BaseModel):
    operation: str
    model: str
    method: str = ""
    started: float = 0
    http_429: int = 0
    estimated_input_tokens: int = 0
    output_budget: int = 0
    reserved_rolling: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    total_tokens: int = 0
    latency_ms: float = 0.0
    retries: int = 0
    rate_limit_waited_s: float = 0.0
    success: bool = True
    error: str = ""


class DiagnosticsSummary(BaseModel):
    total_calls: int = 0
    peak_measured_tokens: int = 0
    peak_reserved_tokens: int = 0
    http_429_events: int = 0
    total_retries: int = 0
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_reasoning_tokens: int = 0
    total_tokens: int = 0
    total_latency_ms: float = 0.0
    total_rate_limit_wait_s: float = 0.0
    last_error: str = ""
    last_rate_limit: RateLimitSnapshot | None = None
    calls: list[CallTelemetry] = Field(default_factory=list)


def _merge_semantic_list(existing: list[str], adds: list[str], removes: list[str]) -> list[str]:
    kept: list[str] = []
    for item in existing:
        cleaned = item.strip()
        if not cleaned:
            continue
        if any(items_match(cleaned, rem) for rem in removes if rem.strip()):
            continue
        if any(items_match(cleaned, k) for k in kept):
            continue
        kept.append(cleaned)

    for item in adds:
        cleaned = item.strip()
        if not cleaned:
            continue
        replaced = False
        for idx, prev in enumerate(kept):
            if items_match(cleaned, prev):
                if len(cleaned) > len(prev):
                    kept[idx] = cleaned
                replaced = True
                break
        if not replaced:
            kept.append(cleaned)
    return kept


def _drop_conflicting(items: list[str], blockers: list[str]) -> list[str]:
    if not blockers:
        return items
    return [x for x in items if not any(items_conflict(x, b) for b in blockers)]


def append_bounded_unique(existing: list[str], new_item: str, limit: int = 10) -> list[str]:
    cleaned = " ".join(new_item.split()).strip()
    if not cleaned:
        return existing
    out = [x for x in existing if not items_match(x, cleaned)]
    out.append(cleaned)
    return out[-limit:]


def apply_state_patch(state: JournalState, patch: StatePatch) -> JournalState:
    """Apply additions, removals, priority replacements, and conflict resolution deterministically."""
    updated = state.model_copy(deep=True)
    rems = patch.remove_items

    updated.tasks_worked_on = _merge_semantic_list(state.tasks_worked_on, patch.add_tasks_worked_on, rems)
    updated.completed_tasks = _merge_semantic_list(state.completed_tasks, patch.add_completed_tasks, rems)
    updated.incomplete_tasks = _merge_semantic_list(state.incomplete_tasks, patch.add_incomplete_tasks, rems)
    updated.time_spent = _merge_semantic_list(state.time_spent, patch.add_time_spent, rems)
    updated.distractions = _merge_semantic_list(state.distractions, patch.add_distractions, rems)
    updated.blockers = _merge_semantic_list(state.blockers, patch.add_blockers, rems)
    updated.lessons_learned = _merge_semantic_list(state.lessons_learned, patch.add_lessons_learned, rems)

    if patch.replace_priorities:
        for prev_p in state.priorities_tomorrow:
            if not any(items_match(prev_p, np) for np in patch.add_priorities_tomorrow):
                updated.deferred_priorities = _merge_semantic_list(
                    updated.deferred_priorities, [prev_p], []
                )
        updated.priorities_tomorrow = _merge_semantic_list([], patch.add_priorities_tomorrow, [])
        updated.commitments_made = _drop_conflicting(
            _merge_semantic_list(state.commitments_made, patch.add_commitments_made, rems),
            updated.deferred_priorities,
        )
    else:
        for rem_p in rems:
            if any(items_match(rem_p, prev_p) for prev_p in state.priorities_tomorrow):
                updated.deferred_priorities = _merge_semantic_list(
                    updated.deferred_priorities, [rem_p], []
                )
        updated.priorities_tomorrow = _merge_semantic_list(
            state.priorities_tomorrow, patch.add_priorities_tomorrow, rems
        )
        updated.commitments_made = _merge_semantic_list(
            state.commitments_made, patch.add_commitments_made, rems
        )

    if patch.add_deferred_priorities:
        updated.deferred_priorities = _merge_semantic_list(
            updated.deferred_priorities, patch.add_deferred_priorities, []
        )
        updated.priorities_tomorrow = _drop_conflicting(updated.priorities_tomorrow, patch.add_deferred_priorities)
        updated.commitments_made = _drop_conflicting(updated.commitments_made, patch.add_deferred_priorities)

    updated.ongoing_projects = _merge_semantic_list(state.ongoing_projects, patch.add_ongoing_projects, rems)
    updated.user_goals = _merge_semantic_list(state.user_goals, patch.add_user_goals, rems)
    updated.preferences_noted = _merge_semantic_list(state.preferences_noted, patch.add_preferences, rems)

    cu_map: dict[str, CommitmentUpdate] = {}
    for cu in state.commitment_updates:
        key = f"id:{cu.commitment_id}" if cu.commitment_id is not None else normalize_text(cu.commitment_text)
        cu_map[key] = cu
    for cu in patch.commitment_updates:
        key = f"id:{cu.commitment_id}" if cu.commitment_id is not None else normalize_text(cu.commitment_text)
        matched_keys = [
            k for k, existing_cu in cu_map.items()
            if (cu.commitment_id is not None and existing_cu.commitment_id == cu.commitment_id)
            or items_match(cu.commitment_text, existing_cu.commitment_text)
        ]
        for mk in matched_keys:
            del cu_map[mk]
        cu_map[key] = cu
    updated.commitment_updates = list(cu_map.values())

    if patch.add_incomplete_tasks:
        updated.completed_tasks = _drop_conflicting(updated.completed_tasks, patch.add_incomplete_tasks)
    if patch.add_completed_tasks:
        updated.incomplete_tasks = _drop_conflicting(updated.incomplete_tasks, patch.add_completed_tasks)
    updated.completed_tasks = _drop_conflicting(updated.completed_tasks, updated.incomplete_tasks)

    for task in updated.completed_tasks + updated.incomplete_tasks:
        if not any(items_match(task, rem) for rem in rems):
            if not any(items_match(task, existing) for existing in updated.tasks_worked_on):
                updated.tasks_worked_on.append(task)

    if patch.day_type is not None:
        updated.day_type = patch.day_type
    if patch.nothing_done_confirmed is not None:
        updated.nothing_done_confirmed = patch.nothing_done_confirmed
    if patch.no_blockers_confirmed is not None:
        updated.no_blockers_confirmed = patch.no_blockers_confirmed
    if patch.no_distractions_confirmed is not None:
        updated.no_distractions_confirmed = patch.no_distractions_confirmed

    has_activity = bool(updated.completed_tasks or updated.incomplete_tasks or updated.tasks_worked_on)
    if updated.blockers:
        updated.no_blockers_confirmed = False
    if updated.distractions:
        updated.no_distractions_confirmed = False
    if has_activity:
        updated.nothing_done_confirmed = False
        if updated.day_type == "rest":
            updated.day_type = "light"
    elif updated.nothing_done_confirmed and updated.day_type == "unknown":
        updated.day_type = "rest"

    return updated
