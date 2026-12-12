"""
pages/insights.py - Deterministic Analytics + Grounded AI Historical Insights.
"""
from __future__ import annotations

import os
import sys

import streamlit as st

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from analytics import compute_analytics
from database import deactivate_memory_item, get_all_reflections, init_db
from llm import generate_historical_insights, request_status
from models import InsightsSynthesis
from theme import (
    esc,
    inject_theme,
    render_bullets_card,
    render_result_card,
    render_sidebar,
)

st.set_page_config(
    page_title="Insights - Pluto",
    layout="centered",
    initial_sidebar_state="expanded",
)
inject_theme()
render_sidebar()

init_db()
reflections = get_all_reflections()
analytics = compute_analytics()
count = analytics["total_reflections"]

st.markdown('<div class="page-title">Insights</div>', unsafe_allow_html=True)
st.markdown(
    '<div class="page-sub">Measured habits, commitment trends, and grounded weekly reviews</div>',
    unsafe_allow_html=True,
)

# ── Deterministic Stats ───────────────────────────────────────────────────────
c_stats = analytics["commitment_stats"]
rate_str = f"{c_stats['completion_rate']}%" if c_stats["completion_rate"] is not None else "—"
rate_sub = (
    c_stats["resolved_denominator"]
    if c_stats["resolved"] > 0
    else c_stats["overall_denominator"]
)

st.markdown(
    '<div class="stats">'
    f'<div class="stat"><div class="stat-number">{count}</div><div class="stat-label">Reflections ({analytics["unique_days_tracked"]} distinct days)</div></div>'
    f'<div class="stat"><div class="stat-number">{analytics["current_streak"]}</div><div class="stat-label">Day streak (best {analytics["longest_streak"]})</div></div>'
    f'<div class="stat"><div class="stat-number">{esc(rate_str)}</div><div class="stat-label">Commitments completed ({esc(rate_sub)})</div></div>'
    "</div>",
    unsafe_allow_html=True,
)

# ── Deterministic Pattern Cards (always grounded in DB counts) ────────────────
if count > 0 or c_stats["total"] > 0:
    consistency_items = [
        f"Reflection consistency: {analytics['last_7_days']} active day(s) in last 7 days vs {analytics['prev_7_days']} in prior 7 days.",
    ]
    if c_stats["total"] > 0:
        consistency_items.append(
            f"User commitment execution ({c_stats['overall_denominator']}): "
            f"{c_stats['completed']} completed, {c_stats['partial']} partial, "
            f"{c_stats['postponed']} postponed, {c_stats['pending']} pending, {c_stats['dropped']} dropped."
        )
    if c_stats["open_incomplete_tasks"] > 0:
        consistency_items.append(f"Carry-over unfinished tasks currently open: {c_stats['open_incomplete_tasks']}.")
    if analytics["rest_days"] > 0:
        consistency_items.append(f"Pure rest/off days logged: {analytics['rest_days']} distinct day(s).")
    render_bullets_card("Consistency vs execution", consistency_items, tone="ice")

if analytics["repeatedly_postponed"]:
    postponed_items = [
        f"{c['text']} (postponed {c['postponed_count']}x, status: {c['status']})"
        for c in analytics["repeatedly_postponed"]
    ]
    render_bullets_card("Repeatedly postponed tasks (2+x)", postponed_items, tone="amber")

col_d, col_c = st.columns(2, gap="large")
with col_d:
    d_list = analytics["recurring_distractions"] or analytics["all_distractions"]
    if d_list:
        label = "Multi-day recurring distractions" if analytics["recurring_distractions"] else "Distractions logged"
        render_bullets_card(
            label,
            [f"{d['content']} ({d.get('distinct_days', 1)} day(s))" for d in d_list],
            tone="amber",
        )
with col_c:
    ch_list = analytics["recurring_challenges"] or analytics["all_challenges"]
    if ch_list:
        label = "Multi-day recurring challenges" if analytics["recurring_challenges"] else "Challenges logged"
        render_bullets_card(
            label,
            [f"{c['content']} ({c.get('distinct_days', 1)} day(s))" for c in ch_list],
            tone="amber",
        )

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
    pips = "".join(f'<span class="pip{" on" if i < days_cnt else ""}"></span>' for i in range(2))
    st.markdown(
        '<div class="empty"><div class="empty-title">Not enough distinct days yet</div>'
        f'<div class="empty-hint">Pluto needs reflections from at least 2 distinct calendar days to identify multi-day patterns without guessing. '
        f"You have {count} reflection(s) across {days_cnt} day(s).</div>"
        f'<div class="pips" aria-hidden="true">{pips}</div></div>',
        unsafe_allow_html=True,
    )
    st.page_link("app.py", label="Start a reflection")
    st.stop()

# ── AI Weekly / Historical Review ─────────────────────────────────────────────
st.markdown(
    '<div class="lede">Pluto synthesizes your last 10 reflections together with the deterministic stats above.</div>',
    unsafe_allow_html=True,
)

if st.button("Generate weekly review", type="primary"):
    with st.spinner("Analyzing patterns across your stored reflections..."):
        try:
            slot = st.empty()
            with request_status(lambda seconds: slot.info(f"Waiting for AI capacity. Rechecking within {seconds} seconds.")):
                st.session_state["insights_synthesis"] = generate_historical_insights(
                    analytics=analytics,
                    reflections=reflections,
                )
        except Exception as exc:
            st.markdown(
                f'<div class="notice"><b>Couldn\'t generate insights.</b><br>{esc(str(exc))}</div>',
                unsafe_allow_html=True,
            )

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
