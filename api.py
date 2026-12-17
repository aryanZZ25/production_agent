"""FastAPI entry point. Run one worker so unfinished conversations stay in this process."""
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

import psycopg
from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

import auth
import database as db
import llm
from analytics import compute_analytics
from reflection import Reflection, edit_entry

app = FastAPI(title="Pluto")
User = Annotated[dict, Depends(auth.current_user)]


@app.middleware("http")
async def private_responses(request: Request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "private, no-store"
    if request.url.path in ("/", "/index.html") and response.status_code == 200:
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; "
            "base-uri 'self'; form-action 'self'"
        )
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.exception_handler(RequestValidationError)
async def invalid_input(request, exc):
    # Validation details may contain submitted passwords or private journal text.
    return JSONResponse({"detail": "Check the submitted fields and try again."}, status_code=422)


@app.exception_handler(sqlite3.Error)
@app.exception_handler(psycopg.Error)
async def database_error(request, exc):
    return JSONResponse({"detail": "Can’t reach your journal. Please retry."}, status_code=503)


@app.get("/health")
def health():
    return {"status": "ok"}


# Require a custom header, including on login. Cross-origin forms cannot set it
# and the API does not allow cross-origin preflight requests.
def tab_id(x_pluto: Annotated[UUID, Header()]):
    return x_pluto


router = APIRouter(prefix="/api", dependencies=[Depends(tab_id)])
router.include_router(auth.router)
drafts = {}
draft_lock = threading.Lock()


@router.post("/logout")
def logout(request: Request, response: Response):
    session_id = auth.logout(request, response)
    with draft_lock:
        for key in list(drafts):
            if key[0] == session_id:
                del drafts[key]


def draft_key(user: User, tab: UUID = Depends(tab_id)):
    return user["session"], tab


def get_draft(user, key):
    now = time.monotonic()
    with draft_lock:
        for old_key, draft in list(drafts.items()):
            if not draft.busy and now - draft.touched > 86400:
                del drafts[old_key]
        if key in drafts:
            drafts[key].touched = now
            return drafts[key]
    draft = Reflection.start(user["path"])
    with draft_lock:
        # Keep abandoned tabs from growing the process without bound.
        if len(drafts) >= 1000 and key not in drafts:
            raise HTTPException(503, "Pluto is at capacity. Please retry later.")
        return drafts.setdefault(key, draft)


@router.get("/reflection")
def reflection(user: User, key=Depends(draft_key)):
    draft = get_draft(user, key)
    with draft_lock:
        return draft.snapshot()


class Action(BaseModel):
    action: Literal["send", "retry", "finish", "factual", "continue", "new", "save", "review"]
    revision: str
    text: str = Field(default="", max_length=32000)


def journal_data(path):
    with db.journal_session(path):
        entries = db.get_all_reflections(path)
        commitments = db.get_all_commitments(path)
        stats = compute_analytics(db_path=path, reflections=entries, commitments=commitments)
    return stats, entries, commitments


@router.post("/reflection")
def advance(form: Action, tasks: BackgroundTasks, user: User, key=Depends(draft_key)):
    draft = get_draft(user, key)
    action = form.action
    if action == "send" and not form.text.strip():
        raise HTTPException(422, "Write a message first.")
    weekly = journal_data(user["path"])[:2] if action == "review" else None
    if weekly and not weekly[0]["has_sufficient_data"]:
        raise HTTPException(409, "Reflect on two different days to unlock your review.")
    fresh = Reflection.start(user["path"]) if action == "new" else None
    with draft_lock:
        if (drafts.get(key) is not draft or draft.busy or
                form.revision != draft.version or not draft.allows(action)):
            raise HTTPException(409, "Your journal changed. Reload to continue.")
        if fresh:
            drafts[key] = fresh
            return fresh.snapshot()
        # Return immediately, even if the quota controller needs a long wait.
        draft.busy = "Reading recent entries…" if weekly else "Pluto is thinking…"
        tasks.add_task(draft.run, action, form.text.strip(), user["path"], weekly)
        return draft.snapshot()


@router.get("/diagnostics")
def diagnostics(user: User, key=Depends(draft_key)):
    tracker = get_draft(user, key).diagnostics
    model = llm.get_configured_model()
    return {"model": model, "reasoning": llm.get_reasoning_effort(model),
            "usage": tracker.snapshot(), "expanded": os.getenv("PLUTO_DIAGNOSTICS") in ("1", "true", "yes")}


@router.get("/journal")
def journal(user: User):
    stats, entries, commitments = journal_data(user["path"])
    return {"stats": stats, "commitments": commitments,
            "entries": [{k: row[k] for k in ("id", "date", "summary")} for row in entries]}


@router.get("/entries/{entry_id}")
def entry(entry_id: int, user: User):
    row = db.get_reflection_by_id(entry_id, user["path"])
    if not row:
        raise HTTPException(404, "This entry is no longer available.")
    return row


class Changes(BaseModel):
    model_config = ConfigDict(str_max_length=32000)
    summary: str
    wins: str
    progress: str = ""
    challenges: str
    focus: str


@router.put("/entries/{entry_id}")
def edit(entry_id: int, changes: Changes, user: User):
    edit_entry(user["path"], entry(entry_id, user), changes.model_dump())
    return entry(entry_id, user)


@router.delete("/entries/{entry_id}")
def remove_entry(entry_id: int, user: User):
    db.delete_reflection(entry_id, user["path"])
    with draft_lock:
        for key, draft in list(drafts.items()):
            if key[0] == user["session"] and draft.saved_id == entry_id:
                del drafts[key]


class Commitment(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=2000)
    kind: Literal["commitment", "goal"]


@router.post("/commitments")
def add(form: Commitment, user: User):
    if form.kind == "goal":
        db.upsert_memory_item("goal", form.text, source="user_commitment", db_path=user["path"])
    db.add_commitment(form.text, db_path=user["path"])


class Status(BaseModel):
    status: Literal["completed", "postponed", "dropped"]


@router.patch("/commitments/{item_id}")
def change(item_id: int, form: Status, user: User):
    db.update_commitment_status(item_id, form.status, db_path=user["path"])


@router.delete("/commitments/{item_id}")
def remove(item_id: int, user: User):
    db.delete_commitment(item_id, user["path"])


@router.delete("/memory/{item_id}")
def archive(item_id: int, user: User):
    db.deactivate_memory_item(item_id, user["path"])


app.include_router(router)

# Mount the Vite build after the API routes so they keep priority.
frontend_dist = Path(__file__).resolve().parent / "frontend" / "dist"
if (frontend_dist / "index.html").is_file():
    app.mount("/", StaticFiles(directory=frontend_dist, html=True), name="frontend")
