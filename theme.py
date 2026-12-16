""" theme.py - Pluto's look. Call inject_theme() once per page, right after set_page_config. """
from __future__ import annotations

from contextlib import contextmanager
import html
import re
import sqlite3
import psycopg
from pathlib import Path

import streamlit as st

STYLESHEET = Path(__file__).with_name("pluto.css")
PLANET = '<span class="mark" aria-hidden="true"><i></i><b></b></span>'


def inject_theme() -> None:
    st.html(STYLESHEET)


def page_header(title: str, detail: str, *, opening: bool = False) -> None:
    style = "journal-header opening" if opening else "journal-header"
    st.markdown(
        f'<header class="{style}"><div class="header-copy">'
        f'<p class="header-detail">{esc(detail)}</p><h1 class="page-title">{esc(title)}</h1>'
        '</div></header>', unsafe_allow_html=True,
    )


def waiting_html(message: str) -> str:
    return f'<div class="working" role="status">{PLANET}<span>{esc(message)}</span></div>'


def notice(title: str, message: str) -> None:
    st.markdown(f'<div class="notice" role="alert"><strong>{esc(title)}</strong>'
                f'<div>{esc(message)}</div></div>', unsafe_allow_html=True)


@contextmanager
def journal_access():
    try:
        yield
    except psycopg.Error:
        notice("Couldn’t access your journal.", "Check the Supabase connection and journal migration.")
        if st.button("Retry journal access"):
            st.rerun()
        st.stop()
    except sqlite3.Error as exc:
        notice("Couldn’t access your journal.", str(exc))
        if st.button("Retry journal access"):
            st.rerun()
        st.stop()


def empty_state(title: str, message: str) -> None:
    st.markdown(f'<div class="empty"><h2>{esc(title)}</h2><p>{esc(message)}</p></div>',
                unsafe_allow_html=True)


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


def render_bullets_card(label: str, items: list[str], tone: str = "sage", *, kind: str = "note") -> None:
    if not items:
        return
    body = "\n".join(f"- {item}" for item in items)
    render_result_card(label, body, kind=kind, tone=tone)


def render_sidebar(active: str) -> None:
    from database import get_reflection_count, get_open_commitments, init_db, journal_session
    from llm import DiagnosticsTracker, get_configured_model, get_reasoning_effort

    if "diagnostics" not in st.session_state:
        st.session_state.diagnostics = DiagnosticsTracker()

    with journal_access(), journal_session():
        init_db()
        count = get_reflection_count()
        open_c = len(get_open_commitments(limit=50))

    with st.sidebar:
        st.markdown(
            f'<div class="brand">{PLANET}<span>Pluto</span></div>'
            '<div class="brand-sub">AI journal &amp; accountability coach</div>',
            unsafe_allow_html=True,
        )
        for slug, path, label, icon in [
            ("reflection", "app.py", "Reflection", "edit_note"),
            ("history", "pages/history.py", "History", "history"),
            ("insights", "pages/insights.py", "Insights", "insights"),
        ]:
            with st.container(key=f"nav_{slug}{'_active' if slug == active else ''}"):
                st.page_link(path, label=label, icon=f":material/{icon}:")
        st.markdown(
            '<div class="library"><div class="small-label">Your journal</div>'
            f'<div>Saved reflections <b>{count}</b></div>'
            f'<div>Open commitments <b>{open_c if open_c < 50 else "50+"}</b></div></div>',
            unsafe_allow_html=True,
        )
        st.text(st.session_state.account_identity[1])
        from accounts import sign_out
        st.button("Sign out", on_click=sign_out)
        if st.checkbox("Developer diagnostics", key="show_diagnostics"):
            diag = st.session_state.diagnostics.snapshot()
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
