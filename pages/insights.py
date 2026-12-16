"""
pages/insights.py - Deterministic Analytics + Grounded AI Historical Insights.
"""
from __future__ import annotations

import os
import sys

import streamlit as st

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from analytics import compute_analytics
from database import deactivate_memory_item, get_all_reflections, init_db, journal_session
from llm import LLMServiceError, generate_historical_insights, request_status
from models import InsightsSynthesis
from theme import (
    esc,
    notice,
    waiting_html,
    empty_state,
    page_header,
    inject_theme,
    journal_access,
    render_bullets_card,
    render_result_card,
    render_sidebar,
)

st.set_page_config(
    page_title="Insights - Pluto",
    layout="centered",
    initial_sidebar_state="auto",
)
inject_theme()
from accounts import require_account
require_account()
with journal_access(), journal_session():
    render_sidebar("insights")
    init_db()
    reflections = get_all_reflections()
    analytics = compute_analytics(reflections=reflections)
count = analytics["total_reflections"]

page_header("Insights", "Habits & commitment trends")

# ── Deterministic Stats ───────────────────────────────────────────────────────
c_stats = analytics["commitment_stats"]
rate_str = f"{c_stats['completion_rate']:g}%" if c_stats["completion_rate"] is not None else "—"
rate_sub = (
    c_stats["resolved_denominator"]
    if c_stats["resolved"] > 0
    else c_stats["overall_denominator"]
)

metrics = [
    ("Reflections", str(count), f"{analytics['unique_days_tracked']} distinct days"),
    ("Day streak", str(analytics["current_streak"]), f"Best streak · {analytics['longest_streak']}"),
    ("Completion", rate_str, rate_sub),
]
cards = "".join(
    f'<div class="stat"><div class="stat-label">{esc(label)}</div>'
    f'<div class="stat-number">{esc(value)}</div><div class="stat-detail">{esc(detail)}</div></div>'
    for label, value, detail in metrics
)
st.markdown(f'<div class="stats">{cards}</div>', unsafe_allow_html=True)

# ── Deterministic Pattern Cards (always grounded in DB counts) ────────────────
if count > 0 or c_stats["total"] > 0:
    consistency_items = [
        f"You reflected on {analytics['last_7_days']} of the last 7 days and {analytics['prev_7_days']} of the previous 7.",
    ]
    if c_stats["total"] > 0:
        consistency_items.append(
            f"Of {c_stats['total']} tracked commitments, "
            f"{c_stats['completed']} completed, {c_stats['partial']} partial, "
            f"{c_stats['postponed']} postponed, {c_stats['pending']} pending, {c_stats['dropped']} dropped."
        )
    if c_stats["open_incomplete_tasks"] > 0:
        consistency_items.append(f"Carry-over unfinished tasks currently open: {c_stats['open_incomplete_tasks']}.")
    if analytics["rest_days"] > 0:
        consistency_items.append(f"Pure rest/off days logged: {analytics['rest_days']} distinct day(s).")
    render_bullets_card("Reflection & follow-through", consistency_items, tone="ice")

if analytics["repeatedly_postponed"]:
    postponed_items = [
        f"{c['text']} (postponed {c['postponed_count']}x, status: {c['status']})"
        for c in analytics["repeatedly_postponed"]
    ]
    render_bullets_card("Repeatedly postponed tasks (2+x)", postponed_items, tone="amber")

patterns = [
    ("Distractions", analytics["recurring_distractions"], analytics["all_distractions"]),
    ("Challenges", analytics["recurring_challenges"], analytics["all_challenges"]),
]
sections = [(label, recurring, recurring or logged) for label, recurring, logged in patterns if recurring or logged]
if sections:
    columns = st.columns(len(sections))
    for column, (label, recurring, rows) in zip(columns, sections):
        with column:
            items = []
            for item in rows:
                days = item.get("distinct_days", 1)
                items.append(f"{item['content']} · {days} day{'s' if days != 1 else ''}")
            render_bullets_card(f"{'Recurring' if recurring else 'Logged'} {label.lower()}", items, tone="amber")

if analytics["active_projects"] or analytics["active_goals"]:
    with st.expander("Tracked projects & goals", expanded=False):
        for item in analytics["active_goals"] + analytics["active_projects"]:
            p_col, btn_col = st.columns([5, 1])
            p_col.markdown(
                f"- **{item['kind'].title()}:** {item['content']} *(logged on {item.get('distinct_days', 1)} day(s))*"
            )
            if btn_col.button("Archive", key=f"arch_{item['id']}"):
                deactivate_memory_item(item["id"])
                st.rerun()

# ── Gate for LLM Weekly Review ────────────────────────────────────────────────
if not analytics["has_sufficient_data"]:
    days_cnt = analytics["unique_days_tracked"]
    empty_state("Weekly review", f"Save reflections on two different days to unlock your review. "
                                 f"You’ve recorded {days_cnt} of 2 days.")
    st.page_link("app.py", label="Start a reflection")
    st.stop()

# ── AI Weekly / Historical Review ─────────────────────────────────────────────
st.markdown(
    '<div class="section-rule"><h2 class="section-heading">Weekly review</h2></div>'
    '<p class="lede">Review patterns across your latest reflections and tracked commitments.</p>',
    unsafe_allow_html=True,
)

if st.button("Generate weekly review", type="primary"):
    slot = st.empty()
    slot.markdown(waiting_html("Reading your recent reflections…"), unsafe_allow_html=True)
    try:
        with request_status(lambda seconds: slot.markdown(
            waiting_html(f"Waiting for AI capacity. Checking again within {seconds} seconds."),
            unsafe_allow_html=True,
        ), st.session_state.diagnostics):
            st.session_state["insights_synthesis"] = generate_historical_insights(
                analytics=analytics,
                reflections=reflections,
            )
    except Exception as exc:
        notice("Couldn't generate insights.", str(exc) if isinstance(exc, LLMServiceError) else "Try again in a moment.")
    finally:
        slot.empty()

synthesis: InsightsSynthesis | None = st.session_state.get("insights_synthesis")
if synthesis:
    st.markdown("<br>", unsafe_allow_html=True)
    render_result_card("Weekly synthesis", synthesis.executive_summary, kind="summary")

    left, right = st.columns(2, gap="large")
    with left:
        render_bullets_card("Goal & completion trends", synthesis.goal_and_completion_trends, tone="sage")
    with right:
        render_bullets_card("Recurring bottlenecks", synthesis.recurring_bottlenecks, tone="amber")

    render_bullets_card("Postponed task patterns", synthesis.postponed_patterns, tone="amber")
    render_bullets_card("Distraction & habit shifts", synthesis.distraction_and_habit_shifts, tone="ice")

    if synthesis.weekly_improvements:
        render_result_card(
            "Actionable weekly improvements",
            "\n".join(f"- {item}" for item in synthesis.weekly_improvements),
            kind="focus",
        )

    if st.button("Refresh analysis"):
        del st.session_state["insights_synthesis"]
        st.rerun()
