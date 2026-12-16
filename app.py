""" app.py - Pluto Daily Reflection & Accountability Coach """
from __future__ import annotations

from datetime import date, datetime
import uuid
import os

import streamlit as st
from accounts import require_account, journal_path
import streamlit.components.v1 as components

from database import (
    get_open_commitments,
    init_db,
    journal_session,
    save_reflection_with_memory,
    update_reflection_with_memory,
)
from llm import (
    LLMServiceError,
    MAX_CONVERSATION_TURNS,
    DiagnosticsTracker,
    factual_reflection,
    request_status,
    generate_opening_message,
    generate_reflection_report,
    report_to_legacy_fields,
    run_chat_turn,
)
from models import ActionItem, DailyReflectionReport, JournalState, items_match
from theme import (
    PLANET,
    esc,
    notice,
    page_header,
    waiting_html,
    inject_theme,
    journal_access,
    render_bullets_card,
    render_result_card,
    render_sidebar,
)

st.set_page_config(
    page_title="Pluto - Daily Reflection",
    layout="centered",
    initial_sidebar_state="auto",
)
inject_theme()
require_account()


# ---------------------------------------------------------------- helpers
def init_session_state() -> None:
    if "messages" not in st.session_state:
        st.session_state.messages = []
    if "journal_state" not in st.session_state:
        st.session_state.journal_state = JournalState()
    if "phase" not in st.session_state:
        st.session_state.phase = "start"
    if "report" not in st.session_state:
        st.session_state.report = None
    if "saved_reflection_id" not in st.session_state:
        st.session_state.saved_reflection_id = None
    if "submission_id" not in st.session_state:
        st.session_state.submission_id = str(uuid.uuid4())
    if "ready_to_wrap_up" not in st.session_state:
        st.session_state.ready_to_wrap_up = False
    if "pending_retry" not in st.session_state:
        st.session_state.pending_retry = False
    if "reflection_failed" not in st.session_state:
        st.session_state.reflection_failed = False
    if "error" not in st.session_state:
        st.session_state.error = None


def capacity_status(slot):
    def show(seconds):
        slot.markdown(waiting_html("Waiting for AI capacity. Your conversation is saved in this session. "
                                   f"Checking again within {seconds} seconds."), unsafe_allow_html=True)
    return request_status(show, st.session_state.get("diagnostics"))


def user_message_count() -> int:
    return sum(1 for m in st.session_state.messages if m["role"] == "user")


def scroll_to_latest() -> None:
    """Keep the newest message in view."""
    script = """<script>
    const doc = window.parent.document;
    const main = doc.querySelector(".stMain, section.main");
    if (main) main.scrollTo({ top: main.scrollHeight });
    </script>"""
    if hasattr(st, "iframe"):
        st.iframe(script, height=1)
    else:
        components.html(script, height=0)


# ---------------------------------------------------------------- renderers
def render_message(role: str, content: str, *, newest: bool = False) -> None:
    user = role == "user"
    author = "You" if user else f"{PLANET} Pluto"
    st.markdown(
        f'<article class="msg {"user" if user else "ai"}{" new" if newest else ""}">'
        f'<div class="author">{author}</div><div class="msg-body">{esc(content)}</div></article>',
        unsafe_allow_html=True,
    )


def render_transcript() -> bool:
    messages = st.session_state.messages
    has_new = len(messages) > st.session_state.get("rendered_messages", 0)
    for index, message in enumerate(messages):
        render_message(message["role"], message["content"], newest=has_new and index == len(messages) - 1)
    st.session_state.rendered_messages = len(messages)
    return has_new


def render_counter() -> None:
    used = st.session_state.journal_state.turns_completed
    pips = "".join(f'<i class="pip{" on" if i < used else ""}"></i>' for i in range(MAX_CONVERSATION_TURNS))
    st.markdown(f'<div class="meter"><span class="pips" aria-hidden="true">{pips}</span>'
                f'{used} of {MAX_CONVERSATION_TURNS} messages</div>', unsafe_allow_html=True)


def render_context_pills() -> None:
    """Show a minimal, non-intrusive summary of what Pluto has understood so far."""
    state: JournalState = st.session_state.journal_state
    pills: list[tuple[str, str]] = []
    if state.completed_tasks:
        pills.append(("sage", f"{len(state.completed_tasks)} done"))
    if state.incomplete_tasks:
        pills.append(("ice", f"{len(state.incomplete_tasks)} in progress"))
    if state.blockers or state.distractions:
        cnt = len(state.blockers) + len(state.distractions)
        pills.append(("amber", f"{cnt} blocker/distraction"))
    if state.priorities_tomorrow or state.commitments_made:
        pills.append(("ice", "tomorrow planned"))
    if state.day_type == "rest":
        pills.append(("ice", "rest day"))

    if pills:
        html_pills = "".join(f'<span class="pill {tone}">{esc(lbl)}</span>' for tone, lbl in pills)
        st.markdown(f'<div class="progress">{html_pills}</div>', unsafe_allow_html=True)


def render_header() -> None:
    today = date.today()
    opening = (
        st.session_state.phase == "chat"
        and not user_message_count()
        and not st.session_state.get("journal_input")
    )
    page_header("Daily reflection", f"{today:%A} · {today.day} {today:%B %Y}", opening=opening)


def render_dock(*, waiting: bool, at_turn_limit: bool = False, generating: bool = False) -> str:
    retrying = st.session_state.pending_retry
    placeholder = "Message Pluto…"
    if generating:
        placeholder = "Writing your reflection…"
    elif waiting:
        placeholder = "Pluto is thinking…"
    elif retrying:
        placeholder = "Retry the last reply to continue"
    elif at_turn_limit:
        placeholder = "You’ve reached the message limit"

    with st.bottom.container(key="reflection_dock", gap=None):
        submitted = st.chat_input(placeholder, key="report_wait" if generating else "journal_input",
                                  disabled=waiting or retrying or at_turn_limit or generating)
        with st.container(key="chat_tools", horizontal=True, horizontal_alignment="distribute",
                          vertical_alignment="center", gap="xsmall"):
            with st.container(width="content"):
                render_counter()
            if user_message_count() and not (waiting or retrying or generating or st.session_state.reflection_failed):
                ready = st.session_state.ready_to_wrap_up
                if st.button("Finish & generate reflection" if ready else "Finish reflection early",
                             type="primary" if ready else "secondary", icon=":material/arrow_forward:"):
                    st.session_state.phase = "generating"
                    st.rerun()
    return submitted.strip() if submitted else ""


# ---------------------------------------------------------------- flow
def process_latest_user_turn() -> None:
    """Run the LangGraph turn on the current message history and handle failures gracefully."""
    try:
        with capacity_status(st.empty()):
            turn_out, new_state, _ = run_chat_turn(
                db_path=journal_path(st.session_state.account_identity[0]),
                messages=st.session_state.messages,
                journal_state=st.session_state.journal_state,
            )
        st.session_state.journal_state = new_state
        if turn_out.intent == "out_of_scope":
            st.session_state.messages[-1]["intent"] = "out_of_scope"
        st.session_state.pending_retry = False
        st.session_state.error = None

        if turn_out.intent == "explicit_finish" or new_state.turns_completed >= MAX_CONVERSATION_TURNS:
            if turn_out.assistant_reply.strip():
                st.session_state.messages.append(
                    {"role": "assistant", "content": turn_out.assistant_reply.strip()}
                )
            st.session_state.phase = "generating"
            return

        if turn_out.assistant_reply.strip():
            st.session_state.messages.append(
                {"role": "assistant", "content": turn_out.assistant_reply.strip()}
            )
        if turn_out.intent != "out_of_scope":
            st.session_state.ready_to_wrap_up = bool(turn_out.ready_to_wrap_up)

    except Exception as exc:
        st.session_state.pending_retry = True
        st.session_state.ready_to_wrap_up = False
        st.session_state.error = str(exc) if isinstance(exc, LLMServiceError) else "Couldn’t complete this reply. Try again."


def render_chat_phase() -> None:
    at_turn_limit = st.session_state.journal_state.turns_completed >= MAX_CONVERSATION_TURNS
    if at_turn_limit and not st.session_state.pending_retry and not st.session_state.reflection_failed:
        st.session_state.phase = "generating"
        st.rerun()

    waiting = bool(st.session_state.get("journal_input"))
    text = render_dock(waiting=waiting, at_turn_limit=at_turn_limit)
    render_context_pills()
    has_new = render_transcript()

    if user_message_count() == 0 and not text:
        open_commitments = get_open_commitments(limit=4)
        if open_commitments:
            with st.expander(f"Open commitments from earlier ({len(open_commitments)})", expanded=False):
                for c in open_commitments:
                    extra = f" · carried over {c['postponed_count']}x" if c.get("postponed_count") else ""
                    st.markdown(
                        f'<div class="commit-card"><div class="commit-text">{esc(c["text"])}</div>'
                        f'<div class="commit-meta">{esc(c["source"].replace("_", " "))}{esc(extra)}</div></div>',
                        unsafe_allow_html=True,
                    )

    error = st.session_state.error
    if error:
        notice("Couldn't reach Pluto right now.", error)

    if st.session_state.reflection_failed:
        col_retry_ref, col_dismiss = st.columns([2, 1])
        if col_retry_ref.button("Retry reflection generation", type="primary"):
            st.session_state.reflection_failed = False
            st.session_state.error = None
            st.session_state.phase = "generating"
            st.rerun()
        if not at_turn_limit and col_dismiss.button("Keep chatting"):
            st.session_state.reflection_failed = False
            st.session_state.error = None
            st.rerun()

        if st.button("Use factual reflection from recorded state"):
            st.session_state.report = factual_reflection(st.session_state.journal_state)
            st.session_state.error = None
            st.session_state.reflection_failed = False
            st.session_state.phase = "result"
            st.rerun()

    if st.session_state.pending_retry:
        col_retry, col_gen = st.columns([1, 2])
        if col_retry.button("Retry last reply", type="primary"):
            st.markdown(waiting_html("Retrying the last reply…"), unsafe_allow_html=True)
            process_latest_user_turn()
            st.rerun()
        if user_message_count() >= 1 and col_gen.button("Generate reflection anyway"):
            st.session_state.pending_retry = False
            st.session_state.reflection_failed = False
            st.session_state.error = None
            st.session_state.phase = "generating"
            st.rerun()

    if text and not at_turn_limit:
        st.session_state.reflection_failed = False
        # Guard against duplicate consecutive identical submissions on rapid reruns
        last_msg = st.session_state.messages[-1] if st.session_state.messages else None
        if not (last_msg and last_msg["role"] == "user" and last_msg["content"] == text):
            st.session_state.messages.append({"role": "user", "content": text})
            render_message("user", text, newest=True)
            st.session_state.rendered_messages = len(st.session_state.messages)
        st.markdown(waiting_html("Pluto is thinking…"), unsafe_allow_html=True)
        scroll_to_latest()
        process_latest_user_turn()
        st.rerun()

    if has_new and user_message_count():
        scroll_to_latest()


def render_generating_phase() -> None:
    render_transcript()
    render_dock(waiting=False, generating=True)
    status = st.empty()
    status.markdown(
        waiting_html("Writing your reflection and action plan…"),
        unsafe_allow_html=True,
    )
    scroll_to_latest()
    try:
        with capacity_status(status):
            report = generate_reflection_report(
                messages=st.session_state.messages,
                journal_state=st.session_state.journal_state,
                on_recovered_state=lambda state: setattr(st.session_state, "journal_state", state),
            )
        st.session_state.report = report
        st.session_state.reflection_failed = False
        st.session_state.error = None
        st.session_state.phase = "result"
    except Exception as exc:
        st.session_state.reflection_failed = True
        st.session_state.error = str(exc) if isinstance(exc, LLMServiceError) else "Couldn’t generate your reflection. Try again."
        st.session_state.phase = "chat"
    st.rerun()


def save_current_reflection(report: DailyReflectionReport) -> None:
    if st.session_state.saved_reflection_id is not None:
        return
    legacy = report_to_legacy_fields(report)
    transcript = "\n\n".join(
        f"{'You' if m['role'] == 'user' else 'Pluto'}: {m['content']}"
        for m in st.session_state.messages
    )
    responses_payload = {
        "conversation": transcript,
        "messages": st.session_state.messages,
        "state": st.session_state.journal_state.model_dump(),
        "report": report.model_dump(),
    }
    ref_id, _ = save_reflection_with_memory(
        date=datetime.now().isoformat(),
        responses=responses_payload,
        summary=legacy["summary"],
        wins=legacy["wins"],
        challenges=legacy["challenges"],
        focus=legacy["focus"],
        state=st.session_state.journal_state,
        report=report,
        submission_id=st.session_state.submission_id,
    )
    st.session_state.saved_reflection_id = ref_id


def render_action_plan_card(items: list[ActionItem]) -> None:
    if not items:
        return
    blocks = []
    for item in items:
        est = f'<span class="plan-est">{esc(item.estimated_duration)}</span>' if item.estimated_duration else ""
        why = f'<div class="plan-why">{esc(item.rationale)}</div>' if item.rationale else ""
        blocks.append(
            f'<div class="plan-item">'
            f'<div class="plan-action">{esc(item.action)}{est}</div>'
            f"{why}</div>"
        )
    st.markdown(
        '<div class="result focus">'
        '<div class="result-label">Pluto’s recommendations</div>'
        f'<div class="result-text">{"".join(blocks)}</div></div>',
        unsafe_allow_html=True,
    )


def render_edit_form(report: DailyReflectionReport) -> None:
    with st.form("edit_reflection_form"):
        overview = st.text_area("Daily overview", value=report.daily_overview, height=100)
        accomplishments_txt = st.text_area(
            "Actual accomplishments (one per line)",
            value="\n".join(report.actual_accomplishments),
            height=90,
        )
        wip_txt = st.text_area(
            "Work still in progress (one per line)",
            value="\n".join(report.work_in_progress),
            height=80,
        )
        challenges_txt = st.text_area(
            "Challenges & distractions (one per line)",
            value="\n".join(report.challenges_and_distractions),
            height=80,
        )
        commitments_txt = st.text_area(
            "Tomorrow's commitments (one per line)",
            value="\n".join(report.commitments_to_track),
            height=80,
        )
        saved_btn = st.form_submit_button("Save changes", type="primary")

    if saved_btn:
        def _lines(raw: str) -> list[str]:
            return [ln.strip().lstrip("-• ").strip() for ln in raw.splitlines() if ln.strip()]

        updated_report = report.model_copy(deep=True)
        updated_report.daily_overview = overview.strip() or report.daily_overview
        updated_report.actual_accomplishments = _lines(accomplishments_txt)
        updated_report.work_in_progress = _lines(wip_txt)
        updated_report.challenges_and_distractions = _lines(challenges_txt)
        updated_report.commitments_to_track = _lines(commitments_txt)

        # Reconcile session state with user edits so memory/commitments stay accurate
        edited_state = st.session_state.journal_state.model_copy(deep=True)
        edited_state.completed_tasks = list(updated_report.actual_accomplishments)
        edited_state.incomplete_tasks = list(updated_report.work_in_progress)
        edited_state.commitments_made = list(updated_report.commitments_to_track)
        edited_state.priorities_tomorrow = list(updated_report.commitments_to_track)
        # Keep matching existing distractions/blockers and add any newly edited items as challenges
        kept_distractions = [
            d for d in edited_state.distractions
            if any(items_match(d, ch) for ch in updated_report.challenges_and_distractions)
        ]
        kept_blockers = [
            b for b in edited_state.blockers
            if any(items_match(b, ch) for ch in updated_report.challenges_and_distractions)
        ]
        for ch in updated_report.challenges_and_distractions:
            if not any(items_match(ch, x) for x in kept_distractions + kept_blockers):
                kept_blockers.append(ch)
        edited_state.distractions = kept_distractions
        edited_state.blockers = kept_blockers

        st.session_state.journal_state = edited_state
        st.session_state.report = updated_report
        if st.session_state.saved_reflection_id is not None:
            legacy = report_to_legacy_fields(updated_report)
            transcript = "\n\n".join(
                f"{'You' if m['role'] == 'user' else 'Pluto'}: {m['content']}"
                for m in st.session_state.messages
            )
            update_reflection_with_memory(
                reflection_id=st.session_state.saved_reflection_id,
                summary=legacy["summary"],
                wins=legacy["wins"],
                challenges=legacy["challenges"],
                focus=legacy["focus"],
                responses={
                    "conversation": transcript,
                    "messages": st.session_state.messages,
                    "state": edited_state.model_dump(),
                    "report": updated_report.model_dump(),
                },
                state=edited_state,
                report=updated_report,
            )
        st.rerun()


def render_result_phase() -> None:
    report: DailyReflectionReport | None = st.session_state.report
    if not report:
        return
    answers = user_message_count()
    st.markdown(
        '<div class="status"><span class="status-dot"></span><span>Saved to memory &amp; history</span>'
        f'<span class="status-meta">Based on {answers} message{"s" if answers != 1 else ""}</span></div>',
        unsafe_allow_html=True,
    )

    render_result_card("Daily overview", report.daily_overview, kind="summary" if st.session_state.get("report_presented") else "summary enter")
    st.session_state.report_presented = True

    if report.actual_accomplishments or report.work_in_progress:
        col_left, col_right = st.columns(2, gap="large")
        with col_left:
            render_bullets_card("Completed work", report.actual_accomplishments, tone="sage")
        with col_right:
            render_bullets_card("Work in progress", report.work_in_progress, tone="ice")

    render_bullets_card("Challenges & distractions", report.challenges_and_distractions, tone="amber")
    render_bullets_card("Previous commitment review", report.previous_commitment_review, tone="ice")
    render_bullets_card("Recorded time", report.time_spent, tone="ice")
    render_bullets_card("Lessons learned", report.lessons_learned, tone="sage")
    render_bullets_card("Observations", report.important_observations, tone="amber")

    render_bullets_card("Your confirmed commitments", report.commitments_to_track, kind="confirmed")
    render_action_plan_card(report.tomorrow_action_plan)

    with st.expander("Edit or correct reflection", expanded=False):
        render_edit_form(report)

    with st.expander("View conversation", expanded=False):
        for message in st.session_state.messages:
            render_message(message["role"], message["content"])

    st.markdown("<br>", unsafe_allow_html=True)
    if st.button("Start a new reflection", type="primary"):
        for key in [
            "rendered_messages",
            "report_presented",
            "diagnostics",
            "messages",
            "journal_state",
            "phase",
            "report",
            "saved_reflection_id",
            "submission_id",
            "ready_to_wrap_up",
            "pending_retry",
            "reflection_failed",
            "error",
        ]:
            if key in st.session_state:
                del st.session_state[key]
        st.rerun()


# ---------------------------------------------------------------- page
init_session_state()
with journal_access(), journal_session():
    init_db()
    if st.session_state.get("phase") == "result" and st.session_state.get("report"):
        save_current_reflection(st.session_state.report)
    render_sidebar("reflection")
    if st.session_state.phase == "start":
        opening = generate_opening_message()
        st.session_state.messages.append({"role": "assistant", "content": opening})
        st.session_state.phase = "chat"
if os.getenv("PLUTO_DIAGNOSTICS", "").lower() in ("1", "true", "yes"):
    if "diagnostics" not in st.session_state:
        st.session_state.diagnostics = DiagnosticsTracker()
    with st.sidebar.expander("AI usage for this reflection"):
        st.json(st.session_state.diagnostics.snapshot().model_dump())
render_header()

if st.session_state.phase == "chat":
    with journal_access():
        render_chat_phase()

if st.session_state.phase == "generating":
    render_generating_phase()

if st.session_state.phase == "result":
    render_result_phase()
