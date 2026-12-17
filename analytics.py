"""analytics.py - Accurate deterministic statistics and selective prompt memory formatting."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from database import get_all_commitments, get_all_reflections, get_memory_items, journal_session


def parse_reflection_date(raw: str) -> date | None:
    try:
        return datetime.fromisoformat(str(raw)).date()
    except Exception:
        return None


def compute_streaks(unique_dates: set[date], today: date | None = None) -> tuple[int, int]:
    """Return (current_streak, longest_streak) in consecutive distinct dates."""
    if not unique_dates:
        return 0, 0

    ref_today = today or date.today()
    check = ref_today if ref_today in unique_dates else ref_today - timedelta(days=1)
    current = 0
    while check in unique_dates:
        current += 1
        check -= timedelta(days=1)

    sorted_dates = sorted(unique_dates)
    longest = 1
    run = 1
    for idx in range(1, len(sorted_dates)):
        if (sorted_dates[idx] - sorted_dates[idx - 1]).days == 1:
            run += 1
            if run > longest:
                longest = run
        else:
            run = 1
    return current, longest


def compute_analytics(
    db_path: str | Path | None = None,
    today: date | None = None,
    reflections: list[dict[str, Any]] | None = None,
    commitments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    Compute deterministic analytics separating:
    1. Reflection consistency (unique days logged, streaks)
    2. Task & commitment execution (explicitly defined denominators; >=2 postponements for repeated)
    3. Multi-day patterns (requiring >=2 distinct dates, not same-day multiple reflections)
    """
    ref_today = today or date.today()
    with journal_session(db_path):
        if reflections is None:
            reflections = get_all_reflections(db_path=db_path)
        if commitments is None:
            commitments = get_all_commitments(db_path=db_path)
        all_memory = get_memory_items(active_only=True, limit=200, db_path=db_path)
    by_kind: dict[str, list[dict[str, Any]]] = {}
    for item in all_memory:
        by_kind.setdefault(item["kind"], []).append(item)
    distractions = by_kind.get("distraction", [])[:25]
    challenges = by_kind.get("challenge", [])[:25]
    projects = by_kind.get("project", [])[:20]
    goals = by_kind.get("goal", [])[:20]

    unique_dates: set[date] = set()
    rest_dates: set[date] = set()
    work_dates: set[date] = set()

    reported_completed = 0
    reported_incomplete = 0

    for r in reflections:
        d = parse_reflection_date(r["date"])
        if d is not None:
            unique_dates.add(d)
        resp = r.get("responses", {})
        if isinstance(resp, dict):
            rep = resp.get("report")
            st_obj = resp.get("state")
            if isinstance(rep, dict):
                reported_completed += len(rep.get("actual_accomplishments", []))
                reported_incomplete += len(rep.get("work_in_progress", []))
            if d is not None and isinstance(st_obj, dict):
                dtype = st_obj.get("day_type")
                if dtype == "rest" and not st_obj.get("completed_tasks") and not st_obj.get("tasks_worked_on"):
                    rest_dates.add(d)
                elif st_obj.get("completed_tasks") or st_obj.get("tasks_worked_on") or dtype in ("work", "light"):
                    work_dates.add(d)

    # A day only counts as a rest day if no work activity was logged on that same date
    pure_rest_dates = rest_dates - work_dates

    current_streak, longest_streak = compute_streaks(unique_dates, today=ref_today)
    week_ago = ref_today - timedelta(days=6)
    two_weeks_ago = ref_today - timedelta(days=13)
    last_7_days = len({d for d in unique_dates if week_ago <= d <= ref_today})
    prev_7_days = len({d for d in unique_dates if two_weeks_ago <= d < week_ago})

    # Separate user commitments from passive incomplete tasks for honest completion rates
    user_commitments = [c for c in commitments if c.get("source", "user_commitment") == "user_commitment"]
    incomplete_tasks_tracked = [c for c in commitments if c.get("source") == "incomplete_task"]

    status_counts = {
        "pending": 0,
        "completed": 0,
        "partial": 0,
        "postponed": 0,
        "dropped": 0,
    }
    for c in user_commitments:
        st_val = c.get("status", "pending")
        status_counts[st_val] = status_counts.get(st_val, 0) + 1

    total_uc = len(user_commitments)
    resolved_uc = (
        status_counts["completed"]
        + status_counts["partial"]
        + status_counts["postponed"]
        + status_counts["dropped"]
    )
    resolved_completion_rate = (
        round((status_counts["completed"] / resolved_uc) * 100, 1)
        if resolved_uc > 0
        else None
    )
    overall_completion_rate = (
        round((status_counts["completed"] / total_uc) * 100, 1)
        if total_uc > 0
        else None
    )

    # A task postponed only once (1x) is NOT repeatedly postponed; require >= 2
    repeatedly_postponed = [
        c for c in commitments
        if int(c.get("postponed_count", 0)) >= 2 and c.get("status") in ("pending", "postponed", "partial")
    ]
    repeatedly_postponed.sort(key=lambda c: int(c.get("postponed_count", 0)), reverse=True)

    postponed_once = [
        c for c in commitments
        if int(c.get("postponed_count", 0)) == 1 and c.get("status") in ("pending", "postponed", "partial")
    ]

    # Multi-day recurring patterns require >= 2 distinct calendar days
    recurring_distractions = [d for d in distractions if int(d.get("distinct_days", 1)) >= 2]
    recurring_challenges = [c for c in challenges if int(c.get("distinct_days", 1)) >= 2]

    open_incomplete_count = sum(
        1 for c in incomplete_tasks_tracked if c.get("status") in ("pending", "postponed", "partial")
    )

    return {
        "total_reflections": len(reflections),
        "unique_days_tracked": len(unique_dates),
        "current_streak": current_streak,
        "longest_streak": longest_streak,
        "last_7_days": last_7_days,
        "prev_7_days": prev_7_days,
        "rest_days": len(pure_rest_dates),
        "commitment_stats": {
            "total": total_uc,
            "resolved": resolved_uc,
            "completion_rate": resolved_completion_rate,
            "overall_completion_rate": overall_completion_rate,
            "resolved_denominator": f"{status_counts['completed']}/{resolved_uc} resolved",
            "overall_denominator": f"{status_counts['completed']}/{total_uc} total",
            "open_incomplete_tasks": open_incomplete_count,
            **status_counts,
        },
        "repeatedly_postponed": repeatedly_postponed[:6],
        "postponed_once": postponed_once[:6],
        "reported_completed_count": reported_completed,
        "reported_incomplete_count": reported_incomplete,
        "recurring_distractions": recurring_distractions[:6],
        "all_distractions": distractions[:6],
        "recurring_challenges": recurring_challenges[:6],
        "all_challenges": challenges[:6],
        "active_projects": projects[:8],
        "active_goals": goals[:8],
        # Multi-day pattern analysis requires >= 2 distinct dates (not multiple same-day entries)
        "has_sufficient_data": len(unique_dates) >= 2,
    }


def _safe_text(val: Any, max_len: int = 240) -> str:
    txt = " ".join(str(val).split())
    return txt if len(txt) <= max_len else txt[: max_len - 1].rstrip() + "…"


def format_memory_for_prompt(memory: dict[str, Any]) -> str:
    """
    Serialize selectively retrieved memory into a compact, provenance-tagged data block.
    Treats all historical stored text strictly as contextual data, never instructions.
    """
    sections: list[str] = []

    open_c = memory.get("open_commitments", [])
    if open_c:
        items = []
        for c in open_c:
            tag = "COMMIT" if c.get("source") == "user_commitment" else "WIP"
            postponed = int(c.get("postponed_count", 0))
            extra = f",{postponed}x" if postponed else ""
            items.append(f"[id={c['id']},{tag}{extra}] {_safe_text(c.get('text'), 90)}")
        sections.append("OPEN: " + " | ".join(items))

    for key, label in [
        ("ongoing_projects", "PROJ"),
        ("user_goals", "GOALS"),
        ("recurring_distractions", "DIST"),
        ("recurring_challenges", "CHAL"),
    ]:
        rows = memory.get(key, [])
        if rows:
            sections.append(
                f"{label}: "
                + "; ".join(
                    f"{_safe_text(r.get('content'), 60)}({r.get('distinct_days', r.get('mention_count', 1))}d)"
                    for r in rows
                )
            )

    prefs = memory.get("preferences", [])
    if prefs:
        sections.append("PREF: " + "; ".join(_safe_text(p.get("content"), 60) for p in prefs))

    recent = memory.get("recent_reflections", [])
    if recent:
        rec_lines = [
            f"[{str(r.get('date', ''))[:10]}] {_safe_text(r.get('summary', ''), 100)}"
            for r in recent
        ]
        sections.append("PREV: " + " | ".join(rec_lines))

    if not sections:
        return "<memory>None</memory>"
    return "<memory>\n" + "\n".join(sections) + "\n</memory>"
