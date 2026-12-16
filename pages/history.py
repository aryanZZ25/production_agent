"""
pages/history.py - Reflection History, Open Commitments, and Goals Tracker.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime

import streamlit as st

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from database import (
    add_commitment,
    delete_commitment,
    delete_reflection,
    get_all_commitments,
    get_all_reflections,
    init_db,
    journal_session,
    update_commitment_status,
    update_reflection_with_memory,
    upsert_memory_item,
)
from models import DailyReflectionReport, JournalState, items_match
from theme import (
    esc,
    empty_state,
    page_header,
    inject_theme,
    journal_access,
    notice,
    render_bullets_card,
    render_result_card,
    render_sidebar,
)

st.set_page_config(
    page_title="History & Commitments - Pluto",
    layout="centered",
    initial_sidebar_state="auto",
)
inject_theme()
from accounts import require_account
require_account()
with journal_access(), journal_session():
    render_sidebar("history")
    init_db()
    reflections = get_all_reflections()
    all_commitments = get_all_commitments()
open_commitments = [c for c in all_commitments if c["status"] in ("pending", "postponed", "partial")]
total = len(reflections)

page_header("History", f"{total} saved reflection{'s' if total != 1 else ''} · "
                       f"{len(open_commitments)} open commitment{'s' if len(open_commitments) != 1 else ''}")

# ── Open commitments & goals ─────────────────────────────────────────────────
with st.expander(f"Active commitments & goals ({len(open_commitments)})", expanded=False):
    if open_commitments:
        for c in open_commitments:
            src = "User commitment" if c["source"] == "user_commitment" else "Unfinished task"
            postponed = f" · postponed {c['postponed_count']}x" if c.get("postponed_count") else ""
            st.markdown(
                f'<div class="commit-card"><div class="commit-text">{esc(c["text"])}</div>'
                f'<div class="commit-meta"><span class="commit-status {esc(c["status"])}">{esc(c["status"].title())}</span>'
                f'{esc(src)}{esc(postponed)}</div></div>',
                unsafe_allow_html=True,
            )
            b1, b2, b3, b4 = st.columns([1, 1, 1, 1])
            if b1.button("Done", key=f"c_done_{c['id']}"):
                update_commitment_status(c["id"], "completed")
                st.rerun()
            if b2.button("Postpone", key=f"c_post_{c['id']}"):
                update_commitment_status(c["id"], "postponed")
                st.rerun()
            if b3.button("Drop", key=f"c_drop_{c['id']}"):
                update_commitment_status(c["id"], "dropped")
                st.rerun()
            if b4.button("Delete", key=f"c_del_{c['id']}"):
                delete_commitment(c["id"])
                st.rerun()
    else:
        st.caption("No open commitments right now.")

    with st.form("add_commitment_form", clear_on_submit=True):
        c_col, g_col = st.columns([3, 1])
        new_text = c_col.text_input("Add a commitment or goal", placeholder="e.g., Finish ML classifier before tutorials")
        kind_choice = g_col.selectbox("Type", ["Commitment", "Goal"])
        if st.form_submit_button("Add"):
            cleaned = new_text.strip()
            if cleaned:
                if kind_choice == "Goal":
                    upsert_memory_item("goal", cleaned, source="user_commitment")
                add_commitment(cleaned, source="user_commitment")
                st.rerun()

if not reflections:
    empty_state("No reflections yet", "Your first saved reflection will appear here.")
    st.page_link("app.py", label="Start a reflection")
    st.stop()


def parse_date(raw: str) -> datetime | None:
    try:
        return datetime.fromisoformat(raw)
    except Exception:
        return None


entry_commitments = {}
for commitment in all_commitments:
    entry_commitments.setdefault(commitment.get("reflection_id"), []).append(commitment)

current_month = None
for r in reflections:
    dt = parse_date(r["date"])
    if dt:
        month = dt.strftime("%B %Y")
        label = f"{dt.strftime('%A')}, {dt.day} {dt.strftime('%B')}, {dt.strftime('%I:%M %p').lstrip('0').lower()}"
    else:
        month, label = "Undated", str(r["date"])

    is_first = month != current_month
    if is_first:
        st.markdown(f'<div class="section-rule"><h2 class="month">{esc(month)}</h2></div>', unsafe_allow_html=True)
        current_month = month

    entry = st.container(key=f"journal_entry_{r['id']}", gap=None)
    entry.markdown(
        '<div class="entry">'
        f'<div class="entry-date">{esc(label)}</div>'
        f'<div class="entry-summary">{esc(r["summary"])}</div></div>',
        unsafe_allow_html=True,
    )

    confirm_key = f"confirm_delete_{r['id']}"
    edit_key = f"edit_entry_{r['id']}"
    confirming = bool(st.session_state.get(confirm_key))
    editing = bool(st.session_state.get(edit_key))

    with entry.expander("Read entry", expanded=(confirming or editing)):
        resp = r.get("responses", {})
        rep = resp.get("report") if isinstance(resp, dict) else None

        if editing:
            with st.form(f"edit_hist_form_{r['id']}"):
                new_sum = st.text_area("Summary", value=r["summary"], height=90)
                new_wins = st.text_area("Accomplishments", value=r["wins"], height=80)
                new_chal = st.text_area("Challenges & in progress", value=r["challenges"], height=80)
                if isinstance(rep, dict):
                    new_focus = st.text_area("Tomorrow's commitments",
                                             value="\n".join(rep.get("commitments_to_track", [])), height=80)
                else:
                    new_focus = st.text_area("Tomorrow's plan / focus", value=r["focus"], height=80)
                s_col, c_col = st.columns([1, 1])
                if s_col.form_submit_button("Save", type="primary"):
                    def _hist_lines(raw: str) -> list[str]:
                        return [ln.strip().lstrip("-• ").strip() for ln in raw.splitlines() if ln.strip()]

                    updated_resp = dict(resp) if isinstance(resp, dict) else {}
                    edited_report = None
                    edited_state = None
                    if isinstance(updated_resp.get("report"), dict):
                        updated_rep = dict(updated_resp["report"])
                        updated_rep["daily_overview"] = new_sum.strip() or r["summary"]
                        updated_rep["actual_accomplishments"] = _hist_lines(new_wins)
                        chal_lines = _hist_lines(new_chal)
                        updated_rep["work_in_progress"] = [
                            ln.removeprefix("In progress:").strip()
                            for ln in chal_lines
                            if ln.lower().startswith("in progress:")
                        ]
                        updated_rep["challenges_and_distractions"] = [
                            ln for ln in chal_lines
                            if not ln.lower().startswith("in progress:")
                        ]
                        updated_rep["commitments_to_track"] = _hist_lines(new_focus)
                        updated_resp["report"] = updated_rep
                        edited_report = DailyReflectionReport.model_validate(updated_rep)

                        if isinstance(updated_resp.get("state"), dict):
                            edited_state = JournalState.model_validate(updated_resp["state"])
                            edited_state.completed_tasks = list(edited_report.actual_accomplishments)
                            edited_state.incomplete_tasks = list(edited_report.work_in_progress)
                            edited_state.commitments_made = list(edited_report.commitments_to_track)
                            edited_state.priorities_tomorrow = list(edited_report.commitments_to_track)
                            kept_d = [
                                d for d in edited_state.distractions
                                if any(items_match(d, ch) for ch in edited_report.challenges_and_distractions)
                            ]
                            kept_b = [
                                b for b in edited_state.blockers
                                if any(items_match(b, ch) for ch in edited_report.challenges_and_distractions)
                            ]
                            for ch in edited_report.challenges_and_distractions:
                                if not any(items_match(ch, x) for x in kept_d + kept_b):
                                    kept_b.append(ch)
                            edited_state.distractions = kept_d
                            edited_state.blockers = kept_b
                            updated_resp["state"] = edited_state.model_dump()

                    update_reflection_with_memory(
                        reflection_id=r["id"],
                        summary=new_sum.strip() or r["summary"],
                        wins=new_wins.strip() or r["wins"],
                        challenges=new_chal.strip() or r["challenges"],
                        focus=new_focus.strip() if edited_report is not None else new_focus.strip() or r["focus"],
                        responses=updated_resp,
                        state=edited_state,
                        report=edited_report,
                    )
                    st.session_state.pop(edit_key, None)
                    st.rerun()
                if c_col.form_submit_button("Cancel"):
                    st.session_state.pop(edit_key, None)
                    st.rerun()
        elif isinstance(rep, dict):
            col1, col2 = st.columns(2, gap="large")
            with col1:
                if rep.get("actual_accomplishments"):
                    render_bullets_card("Actual accomplishments", rep["actual_accomplishments"], tone="sage")
            with col2:
                if rep.get("work_in_progress"):
                    render_bullets_card("Work still in progress", rep["work_in_progress"], tone="ice")
            if rep.get("challenges_and_distractions"):
                render_bullets_card("Challenges & distractions", rep["challenges_and_distractions"], tone="amber")
            if rep.get("previous_commitment_review"):
                render_bullets_card("Commitment review", rep["previous_commitment_review"], tone="ice")
            if rep.get("important_observations"):
                render_bullets_card("Observations", rep["important_observations"], tone="amber")
            render_bullets_card("Recorded time", rep.get("time_spent", []), tone="ice")
            render_bullets_card("Your confirmed commitments", rep.get("commitments_to_track", []), kind="confirmed")
            suggestions = [action["action"] for action in rep.get("tomorrow_action_plan", [])
                           if isinstance(action, dict) and action.get("action")]
            render_bullets_card("Pluto’s recommendations", suggestions, kind="focus")
        else:
            wins_col, challenges_col = st.columns(2, gap="large")
            with wins_col:
                render_result_card("Wins", r["wins"], tone="sage")
            with challenges_col:
                render_result_card("Challenges", r["challenges"], tone="amber")
            render_result_card("Tomorrow's focus", r["focus"], kind="focus")

        if not editing and entry_commitments.get(r["id"]):
            for c in entry_commitments[r["id"]]:
                st.markdown(f'<div class="commit-card"><span class="commit-status {esc(c["status"])}">'
                            f'{esc(c["status"].title())}</span> {esc(c["text"])}</div>', unsafe_allow_html=True)
        conversation = resp.get("conversation", "—") if isinstance(resp, dict) else "—"
        st.markdown(
            f'<div class="answers"><div class="result-label">Conversation</div>{esc(conversation)}</div>',
            unsafe_allow_html=True,
        )

        if confirming:
            notice("Delete this reflection?", "This permanently removes the journal entry.")
            yes_col, no_col, _ = st.columns([1, 1, 3])
            if yes_col.button("Delete", key=f"yes_{r['id']}"):
                delete_reflection(r["id"])
                st.session_state.pop(confirm_key, None)
                st.rerun()
            if no_col.button("Cancel", key=f"no_{r['id']}"):
                st.session_state.pop(confirm_key, None)
                st.rerun()
        elif not editing:
            b_edit, b_del, _ = st.columns([1, 1, 3])
            if b_edit.button("Edit entry", key=f"edit_{r['id']}"):
                st.session_state[edit_key] = True
                st.rerun()
            if b_del.button("Delete entry", key=f"delete_{r['id']}"):
                st.session_state[confirm_key] = True
                st.rerun()
