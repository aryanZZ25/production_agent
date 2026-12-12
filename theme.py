""" theme.py - Pluto's look. Call inject_theme() once per page, right after set_page_config. """
from __future__ import annotations

import html
import re

import streamlit as st

THEME_CSS = r"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Instrument+Sans:wght@400;500;600&family=Newsreader:ital,opsz,wght@0,6..72,400..600;1,6..72,400&display=swap');

:root {
    --dusk:    #181a2c;   /* page */
    --deep:    #131526;   /* sidebar */
    --surface: #22253d;   /* your replies, input */
    --line:    #31354f;   /* borders, empty progress */
    --moon:    #e8e6f0;   /* primary text */
    --mist:    #a3a5c0;   /* secondary text */
    --haze:    #8587a6;   /* tertiary text, still AA on dusk */
    --ice:     #9fd3e6;   /* Pluto: actions, focus, progress */
    --sage:    #94cfa8;   /* wins */
    --amber:   #e6b06c;   /* challenges, Charon, errors */
    --serif: 'Newsreader', Georgia, 'Times New Roman', serif;
    --sans:  'Instrument Sans', system-ui, -apple-system, 'Segoe UI', sans-serif;
}

/* ---------- base ---------- */
html, body, .stApp, [data-testid="stAppViewContainer"] { background: var(--dusk); }
.stApp, .stApp button, .stApp textarea, .stApp input { font-family: var(--sans); }
::selection { background: rgba(159, 211, 230, 0.3); }
.stApp :focus-visible { outline: 2px solid var(--ice); outline-offset: 2px; }

#MainMenu, footer, [data-testid="stToolbar"], [data-testid="stDecoration"] { visibility: hidden; }
[data-testid="stExpandSidebarButton"],
[data-testid="collapsedControl"] { visibility: visible; color: var(--mist); }
[data-testid="stExpandSidebarButton"]:hover,
[data-testid="collapsedControl"]:hover { color: var(--ice); }
[data-testid="stHeader"] { background: transparent; }

.block-container { max-width: 760px; padding-top: 3.2rem; padding-bottom: 8rem; }

/* ---------- sidebar ---------- */
[data-testid="stSidebar"] { background: var(--deep); border-right: 1px solid var(--line); }
[data-testid="stSidebar"] hr { border-color: var(--line); margin: 1.4rem 0 1.1rem; }

.brand { display: flex; align-items: center; gap: 0.7rem; margin-bottom: 0.15rem; }
.mark { position: relative; width: 26px; height: 26px; flex: none; }
.mark i { position: absolute; left: 0; top: 0; width: 18px; height: 18px; border-radius: 50%; background: var(--ice); }
.mark b {
    position: absolute; right: -2px; bottom: -2px;
    box-sizing: content-box; width: 8px; height: 8px;
    border-radius: 50%; background: var(--amber); border: 2px solid var(--deep);
}
.brand-name { font: 500 1.55rem/1 var(--serif); color: var(--moon); letter-spacing: -0.01em; }
.brand-sub  { font-size: 0.8rem; color: var(--haze); margin: 0.1rem 0 1.8rem 2.2rem; }

[data-testid="stPageLink-NavLink"] {
    border-radius: 8px; padding: 0.45rem 0.7rem; color: var(--mist);
    transition: background 0.15s, color 0.15s;
}
[data-testid="stPageLink-NavLink"]:hover,
[data-testid="stPageLink-NavLink"][aria-current="page"] { background: var(--surface); color: var(--moon); }
[data-testid="stPageLink-NavLink"] p { font-size: 0.9rem; font-weight: 500; color: inherit; }

.sidebar-count { font-size: 0.82rem; color: var(--haze); margin-bottom: 0.35rem; }
.sidebar-count b { color: var(--mist); font-weight: 600; }

/* ---------- page header + status ---------- */
.page-title { font: 500 2.1rem/1.15 var(--serif); color: var(--moon); letter-spacing: -0.015em; margin: 0 0 0.4rem; }
.page-date, .page-sub { font-size: 0.9rem; color: var(--haze); margin-bottom: 1.4rem; }

.progress { display: flex; align-items: center; flex-wrap: wrap; gap: 0.65rem; font-size: 0.82rem; color: var(--haze); margin-bottom: 2rem; }
.pips { display: flex; gap: 5px; }
.pip  { width: 24px; height: 3px; border-radius: 2px; background: var(--line); }
.pip.on { background: var(--ice); }

.pill {
    display: inline-block; padding: 0.2rem 0.6rem; border-radius: 999px;
    font-size: 0.76rem; color: var(--mist); background: var(--surface); border: 1px solid var(--line);
}
.pill.ice   { border-color: rgba(159, 211, 230, 0.35); color: var(--ice); }
.pill.sage  { border-color: rgba(148, 207, 168, 0.35); color: var(--sage); }
.pill.amber { border-color: rgba(230, 176, 108, 0.35); color: var(--amber); }

/* ---------- conversation ---------- */
.msg { display: flex; margin: 0 0 1.6rem; }
.msg.user { justify-content: flex-end; }
.ai-text   { font: 400 1.24rem/1.52 var(--serif); color: var(--moon); max-width: 36rem; }
.user-text {
    max-width: min(30rem, 82%);
    background: var(--surface); border: 1px solid var(--line); color: var(--moon);
    font-size: 0.95rem; line-height: 1.55; padding: 0.75rem 1.05rem;
    border-radius: 16px 16px 4px 16px;
}

.typing { display: inline-flex; gap: 5px; padding: 0.5rem 0; }
.typing span { width: 6px; height: 6px; border-radius: 50%; background: var(--ice); opacity: 0.25; animation: pulse 1.2s infinite ease-in-out; }
.typing span:nth-child(2) { animation-delay: 0.15s; }
.typing span:nth-child(3) { animation-delay: 0.3s; }
@keyframes pulse { 0%, 80%, 100% { opacity: 0.25; } 40% { opacity: 1; } }

.working { display: flex; align-items: center; gap: 0.7rem; color: var(--mist); font-size: 0.9rem; margin: 0.5rem 0 1rem; }

.notice {
    background: rgba(230, 176, 108, 0.08); border: 1px solid rgba(230, 176, 108, 0.35);
    border-radius: 12px; padding: 0.9rem 1.1rem; margin: 0 0 1.6rem;
    font-size: 0.9rem; line-height: 1.6; color: var(--moon);
}
.notice b { color: var(--amber); font-weight: 600; }
.notice code { background: var(--surface); border-radius: 4px; padding: 0.1rem 0.4rem; font-size: 0.85em; }

/* ---------- result ---------- */
.status { display: flex; align-items: center; gap: 0.5rem; font-size: 0.85rem; color: var(--sage); margin-bottom: 2rem; }
.status-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--sage); }
.status-meta { color: var(--haze); margin-left: 0.75rem; }

.result-label { font-size: 0.85rem; font-weight: 600; margin-bottom: 0.5rem; }
.result-text  { color: var(--moon); }

.result.summary { margin-bottom: 2.2rem; }
.result.summary .result-label { color: var(--mist); }
.result.summary .result-text  { font: 400 1.28rem/1.6 var(--serif); max-width: 38rem; }

.result.note { border-left: 2px solid var(--tone); padding: 0.1rem 0 0.1rem 1.1rem; margin-bottom: 1.5rem; }
.result.note.sage  { --tone: var(--sage); }
.result.note.amber { --tone: var(--amber); }
.result.note.ice   { --tone: var(--ice); }
.result.note .result-label { color: var(--tone); }
.result.note .result-text  { font-size: 0.95rem; line-height: 1.7; }

.result.focus {
    background: rgba(159, 211, 230, 0.07); border: 1px solid rgba(159, 211, 230, 0.28);
    border-radius: 14px; padding: 1.3rem 1.5rem; margin: 1.2rem 0 2rem;
}
.result.focus .result-label { color: var(--ice); }
.result.focus .result-text  { font: 400 1.05rem/1.6 var(--sans); }

.plan-item { margin-bottom: 0.85rem; }
.plan-item:last-child { margin-bottom: 0; }
.plan-action { color: var(--moon); font-weight: 600; }
.plan-est {
    display: inline-block; margin-left: 0.45rem; padding: 0.08rem 0.48rem;
    border-radius: 999px; font-size: 0.75rem; color: var(--ice);
    background: rgba(159, 211, 230, 0.12); border: 1px solid rgba(159, 211, 230, 0.3);
}
.plan-why { color: var(--mist); font-size: 0.9rem; margin-top: 0.15rem; }

/* ---------- commitments ---------- */
.commit-card {
    background: var(--surface); border: 1px solid var(--line); border-radius: 12px;
    padding: 0.8rem 1rem; margin-bottom: 0.65rem;
}
.commit-text { color: var(--moon); font-size: 0.94rem; font-weight: 500; }
.commit-meta { color: var(--haze); font-size: 0.78rem; margin-top: 0.25rem; }

/* ---------- rich text ---------- */
.rich p { margin: 0 0 0.55rem; }
.rich p:last-child { margin-bottom: 0; }
.rich ul { margin: 0; padding-left: 1.15rem; }
.rich li { margin: 0.3rem 0; padding-left: 0.1rem; }
.rich li::marker { color: var(--haze); }
.rich strong { font-weight: 600; }

/* ---------- insights ---------- */
.stats { display: flex; flex-wrap: wrap; gap: 1rem; margin: 0 0 2.2rem; }
.stat { flex: 1; min-width: 120px; padding: 0.2rem 0 0.2rem 1.25rem; border-left: 1px solid var(--line); }
.stat:first-child { padding-left: 0; border-left: none; }
.stat-number { font: 500 2.2rem/1.1 var(--serif); color: var(--moon); letter-spacing: -0.02em; }
.stat-label  { font-size: 0.82rem; color: var(--haze); margin-top: 0.25rem; }
.lede { font-size: 0.95rem; color: var(--mist); margin: 0 0 1rem; }

.empty { padding: 2.2rem 0 1.2rem; }
.empty-title { font: 500 1.5rem/1.2 var(--serif); color: var(--moon); margin-bottom: 0.5rem; }
.empty-hint  { font-size: 0.92rem; line-height: 1.6; color: var(--mist); max-width: 30rem; margin-bottom: 1rem; }

/* ---------- history ---------- */
.month { font-size: 0.85rem; font-weight: 600; color: var(--mist); margin: 2.4rem 0 0.2rem; }
.entry { border-top: 1px solid var(--line); padding-top: 1.3rem; margin-top: 1.1rem; }
.entry.first { border-top: none; padding-top: 0.5rem; margin-top: 0; }
.entry-date { font-size: 0.85rem; color: var(--haze); margin-bottom: 0.45rem; }
.entry-summary { font: 400 1.12rem/1.6 var(--serif); color: var(--moon); margin-bottom: 0.9rem; max-width: 36rem; }
.answers { border-left: 2px solid var(--line); padding-left: 1rem; font-size: 0.88rem; line-height: 1.65; color: var(--mist); margin: 0.4rem 0 1rem; }
.answers .result-label { color: var(--mist); }

/* pages are linked from our own sidebar, so hide Streamlit's default list */
[data-testid="stSidebarNav"] { display: none; }

/* ---------- widgets ---------- */
.stButton > button {
    border-radius: 10px; padding: 0.5rem 1.1rem; font-weight: 500; font-size: 0.9rem;
    background: transparent; color: var(--moon); border: 1px solid var(--line);
    transition: border-color 0.15s, color 0.15s, background 0.15s;
}
.stButton > button p { color: inherit; font-weight: 500; }
.stButton > button:hover { border-color: var(--ice); color: var(--ice); background: transparent; }
.stButton > button[kind="primary"],
.stButton > button[data-testid="stBaseButton-primary"] { background: var(--ice); border-color: var(--ice); color: #10121f; }
.stButton > button[kind="primary"]:hover,
.stButton > button[data-testid="stBaseButton-primary"]:hover { background: #b9e2ef; border-color: #b9e2ef; color: #10121f; }

[data-testid="stExpander"] details { border: 1px solid var(--line); border-radius: 12px; background: transparent; }
[data-testid="stExpander"] summary { color: var(--mist); font-size: 0.9rem; }
[data-testid="stExpander"] summary:hover { color: var(--moon); }

[data-testid="stTextInput"] input,
[data-testid="stTextArea"] textarea {
    background: var(--surface); color: var(--moon); border: 1px solid var(--line); border-radius: 10px;
}

[data-testid="stBottom"], [data-testid="stBottom"] > div { background: var(--dusk); }
[data-testid="stChatInput"] { background: var(--surface); border: 1px solid var(--line); border-radius: 14px; }
[data-testid="stChatInput"]:focus-within { border-color: var(--ice); box-shadow: 0 0 0 3px rgba(159, 211, 230, 0.15); }
[data-testid="stChatInput"] textarea { color: var(--moon); font-size: 0.95rem; }
[data-testid="stChatInput"] textarea::placeholder { color: var(--haze); }
[data-testid="stChatInput"] button { color: var(--ice); }

/* ---------- small screens + motion ---------- */
@media (max-width: 640px) {
    .block-container { padding-left: 1rem; padding-right: 1rem; padding-top: 2rem; }
    .page-title { font-size: 1.75rem; }
    .ai-text { font-size: 1.15rem; }
    .user-text { max-width: 90%; }
    .result.summary .result-text { font-size: 1.15rem; }
}
@media (prefers-reduced-motion: reduce) {
    .typing span { animation: none; opacity: 0.7; }
    * { transition: none !important; }
}
</style>
"""


def inject_theme() -> None:
    st.markdown(THEME_CSS, unsafe_allow_html=True)


# ------------------------------------------------------------ shared helpers
def esc(text: str) -> str:
    """Escape for raw HTML. Newlines become <br> and $ is neutralised so it can't trigger LaTeX."""
    return html.escape(str(text)).replace("\n", "<br>").replace("$", "&#36;")


_BULLET = re.compile(r"^\s*(?:[-*\u2022]|\d+[.)])\s+")
_BOLD = re.compile(r"\*\*(.+?)\*\*")


def rich_html(text: str) -> str:
    """LLM/user text -> safe single-line HTML: paragraphs, bullet lists and **bold**."""
    parts: list[str] = []
    items: list[str] = []

    def inline(raw: str) -> str:
        return _BOLD.sub(r"<strong>\1</strong>", esc(raw))

    def flush() -> None:
        if items:
            parts.append("<ul>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>")
            items.clear()

    for line in str(text).splitlines():
        line = line.strip()
        if not line:
            flush()
        elif _BULLET.match(line):
            items.append(inline(_BULLET.sub("", line, count=1)))
        else:
            flush()
            parts.append(f"<p>{inline(line)}</p>")
    flush()
    return '<div class="rich">' + "".join(parts) + "</div>"


def render_result_card(label: str, text: str, kind: str = "note", tone: str = "sage") -> None:
    """kind: summary | note | focus.  tone (notes only): sage | amber | ice."""
    st.markdown(
        f'<div class="result {kind} {tone}">'
        f'<div class="result-label">{html.escape(label)}</div>'
        f'<div class="result-text">{rich_html(text)}</div></div>',
        unsafe_allow_html=True,
    )


def render_bullets_card(label: str, items: list[str], tone: str = "sage") -> None:
    if not items:
        return
    body = "\n".join(f"- {item}" for item in items)
    render_result_card(label, body, kind="note", tone=tone)


def render_sidebar() -> None:
    from database import get_all_reflections, get_open_commitments, init_db
    from llm import get_configured_model, get_diagnostics_summary, get_reasoning_effort

    with st.sidebar:
        st.markdown(
            '<div class="brand"><span class="mark"><i></i><b></b></span>'
            '<span class="brand-name">Pluto</span></div>'
            '<div class="brand-sub">AI journal &amp; accountability coach</div>',
            unsafe_allow_html=True,
        )
        st.page_link("app.py", label="Reflection")
        st.page_link("pages/history.py", label="History & Commitments")
        st.page_link("pages/insights.py", label="Insights")
        st.markdown("---")
        init_db()
        count = len(get_all_reflections())
        open_c = len(get_open_commitments(limit=50))
        suffix = "s" if count != 1 else ""
        c_suffix = "s" if open_c != 1 else ""
        st.markdown(
            f'<div class="sidebar-count"><b>{count}</b> reflection{suffix} saved</div>'
            f'<div class="sidebar-count"><b>{open_c}</b> open commitment{c_suffix}</div>',
            unsafe_allow_html=True,
        )
        st.markdown("---")
        if st.checkbox("Developer diagnostics", key="show_diagnostics"):
            diag = get_diagnostics_summary()
            model_name = get_configured_model()
            effort = get_reasoning_effort(model_name) or "default"
            st.caption(f"Model: `{model_name}` (reasoning: `{effort}`)")
            st.caption(
                f"Calls: {diag.total_calls} | Retries: {diag.total_retries} | "
                f"Latency: {diag.total_latency_ms:.0f} ms"
            )
            st.caption(
                f"Tokens — In: {diag.total_input_tokens} | Out: {diag.total_output_tokens} "
                f"(reasoning: {diag.total_reasoning_tokens}) | Total: {diag.total_tokens}"
            )
            if diag.total_rate_limit_wait_s > 0:
                st.caption(f"Rate-limit wait: {diag.total_rate_limit_wait_s:.2f}s")
            if diag.last_rate_limit:
                rl = diag.last_rate_limit
                st.caption(
                    f"Provider headers — TPM rem: {rl.remaining_tokens}/{rl.limit_tokens} "
                    f"(reset {rl.reset_tokens_seconds}s) | RPM rem: {rl.remaining_requests}/{rl.limit_requests}"
                )
            if diag.last_error:
                st.caption(f"Last error: {diag.last_error}")
            if diag.calls:
                with st.expander("Recent API calls", expanded=False):
                    for idx, c in enumerate(reversed(diag.calls[-8:]), 1):
                        status = "OK" if c.success else f"ERR ({c.error[:40]})"
                        st.caption(
                            f"{idx}. {c.operation} [{c.method}] · "
                            f"in={c.input_tokens}, out={c.output_tokens} (r={c.reasoning_tokens}), "
                            f"tot={c.total_tokens} · {c.latency_ms:.0f}ms · retries={c.retries} · {status}"
                        )
