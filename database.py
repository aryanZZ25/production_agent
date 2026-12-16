"""
database.py - Transactional SQLite and PostgreSQL storage for reflections, commitments, and memory.

Maintains full backward compatibility with legacy `reflections` rows while ensuring
idempotent saves, transactional reflection-to-memory reconciliation on edits/deletes,
and provenance-aware selective retrieval.
"""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from typing import Any

from models import items_conflict, items_match

DB_PATH = str(Path(__file__).with_name("reflections.db"))
journal_context = ContextVar("pluto_journal_path", default=None)
_read_session: ContextVar[dict[str, Any] | None] = ContextVar("pluto_read_session", default=None)


class _SharedConnection:
    """Borrow an active read-only connection within `journal_session` without closing it early."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    def execute(self, *args: Any, **kwargs: Any) -> Any:
        return self._conn.execute(*args, **kwargs)

    def close(self) -> None:
        pass


@contextmanager
def journal_session(db_path: str | Path | None = None):
    """Reuse one read-only database connection across multiple reads in a request."""
    target = _resolve_db_path(db_path)
    existing = _read_session.get()
    if existing is not None and existing["target"] == target:
        yield
        return
    state: dict[str, Any] = {"target": target, "conn": None}
    token = _read_session.set(state)
    try:
        yield
    finally:
        _read_session.reset(token)
        if state["conn"] is not None:
            state["conn"].close()


def _resolve_db_path(db_path: str | Path | None = None) -> str:
    return str(db_path) if db_path is not None else journal_context.get() or DB_PATH


def normalize_key(text: str) -> str:
    """Normalize short text into a stable deduplication key."""
    cleaned = re.sub(r"[^\w\s]", " ", text.lower())
    return " ".join(cleaned.split())


def _open_connection(target: str, *, lock: bool = True) -> Any:
    if target.startswith("supabase:"):
        from supabase_backend import connect_journal
        return connect_journal(target.removeprefix("supabase:"), lock=lock)
    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_connection(db_path: str | Path | None = None, *, lock: bool = True) -> Any:
    """Open the current user's Supabase transaction or local SQLite journal."""
    target = _resolve_db_path(db_path)
    if not lock:
        session = _read_session.get()
        if session is not None and session["target"] == target:
            if session["conn"] is None:
                session["conn"] = _open_connection(target, lock=False)
            return _SharedConnection(session["conn"])
    return _open_connection(target, lock=lock)


def init_db(db_path: str | Path | None = None) -> None:
    """Create or safely migrate tables without modifying existing data."""
    if _resolve_db_path(db_path).startswith("supabase:"):
        return  # Hosted schema is installed by the versioned SQL migration.
    conn = get_connection(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS reflections (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                date          TEXT NOT NULL,
                responses     TEXT NOT NULL,
                summary       TEXT NOT NULL,
                wins          TEXT NOT NULL,
                challenges    TEXT NOT NULL,
                focus         TEXT NOT NULL,
                created_at    TEXT NOT NULL,
                submission_id TEXT
            )
            """
        )

        cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(reflections)").fetchall()
        }
        if "submission_id" not in cols:
            conn.execute("ALTER TABLE reflections ADD COLUMN submission_id TEXT")

        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_reflections_submission_id
            ON reflections(submission_id)
            WHERE submission_id IS NOT NULL
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS commitments (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                reflection_id   INTEGER,
                text            TEXT NOT NULL,
                normalized_key  TEXT NOT NULL,
                source          TEXT NOT NULL DEFAULT 'user_commitment',
                status          TEXT NOT NULL DEFAULT 'pending',
                postponed_count INTEGER NOT NULL DEFAULT 0,
                note            TEXT NOT NULL DEFAULT '',
                created_at      TEXT NOT NULL,
                updated_at      TEXT NOT NULL,
                FOREIGN KEY (reflection_id) REFERENCES reflections(id) ON DELETE SET NULL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS memory_items (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                kind           TEXT NOT NULL,
                content        TEXT NOT NULL,
                normalized_key TEXT NOT NULL,
                source         TEXT NOT NULL DEFAULT 'confirmed_fact',
                mention_count  INTEGER NOT NULL DEFAULT 1,
                first_seen     TEXT NOT NULL,
                last_seen      TEXT NOT NULL,
                active         INTEGER NOT NULL DEFAULT 1,
                UNIQUE(kind, normalized_key)
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS reflection_memory_links (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                reflection_id  INTEGER NOT NULL,
                memory_item_id INTEGER NOT NULL,
                created_at     TEXT NOT NULL,
                UNIQUE(reflection_id, memory_item_id),
                FOREIGN KEY (reflection_id) REFERENCES reflections(id) ON DELETE CASCADE,
                FOREIGN KEY (memory_item_id) REFERENCES memory_items(id) ON DELETE CASCADE
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------- internal tx helpers
def _add_commitment_tx(
    conn: sqlite3.Connection,
    text: str,
    source: str = "user_commitment",
    reflection_id: int | None = None,
    status: str = "pending",
    note: str = "",
    now_iso: str | None = None,
) -> int | None:
    cleaned = " ".join(text.split()).strip()
    norm = normalize_key(cleaned)
    if not cleaned or not norm:
        return None
    ts = now_iso or datetime.now().isoformat()

    # Check exact normalized_key or semantic match among currently open items
    open_rows = conn.execute(
        """
        SELECT id, text, normalized_key, status, postponed_count, reflection_id
        FROM commitments
        WHERE status IN ('pending', 'postponed', 'partial')
        ORDER BY id DESC
        """
    ).fetchall()
    for existing in open_rows:
        if existing["normalized_key"] == norm or items_match(cleaned, existing["text"]):
            if source == "incomplete_task" and existing["reflection_id"] != reflection_id:
                conn.execute(
                    """
                    UPDATE commitments
                    SET postponed_count = postponed_count + 1, status = 'postponed', updated_at = ?
                    WHERE id = ?
                    """,
                    (ts, existing["id"]),
                )
            return int(existing["id"])

    cur = conn.execute(
        """
        INSERT INTO commitments (
            reflection_id, text, normalized_key, source, status, postponed_count, note, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?) RETURNING id
        """,
        (reflection_id, cleaned, norm, source, status, note, ts, ts),
    )
    return int(cur.fetchone()["id"])


def _update_commitment_status_tx(
    conn: sqlite3.Connection,
    commitment_id: int,
    status: str,
    note: str = "",
    now_iso: str | None = None,
) -> None:
    ts = now_iso or datetime.now().isoformat()
    row = conn.execute(
        "SELECT postponed_count, note FROM commitments WHERE id = ?",
        (commitment_id,),
    ).fetchone()
    if not row:
        return
    postponed_count = int(row["postponed_count"])
    if status == "postponed":
        postponed_count += 1
    final_note = note.strip() or row["note"]
    conn.execute(
        """
        UPDATE commitments
        SET status = ?, postponed_count = ?, note = ?, updated_at = ?
        WHERE id = ?
        """,
        (status, postponed_count, final_note, ts, commitment_id),
    )


def _link_and_upsert_memory_tx(
    conn: sqlite3.Connection,
    reflection_id: int | None,
    kind: str,
    content: str,
    source: str,
    now_iso: str,
) -> int | None:
    cleaned = " ".join(content.split()).strip()
    norm = normalize_key(cleaned)
    if not cleaned or not norm:
        return None

    existing = conn.execute(
        "SELECT id, mention_count FROM memory_items WHERE kind = ? AND normalized_key = ?",
        (kind, norm),
    ).fetchone()

    if reflection_id is not None and existing is not None:
        linked = conn.execute(
            "SELECT 1 FROM reflection_memory_links WHERE reflection_id = ? AND memory_item_id = ?",
            (reflection_id, existing["id"]),
        ).fetchone()
        if linked:
            # Already linked to this reflection: refresh wording without inflating mention_count
            conn.execute(
                "UPDATE memory_items SET content = ?, last_seen = ?, active = 1 WHERE id = ?",
                (cleaned, now_iso, existing["id"]),
            )
            return int(existing["id"])

    if existing is not None:
        conn.execute(
            """
            UPDATE memory_items
            SET content = ?, mention_count = mention_count + 1, last_seen = ?, active = 1
            WHERE id = ?
            """,
            (cleaned, now_iso, existing["id"]),
        )
        item_id = int(existing["id"])
    else:
        cur = conn.execute(
            """
            INSERT INTO memory_items (
                kind, content, normalized_key, source, mention_count, first_seen, last_seen, active
            )
            VALUES (?, ?, ?, ?, 1, ?, ?, 1) RETURNING id
            """,
            (kind, cleaned, norm, source, now_iso, now_iso),
        )
        item_id = int(cur.fetchone()["id"])

    if reflection_id is not None:
        conn.execute(
            """
            INSERT INTO reflection_memory_links (reflection_id, memory_item_id, created_at)
            VALUES (?, ?, ?) ON CONFLICT (reflection_id, memory_item_id) DO NOTHING
            """,
            (reflection_id, item_id, now_iso),
        )
    return item_id


def _unlink_memory_item_tx(conn: sqlite3.Connection, reflection_id: int, memory_item_id: int) -> None:
    conn.execute(
        "DELETE FROM reflection_memory_links WHERE reflection_id = ? AND memory_item_id = ?",
        (reflection_id, memory_item_id),
    )
    row = conn.execute(
        "SELECT mention_count FROM memory_items WHERE id = ?",
        (memory_item_id,),
    ).fetchone()
    if not row:
        return
    new_count = int(row["mention_count"]) - 1
    if new_count <= 0:
        conn.execute("DELETE FROM memory_items WHERE id = ?", (memory_item_id,))
    else:
        conn.execute(
            "UPDATE memory_items SET mention_count = ? WHERE id = ?",
            (new_count, memory_item_id),
        )


def _extract_desired_memory(state: Any, report: Any) -> list[tuple[str, str, str]]:
    """Build deduplicated (kind, content, source) tuples from state and report."""
    desired: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()

    def _add(kind: str, items: list[str], source: str) -> None:
        for item in items:
            cleaned = " ".join(str(item).split()).strip()
            n = normalize_key(cleaned)
            if not n or (kind, n) in seen:
                continue
            seen.add((kind, n))
            desired.append((kind, cleaned, source))

    if state is not None:
        _add("project", list(getattr(state, "ongoing_projects", [])), "confirmed_fact")
        _add("goal", list(getattr(state, "user_goals", [])), "user_commitment")
        _add("distraction", list(getattr(state, "distractions", [])), "confirmed_fact")
        _add("challenge", list(getattr(state, "blockers", [])), "confirmed_fact")
        _add("preference", list(getattr(state, "preferences_noted", [])), "confirmed_fact")

    # Also reconcile challenges/distractions edited directly in the report when no state override exists
    if report is not None and state is None:
        _add("challenge", list(getattr(report, "challenges_and_distractions", [])), "confirmed_fact")

    return desired


def _extract_user_commitments_and_wip(state: Any, report: Any) -> tuple[list[str], list[str]]:
    """
    Separate confirmed user commitments from unfinished work.
    Never promote unaccepted AI suggestions into `user_commitment`.
    """
    user_confirmed: list[str] = []
    if state is not None:
        state_commitments = list(getattr(state, "commitments_made", []))
        state_priorities = list(getattr(state, "priorities_tomorrow", []))
        confirmed_pool = state_commitments + state_priorities
        report_commitments = list(getattr(report, "commitments_to_track", [])) if report is not None else []

        # Only keep report commitments that match user-confirmed commitments/priorities
        if confirmed_pool:
            for rc in report_commitments:
                if any(items_match(rc, uc) for uc in confirmed_pool):
                    if not any(items_match(rc, existing) for existing in user_confirmed):
                        user_confirmed.append(rc)
            if not user_confirmed:
                for uc in confirmed_pool:
                    if not any(items_match(uc, existing) for existing in user_confirmed):
                        user_confirmed.append(uc)
    elif report is not None:
        # User explicitly edited commitments_to_track directly in UI
        user_confirmed = list(getattr(report, "commitments_to_track", []))

    wip_items: list[str] = []
    if report is not None:
        wip_items = list(getattr(report, "work_in_progress", []))
    elif state is not None:
        wip_items = list(getattr(state, "incomplete_tasks", []))

    # Avoid adding an unfinished task if already tracked as an active commitment for this session
    dedup_wip: list[str] = []
    for w in wip_items:
        if not any(items_conflict(w, uc) for uc in user_confirmed) and not any(items_match(w, d) for d in dedup_wip):
            dedup_wip.append(w)

    return user_confirmed, dedup_wip


def _sync_session_memory_tx(
    conn: sqlite3.Connection,
    reflection_id: int,
    state: Any,
    report: Any,
    now_iso: str,
    *,
    is_edit: bool = False,
) -> None:
    open_rows = conn.execute(
        """
        SELECT id, text, normalized_key, source, status
        FROM commitments
        WHERE status IN ('pending', 'postponed', 'partial')
        ORDER BY id DESC
        """
    ).fetchall()

    # 1. Apply commitment updates discovered during conversation (initial save only)
    if not is_edit and state is not None:
        for cu in getattr(state, "commitment_updates", []):
            target_id = cu.commitment_id
            if target_id is None:
                for row in open_rows:
                    if items_match(cu.commitment_text, row["text"]):
                        target_id = int(row["id"])
                        break
            if target_id is not None:
                _update_commitment_status_tx(conn, target_id, cu.status, cu.note, now_iso=now_iso)

    # 2. Reconcile commitments & unfinished tasks belonging to this reflection
    user_commitments, wip_items = _extract_user_commitments_and_wip(state, report)
    desired_commitments: list[tuple[str, str]] = [
        (text, "user_commitment") for text in user_commitments
    ] + [
        (text, "incomplete_task") for text in wip_items
    ]

    if is_edit:
        existing_for_ref = conn.execute(
            """
            SELECT id, text, source, status
            FROM commitments
            WHERE reflection_id = ?
            """,
            (reflection_id,),
        ).fetchall()

        matched_existing_ids: set[int] = set()
        for text, src in desired_commitments:
            matched_row = None
            for row in existing_for_ref:
                if row["id"] in matched_existing_ids:
                    continue
                if items_match(text, row["text"]):
                    matched_row = row
                    break
            if matched_row is not None:
                matched_existing_ids.add(int(matched_row["id"]))
                if matched_row["status"] in ("pending", "postponed"):
                    conn.execute(
                        "UPDATE commitments SET text = ?, normalized_key = ?, source = ?, updated_at = ? WHERE id = ?",
                        (text.strip(), normalize_key(text), src, now_iso, matched_row["id"]),
                    )
            else:
                _add_commitment_tx(
                    conn, text, source=src, reflection_id=reflection_id, now_iso=now_iso
                )

        # Delete unresolved commitments from this reflection that the user removed during edit
        for row in existing_for_ref:
            if row["id"] not in matched_existing_ids and row["status"] in ("pending", "postponed"):
                conn.execute("DELETE FROM commitments WHERE id = ?", (row["id"],))
    else:
        for text, src in desired_commitments:
            _add_commitment_tx(
                conn, text, source=src, reflection_id=reflection_id, now_iso=now_iso
            )

    # 3. Reconcile memory_items via reflection_memory_links (never inflates mention_count on edits)
    desired_memory = _extract_desired_memory(state, report)
    desired_keys = {(kind, normalize_key(content)) for kind, content, _ in desired_memory}

    if is_edit:
        linked_rows = conn.execute(
            """
            SELECT m.id, m.kind, m.normalized_key
            FROM reflection_memory_links rml
            JOIN memory_items m ON m.id = rml.memory_item_id
            WHERE rml.reflection_id = ?
            """,
            (reflection_id,),
        ).fetchall()
        for row in linked_rows:
            if (row["kind"], row["normalized_key"]) not in desired_keys:
                _unlink_memory_item_tx(conn, reflection_id, int(row["id"]))

    for kind, content, source in desired_memory:
        _link_and_upsert_memory_tx(conn, reflection_id, kind, content, source, now_iso)


# ---------------------------------------------------------------- public reflection API
def save_reflection(
    date: str,
    responses: dict[str, Any],
    summary: str,
    wins: str,
    challenges: str,
    focus: str,
    submission_id: str | None = None,
    db_path: str | Path | None = None,
) -> int:
    """Save a completed reflection idempotently (via optional submission_id)."""
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        if submission_id:
            existing = conn.execute(
                "SELECT id FROM reflections WHERE submission_id = ?",
                (submission_id,),
            ).fetchone()
            if existing:
                return int(existing["id"])

        now_iso = datetime.now().isoformat()
        cur = conn.execute(
            """
            INSERT INTO reflections (
                date, responses, summary, wins, challenges, focus, created_at, submission_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?) RETURNING id
            """,
            (
                date,
                json.dumps(responses),
                summary,
                wins,
                challenges,
                focus,
                now_iso,
                submission_id,
            ),
        )
        saved_id = int(cur.fetchone()["id"])
        conn.commit()
        return saved_id
    finally:
        conn.close()


def save_reflection_with_memory(
    date: str,
    responses: dict[str, Any],
    summary: str,
    wins: str,
    challenges: str,
    focus: str,
    state: Any,
    report: Any,
    submission_id: str | None = None,
    db_path: str | Path | None = None,
) -> tuple[int, bool]:
    """
    Atomically save reflection + sync commitments and memory items in one transaction.
    Returns (reflection_id, created_new) where created_new=False on idempotent replay.
    """
    init_db(db_path)
    conn = get_connection(db_path)
    now_iso = datetime.now().isoformat()
    try:
        if isinstance(conn, sqlite3.Connection):
            conn.execute("BEGIN IMMEDIATE")
        if submission_id:
            existing = conn.execute(
                "SELECT id FROM reflections WHERE submission_id = ?",
                (submission_id,),
            ).fetchone()
            if existing:
                conn.commit()
                return int(existing["id"]), False

        cur = conn.execute(
            """
            INSERT INTO reflections (
                date, responses, summary, wins, challenges, focus, created_at, submission_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?) RETURNING id
            """,
            (
                date,
                json.dumps(responses),
                summary,
                wins,
                challenges,
                focus,
                now_iso,
                submission_id,
            ),
        )
        ref_id = int(cur.fetchone()["id"])
        _sync_session_memory_tx(conn, ref_id, state, report, now_iso, is_edit=False)
        conn.commit()
        return ref_id, True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def update_reflection(
    reflection_id: int,
    summary: str,
    wins: str,
    challenges: str,
    focus: str,
    responses: dict[str, Any] | None = None,
    db_path: str | Path | None = None,
) -> None:
    """Update reflection text columns (and optionally responses JSON)."""
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        if responses is not None:
            conn.execute(
                """
                UPDATE reflections
                SET summary = ?, wins = ?, challenges = ?, focus = ?, responses = ?
                WHERE id = ?
                """,
                (summary, wins, challenges, focus, json.dumps(responses), reflection_id),
            )
        else:
            conn.execute(
                """
                UPDATE reflections
                SET summary = ?, wins = ?, challenges = ?, focus = ?
                WHERE id = ?
                """,
                (summary, wins, challenges, focus, reflection_id),
            )
        conn.commit()
    finally:
        conn.close()


def update_reflection_with_memory(
    reflection_id: int,
    summary: str,
    wins: str,
    challenges: str,
    focus: str,
    responses: dict[str, Any] | None = None,
    state: Any = None,
    report: Any = None,
    db_path: str | Path | None = None,
) -> None:
    """
    Atomically update reflection AND reconcile associated commitments and memory links
    without inflating mention counts.
    """
    init_db(db_path)
    conn = get_connection(db_path)
    now_iso = datetime.now().isoformat()
    try:
        if isinstance(conn, sqlite3.Connection):
            conn.execute("BEGIN IMMEDIATE")
        if responses is not None:
            conn.execute(
                """
                UPDATE reflections
                SET summary = ?, wins = ?, challenges = ?, focus = ?, responses = ?
                WHERE id = ?
                """,
                (summary, wins, challenges, focus, json.dumps(responses), reflection_id),
            )
        else:
            conn.execute(
                """
                UPDATE reflections
                SET summary = ?, wins = ?, challenges = ?, focus = ?
                WHERE id = ?
                """,
                (summary, wins, challenges, focus, reflection_id),
            )

        _sync_session_memory_tx(conn, reflection_id, state, report, now_iso, is_edit=True)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _parse_responses(raw: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {"raw": parsed}
    except Exception:
        return {"conversation": raw}


def get_all_reflections(db_path: str | Path | None = None) -> list[dict[str, Any]]:
    """Fetch all reflections newest-first, compatible with legacy and rich records."""
    init_db(db_path)
    conn = get_connection(db_path, lock=False)
    try:
        rows = conn.execute(
            "SELECT * FROM reflections ORDER BY date DESC, created_at DESC, id DESC"
        ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            entry = dict(row)
            entry["responses"] = _parse_responses(entry.get("responses", "{}"))
            result.append(entry)
        return result
    finally:
        conn.close()


def get_reflection_by_id(reflection_id: int, db_path: str | Path | None = None) -> dict[str, Any] | None:
    init_db(db_path)
    conn = get_connection(db_path, lock=False)
    try:
        row = conn.execute("SELECT * FROM reflections WHERE id = ?", (reflection_id,)).fetchone()
        if not row:
            return None
        entry = dict(row)
        entry["responses"] = _parse_responses(entry.get("responses", "{}"))
        return entry
    finally:
        conn.close()


def get_reflection_count(db_path: str | Path | None = None) -> int:
    init_db(db_path)
    conn = get_connection(db_path, lock=False)
    try:
        return int(conn.execute("SELECT COUNT(*) AS total FROM reflections").fetchone()["total"])
    finally:
        conn.close()


def delete_reflection(reflection_id: int, db_path: str | Path | None = None) -> None:
    """Delete a reflection and cleanly decrement/unlink its linked memory items."""
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        if isinstance(conn, sqlite3.Connection):
            conn.execute("BEGIN IMMEDIATE")
        links = conn.execute(
            "SELECT memory_item_id FROM reflection_memory_links WHERE reflection_id = ?",
            (reflection_id,),
        ).fetchall()
        for link in links:
            _unlink_memory_item_tx(conn, reflection_id, int(link["memory_item_id"]))
        conn.execute("DELETE FROM reflections WHERE id = ?", (reflection_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------- commitments
def add_commitment(
    text: str,
    source: str = "user_commitment",
    reflection_id: int | None = None,
    status: str = "pending",
    note: str = "",
    db_path: str | Path | None = None,
) -> int | None:
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        cid = _add_commitment_tx(conn, text, source=source, reflection_id=reflection_id, status=status, note=note)
        conn.commit()
        return cid
    finally:
        conn.close()


def update_commitment_status(
    commitment_id: int,
    status: str,
    note: str = "",
    db_path: str | Path | None = None,
) -> None:
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        _update_commitment_status_tx(conn, commitment_id, status, note=note)
        conn.commit()
    finally:
        conn.close()


def get_open_commitments(limit: int = 12, db_path: str | Path | None = None) -> list[dict[str, Any]]:
    init_db(db_path)
    conn = get_connection(db_path, lock=False)
    try:
        rows = conn.execute(
            """
            SELECT * FROM commitments
            WHERE status IN ('pending', 'postponed', 'partial')
            ORDER BY
                postponed_count DESC,
                CASE WHEN source = 'user_commitment' THEN 0 ELSE 1 END,
                updated_at DESC,
                id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_all_commitments(db_path: str | Path | None = None) -> list[dict[str, Any]]:
    init_db(db_path)
    conn = get_connection(db_path, lock=False)
    try:
        rows = conn.execute(
            "SELECT * FROM commitments ORDER BY updated_at DESC, id DESC"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def delete_commitment(commitment_id: int, db_path: str | Path | None = None) -> None:
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        conn.execute("DELETE FROM commitments WHERE id = ?", (commitment_id,))
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------- memory items
def upsert_memory_item(
    kind: str,
    content: str,
    source: str = "confirmed_fact",
    reflection_id: int | None = None,
    db_path: str | Path | None = None,
) -> int | None:
    init_db(db_path)
    conn = get_connection(db_path)
    now_iso = datetime.now().isoformat()
    try:
        item_id = _link_and_upsert_memory_tx(conn, reflection_id, kind, content, source, now_iso)
        conn.commit()
        return item_id
    finally:
        conn.close()


def get_memory_items(
    kind: str | None = None,
    active_only: bool = True,
    limit: int = 30,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Fetch memory items annotated with distinct_days count from linked reflections."""
    init_db(db_path)
    conn = get_connection(db_path, lock=False)
    try:
        clauses = []
        params: list[Any] = []
        if kind:
            clauses.append("m.kind = ?")
            params.append(kind)
        if active_only:
            clauses.append("m.active = 1")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        rows = conn.execute(
            f"""
            SELECT
                m.*,
                COUNT(DISTINCT substr(r.date, 1, 10)) AS linked_distinct_days,
                COUNT(DISTINCT rml.reflection_id) AS linked_reflections
            FROM memory_items m
            LEFT JOIN reflection_memory_links rml ON rml.memory_item_id = m.id
            LEFT JOIN reflections r ON r.id = rml.reflection_id
            {where}
            GROUP BY m.id
            ORDER BY
                CASE WHEN COUNT(DISTINCT substr(r.date, 1, 10)) > 0
                     THEN COUNT(DISTINCT substr(r.date, 1, 10))
                     ELSE m.mention_count END DESC,
                m.mention_count DESC,
                m.last_seen DESC,
                m.id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
        results: list[dict[str, Any]] = []
        for row in rows:
            d = dict(row)
            # If linked via reflection_memory_links, use distinct dates; otherwise preserve manual count
            linked_refs = int(d.get("linked_reflections") or 0)
            distinct_days = int(d.get("linked_distinct_days") or 0)
            d["distinct_days"] = distinct_days if linked_refs > 0 else int(d.get("mention_count", 1))
            results.append(d)
        return results
    finally:
        conn.close()


def deactivate_memory_item(item_id: int, db_path: str | Path | None = None) -> None:
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        conn.execute("UPDATE memory_items SET active = 0 WHERE id = ?", (item_id,))
        conn.commit()
    finally:
        conn.close()


def sync_session_memory(
    reflection_id: int,
    state: Any,
    report: Any,
    db_path: str | Path | None = None,
) -> None:
    """Persist or reconcile structured facts, commitments, and memory links atomically."""
    init_db(db_path)
    conn = get_connection(db_path)
    now_iso = datetime.now().isoformat()
    try:
        if isinstance(conn, sqlite3.Connection):
            conn.execute("BEGIN IMMEDIATE")
        _sync_session_memory_tx(conn, reflection_id, state, report, now_iso, is_edit=False)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _token_overlap_score(query_tokens: set[str], text: str) -> int:
    if not query_tokens:
        return 0
    tokens = set(normalize_key(text).split())
    return len(query_tokens & tokens)


def retrieve_relevant_memory(
    query_text: str = "",
    max_recent_reflections: int = 1,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """
    Selectively retrieve only high-signal relevant memory to minimize prompt tokens:
    - Top open/postponed commitments (<=4)
    - Keyword-relevant projects & goals (<=2 each)
    - Multi-day recurring distractions & challenges (distinct_days >= 2, <=2 each)
    - At most 1 recent reflection + 1 keyword-matched historical reflection
    """
    init_db(db_path)
    query_tokens = {t for t in normalize_key(query_text).split() if len(t) > 2}

    with journal_session(db_path):
        open_commitments = get_open_commitments(limit=4, db_path=db_path)
        all_memory = get_memory_items(active_only=True, limit=200, db_path=db_path)
        by_kind: dict[str, list[dict[str, Any]]] = {}
        for item in all_memory:
            by_kind.setdefault(item["kind"], []).append(item)
        projects = by_kind.get("project", [])[:12]
        goals = by_kind.get("goal", [])[:12]
        distractions = by_kind.get("distraction", [])[:12]
        challenges = by_kind.get("challenge", [])[:12]
        preferences = by_kind.get("preference", [])[:4]

        if query_tokens:
            projects = sorted(
                projects,
                key=lambda x: (_token_overlap_score(query_tokens, x["content"]), x["distinct_days"]),
                reverse=True,
            )
            goals = sorted(
                goals,
                key=lambda x: (_token_overlap_score(query_tokens, x["content"]), x["distinct_days"]),
                reverse=True,
            )

        conn = get_connection(db_path, lock=False)
        try:
            rows = conn.execute(
                """
                SELECT id, date, summary, challenges, focus
                FROM reflections
                ORDER BY date DESC, created_at DESC, id DESC
                LIMIT 8
                """
            ).fetchall()
        finally:
            conn.close()

    recent_list = [dict(r) for r in rows[:max_recent_reflections]]
    older_candidates = [dict(r) for r in rows[max_recent_reflections:]]
    if query_tokens and older_candidates:
        older_scored = [
            (
                _token_overlap_score(query_tokens, f"{r['summary']} {r['challenges']} {r['focus']}"),
                r,
            )
            for r in older_candidates
        ]
        matched_older = [r for score, r in sorted(older_scored, key=lambda x: x[0], reverse=True) if score > 0][:1]
        recent_list.extend(matched_older)

    return {
        "open_commitments": open_commitments[:4],
        "ongoing_projects": projects[:2],
        "user_goals": goals[:2],
        "recurring_distractions": [d for d in distractions if d.get("distinct_days", 1) >= 2][:2],
        "recent_distractions": distractions[:2],
        "recurring_challenges": [c for c in challenges if c.get("distinct_days", 1) >= 2][:2],
        "preferences": preferences[:2],
        "recent_reflections": recent_list,
    }
